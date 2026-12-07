"""Magok neighbour coupling check: do units directly above or below a unit that was not heated all winter use more
heat, and does the v1.0 model say the same? Rules: docs/magok-neighbour-protocol.md (confirmed 2026-12-07).

The model prediction is computed and saved before the measured neighbours' heat is read:

    uv run python -m airlab.magok_neighbour model      # -> artifacts/magok-neighbour-model.json (about 5 min)
    uv run python -m airlab.magok_neighbour observed   # -> artifacts/magok-neighbour.json (needs the model file)
"""

from __future__ import annotations

import json
import sys
import time
from collections import defaultdict
from concurrent.futures import ProcessPoolExecutor

import numpy as np

from airlab import apt_rc as rc
from airlab import magok_mech as mm
from airlab import magok_occupancy as mo
from airlab import magok_v1check as v1
from airlab import spec_v1 as sv
from airlab.magok_data import MAIN_BLOCKS
from airlab.magok_rc import ART, BASES
from airlab.magok_shade import FIRST, LAST

T_MAX, T_MAX_SENS = 0.5, 1.0  # kWh/m2 over the window (MWh basis): "not heated"
FLOOR_SPAN = 3  # controls within +-3 floors of the exposed unit, same line group
MIN_CONTROLS = 2
VACANT_SHARE = 0.5  # share of whole-day absences (electricity and water) for an "empty" unheated unit
N_BOOT, SEED = 2000, 0
T_OFF = 10.0  # setpoint of the unheated unit in the model
KINDS = ("above", "below", "both")  # where the unheated unit is: above the exposed unit (N1), below (N2), both (N3)
MODEL_OUT, OUT = ART / "magok-neighbour-model.json", ART / "magok-neighbour.json"
_SEL: dict = {}


def own_heat(S) -> np.ndarray:
    """kWh/m2 over the window, MWh basis (the meter unit is undocumented: magok_v1check.METER_KWH)."""
    return S["win_obs"] / S["area"] * v1.METER_KWH["mwh"]


def select(S, t_max: float = T_MAX, fake_t: np.ndarray | None = None) -> dict:
    """Unheated units T, exposed units E (mid floor, directly above or below a T) with their controls.

    Uses each unit's own heat only to decide whether it is a T (below t_max) or a heated unit; the exposed units'
    heat is never read here. fake_t: placebo T units (real T are then excluded like their neighbours)."""
    data, pos, gid = S["data"], S["pos"], S["gid"]
    units = data.units
    own = own_heat(S)
    complete = np.isfinite(own)
    scope = np.array([v1.in_scope(a) for a in S["area"]])
    real_t = complete & (own < t_max)
    t = real_t if fake_t is None else fake_t
    heated = complete & ~real_t & ~t
    at = {(u.block, u.dong, u.line, u.floor): i for i, u in enumerate(units)}
    busy = {(units[i].block, units[i].dong, units[i].floor) for i in np.where(real_t | t)[0]}

    def vert(i, df):
        u = units[i]
        j = at.get((u.block, u.dong, u.line, u.floor + df))
        return j if j is not None and gid[j] == gid[i] else None

    near_real = np.zeros(len(units), bool)
    for i in np.where(real_t)[0]:
        for df in (-1, 1):
            if (j := vert(i, df)) is not None:
                near_real[j] = True
    exposed, pool = [], defaultdict(list)
    for i in np.where(heated & scope & (pos == "mid"))[0]:
        u = units[i]
        if (u.block, u.dong, u.floor) in busy:
            continue  # another unheated unit on the same floor of the building: keep side effects out
        up, dn = vert(i, 1), vert(i, -1)
        t_up, t_dn = up is not None and t[up], dn is not None and t[dn]
        if fake_t is not None and near_real[i]:
            continue
        if t_up or t_dn:
            kind = "both" if t_up and t_dn else "above" if t_up else "below"
            exposed.append(dict(i=int(i), kind=kind, up=int(up) if t_up else None, dn=int(dn) if t_dn else None))
        else:
            pool[gid[i]].append(int(i))
    kept, dropped = [], 0
    for e in exposed:
        f = units[e["i"]].floor
        c = [j for j in pool[gid[e["i"]]] if abs(units[j].floor - f) <= FLOOR_SPAN]
        if len(c) < MIN_CONTROLS:
            dropped += 1
            continue
        e["controls"] = c
        e["block"] = units[e["i"]].block
        e["dong"] = f"{units[e['i']].block}|{units[e['i']].dong}"
        kept.append(e)
    return dict(t=np.where(t)[0].tolist(), exposed=kept, dropped=dropped, heated=heated)


