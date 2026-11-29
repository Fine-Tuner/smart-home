"""Literature-bounded parameter ranges vs Magok, no fitting. Rules: docs/magok-mech-protocol.md.

uv run python -m airlab.magok_mech            # -> artifacts/magok-mech.json, artifacts/magok-mech.png
uv run python -m airlab.magok_mech --draws 2  # quick smoke run, writes nothing
"""

from __future__ import annotations

import argparse
import datetime as dt
import json
import time
from collections import defaultdict
from concurrent.futures import ProcessPoolExecutor

import numpy as np

from airlab import apt_rc as rc
from airlab.magok_balcony import BANDS, recessed_series
from airlab.magok_data import MAIN_BLOCKS, RAW, load
from airlab.magok_geom import sky_view, unit_geometry
from airlab.magok_rc import ART, BASES, classify, params
from airlab.magok_shade import (AFTERNOON, FIRST, JAN_LAST, LAST, day_features, facade_series, hour_shares,
                                line_ratios, observed_hour_shares, rel_floor, solar_k, weather)
from airlab.magok_sky import sky_drop

SEED = 0
N_DRAWS = 30
SETS = (("main", MAIN_BLOCKS), ("mg09", ("MG09",)))
POS3 = ("low_ground", "low_pilotis", "top")
WIDTH = dict(m1=1.0, m3=0.4, m4=0.06)
COMMON = dict(wall_mult=(0.8, 1.3), u_win_dir=(2.4, 3.4), roof_mult=(0.8, 1.5), low_mult=(0.8, 1.5),
              t_ground=(4.0, 12.0), ach=(0.2, 0.9), q_int=(3.0, 6.0), r_hs_mult=(0.75, 1.35),
              glass=(0.40, 0.50), incidence=(0.85, 0.90), frame=(0.66, 0.75), screen=(0.77, 0.93),
              curtain=(0.75, 1.0))
VARIANTS = {
    "A": dict(t_set=(20.0, 23.0)),
    "C": dict(t_set=(23.0, 25.0), deadband=(0.5, 1.0), t_water=(38.0, 48.0), k_pipe=(10.0, 40.0)),
}
WINDOW = ("glass", "incidence", "frame", "screen", "curtain")


def draws(rng: np.random.Generator, n: int) -> dict[str, list[dict]]:
    out = {}
    for name, extra in VARIANTS.items():
        ranges = {**COMMON, **extra}
        out[name] = [{k: float(rng.uniform(*r)) for k, r in ranges.items()} for _ in range(n)]
        for d in out[name]:
            d["shgc_eff"] = float(np.prod([d[k] for k in WINDOW]))
    return out


# ---------------------------------------------------------------- shared state for worker processes
_S: dict = {}


def setup() -> dict:
    data = load()
    pos, gid, base = classify(data)
    geom = unit_geometry(data.units)
    times, t_out, ghi, dni, dhi = weather()
    win_obs = data.window(FIRST, LAST)
    d0, d1 = (FIRST - data.days[0]).days, (LAST - data.days[0]).days
    sims_sel = geom.matched & np.isfinite(win_obs) & np.isin(pos, rc.POSITIONS)
    idx = np.where(sims_sel)[0]
    front, back = facade_series(times, ghi, dni, dhi, geom, idx, "shade")
    return dict(data=data, pos=pos, gid=gid, base=base, geom=geom, times=times, t_out=t_out, ghi=ghi,
                win_obs=win_obs, d0=d0, d1=d1, sims_sel=sims_sel, idx=idx, front=front, back=back,
                rec=recessed_series(times, ghi, dni, dhi, geom, idx), dts=sky_drop(times),
                f_front=sky_view(geom.front_h[idx]), f_back=sky_view(geom.back_h[idx]))


def _init() -> None:
    _S.update(setup())


def simulate(d: dict, hydro: bool):
    S = _S
    idx, base, pos = S["idx"], S["base"], S["pos"]
    groups = defaultdict(list)
    for r, k in enumerate(idx):
        groups[(base[k], pos[k])].append(r)
    daily = hourly = days = None
    for (b, p), rows in groups.items():
        rows = np.array(rows)
        n = len(rows)
        pr = params(n, u_wall_dir=0.47 * d["wall_mult"], u_wall_ind=0.64 * d["wall_mult"], u_win_dir=d["u_win_dir"],
                    u_roof=0.29 * d["roof_mult"], u_low=0.35 * d["low_mult"], t_ground=d["t_ground"], ach=d["ach"],
                    q_int=d["q_int"], r_hs_mult=d["r_hs_mult"], t_set=d["t_set"], shgc=d["shgc_eff"], sky=1.0,
                    ext=1.0)
        pr.f_sky_front, pr.f_sky_back = S["f_front"][rows].copy(), S["f_back"][rows].copy()
        w = rc.Weather(S["times"], S["t_out"], S["front"][rows], S["back"][rows], S["rec"][rows], S["dts"])
        hy = None
        if hydro:
            hy = rc.Hydro(t_water=np.full(n, d["t_water"]), k_pipe=np.full(n, d["k_pipe"]),
                          deadband=np.full(n, d["deadband"]))
        res = rc.simulate(BASES[b], p, pr, w, hydro=hy)
        if daily is None:
            days = res.days
            daily = np.full((len(idx), len(days)), np.nan)
            hourly = np.full((len(idx), len(S["times"])), np.nan)
        daily[rows], hourly[rows] = res.heat_kwh_m2, res.hourly_kwh_m2
    return days, daily, hourly


