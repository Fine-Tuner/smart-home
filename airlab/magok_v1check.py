"""Winter spec v1 vs Magok: the one post-freeze check of docs/model-spec-v1.md §6.

Rules: docs/magok-v1check-protocol.md. No fitting: spec v1 ranges, constants and default households are used as
they are; only Magok-specific automatic inputs (era, plan, position, end unit, orientation, shading) are set here.

uv run python -m airlab.magok_v1check            # -> artifacts/magok-v1check.json, artifacts/magok-v1check.png
uv run python -m airlab.magok_v1check --draws 2  # smoke run, writes nothing
"""

from __future__ import annotations

import argparse
import json
import time
from collections import defaultdict
from concurrent.futures import ProcessPoolExecutor
from dataclasses import replace

import numpy as np

from airlab import apt_rc as rc
from airlab import magok_mech as mm
from airlab import spec_v1 as sv
from airlab.magok_rc import ART, BASES
from airlab.magok_shade import FIRST, LAST

SEED = 0
N_DRAWS = sv.N_DRAWS
ERA = 2009  # 2014 complexes and MG09: business-plan approval 2009-2010
SCOPE = ((55.0, 65.0), (80.0, 90.0))  # private areas mapped to the 59 / 84 m2 plans that v1 computes
METER_KWH = {"mwh": 1000.0, "gcal": 1163.0}  # the OA-22837 heat unit is not documented
POS3 = mm.POS3
JUDGED = ("l1_mid_level", "l2_mid_spread", "m1", *[f"m3_{c}" for c in POS3])


def in_scope(area: float) -> bool:
    return any(lo <= area <= hi for lo, hi in SCOPE)


def end_units(units) -> np.ndarray:
    """End unit = smallest or largest line number in its building (all units of the building count)."""
    lines = defaultdict(list)
    for u in units:
        lines[(u.block, u.dong)].append(u.line)
    ends = {k: (min(v), max(v)) for k, v in lines.items()}
    return np.array([u.line in ends[(u.block, u.dong)] for u in units])


def setup() -> dict:
    """Magok state of the earlier experiments (magok_mech.setup), restricted to the v1 plans."""
    S = mm.setup()
    data = S["data"]
    area = np.array([u.area for u in data.units])
    scope = np.array([in_scope(a) for a in area])
    keep = scope[S["idx"]]
    for k in ("front", "back", "rec", "f_front", "f_back"):
        S[k] = S[k][keep]
    S["idx"] = S["idx"][keep]
    S["sims_sel"] = S["sims_sel"] & scope
    S["area"] = area
    S["end"] = end_units(data.units)
    return S


def _init() -> None:
    mm._S.update(setup())


def _sky(p: rc.Params, rows: np.ndarray) -> rc.Params:
    S = mm._S
    p.f_sky_front, p.f_sky_back = S["f_front"][rows].copy(), S["f_back"][rows].copy()
    return p


def simulate(i: int):
    """One draw: one envelope set for every unit, a default household and a fixed default neighbour per unit."""
    S = mm._S
    rng = np.random.default_rng([SEED, i])
    idx, base, pos, end, area = S["idx"], S["base"], S["pos"], S["end"], S["area"]
    n = len(idx)
    bld = sv.draw_building(rng, sv.Home(84.0, ERA, "mid", extended=True))
    user = [sv.draw_household(rng, sv.Household(), float(area[k])) for k in idx]
    nbh = [sv.draw_household(rng, sv.Household(), float(area[k])) for k in idx]
    vacant = rng.random(n) < sv.DEFAULT["neighbour_vacant_p"]
    vacant_t = rng.uniform(*sv.DEFAULT["vacant_t"], n)
    groups = defaultdict(list)
    for r, k in enumerate(idx):
        groups[(base[k], pos[k], bool(end[k]))].append(r)
    times = S["times"]
    daily = hourly = days = None
    old = sv.apply_constants()
    try:
        for (plan, p, e), rows in groups.items():
            rows = np.array(rows)
            env = BASES[plan]  # per-m2 results do not depend on scaling the plan to the unit's area
            home = sv.Home(float(area[idx[rows[0]]]), ERA, p, extended=True, end_unit=e)
            w = rc.Weather(times, S["t_out"], S["front"][rows], S["back"][rows], S["rec"][rows], S["dts"])
            # neighbours: a mid-floor unit of the same building with a default household (spec v1 §1.3)
            mid = replace(home, position="mid", end_unit=False)
            pn = _sky(sv.params_for(mid, [(bld, nbh[r]) for r in rows]), rows)
            tn = np.array([sv.setpoint_series(times, nbh[r]["t_set"], nbh[r]["mode"]) for r in rows])
            nb_air, nb_heat = rc.neighbour_series(env, pn, w, t_set_h=tn)
            v = vacant[rows]
            nb_air[v] = vacant_t[rows][v, None, None]
            nb_heat[v] = vacant_t[rows][v, None, None]
            pu = _sky(sv.params_for(home, [(bld, user[r]) for r in rows]), rows)
            tu = np.array([sv.setpoint_series(times, user[r]["t_set"], user[r]["mode"]) for r in rows])
            res = rc.simulate(env, p, pu, w, t_set_h=tu, nb_air=nb_air, nb_heated=nb_heat)
            if daily is None:
                days = res.days
                daily = np.full((n, len(days)), np.nan)
                hourly = np.full((n, len(times)), np.nan)
            daily[rows], hourly[rows] = res.heat_kwh_m2, res.hourly_kwh_m2
    finally:
        for k, val in old.items():
            setattr(rc, k, val)
    return days, daily, hourly, bld