def t_class(S) -> tuple[np.ndarray, np.ndarray]:
    """Per unit: empty (whole-day absence share >= VACANT_SHARE) and mean electric power in W/m2 over the window."""
    data = S["data"]
    h = mo.joined(data.units)
    d0, d1 = mo.day_index(FIRST), mo.day_index(LAST)
    days = list(range(d0, d1 + 1))
    elec = h[:, 0].reshape(len(h), mo.NDAYS, 24)[:, days]
    night = elec[:, :, 2:5].reshape(len(h), -1)
    base = np.nanpercentile(np.where(np.isfinite(night), night, np.nan), 25, axis=1)
    _, absent_day, _ = mo.occupancy(h, base, mo.THR)
    empty = absent_day[:, days].mean(1) >= VACANT_SHARE
    w_m2 = np.nanmean(elec, axis=(1, 2)) * 1000 / S["area"]  # kWh per hour -> W, per m2
    return empty, w_m2


# ---------------------------------------------------------------- model (computed first)
def _init() -> None:
    v1._init()
    S = mm._S
    sel = select(S)
    empty, w_m2 = t_class(S)
    row_of = np.full(len(S["data"].units), -1)
    row_of[S["idx"]] = np.arange(len(S["idx"]))
    _SEL.update(sel=sel, empty=empty, w_m2=w_m2, row_of=row_of)


def _window(res) -> np.ndarray:
    a0, a1 = res.days.index(FIRST), res.days.index(LAST)
    return res.heat_kwh_m2[:, a0:a1 + 1].sum(1)