def metrics(days_m, daily_m, hourly_m) -> dict:
    S = _S
    data, pos, gid, idx, sims_sel = S["data"], S["pos"], S["gid"], S["idx"], S["sims_sel"]
    block = np.array([u.block for u in data.units])
    area = np.array([u.area for u in data.units])
    complete = np.isfinite(data.daily[:, S["d0"]:S["d1"] + 1]).all(1)
    row_of = np.full(len(data.units), -1)
    row_of[idx] = np.arange(len(idx))
    X = design(S["ghi"])
    relf = rel_floor(data, gid)
    a0, a1 = days_m.index(FIRST), days_m.index(LAST)
    out = {}
    for key, blocks in SETS:
        inb = np.isin(block, blocks) & sims_sel
        m1 = inb & complete
        tot = lambda m: (daily_m[row_of[m]][:, a0:a1 + 1] * area[m][:, None]).sum(0)
        win = np.full(len(data.units), np.nan)
        win[idx] = daily_m[:, a0:a1 + 1].sum(1)
        bands = [solar_k(tot(m1 & (pos == "mid") & (relf > lo) & (relf <= hi)), X)[0] for lo, hi in BANDS]
        sh = hour_shares((hourly_m[row_of[m1]] * area[m1][:, None]).sum(0), S["times"], FIRST, JAN_LAST)
        mid = m1 & (pos == "mid")
        out[key] = dict(m1=solar_k(tot(m1), X)[0], m2=bands[0] / bands[-1], m3=line_ratios(win, pos, gid, inb),
                        m4=float(sum(sh[h] for h in AFTERNOON)),
                        mid_kwh_m2=float(np.median(daily_m[row_of[mid]][:, a0:a1 + 1].sum(1))))
    return out


def design(ghi) -> np.ndarray:
    S = _S
    days = S["data"].days[S["d0"]:S["d1"] + 1]
    feats = day_features(S["times"], S["t_out"], ghi, days)
    return np.array([[1, *feats[d]] for d in days])


def run_one(job):
    name, i, d = job
    t0 = time.time()
    m = metrics(*simulate(d, hydro=name == "C"))
    return name, i, m, time.time() - t0


def era5_ghi(times) -> np.ndarray:
    h = json.loads((RAW / "openmeteo_magok_2025_era5.json").read_text())["hourly"]
    lookup = {dt.datetime.fromisoformat(t): g for t, g in zip(h["time"], h["shortwave_radiation"])}
    return np.array([np.nan if lookup.get(t) is None else lookup[t] for t in times], float)


def observed(rng) -> dict:
    S = _S
    data, pos, gid, sims_sel = S["data"], S["pos"], S["gid"], S["sims_sel"]
    block = np.array([u.block for u in data.units])
    complete = np.isfinite(data.daily[:, S["d0"]:S["d1"] + 1]).all(1)
    relf = rel_floor(data, gid)
    X, Xe = design(S["ghi"]), design(era5_ghi(S["times"]))
    out = {}
    for key, blocks in SETS:
        m1 = np.isin(block, blocks) & sims_sel & complete
        tot = lambda m: np.nansum(data.daily[m][:, S["d0"]:S["d1"] + 1], 0)
        k, ci = solar_k(tot(m1), X, rng, 2000)
        ke, cie = solar_k(tot(m1), Xe, rng, 2000)
        bands = [solar_k(tot(m1 & (pos == "mid") & (relf > lo) & (relf <= hi)), X)[0] for lo, hi in BANDS]
        sh, _ = observed_hour_shares(data, m1)
        out[key] = dict(m1=k, m1_ci90=ci, m1_era5=ke, m1_era5_ci90=cie, m2=bands[0] / bands[-1],
                        m3=line_ratios(S["win_obs"], pos, gid, np.isin(block, blocks) & sims_sel),
                        m4=float(sum(sh[h] for h in AFTERNOON)))
    return out