def mid_values_model(days_m, daily_m) -> dict:
    """Per set: Jan 2 - Feb 28 kWh/m2 of the complete mid-floor units."""
    S = mm._S
    data, pos, idx, sims_sel = S["data"], S["pos"], S["idx"], S["sims_sel"]
    block = np.array([u.block for u in data.units])
    complete = np.isfinite(data.daily[:, S["d0"]:S["d1"] + 1]).all(1)
    row_of = np.full(len(data.units), -1)
    row_of[idx] = np.arange(len(idx))
    a0, a1 = days_m.index(FIRST), days_m.index(LAST)
    out = {}
    for key, blocks in mm.SETS:
        mid = np.isin(block, blocks) & sims_sel & complete & (pos == "mid")
        out[key] = daily_m[row_of[mid]][:, a0:a1 + 1].sum(1)
    return out


def spread(v) -> float:
    p25, p75 = np.percentile(v, [25, 75])
    return float(p75 / p25)


def run_one(i: int):
    t0 = time.time()
    days_m, daily_m, hourly_m, bld = simulate(i)
    m = mm.metrics(days_m, daily_m, hourly_m)
    for key, v in mid_values_model(days_m, daily_m).items():
        m[key]["l1_mid_level"] = float(np.median(v))
        m[key]["l2_mid_spread"] = spread(v)
        m[key]["mid_p25_p75"] = np.percentile(v, [25, 75]).tolist()
        m[key]["mid_below_2"] = float(np.mean(v < 2.0))
        m[key]["n_mid"] = int(len(v))
    return i, m, bld, time.time() - t0


def observed(rng) -> dict:
    S = mm._S
    obs = mm.observed(rng)
    data, pos, sims_sel = S["data"], S["pos"], S["sims_sel"]
    block = np.array([u.block for u in data.units])
    complete = np.isfinite(data.daily[:, S["d0"]:S["d1"] + 1]).all(1)
    for key, blocks in mm.SETS:
        mid = np.isin(block, blocks) & sims_sel & complete & (pos == "mid")
        v = S["win_obs"][mid] / S["area"][mid]  # meter units per m2
        lv = {u: float(np.median(v) * f) for u, f in METER_KWH.items()}
        obs[key].update(l1_mid_level=[min(lv.values()), max(lv.values())], l1_by_unit=lv, l2_mid_spread=spread(v),
                        mid_p25_p75_mwh=(np.percentile(v, [25, 75]) * METER_KWH["mwh"]).tolist(),
                        n_mid=int(mid.sum()), n_all=int((np.isin(block, blocks) & sims_sel & complete).sum()))
    return obs