def draw(i: int):
    """One draw: v1.0 envelope and default households; each exposed unit with default neighbours, then with its
    unheated neighbour(s) replaced by a simulated unheated unit (10 C setpoint) of the same line."""
    S, sel, empty, w_m2, row_of = mm._S, _SEL["sel"], _SEL["empty"], _SEL["w_m2"], _SEL["row_of"]
    exp = [e for e in sel["exposed"] if row_of[e["i"]] >= 0]  # units with building geometry
    rng = np.random.default_rng([SEED, i])
    bld = sv.draw_building(rng, sv.Home(84.0, v1.ERA, "mid", extended=True))
    area, base, pos, end = S["area"], S["base"], S["pos"], S["end"]
    user = [sv.draw_household(rng, sv.Household(), float(area[e["i"]])) for e in exp]
    nbh = [sv.draw_household(rng, sv.Household(), float(area[e["i"]])) for e in exp]
    pairs = [(r, side, t) for r, e in enumerate(exp) for side, t in (("up", e["up"]), ("dn", e["dn"])) if t is not None]
    t_hh = [sv.draw_household(rng, sv.Household(), float(area[t])) for _, _, t in pairs]
    t_nb = [sv.draw_household(rng, sv.Household(), float(area[t])) for _, _, t in pairs]
    times = S["times"]

    def weather(rows):
        return rc.Weather(times, S["t_out"], S["front"][rows], S["back"][rows], S["rec"][rows], S["dts"])

    def neighbours(env, home, hhs, rows, w):
        mid = sv.Home(home.area, v1.ERA, "mid", extended=True)
        pn = v1._sky(sv.params_for(mid, [(bld, h) for h in hhs]), rows)
        tn = np.array([sv.setpoint_series(times, h["t_set"], h["mode"]) for h in hhs])
        return rc.neighbour_series(env, pn, w, t_set_h=tn)

    old = sv.apply_constants()
    try:
        # 1. the unheated units, one per (exposed unit, side), on the exposed unit's facade and sky
        t_air, t_heat = {}, {}
        groups = defaultdict(list)
        for k, (r, side, t) in enumerate(pairs):
            groups[(base[t], pos[t], bool(end[t]))].append(k)
        for (plan, p, e), ks in groups.items():
            rows = np.array([row_of[exp[pairs[k][0]]["i"]] for k in ks])
            env, w = BASES[plan], weather(rows)
            home = sv.Home(float(area[pairs[ks[0]][2]]), v1.ERA, p, extended=True, end_unit=e)
            nb_air, nb_heat = neighbours(env, home, [t_nb[k] for k in ks], rows, w)
            hh = [dict(t_hh[k], vent=0.0) if empty[pairs[k][2]] else t_hh[k] for k in ks]
            pt = v1._sky(sv.params_for(home, [(bld, h) for h in hh]), rows)
            for j, k in enumerate(ks):
                if empty[pairs[k][2]]:  # an empty unit: its own measured electricity is the only internal gain
                    pt.q_int[j] = w_m2[pairs[k][2]]
            res = rc.simulate(env, p, pt, w, t_set_h=np.full((len(ks), len(times)), T_OFF), nb_air=nb_air,
                              nb_heated=nb_heat, record_zones=True)
            for j, k in enumerate(ks):
                t_air[k], t_heat[k] = res.zone_air_h[j], res.zone_heated_h[j]
        # 2. the exposed units: default neighbours, then the unheated one(s) in place
        base_h, exp_h = np.full(len(exp), np.nan), np.full(len(exp), np.nan)
        by_r = defaultdict(dict)
        for k, (r, side, _) in enumerate(pairs):
            by_r[r][side] = k
        groups = defaultdict(list)
        for r, e in enumerate(exp):
            groups[(base[e["i"]], bool(end[e["i"]]))].append(r)
        for (plan, e), rs in groups.items():
            rows = np.array([row_of[exp[r]["i"]] for r in rs])
            env, w = BASES[plan], weather(rows)
            home = sv.Home(float(area[exp[rs[0]]["i"]]), v1.ERA, "mid", extended=True, end_unit=e)
            nb_air, nb_heat = neighbours(env, home, [nbh[r] for r in rs], rows, w)
            pu = v1._sky(sv.params_for(home, [(bld, user[r]) for r in rs]), rows)
            tu = np.array([sv.setpoint_series(times, user[r]["t_set"], user[r]["mode"]) for r in rs])
            base_h[rs] = _window(rc.simulate(env, "mid", pu, w, t_set_h=tu, nb_air=nb_air, nb_heated=nb_heat))
            nb_air2, nb_heat2 = nb_air.copy(), nb_heat.copy()
            for j, r in enumerate(rs):
                if "up" in by_r[r]:
                    nb_heat2[j] = t_heat[by_r[r]["up"]]  # the unit above heats our ceiling through its slab
                if "dn" in by_r[r]:
                    nb_air2[j] = t_air[by_r[r]["dn"]]  # our slab loses to the air of the unit below
            exp_h[rs] = _window(rc.simulate(env, "mid", pu, w, t_set_h=tu, nb_air=nb_air2, nb_heated=nb_heat2,
                                            nb_side_air=nb_air))
    finally:
        for k, val in old.items():
            setattr(rc, k, val)
    return i, base_h, exp_h


def _summ(v) -> dict:
    v = np.asarray(v, float)
    return dict(p5=float(np.percentile(v, 5)), median=float(np.median(v)), p95=float(np.percentile(v, 95)))


