"""Sky long-wave loss and LH window SHGC in the Magok RC model. Rules: docs/magok-sky-protocol.md.

uv run python -m airlab.magok_sky   # -> artifacts/magok-sky.json, artifacts/magok-sky.png
"""

from __future__ import annotations

import datetime as dt
import json
from collections import defaultdict

import numpy as np

from airlab import apt_rc as rc
from airlab.magok_balcony import BANDS, recessed_series
from airlab.magok_data import MAIN_BLOCKS, load
from airlab.magok_geom import sky_view, unit_geometry
from airlab.magok_rc import ART, BASES, WEATHER, classify, params
from airlab.magok_shade import (AFTERNOON, FIRST, JAN_LAST, LAST, day_features, facade_series, hour_shares,
                                line_ratios, observed_hour_shares, rel_floor, solar_k, weather)

SEED = 0
VARIANTS = {
    "base": dict(shgc=0.6, sky=0.0, ext=1.0),
    "sky": dict(shgc=0.6, sky=1.0, ext=1.0),
    "shgc": dict(shgc=0.456, sky=0.0, ext=1.0),
    "both": dict(shgc=0.456, sky=1.0, ext=1.0),
    "both_unextended": dict(shgc=0.456, sky=1.0, ext=0.0),
    "both_half_sun": dict(shgc=0.228, sky=1.0, ext=1.0),
}


def sky_drop(times):
    h = json.loads(WEATHER.read_text())["hourly"]
    lookup = {dt.datetime.fromisoformat(t): i for i, t in enumerate(h["time"])}
    ix = [lookup[t] for t in times]
    arr = lambda k: np.array([np.nan if h[k][i] is None else h[k][i] for i in ix], float)
    return rc.sky_temperature_drop(arr("temperature_2m"), arr("relative_humidity_2m"), arr("cloud_cover"))


