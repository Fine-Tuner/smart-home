"""Audited literature ranges vs Magok, no fitting. Rules: docs/magok-audit-protocol.md.

uv run python -m airlab.magok_audit   # -> artifacts/magok-audit.json, artifacts/magok-audit.png
"""

from __future__ import annotations

import json
from concurrent.futures import ProcessPoolExecutor

import numpy as np

from airlab import magok_mech as mm
from airlab import magok_sens as ms
from airlab.magok_rc import ART

SEED = 0
N_DRAWS = 30
RANGES = {
    "u_wall_dir": (0.36, 0.47), "u_wall_ind": (0.49, 0.64), "wall_field": (1.0, 1.15), "u_side": (0.27, 0.47),
    "u_win_dir": (1.6, 2.2), "u_win_ind": (2.1, 3.3), "u_door": (1.5, 2.7), "u_roof": (0.20, 0.29),
    "u_low": (0.30, 0.35), "u_low_ground": (0.43, 0.52), "t_ground": (2.0, 10.0), "tb_ua": (0.14, 0.24),
    "infiltration": (0.1, 0.4), "mech_share": (0.1, 0.6), "mech_eff": (0.15, 0.35),
    "glass": (0.35, 0.52), "incidence": (0.80, 0.90), "frame": (0.66, 0.75), "screen": (0.70, 0.93),
    "curtain": (0.75, 1.0), "t_set": (21.0, 25.0), "q_int": (3.0, 6.0), "INDIRECT_FACTOR": (0.3, 0.7),
    "SOLAR_TO_AIR": (0.0, 0.2), "C_MASS_MULT": (0.4, 1.5), "FURNITURE_C": (10e3, 30e3), "DOOR_FLOW": (30.0, 300.0),
    "G_FLOOR_UP": (6.0, 9.5), "r_hs_mult": (0.75, 1.3), "CEILING_H": (2.25, 2.4),
}
LEVEL_OBS = (16.9, 19.6)  # mid-floor Jan-Feb kWh/m2 if the meter is MWh / Gcal
LEVEL_WIDTH = 15.0


def draws(n: int) -> list[dict]:
    rng = np.random.default_rng(SEED)
    out = []
    for _ in range(n):
        d = {k: float(rng.uniform(*r)) for k, r in RANGES.items()}
        d["shgc_eff"] = d["glass"] * d["incidence"] * d["frame"] * d["screen"] * d["curtain"]
        d["mech_vent"] = d["mech_share"] * d["mech_eff"]
        out.append(d)
    return out


def run_one(job):
    i, d = job
    m = mm.metrics(*ms.simulate(d))
    m["levers"] = ms.levers(d)
    return i, m


def main(workers: int = 5) -> None:
    plan = draws(N_DRAWS)
    mm._init()
    obs = mm.observed(np.random.default_rng(SEED + 1))
    runs = [None] * N_DRAWS
    with ProcessPoolExecutor(workers, initializer=mm._init) as ex:
        for i, m in ex.map(run_one, enumerate(plan)):
            runs[i] = m
            r = m["main"]
            print(f"[{i}] shgc {plan[i]['shgc_eff']:.3f} vent {plan[i]['infiltration'] + plan[i]['mech_vent']:.2f} "
                  f"tset {plan[i]['t_set']:.1f} M1 {r['m1']:.2f} M4 {r['m4']:.3f} "
                  f"M3 { {k: round(v, 2) for k, v in r['m3'].items()} } mid {r['mid_kwh_m2']:.1f} "
                  f"L {m['levers']['setpoint_minus1']:+.3f}/{m['levers']['weekday_setback3']:+.3f}", flush=True)
    summ = mm.summarize(runs, obs)
    for key in summ:
        lv = [r[key]["mid_kwh_m2"] for r in runs]
        p5, p95 = float(np.percentile(lv, 5)), float(np.percentile(lv, 95))
        inc = p5 <= LEVEL_OBS[1] and p95 >= LEVEL_OBS[0]
        summ[key]["verdict"]["mid_kwh_m2"] = dict(observed=list(LEVEL_OBS), included=bool(inc),
                                                  side="in" if inc else ("model high" if p5 > LEVEL_OBS[1] else "model low"),
                                                  width=p95 - p5, informative=bool(p95 - p5 <= LEVEL_WIDTH))
        judged = ["m1", "m4", "m3_low_ground", "m3_low_pilotis", "m3_top", "mid_kwh_m2"]
        ok = all(summ[key]["verdict"][k]["included"] and summ[key]["verdict"][k]["informative"] for k in judged)
        summ[key]["overall"] = "pass" if ok else "partial"
    lev = {k: dict(zip(("p5", "median", "p95"), np.percentile([r["levers"][k] for r in runs], [5, 50, 95]).tolist()))
           for k in ("setpoint_minus1", "weekday_setback3")}
    out = {"protocol": "docs/magok-audit-protocol.md", "n_draws": N_DRAWS, "ranges": RANGES, "observed": obs,
           "draws": plan, "runs": runs, "summary": summ, "levers": lev}
    s = summ["main"]
    print(s["overall"], {k: (v["side"], round(v["width"], 2)) for k, v in s["verdict"].items()})
    print("levers", lev)
    ART.mkdir(exist_ok=True)
    (ART / "magok-audit.json").write_text(json.dumps(out, indent=1, ensure_ascii=False, default=float))
    plot(out)


def plot(out) -> None:
    import matplotlib

    matplotlib.use("Agg")
    import matplotlib.pyplot as plt

    keys = ["m1", "m4", "m3_low_ground", "m3_low_pilotis", "m3_top", "mid_kwh_m2"]
    fig, ax = plt.subplots(1, len(keys), figsize=(16, 3.8))
    for j, k in enumerate(keys):
        vals = [r["main"]["m3"][k[3:]] if k.startswith("m3") else r["main"][k] for r in out["runs"]]
        ax[j].scatter(np.random.default_rng(0).uniform(-0.1, 0.1, len(vals)), vals, s=10)
        o = out["summary"]["main"]["verdict"][k]["observed"]
        if isinstance(o, list):
            ax[j].axhspan(*o, color="k", alpha=0.15, label="observed")
        else:
            ax[j].axhline(o, color="k", label="observed")
        ax[j].set_xticks([])
        ax[j].set_title(k)
    ax[0].legend(fontsize=8)
    fig.suptitle("Audited ranges vs Magok 2014 complexes (30 draws)")
    fig.tight_layout()
    fig.savefig(ART / "magok-audit.png", dpi=120)


if __name__ == "__main__":
    main()