def _groups(exposed, empty) -> dict[str, np.ndarray]:
    """Index sets of the exposed list: judged (main blocks) per kind, empty/occupied splits, MG09."""
    kind = np.array([e["kind"] for e in exposed])
    main = np.array([e["block"] in MAIN_BLOCKS for e in exposed])
    t_empty = np.array([any(empty[t] for t in (e["up"], e["dn"]) if t is not None) for e in exposed])
    out = {}
    for k in KINDS:
        out[k] = main & (kind == k)
        out[f"{k}_empty_t"] = main & (kind == k) & t_empty
        out[f"{k}_occupied_t"] = main & (kind == k) & ~t_empty
        out[f"mg09_{k}"] = ~main & (kind == k)
    return out


def model(n_draws: int = v1.N_DRAWS, workers: int = 5) -> None:
    _init()
    S, sel, empty, row_of = mm._S, _SEL["sel"], _SEL["empty"], _SEL["row_of"]
    exp = [e for e in sel["exposed"] if row_of[e["i"]] >= 0]
    t0 = time.time()
    with ProcessPoolExecutor(workers, initializer=_init) as ex:
        runs = sorted(ex.map(draw, range(n_draws)), key=lambda x: x[0])
    base_h = np.array([r[1] for r in runs])
    exp_h = np.array([r[2] for r in runs])
    ratio, diff = exp_h / base_h, exp_h - base_h
    out = dict(protocol="docs/magok-neighbour-protocol.md", draws=n_draws, seconds=round(time.time() - t0),
               n_t=len(sel["t"]), n_exposed=len(sel["exposed"]), n_exposed_dropped_few_controls=sel["dropped"],
               n_exposed_modelled=len(exp), exposed=[S["data"].units[e["i"]].__dict__ | {"kind": e["kind"]} for e in exp],
               base_kwh_m2=_summ(np.nanmedian(base_h, axis=1)), metrics={})
    for name, m in _groups(exp, empty).items():
        if not m.any():
            continue
        out["metrics"][name] = dict(n=int(m.sum()), r=_summ(np.nanmedian(ratio[:, m], axis=1)),
                                    d_kwh_m2=_summ(np.nanmedian(diff[:, m], axis=1)))
    MODEL_OUT.write_text(json.dumps(out, ensure_ascii=False, indent=1))
    print(json.dumps({k: v for k, v in out.items() if k != "exposed"}, ensure_ascii=False, indent=1))


# ---------------------------------------------------------------- observed (after the model file exists)
def effects(S, exposed) -> tuple[np.ndarray, np.ndarray]:
    own = own_heat(S)
    r = np.array([own[e["i"]] / np.median(own[e["controls"]]) for e in exposed])
    d = np.array([own[e["i"]] - np.median(own[e["controls"]]) for e in exposed])
    return r, d


def boot(values: np.ndarray, clusters: np.ndarray, rng) -> list[float]:
    """90% interval of the median, resampling buildings (dong) with replacement."""
    ids = np.unique(clusters)
    members = [np.where(clusters == c)[0] for c in ids]
    meds = []
    for _ in range(N_BOOT):
        pick = rng.integers(len(ids), size=len(ids))
        meds.append(np.median(values[np.concatenate([members[p] for p in pick])]))
    return np.percentile(meds, [5, 95]).tolist()


def measured(S, sel, empty, rng) -> dict:
    exp = sel["exposed"]
    r, d = effects(S, exp)
    clusters = np.array([e["dong"] for e in exp])
    out = {}
    for name, m in _groups(exp, empty).items():
        if m.sum() < 3:
            out[name] = dict(n=int(m.sum()))
            continue
        out[name] = dict(n=int(m.sum()), r=float(np.median(r[m])), r_90=boot(r[m], clusters[m], rng),
                         d_kwh_m2_mwh=float(np.median(d[m])), d_90_mwh=boot(d[m], clusters[m], rng),
                         d_kwh_m2_gcal=float(np.median(d[m]) * v1.METER_KWH["gcal"] / v1.METER_KWH["mwh"]))
    return out