def summarize(runs: list[dict], obs: dict) -> dict:
    out = {}
    for key, _ in mm.SETS:
        vals = {k: [r[key][k] for r in runs] for k in ("l1_mid_level", "l2_mid_spread", "m1", "m2", "m4")}
        for c in POS3:
            vals[f"m3_{c}"] = [r[key]["m3"][c] for r in runs]
        rng_ = {k: dict(p5=float(np.percentile(v, 5)), median=float(np.median(v)), p95=float(np.percentile(v, 95)))
                for k, v in vals.items()}
        o = obs[key]
        ov = {"l1_mid_level": o["l1_mid_level"], "l2_mid_spread": o["l2_mid_spread"], "m1": o["m1"], "m2": o["m2"],
              "m4": o["m4"], **{f"m3_{c}": o["m3"][c] for c in POS3}}
        verdict = {}
        for k, x in ov.items():
            r = rng_[k]
            if isinstance(x, list):  # an observed interval: included when it overlaps the model range
                inc = r["p5"] <= x[1] and r["p95"] >= x[0]
                side = "in" if inc else ("model high" if r["p5"] > x[1] else "model low")
            else:
                inc = r["p5"] <= x <= r["p95"]
                side = "in" if inc else ("model high" if x < r["p5"] else "model low")
            verdict[k] = dict(observed=x, included=bool(inc), side=side, width=float(r["p95"] - r["p5"]),
                              judged=k in JUDGED)
        ok = all(verdict[k]["included"] for k in JUDGED)
        out[key] = dict(ranges=rng_, verdict=verdict, decision="absolute range" if ok else "percent only")
    return out


def main(n_draws: int = N_DRAWS, workers: int = 5) -> None:
    _init()
    S = mm._S
    obs = observed(np.random.default_rng(SEED + 1))
    print("units simulated", len(S["idx"]), "end units", int(S["end"][S["idx"]].sum()), flush=True)
    print("observed", json.dumps({k: {kk: obs[k][kk] for kk in ("l1_mid_level", "l2_mid_spread", "m1", "m3", "m4",
                                                                "n_mid")} for k in obs}, default=float), flush=True)
    runs, blds = [None] * n_draws, [None] * n_draws
    with ProcessPoolExecutor(workers, initializer=_init) as ex:
        for i, m, bld, sec in ex.map(run_one, range(n_draws)):
            runs[i], blds[i] = m, bld
            r = m["main"]
            print(f"[{i}] mid {r['l1_mid_level']:.1f} spread {r['l2_mid_spread']:.2f} M1 {r['m1']:.2f} "
                  f"M3 { {k: round(v, 2) for k, v in r['m3'].items()} } M4 {r['m4']:.3f} ({sec:.0f}s)", flush=True)
    summ = summarize(runs, obs)
    for key, s in summ.items():
        print(key, s["decision"], {k: (v["side"], round(v["width"], 2)) for k, v in s["verdict"].items()}, flush=True)
    if n_draws < N_DRAWS:
        return
    out = {"protocol": "docs/magok-v1check-protocol.md", "spec": "docs/model-spec-v1.md", "n_draws": n_draws,
           "era": ERA, "scope_m2": SCOPE, "units_simulated": int(len(S["idx"])),
           "end_units_simulated": int(S["end"][S["idx"]].sum()), "observed": obs, "buildings": blds, "runs": runs,
           "summary": summ}
    ART.mkdir(exist_ok=True)
    (ART / "magok-v1check.json").write_text(json.dumps(out, indent=1, ensure_ascii=False, default=float))
    plot(out)


def plot(out) -> None:
    import matplotlib

    matplotlib.use("Agg")
    import matplotlib.pyplot as plt

    keys = [*JUDGED, "m4"]
    fig, ax = plt.subplots(1, len(keys), figsize=(18, 3.8))
    for j, k in enumerate(keys):
        vals = [r["main"]["m3"][k[3:]] if k.startswith("m3_") else r["main"][k] for r in out["runs"]]
        ax[j].scatter(np.random.default_rng(0).uniform(-0.1, 0.1, len(vals)), vals, s=10)
        rr = out["summary"]["main"]["ranges"][k]
        ax[j].plot([0, 0], [rr["p5"], rr["p95"]], lw=4, alpha=0.4)
        o = out["summary"]["main"]["verdict"][k]["observed"]
        if isinstance(o, list):
            ax[j].axhspan(*o, color="k", alpha=0.15, label="observed")
        else:
            ax[j].axhline(o, color="k", label="observed")
        ax[j].set_xticks([])
        ax[j].set_title(k + ("" if k in JUDGED else " (report)"), fontsize=9)
    ax[0].legend(fontsize=8)
    fig.suptitle(f"Winter spec v1 vs Magok 2014 complexes, 59/84 m2 plans ({out['n_draws']} draws, 5-95% bars): "
                 f"{out['summary']['main']['decision']}")
    fig.tight_layout()
    fig.savefig(ART / "magok-v1check.png", dpi=120)


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--draws", type=int, default=N_DRAWS)
    ap.add_argument("--workers", type=int, default=5)
    a = ap.parse_args()
    main(a.draws, a.workers)
