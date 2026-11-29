"""Facade orientation and neighbour shading for the Magok RC model. Rules: docs/magok-shade-protocol.md.

uv run python -m airlab.magok_shade   # -> artifacts/magok-shade.json, artifacts/magok-shade.png
"""

from __future__ import annotations

import datetime as dt
import json
from collections import defaultdict

import numpy as np

from airlab import apt_rc as rc
from airlab.magok_data import MAIN_BLOCKS, HeatData, load
from airlab.magok_geom import unit_geometry
from airlab.magok_rc import ART, BASES, LAT, LON, WEATHER, classify, observed_ratios, params

FIRST, LAST = dt.date(2025, 1, 2), dt.date(2025, 2, 28)
JAN_LAST = dt.date(2025, 1, 31)
SEED = 0
SOL_GRID = [0.25, 0.5, 0.75, 1.0, 1.25, 1.5]
TG_GRID = list(range(-4, 13, 2))
ROOF_GRID = [0.25, 0.4, 0.55, 0.7, 0.85, 1.0, 1.25]
CLASSES = ("low_ground", "low_pilotis", "top")
AFTERNOON = (13, 14, 15, 16)


# ---------------------------------------------------------------- weather and facade irradiance
def weather():
    h = json.loads(WEATHER.read_text())["hourly"]
    times = [dt.datetime.fromisoformat(t) for t in h["time"]]
    keep = [i for i, t in enumerate(times) if (t - dt.timedelta(minutes=1)).date() <= LAST]
    arr = {k: np.array([np.nan if v is None else v for v in h[k]], float)[keep] for k in h if k != "time"}
    times = [times[i] for i in keep]
    return times, arr["temperature_2m"], arr["shortwave_radiation"], arr["direct_normal_irradiance"], arr["diffuse_radiation"]


def facade_series(times, ghi, dni, dhi, geom, idx, variant):
    """(unit, hour) front and back irradiance for one of: none, orient, shade."""
    sun = rc.sub_suns(times, LAT, LON)
    front = np.empty((len(idx), len(times)))
    back = np.empty_like(front)
    cache = {}
    for r, k in enumerate(idx):
        az = 180.0 if variant == "none" else float(geom.front_az[k])
        hf = geom.front_h[k] if variant == "shade" else None
        hb = geom.back_h[k] if variant == "shade" else None
        key = (az, None if hf is None else hf.tobytes(), None if hb is None else hb.tobytes())
        if key not in cache:
            cache[key] = (rc.facade_irradiance(times, ghi, dni, dhi, LAT, LON, az, hf, sun=sun),
                          rc.facade_irradiance(times, ghi, dni, dhi, LAT, LON, (az + 180) % 360, hb, sun=sun))
        front[r], back[r] = cache[key]
    return front, back


# ---------------------------------------------------------------- simulation per unit
def simulate_units(idx, pos, base, front, back, times, t_out, sol=1.0, t_ground=8.0, roof=1.0):
    """Per-unit daily and hourly heat (kWh/m2). idx are unit indices; front/back rows align with idx."""
    groups = defaultdict(list)
    for r, k in enumerate(idx):
        groups[(base[k], pos[k])].append(r)
    daily = hourly = days = None
    for (b, p), rows in groups.items():
        rows = np.array(rows)
        n = len(rows)
        pr = params(n, shgc=0.6 * sol, t_ground=t_ground, u_roof=0.29 * roof)
        w = rc.Weather(times, t_out, front[rows], back[rows])
        res = rc.simulate(BASES[b], p, pr, w)
        if daily is None:
            days = res.days
            daily = np.full((len(idx), len(days)), np.nan)
            hourly = np.full((len(idx), len(times)), np.nan)
        daily[rows] = res.heat_kwh_m2
        hourly[rows] = res.hourly_kwh_m2
    return days, daily, hourly


# ---------------------------------------------------------------- metrics
def day_features(times, t_out, ghi, days):
    acc = defaultdict(lambda: [[], []])
    for t, a, g in zip(times, t_out, ghi):
        d = (t - dt.timedelta(minutes=1)).date()
        acc[d][0].append(a)
        acc[d][1].append(g)
    return {d: (np.mean(acc[d][0]), np.nansum(acc[d][1]) / 1000) for d in days}


def solar_k(total: np.ndarray, X: np.ndarray, rng=None, n_boot=0):
    c, *_ = np.linalg.lstsq(X, total, rcond=None)
    k = float(c[2] / c[1])
    if not n_boot:
        return k, None
    bs = []
    for _ in range(n_boot):
        s = rng.integers(0, len(total), len(total))
        cc, *_ = np.linalg.lstsq(X[s], total[s], rcond=None)
        bs.append(cc[2] / cc[1])
    return k, [float(np.percentile(bs, 5)), float(np.percentile(bs, 95))]