def summarize(runs: list[dict], obs: dict) -> dict:
    """runs: per-draw metrics for one variant. Returns ranges and the per-metric verdicts."""
    out = {}
    for key, _ in SETS:
        vals = {"m1": [r[key]["m1"] for r in runs], "m2": [r[key]["m2"] for r in runs],
                "m4": [r[key]["m4"] for r in runs], "mid_kwh_m2": [r[key]["mid_kwh_m2"] for r in runs]}
        for c in POS3:
            vals[f"m3_{c}"] = [r[key]["m3"][c] for r in runs]
        rng_ = {k: dict(p5=float(np.percentile(v, 5)), median=float(np.median(v)), p95=float(np.percentile(v, 95)))
                for k, v in vals.items()}
        o = obs[key]
        ov = {"m1": o["m1"], "m2": o["m2"], "m4": o["m4"], **{f"m3_{c}": o["m3"][c] for c in POS3}}
        verdict = {}
        for k, x in ov.items():
            r = rng_[k]
            width = r["p95"] - r["p5"]
            lim = WIDTH.get(k.split("_")[0] if k.startswith("m3") else k)
            verdict[k] = dict(observed=float(x), included=bool(r["p5"] <= x <= r["p95"]),
                              side="in" if r["p5"] <= x <= r["p95"] else ("model high" if x < r["p5"] else "model low"),
                              width=float(width), informative=None if lim is None else bool(width <= lim))
        judged = ["m1", "m4", *[f"m3_{c}" for c in POS3]]
        ok = all(verdict[k]["included"] and verdict[k]["informative"] for k in judged)
        out[key] = dict(ranges=rng_, verdict=verdict, overall="pass" if ok else "partial")
    return out


def main(n_draws: int = N_DRAWS, workers: int = 4) -> None:
    rng = np.random.default_rng(SEED)
    plan = draws(rng, n_draws)
    _init()
    obs = observed(np.random.default_rng(SEED + 1))
    print("observed", json.dumps({k: {kk: obs[k][kk] for kk in ("m1", "m1_ci90", "m1_era5", "m4")} for k in obs},
                                 default=float), flush=True)
    jobs = [(name, i, d) for name, ds in plan.items() for i, d in enumerate(ds)]
    results: dict[str, list] = {name: [None] * n_draws for name in plan}
    with ProcessPoolExecutor(workers, initializer=_init) as ex:
        for name, i, m, sec in ex.map(run_one, jobs):
            results[name][i] = m
            r = m["main"]
            print(f"{name}[{i}] shgc {plan[name][i]['shgc_eff']:.3f} M1 {r['m1']:.2f} M4 {r['m4']:.3f} "
                  f"M3 { {k: round(v, 2) for k, v in r['m3'].items()} } mid {r['mid_kwh_m2']:.1f} ({sec:.0f}s)",
                  flush=True)
    out = {"protocol": "docs/magok-mech-protocol.md", "n_draws": n_draws, "units_simulated": int(len(_S["idx"])),
           "observed": obs, "draws": plan, "runs": results,
           "summary": {name: summarize(results[name], obs) for name in plan}}
    a, c = out["summary"]["A"]["main"]["ranges"]["m4"]["median"], out["summary"]["C"]["main"]["ranges"]["m4"]["median"]
    out["c_m4_closer"] = bool(abs(c - obs["main"]["m4"]) < abs(a - obs["main"]["m4"]))
    for name in plan:
        s = out["summary"][name]["main"]
        print(name, s["overall"], {k: (v["side"], round(v["width"], 2)) for k, v in s["verdict"].items()}, flush=True)
    print("C M4 closer than A:", out["c_m4_closer"])
    if n_draws < N_DRAWS:
        return
    ART.mkdir(exist_ok=True)
    (ART / "magok-mech.json").write_text(json.dumps(out, indent=1, ensure_ascii=False, default=float))
    plot(out)


def metered_shares(hourly_kwh: np.ndarray, tick_kwh: float, rng) -> np.ndarray:
    """(unit, hour) heat -> what the 0.01-unit cumulative meter would show: ticks counted in the hour the counter
    crosses each step, starting from a random phase. Returns January 2-31 hour-of-day shares of the ticks."""
    S = _S
    cum = np.cumsum(np.nan_to_num(hourly_kwh), axis=1) + rng.uniform(0, tick_kwh, (len(hourly_kwh), 1))
    ticks = np.diff(np.floor(cum / tick_kwh), axis=1, prepend=np.floor(cum[:, :1] / tick_kwh))
    return hour_shares(ticks.sum(0), S["times"], FIRST, JAN_LAST)


