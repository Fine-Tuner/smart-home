"""One-at-a-time sensitivity of the Magok metrics and of two recommendation levers to every model parameter.

Descriptive only (no judgement, no fitting). Each parameter is moved to the ends of its plausible range
(docs/parameter-register.md) with the others held at the base point.

uv run python -m airlab.magok_sens   # -> artifacts/magok-sens.json, artifacts/magok-sens.png
"""

from __future__ import annotations

import datetime as dt
import json
from collections import defaultdict
from concurrent.futures import ProcessPoolExecutor

import numpy as np

from airlab import apt_rc as rc
from airlab import magok_mech as mm
from airlab.magok_data import MAIN_BLOCKS
from airlab.magok_rc import ART, BASES, params
from airlab.magok_shade import FIRST, LAST

# name: (low, base, high). Envelope values follow the 2026-11-29 register; see docs/magok-sens-results.md.
SPACE = {
    "u_wall_dir": (0.33, 0.40, 0.47),
    "u_wall_ind": (0.45, 0.55, 0.64),
    "u_side": (0.27, 0.35, 0.47),
    "u_win_dir": (1.6, 2.1, 3.0),
    "u_win_ind": (2.1, 3.0, 4.3),
    "u_door": (1.4, 1.8, 2.7),
    "u_roof": (0.20, 0.25, 0.29),
    "u_low": (0.30, 0.33, 0.35),
    "tb_ua": (0.0, 0.13, 0.20),
    "t_ground": (4.0, 8.0, 12.0),
    "infiltration": (0.10, 0.15, 0.30),
    "mech_vent": (0.0, 0.35, 0.7),
    "shgc_eff": (0.13, 0.23, 0.31),
    "t_set": (20.0, 22.5, 25.0),
    "q_int": (3.0, 4.4, 6.0),
    "r_hs_mult": (0.75, 1.0, 1.35),
    # model constants (module globals of apt_rc)
    "INDIRECT_FACTOR": (0.3, 0.5, 0.7),
    "DOOR_FLOW": (30.0, 60.0, 200.0),
    "C_MASS_MULT": (0.5, 1.0, 1.5),
    "FURNITURE_C": (10e3, 20e3, 40e3),
    "SOLAR_TO_AIR": (0.2, 0.5, 0.8),
    "G_FLOOR_UP": (5.0, 6.4, 8.0),
    "CEILING_H": (2.2, 2.3, 2.45),
}
MODULE = ("INDIRECT_FACTOR", "DOOR_FLOW", "FURNITURE_C", "SOLAR_TO_AIR", "G_FLOOR_UP", "CEILING_H")
C_MASS0 = rc.C_MASS
N_LEVER = 150  # mid units used for the lever runs
SEED = 0


def base_point() -> dict:
    return {k: v[1] for k, v in SPACE.items()}


def apply_module(d: dict) -> None:
    for k in MODULE:
        setattr(rc, k, d[k])
    rc.C_MASS = C_MASS0 * d["C_MASS_MULT"]


def make_params(n: int, d: dict, rows, pos: str = "mid") -> rc.Params:
    """Optional keys: wall_field (multiplies both wall U), u_low_ground (indirect lowest floor over a garage)."""
    S = mm._S
    wf = d.get("wall_field", 1.0)
    u_low = d["u_low_ground"] if pos == "low_ground" and "u_low_ground" in d else d["u_low"]
    pr = params(n, u_wall_dir=d["u_wall_dir"] * wf, u_wall_ind=d["u_wall_ind"] * wf, u_win_dir=d["u_win_dir"],
                u_win_ind=d["u_win_ind"], u_roof=d["u_roof"], u_low=u_low, t_ground=d["t_ground"],
                ach=d["infiltration"] + d["mech_vent"], q_int=d["q_int"], r_hs_mult=d["r_hs_mult"],
                t_set=d["t_set"], shgc=d["shgc_eff"], sky=1.0, ext=1.0, u_door=d["u_door"], u_side=d["u_side"] * wf,
                tb_ua=d["tb_ua"])
    pr.f_sky_front, pr.f_sky_back = S["f_front"][rows].copy(), S["f_back"][rows].copy()
    return pr


def simulate(d: dict, rows_only=None, t_set_fn=None):
    """All simulated units (or only `rows_only`, positions into idx). t_set_fn(n, times) -> (n, hours)."""
    S = mm._S
    apply_module(d)
    idx, base, pos = S["idx"], S["base"], S["pos"]
    sel = np.arange(len(idx)) if rows_only is None else rows_only
    groups = defaultdict(list)
    for r in sel:
        groups[(base[idx[r]], pos[idx[r]])].append(r)
    daily = hourly = days = None
    for (b, p), rows in groups.items():
        rows = np.array(rows)
        n = len(rows)
        w = rc.Weather(S["times"], S["t_out"], S["front"][rows], S["back"][rows], S["rec"][rows], S["dts"])
        tset = None if t_set_fn is None else t_set_fn(n, S["times"], d["t_set"])
        res = rc.simulate(BASES[b], p, make_params(n, d, rows, p), w, t_set_h=tset)
        if daily is None:
            days = res.days
            daily = np.full((len(idx), len(days)), np.nan)
            hourly = np.full((len(idx), len(S["times"])), np.nan)
        daily[rows], hourly[rows] = res.heat_kwh_m2, res.hourly_kwh_m2
    return days, daily, hourly