def main() -> None:
    rng = np.random.default_rng(SEED)
    data = load()
    pos, gid, base = classify(data)
    geom = unit_geometry(data.units)
    times, t_out, ghi, dni, dhi = weather()
    dts = sky_drop(times)
    area = np.array([u.area for u in data.units])
    block = np.array([u.block for u in data.units])
    win_obs = data.window(FIRST, LAST)
    d0, d1 = (FIRST - data.days[0]).days, (LAST - data.days[0]).days
    complete = np.isfinite(data.daily[:, d0:d1 + 1]).all(1)
    sims_sel = geom.matched & np.isfinite(win_obs) & np.isin(pos, rc.POSITIONS)
    idx = np.where(sims_sel)[0]
    row_of = np.full(len(data.units), -1)
    row_of[idx] = np.arange(len(idx))
    feats = day_features(times, t_out, ghi, data.days[d0:d1 + 1])
    X = np.array([[1, *feats[d]] for d in data.days[d0:d1 + 1]])
    relf = rel_floor(data, gid)
    front, back = facade_series(times, ghi, dni, dhi, geom, idx, "shade")
    rec = recessed_series(times, ghi, dni, dhi, geom, idx)
    f_front, f_back = sky_view(geom.front_h[idx]), sky_view(geom.back_h[idx])

    def simulate(v):
        groups = defaultdict(list)
        for r, k in enumerate(idx):
            groups[(base[k], pos[k])].append(r)
        daily = hourly = days = None
        for (b, p), rows in groups.items():
            rows = np.array(rows)
            pr = params(len(rows), shgc=v["shgc"], sky=v["sky"], ext=v["ext"])
            pr.f_sky_front, pr.f_sky_back = f_front[rows].copy(), f_back[rows].copy()
            w = rc.Weather(times, t_out, front[rows], back[rows], rec[rows], dts)
            res = rc.simulate(BASES[b], p, pr, w)
            if daily is None:
                days = res.days
                daily = np.full((len(idx), len(days)), np.nan)
                hourly = np.full((len(idx), len(times)), np.nan)
            daily[rows], hourly[rows] = res.heat_kwh_m2, res.hourly_kwh_m2
        return days, daily, hourly

    def metrics(blocks, daily_m, hourly_m, days_m):
        inb = np.isin(block, blocks) & sims_sel
        m1 = inb & complete
        a0, a1 = days_m.index(FIRST), days_m.index(LAST)
        tot = lambda m: (daily_m[row_of[m]][:, a0:a1 + 1] * area[m][:, None]).sum(0)
        win = np.full(len(data.units), np.nan)
        win[idx] = daily_m[:, a0:a1 + 1].sum(1)
        bands = [solar_k(tot(m1 & (pos == "mid") & (relf > a) & (relf <= b)), X)[0] for a, b in BANDS]
        sh = hour_shares((hourly_m[row_of[m1]] * area[m1][:, None]).sum(0), times, FIRST, JAN_LAST)
        mid = m1 & (pos == "mid")
        mid_level = float(np.median(daily_m[row_of[mid]][:, a0:a1 + 1].sum(1)))
        return dict(m1_solar_k=solar_k(tot(m1), X)[0], m2_band_solar_k=bands, m2_low_over_high=bands[0] / bands[-1],
                    m3_ratios=line_ratios(win, pos, gid, inb), m4_afternoon=float(sum(sh[h] for h in AFTERNOON)),
                    m4_hour_share=[float(v) for v in sh], mid_kwh_m2=mid_level)

    out: dict = {"protocol": "docs/magok-sky-protocol.md", "units_simulated": int(len(idx)),
                 "sky_drop_K": dict(mean=float(np.nanmean(dts)), p10=float(np.nanpercentile(dts, 10)),
                                    p90=float(np.nanpercentile(dts, 90))),
                 "sky_view_front_median": float(np.median(f_front)), "sky_view_back_median": float(np.median(f_back))}
    obs = {}
    for key, blocks in (("main", MAIN_BLOCKS), ("mg09", ("MG09",))):
        m1 = np.isin(block, blocks) & sims_sel & complete
        k, ci = solar_k(np.nansum(data.daily[m1][:, d0:d1 + 1], 0), X, rng, 2000)
        sh, _ = observed_hour_shares(data, m1)
        obs[key] = dict(m1_solar_k=k, m1_ci90=ci, m4_afternoon=float(sum(sh[h] for h in AFTERNOON)),
                        m3_ratios=line_ratios(win_obs, pos, gid, np.isin(block, blocks) & sims_sel))
    out["observed"] = obs
    # daily sky drop alongside daily sun: how correlated are the two regressors?
    sky_day = defaultdict(list)
    for t, v in zip(times, dts):
        sky_day[(t - dt.timedelta(minutes=1)).date()].append(v)
    sd = np.array([np.mean(sky_day[d]) for d in data.days[d0:d1 + 1]])
    out["corr_daily_sun_vs_sky_drop"] = float(np.corrcoef(X[:, 2], sd)[0, 1])
    out["variants"] = {}
    for name, v in VARIANTS.items():
        days_m, d, h = simulate(v)
        out["variants"][name] = {k: metrics(b, d, h, days_m) for k, b in (("main", MAIN_BLOCKS), ("mg09", ("MG09",)))}
        r = out["variants"][name]["main"]
        print(f"{name}: M1 {r['m1_solar_k']:.3f} M2 {r['m2_low_over_high']:.2f} "
              f"M3 { {k: round(x, 2) for k, x in r['m3_ratios'].items()} } M4 {r['m4_afternoon']:.3f} "
              f"mid {r['mid_kwh_m2']:.1f}", flush=True)
    m = {k: out["variants"][k]["main"]["m1_solar_k"] for k in VARIANTS}
    o, ci = obs["main"]["m1_solar_k"], obs["main"]["m1_ci90"]
    gap = m["base"] - o
    # linear interpolation in SHGC between "both" (0.456) and "both_half_sun" (0.228)
    slope = (m["both"] - m["both_half_sun"]) / (0.456 - 0.228)
    shgc_needed = 0.456 - (m["both"] - o) / slope
    extra_mult = shgc_needed / 0.456
    out["judgement"] = dict(
        both_in_ci=bool(ci[0] <= m["both"] <= ci[1]),
        gap_closed_by_sky=float((m["base"] - m["sky"]) / gap), gap_closed_by_shgc=float((m["base"] - m["shgc"]) / gap),
        gap_closed_by_both=float((m["base"] - m["both"]) / gap), shgc_needed=float(shgc_needed),
        extra_multiplier_needed=float(extra_mult),
        reading="frame/curtain level" if extra_mult >= 0.7 else "outside the envelope physics (control, occupants)"
        if extra_mult < 0.5 else "between")
    print(json.dumps({k: out[k] for k in ("sky_drop_K", "sky_view_front_median", "sky_view_back_median",
                                          "corr_daily_sun_vs_sky_drop", "judgement")}, indent=1), flush=True)
    ART.mkdir(exist_ok=True)
    (ART / "magok-sky.json").write_text(json.dumps(out, indent=1, ensure_ascii=False, default=float))
    plot(out)


def plot(out) -> None:
    import matplotlib

    matplotlib.use("Agg")
    import matplotlib.pyplot as plt

    fig, ax = plt.subplots(1, 2, figsize=(11, 4.2))
    names = list(VARIANTS)
    vals = [out["variants"][n]["main"]["m1_solar_k"] for n in names]
    ax[0].bar(range(len(names)), vals, color="C0")
    ax[0].axhspan(*out["observed"]["main"]["m1_ci90"], color="C1", alpha=0.25, label="observed 90% CI")
    ax[0].axhline(out["observed"]["main"]["m1_solar_k"], color="C1")
    ax[0].set_xticks(range(len(names)), names, rotation=25, ha="right")
    ax[0].set_ylabel("sun effect, K per kWh/m2/day")
    ax[0].set_title("Complex sun effect, 2014 complexes")
    ax[0].legend(fontsize=8)
    for n in ("base", "both", "both_half_sun"):
        ax[1].plot(range(24), np.array(out["variants"][n]["main"]["m4_hour_share"]) * 100, label=n)
    ax[1].axhline(2.6, color="k", lw=0.6, ls=":", label="observed 14h minimum")
    ax[1].set_xlabel("hour")
    ax[1].set_ylabel("% of January heat")
    ax[1].set_title("Diurnal shape")
    ax[1].legend(fontsize=8)
    fig.tight_layout()
    fig.savefig(ART / "magok-sky.png", dpi=120)


if __name__ == "__main__":
    main()