def rel_floor(data: HeatData, gid):
    lohi = {}
    for g in np.unique(gid):
        f = [data.units[i].floor for i in np.where(gid == g)[0]]
        lohi[g] = (min(f), max(f))
    return np.array([(u.floor - lohi[g][0]) / max(1, lohi[g][1] - lohi[g][0]) for u, g in zip(data.units, gid)])


def line_ratios(win: np.ndarray, pos, gid, sel) -> dict:
    """Median of unit / line mid-median per class; same line rules as observed_ratios (no bootstrap)."""
    vals = defaultdict(list)
    for g in np.unique(gid[sel]):
        idx = np.where((gid == g) & sel)[0]
        if len(idx) < 6:
            continue
        mids = idx[(pos[idx] == "mid") & np.isfinite(win[idx])]
        if len(mids) < 3:
            continue
        m = np.median(win[mids])
        if m <= 0:
            continue
        for i in idx:
            if pos[i] != "mid" and np.isfinite(win[i]):
                vals[pos[i]].append(win[i] / m)
    return {c: float(np.median(vals[c])) if vals[c] else None for c in CLASSES}


def hour_shares(hourly_total: np.ndarray, times, first: dt.date, last: dt.date) -> np.ndarray:
    s = np.zeros(24)
    for v, t in zip(hourly_total, times):
        d = (t - dt.timedelta(minutes=1)).date()
        if first <= d <= last and np.isfinite(v):
            s[t.hour] += v
    return s / s.sum()


def observed_hour_shares(data: HeatData, sel) -> tuple[np.ndarray, int]:
    """Hour-of-day shares of January 2-31 heat. No unit has every hour, so each hour of day uses the mean over
    the valid unit-hours (finite, non-negative step of the counter)."""
    jan = data.jan_hourly[sel].astype(float)
    diff = np.diff(jan, axis=1)[:, 24:]  # step into reading i+1; drop Jan 1 and the Jan 2 00:00 reading
    hours = (np.arange(diff.shape[1]) + 25) % 24  # reading hour of each step (hour ending at that reading)
    ok = np.isfinite(diff) & (diff >= 0)
    mean = np.array([np.nanmean(np.where(ok[:, hours == h], diff[:, hours == h], np.nan)) for h in range(24)])
    return mean / mean.sum(), int(ok.any(1).sum())