def minus_one(n, times, t):
    return np.full((n, len(times)), t - 1.0)


def weekday_setback(n, times, t):
    """3 K lower on weekdays 09-17 (hours ending 10..17)."""
    away = np.array([t_.weekday() < 5 and 10 <= t_.hour <= 17 for t_ in times])
    return np.repeat(np.where(away, t - 3.0, t)[None, :], n, axis=0)


def lever_rows() -> np.ndarray:
    S = mm._S
    block = np.array([u.block for u in S["data"].units])
    cand = np.where((S["pos"][S["idx"]] == "mid") & np.isin(block[S["idx"]], MAIN_BLOCKS))[0]
    return np.sort(np.random.default_rng(SEED).choice(cand, N_LEVER, replace=False))


def levers(d: dict) -> dict:
    rows = lever_rows()
    out = {}
    tot = {}
    for name, fn in (("base", None), ("minus1", minus_one), ("setback", weekday_setback)):
        days, daily, _ = simulate(d, rows, fn)
        a0, a1 = days.index(FIRST), days.index(LAST)
        tot[name] = float(np.nansum(daily[rows][:, a0:a1 + 1]))
    out["setpoint_minus1"] = tot["minus1"] / tot["base"] - 1
    out["weekday_setback3"] = tot["setback"] / tot["base"] - 1
    return out


def run_one(job):
    name, end, d = job
    m = mm.metrics(*simulate(d))
    m["levers"] = levers(d)
    return name, end, m


def main(workers: int = 5) -> None:
    mm._init()
    b = base_point()
    jobs = [("base", "base", b)]
    for k, (lo, _, hi) in SPACE.items():
        jobs += [(k, "low", {**b, k: lo}), (k, "high", {**b, k: hi})]
    res: dict = defaultdict(dict)
    with ProcessPoolExecutor(workers, initializer=mm._init) as ex:
        for name, end, m in ex.map(run_one, jobs):
            res[name][end] = m
            r = m["main"]
            print(f"{name:16s} {end:4s} M1 {r['m1']:.2f} M4 {r['m4']:.3f} 1F {r['m3']['low_ground']:.2f} "
                  f"pil {r['m3']['low_pilotis']:.2f} top {r['m3']['top']:.2f} mid {r['mid_kwh_m2']:.1f} "
                  f"L1 {m['levers']['setpoint_minus1']:+.3f} L2 {m['levers']['weekday_setback3']:+.3f}", flush=True)
    out = {"space": SPACE, "base": res.pop("base")["base"], "runs": dict(res), "n_lever_units": N_LEVER}
    ART.mkdir(exist_ok=True)
    (ART / "magok-sens.json").write_text(json.dumps(out, indent=1, default=float))
    plot(out)


METRICS = (("mid_kwh_m2", "mid-floor kWh/m2"), ("m1", "M1 sun effect"), ("m3:low_ground", "M3 ground"),
           ("m3:low_pilotis", "M3 pilotis"), ("m3:top", "M3 top"), ("m4", "M4 13-16h share"),
           ("lv:setpoint_minus1", "lever: setpoint -1K"), ("lv:weekday_setback3", "lever: weekday setback"))


def value(m, key):
    if key.startswith("m3:"):
        return m["main"]["m3"][key[3:]]
    if key.startswith("lv:"):
        return m["levers"][key[3:]]
    return m["main"][key]


def plot(out) -> None:
    import matplotlib

    matplotlib.use("Agg")
    import matplotlib.pyplot as plt

    fig, axes = plt.subplots(2, 4, figsize=(18, 9))
    for ax, (key, title) in zip(axes.ravel(), METRICS):
        b = value(out["base"], key)
        rows = sorted(out["runs"], key=lambda k: -abs(value(out["runs"][k]["high"], key) - value(out["runs"][k]["low"], key)))
        for i, k in enumerate(rows):
            lo, hi = value(out["runs"][k]["low"], key) - b, value(out["runs"][k]["high"], key) - b
            ax.barh(i, lo, color="C0")
            ax.barh(i, hi, color="C3")
        ax.set_yticks(range(len(rows)), rows, fontsize=7)
        ax.invert_yaxis()
        ax.axvline(0, color="k", lw=0.6)
        ax.set_title(f"{title} (base {b:.3g})", fontsize=9)
    fig.suptitle("One-at-a-time sensitivity (blue = low end, red = high end), 2014 complexes")
    fig.tight_layout()
    fig.savefig(ART / "magok-sens.png", dpi=110)


if __name__ == "__main__":
    main()