def meter_check() -> None:
    """Post hoc (not in the protocol): does the coarse heat meter (90% of unit-hours read zero, one 0.01 step every
    ~11 h) bias the observed afternoon share? Runs the median draw of A and C and meters the model output."""
    _init()
    S, rng = _S, np.random.default_rng(SEED)
    data = S["data"]
    block = np.array([u.block for u in data.units])
    area = np.array([u.area for u in data.units])
    complete = np.isfinite(data.daily[:, S["d0"]:S["d1"] + 1]).all(1)
    sel = np.isin(block, MAIN_BLOCKS) & S["sims_sel"] & complete
    rows = np.where(sel[S["idx"]])[0]
    obs_sh, _ = observed_hour_shares(data, sel)
    jan = data.jan_hourly[sel].astype(float)
    step = np.diff(jan, axis=1)[:, 24:]
    obs_rate = float(np.nanmean(np.where(step >= 0, step, np.nan)))  # meter units per unit-hour, Jan 2-31
    out = {"observed_m4": float(sum(obs_sh[h] for h in AFTERNOON)), "observed_units_per_hour": obs_rate,
           "observed_zero_share": float(np.nanmean(np.where(np.isfinite(step), step == 0, np.nan)))}
    plan = draws(np.random.default_rng(SEED), N_DRAWS)
    res = json.loads((ART / "magok-mech.json").read_text())
    for name in VARIANTS:
        m4s = [r["main"]["m4"] for r in res["runs"][name]]
        i = int(np.argsort(m4s)[len(m4s) // 2])
        days_m, daily_m, hourly_m = simulate(plan[name][i], hydro=name == "C")
        kwh = hourly_m[rows] * area[S["idx"][rows]][:, None]
        true_sh = hour_shares(kwh.sum(0), S["times"], FIRST, JAN_LAST)
        r = dict(draw=i, true_m4=float(sum(true_sh[h] for h in AFTERNOON)), true_shares=true_sh.tolist())
        for unit, tick in (("gcal", 11.63), ("mwh", 10.0)):
            sh = metered_shares(kwh, tick, rng)
            # same consumption rate as observed: scale model heat so the mean tick rate matches the meter
            jan_mask = np.array([FIRST <= (t - dt.timedelta(minutes=1)).date() <= JAN_LAST for t in S["times"]])
            scale = obs_rate * tick / 0.01 / np.nanmean(kwh[:, jan_mask])
            sh_s = metered_shares(kwh * scale, tick, rng)
            r[unit] = dict(metered_m4=float(sum(sh[h] for h in AFTERNOON)),
                           metered_m4_rate_matched=float(sum(sh_s[h] for h in AFTERNOON)), rate_scale=float(scale),
                           metered_shares=sh.tolist(), rate_matched_shares=sh_s.tolist())
        out[name] = r
        print(name, {k: (v if not isinstance(v, dict) else {kk: round(vv, 3) for kk, vv in v.items()
                                                             if not isinstance(vv, list)})
                     for k, v in r.items() if k != "true_shares"}, flush=True)
    out["observed_shares"] = obs_sh.tolist()
    (ART / "magok-mech-meter.json").write_text(json.dumps(out, indent=1, default=float))
    print(json.dumps({k: out[k] for k in ("observed_m4", "observed_units_per_hour", "observed_zero_share")}))


def plot(out) -> None:
    import matplotlib

    matplotlib.use("Agg")
    import matplotlib.pyplot as plt

    keys = ["m1", "m4", *[f"m3_{c}" for c in POS3]]
    fig, ax = plt.subplots(1, len(keys), figsize=(14, 3.8))
    for j, k in enumerate(keys):
        for i, name in enumerate(VARIANTS):
            vals = [r["main"][k] if not k.startswith("m3") else r["main"]["m3"][k[3:]] for r in out["runs"][name]]
            ax[j].scatter(np.full(len(vals), i) + np.random.default_rng(0).uniform(-0.1, 0.1, len(vals)), vals,
                          s=10, color=f"C{i}")
            rr = out["summary"][name]["main"]["ranges"][k]
            ax[j].plot([i, i], [rr["p5"], rr["p95"]], color=f"C{i}", lw=3, alpha=0.5)
        ax[j].axhline(out["summary"]["A"]["main"]["verdict"][k]["observed"], color="k", lw=1, label="observed")
        if k == "m1":
            ax[j].axhspan(*out["observed"]["main"]["m1_ci90"], color="k", alpha=0.1)
        ax[j].set_xticks(range(len(VARIANTS)), list(VARIANTS))
        ax[j].set_title(k)
    ax[0].legend(fontsize=8)
    fig.suptitle("Literature ranges vs Magok 2014 complexes (30 draws, 5-95% bars)")
    fig.tight_layout()
    fig.savefig(ART / "magok-mech.png", dpi=120)


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--draws", type=int, default=N_DRAWS)
    ap.add_argument("--workers", type=int, default=4)
    ap.add_argument("--meter-check", action="store_true", help="post hoc meter-resolution check (needs the main run)")
    a = ap.parse_args()
    meter_check() if a.meter_check else main(a.draws, a.workers)