# ---------------------------------------------------------------- main
def main() -> None:
    rng = np.random.default_rng(SEED)
    data = load()
    pos, gid, base = classify(data)
    geom = unit_geometry(data.units)
    times, t_out, ghi, dni, dhi = weather()
    area = np.array([u.area for u in data.units])
    block = np.array([u.block for u in data.units])
    win_obs = data.window(FIRST, LAST)
    d0, d1 = (FIRST - data.days[0]).days, (LAST - data.days[0]).days
    complete = np.isfinite(data.daily[:, d0:d1 + 1]).all(1)
    sims_sel = geom.matched & np.isfinite(win_obs) & np.isin(pos, rc.POSITIONS)
    idx = np.where(sims_sel)[0]
    row_of = {k: r for r, k in enumerate(idx)}
    feats = day_features(times, t_out, ghi, data.days[d0:d1 + 1])
    X = np.array([[1, *feats[d]] for d in data.days[d0:d1 + 1]])
    relf = rel_floor(data, gid)
    bands = [(-0.01, 0.25), (0.25, 0.5), (0.5, 0.75), (0.75, 1.0)]
    out: dict = {"protocol": "docs/magok-shade-protocol.md", "units_simulated": int(len(idx)),
                 "geometry": geom.report, "aspect_below_1_3_units": int(np.sum(geom.matched & (geom.aspect < 1.3)))}

    def sets(blocks):
        inb = np.isin(block, blocks) & sims_sel
        return dict(e1=inb, m1=inb & complete, bands=[inb & complete & (pos == "mid") & (relf > a) & (relf <= b)
                                                      for a, b in bands])

    def metrics(blocks, daily_m, hourly_m, days_m, obs=False):
        s = sets(blocks)
        m0 = days_m.index(FIRST)
        m1 = days_m.index(LAST)
        if obs:
            tot = lambda m: np.nansum(data.daily[m][:, d0:d1 + 1], 0)
            win = win_obs
        else:
            rows = lambda m: np.array([row_of[k] for k in np.where(m)[0]])
            tot = lambda m: (daily_m[rows(m)][:, m0:m1 + 1] * area[m][:, None]).sum(0)
            win = np.full(len(data.units), np.nan)
            win[idx] = daily_m[:, m0:m1 + 1].sum(1)
        res = {}
        k, ci = solar_k(tot(s["m1"]), X, rng, 2000 if obs else 0)
        res["m1_solar_k"] = k
        if ci:
            res["m1_ci90"] = ci
        res["m2_band_solar_k"] = [solar_k(tot(b), X)[0] for b in s["bands"]]
        res["m2_low_over_high"] = res["m2_band_solar_k"][0] / res["m2_band_solar_k"][-1]
        res["m3_ratios"] = line_ratios(win, pos, gid, s["e1"])
        if obs:
            sh, n_h = observed_hour_shares(data, s["m1"])
            res["m4_units"] = n_h
        else:
            rows_m = np.array([row_of[k] for k in np.where(s["m1"])[0]])
            h_tot = (hourly_m[rows_m] * area[s["m1"]][:, None]).sum(0)
            sh = hour_shares(h_tot, times, FIRST, JAN_LAST)
        res["m4_hour_share"] = [float(v) for v in sh]
        res["m4_afternoon"] = float(sum(sh[h] for h in AFTERNOON))
        res["n_units_m1"] = int(s["m1"].sum())
        return res

    obs = {"main": metrics(MAIN_BLOCKS, None, None, data.days, obs=True),
           "mg09": metrics(("MG09",), None, None, data.days, obs=True)}
    obs["main"]["m3_boot"], _ = observed_ratios(data, pos, gid, base, MAIN_BLOCKS, rng)
    obs["mg09"]["m3_boot"], _ = observed_ratios(data, pos, gid, base, ("MG09",), rng)
    out["observed"] = obs
    print("observed", json.dumps({k: {kk: vv for kk, vv in v.items() if kk != "m4_hour_share"} for k, v in obs.items()},
                                 indent=1), flush=True)

    # ---- Stage A: geometry variants, no tuning
    series = {}
    out["stage_a"] = {}
    for variant in ("none", "orient", "shade"):
        fb = facade_series(times, ghi, dni, dhi, geom, idx, variant)
        if variant == "shade":
            series[variant] = fb
        days_m, daily_m, hourly_m = simulate_units(idx, pos, base, *fb, times, t_out)
        out["stage_a"][variant] = {"main": metrics(MAIN_BLOCKS, daily_m, hourly_m, days_m),
                                   "mg09": metrics(("MG09",), daily_m, hourly_m, days_m)}
        print("A", variant, json.dumps({k: {kk: vv for kk, vv in v.items() if kk != "m4_hour_share"}
                                        for k, v in out["stage_a"][variant].items()}, indent=1), flush=True)
    a = out["stage_a"]["shade"]["main"]
    ci = obs["main"]["m1_ci90"]
    out["stage_a"]["judgement"] = dict(m1_in_ci=bool(ci[0] <= a["m1_solar_k"] <= ci[1]))

    # ---- Stage B: calibrate on the 2014 complexes (shade variant), test on MG09
    front, back = series["shade"]
    main_rows = np.array([r for r, k in enumerate(idx) if block[k] in MAIN_BLOCKS])

    def run(rows, **kw):
        return simulate_units(idx[rows], pos, base, front[rows], back[rows], times, t_out, **kw)

    def scatter(rows, days_m, d, h):
        daily_full = np.full((len(idx), len(days_m)), np.nan)
        hourly_full = np.full((len(idx), len(times)), np.nan)
        daily_full[rows], hourly_full[rows] = d, h
        return daily_full, hourly_full

    fit = {}
    sol_err = {}
    for f in SOL_GRID:
        days_m, d, h = run(main_rows, sol=f)
        df, hf = scatter(main_rows, days_m, d, h)
        mm = metrics(MAIN_BLOCKS, df, hf, days_m)
        sol_err[f] = (abs(mm["m1_solar_k"] - obs["main"]["m1_solar_k"]), mm["m1_solar_k"], df, hf, days_m)
        print("B sol", f, round(mm["m1_solar_k"], 3), flush=True)
    fit["sol"] = min(sol_err, key=lambda f: sol_err[f][0])
    _, _, base_daily, base_hourly, days_m = sol_err[fit["sol"]]

    def refit(cls, key, grid, kw_name):
        rows = np.array([r for r in main_rows if pos[idx[r]] == cls])
        errs = {}
        for v in grid:
            kw = {"sol": fit["sol"], kw_name: v}
            if kw_name == "roof":
                kw["t_ground"] = fit.get("t_ground", 8.0)
            _, d, h = run(rows, **kw)
            df, hf = base_daily.copy(), base_hourly.copy()
            df[rows], hf[rows] = d, h
            r = metrics(MAIN_BLOCKS, df, hf, days_m)["m3_ratios"][cls]
            errs[v] = (abs(r - obs["main"]["m3_ratios"][cls]), r, d, h, rows)
            print("B", kw_name, v, round(r, 3), flush=True)
        best = min(errs, key=lambda v: errs[v][0])
        _, _, d, h, rows = errs[best]
        base_daily[rows], base_hourly[rows] = d, h
        return best, {str(v): e[1] for v, e in errs.items()}

    fit["t_ground"], tg_curve = refit("low_ground", "t_ground", TG_GRID, "t_ground")
    fit["roof"], roof_curve = refit("top", "roof", ROOF_GRID, "roof")
    main_after = metrics(MAIN_BLOCKS, base_daily, base_hourly, days_m)
    rows9 = np.array([r for r, k in enumerate(idx) if block[k] == "MG09"])
    _, d9, h9 = run(rows9, sol=fit["sol"], t_ground=fit["t_ground"], roof=fit["roof"])
    df9, hf9 = scatter(rows9, days_m, d9, h9)
    mg09 = metrics(("MG09",), df9, hf9, days_m)
    within = {c: abs(mg09["m3_ratios"][c] - obs["mg09"]["m3_ratios"][c]) <= 0.10 for c in CLASSES}
    ci9 = obs["mg09"]["m1_ci90"]
    out["stage_b"] = dict(fit=fit, sol_curve={str(f): e[1] for f, e in sol_err.items()}, t_ground_curve=tg_curve,
                          roof_curve=roof_curve, main_after=main_after, mg09=mg09,
                          judgement=dict(within_0_10=within, verdict="pass" if all(within.values()) else
                                         ("partial" if any(within.values()) else "fail"),
                                         m1_in_ci=bool(ci9[0] <= mg09["m1_solar_k"] <= ci9[1])))
    print("B", json.dumps({k: v for k, v in out["stage_b"].items() if k not in ("main_after", "mg09")}, indent=1))
    print("B mg09", json.dumps({k: v for k, v in mg09.items() if k != "m4_hour_share"}, indent=1))
    ART.mkdir(exist_ok=True)
    (ART / "magok-shade.json").write_text(json.dumps(out, indent=1, ensure_ascii=False, default=float))
    plot(out)