def placebo(S, sel, rng) -> dict:
    """Random heated mid units (main blocks, in scope, away from real unheated units) as fake T, same count as the
    real T of the main blocks; the same exposure and control rules; r pooled over all kinds."""
    units, own, pos = S["data"].units, own_heat(S), S["pos"]
    real = np.zeros(len(units), bool)
    real[sel["t"]] = True
    main = np.array([u.block in MAIN_BLOCKS for u in units])
    scope = np.array([v1.in_scope(a) for a in S["area"]])
    cand = np.where(np.isfinite(own) & ~real & main & scope & (pos == "mid"))[0]
    fake = np.zeros(len(units), bool)
    fake[rng.choice(cand, size=int((real & main).sum()), replace=False)] = True
    ps = select(S, fake_t=fake)
    exp = [e for e in ps["exposed"] if e["block"] in MAIN_BLOCKS]
    r, _ = effects(S, exp)
    return dict(n_fake_t=int(fake.sum()), n_exposed=len(exp), r=float(np.median(r)),
                r_90=boot(r, np.array([e["dong"] for e in exp]), rng))


def verdict(mod: dict, obs: dict) -> dict:
    sides = {}
    for k in ("above", "below"):
        m, o = mod["metrics"][k]["r"], obs[k]
        lo, hi = o["r_90"]
        sides[k] = "in" if m["p5"] <= hi and m["p95"] >= lo else ("model high" if m["p5"] > hi else "model low")
    s = set(sides.values())
    final = "맞음" if s == {"in"} else "모델 과대" if "model high" in s else "모델 과소"
    return dict(by_kind=sides, result=final)


def observed() -> None:
    if not MODEL_OUT.exists():
        sys.exit("run the model first: uv run python -m airlab.magok_neighbour model")
    mod = json.loads(MODEL_OUT.read_text())
    v1._init()
    S = mm._S
    empty, _ = t_class(S)
    rng = np.random.default_rng(SEED)
    sel = select(S)
    out = dict(protocol="docs/magok-neighbour-protocol.md", n_t=len(sel["t"]),
               n_t_main=int(sum(S["data"].units[t].block in MAIN_BLOCKS for t in sel["t"])),
               n_exposed=len(sel["exposed"]), dropped_few_controls=sel["dropped"],
               measured=measured(S, sel, empty, rng))
    out["placebo"] = placebo(S, sel, rng)
    lo, hi = out["placebo"]["r_90"]
    out["placebo"]["ok"] = bool(lo <= 1.0 <= hi)
    sens = select(S, t_max=T_MAX_SENS)
    out["sensitivity_t_max_1"] = dict(n_t=len(sens["t"]), measured={k: v for k, v in measured(S, sens, empty, rng).items()
                                                                     if k in KINDS})
    row_of = np.full(len(S["data"].units), -1)
    row_of[S["idx"]] = np.arange(len(S["idx"]))
    modelled = [e for e in sel["exposed"] if row_of[e["i"]] >= 0]
    out["measured_modelled_units_only"] = {k: v for k, v in measured(S, dict(sel, exposed=modelled), empty, rng).items()
                                           if k in KINDS}
    out["model"] = mod["metrics"]
    out["verdict"] = verdict(mod, out["measured"])
    OUT.write_text(json.dumps(out, ensure_ascii=False, indent=1))
    print(json.dumps(out, ensure_ascii=False, indent=1))


if __name__ == "__main__":
    cmd = sys.argv[1] if len(sys.argv) > 1 else ""
    if cmd == "model":
        model(int(sys.argv[2]) if len(sys.argv) > 2 else v1.N_DRAWS)
    elif cmd == "observed":
        observed()
    else:
        sys.exit(__doc__)