def plot(out) -> None:
    import matplotlib

    matplotlib.use("Agg")
    import matplotlib.pyplot as plt

    fig, ax = plt.subplots(1, 3, figsize=(15, 4.2))
    obs = out["observed"]["main"]
    labels = ["observed", "no geometry", "orientation", "orient+shade", "calibrated"]
    runs = [obs, out["stage_a"]["none"]["main"], out["stage_a"]["orient"]["main"], out["stage_a"]["shade"]["main"],
            out["stage_b"]["main_after"]]
    x = np.arange(4)
    for i, (lab, r) in enumerate(zip(labels, runs)):
        ax[0].plot(x, r["m2_band_solar_k"], "o-", label=lab, lw=2.5 if i == 0 else 1.2)
    ax[0].set_xticks(x, ["0-25%", "25-50%", "50-75%", "75-100%"])
    ax[0].set_xlabel("relative floor within line (mid units)")
    ax[0].set_ylabel("sun effect, K per kWh/m2/day")
    ax[0].set_title("Solar effect by floor (2014 complexes)")
    ax[0].legend(fontsize=8)
    for i, (lab, r) in enumerate(zip(labels, runs)):
        ax[1].plot(range(24), np.array(r["m4_hour_share"]) * 100, label=lab, lw=2.5 if i == 0 else 1.2)
    ax[1].set_xlabel("hour (end of interval)")
    ax[1].set_ylabel("% of January heat")
    ax[1].set_title("Diurnal shape, January")
    o9, m9 = out["observed"]["mg09"]["m3_ratios"], out["stage_b"]["mg09"]["m3_ratios"]
    v1 = {"low_ground": 1.20, "low_pilotis": 1.50, "top": 1.78}
    xx = np.arange(3)
    ax[2].bar(xx - 0.25, [o9[c] for c in CLASSES], 0.25, label="observed")
    ax[2].bar(xx, [v1[c] for c in CLASSES], 0.25, label="previous model (prior median)")
    ax[2].bar(xx + 0.25, [m9[c] for c in CLASSES], 0.25, label="calibrated on 2014 complexes")
    ax[2].set_xticks(xx, ["ground", "pilotis", "top"])
    ax[2].axhline(1, color="k", lw=0.5)
    ax[2].set_ylabel("heat / line mid-floor median")
    ax[2].set_title("Complex 9 (held out)")
    ax[2].legend(fontsize=8)
    fig.tight_layout()
    fig.savefig(ART / "magok-shade.png", dpi=120)


if __name__ == "__main__":
    main()
