"""Balcony extension and window solar gain in Magok. Rules: docs/magok-balcony-protocol.md.

uv run python -m airlab.magok_balcony   # -> artifacts/magok-balcony.json, artifacts/magok-balcony.png
"""

from __future__ import annotations

import json
from collections import defaultdict

import numpy as np

from airlab import apt_rc as rc
from airlab.magok_data import MAIN_BLOCKS, load
from airlab.magok_geom import unit_geometry
from airlab.magok_rc import ART, BASES, LAT, LON, classify, observed_ratios, params
from airlab.magok_shade import (AFTERNOON, FIRST, JAN_LAST, LAST, day_features, facade_series, hour_shares,
                                line_ratios, observed_hour_shares, rel_floor, solar_k, weather)

SEED = 0
EXT_GRID = [1.0, 0.75, 0.5, 0.25, 0.0]
SENS = [dict(tau=0.6), dict(tau=0.76), dict(depth=1.2), dict(depth=1.8)]
BANDS = [(-0.01, 0.25), (0.25, 0.5), (0.5, 0.75), (0.75, 1.0)]


def recessed_series(times, ghi, dni, dhi, geom, idx, **kw):
    sun = rc.sub_suns(times, LAT, LON)
    out = np.empty((len(idx), len(times)))
    cache = {}
    for r, k in enumerate(idx):
        key = (float(geom.front_az[k]), geom.front_h[k].tobytes())
        if key not in cache:
            cache[key] = rc.recessed_irradiance(times, ghi, dni, dhi, LAT, LON, float(geom.front_az[k]),
                                                geom.front_h[k], sun=sun, **kw)
        out[r] = cache[key]
    return out


def simulate(idx, pos, base, front, back, rec, times, t_out, ext):
    groups = defaultdict(list)
    for r, k in enumerate(idx):
        groups[(base[k], pos[k])].append(r)
    daily = hourly = days = None
    for (b, p), rows in groups.items():
        rows = np.array(rows)
        res = rc.simulate(BASES[b], p, params(len(rows), ext=ext), rc.Weather(times, t_out, front[rows], back[rows], rec[rows]))
        if daily is None:
            days = res.days
            daily = np.full((len(idx), len(days)), np.nan)
            hourly = np.full((len(idx), len(times)), np.nan)
        daily[rows], hourly[rows] = res.heat_kwh_m2, res.hourly_kwh_m2
    return days, daily, hourly


def unit_solar_k(Y: np.ndarray, X: np.ndarray):
    """Per-row OLS of Y (unit, day) on X; returns solar-K, its delta-method SE and the t of the temperature term."""
    XtX_inv = np.linalg.inv(X.T @ X)
    B = Y @ X @ XtX_inv  # (unit, 3)
    resid = Y - B @ X.T
    s2 = (resid ** 2).sum(1) / (X.shape[0] - X.shape[1])
    bt, bg = B[:, 1], B[:, 2]
    vt, vg, cv = s2 * XtX_inv[1, 1], s2 * XtX_inv[2, 2], s2 * XtX_inv[1, 2]
    k = bg / bt
    se = np.sqrt(np.maximum(vg / bt ** 2 + bg ** 2 * vt / bt ** 4 - 2 * bg * cv / bt ** 3, 0))
    return k, se, bt / np.sqrt(vt)


def gmm_bic(x: np.ndarray, k: int, rng, n_init=10, iters=300):
    best = None
    for _ in range(n_init):
        mu = rng.choice(x, k, replace=False)
        sd = np.full(k, x.std())
        w = np.full(k, 1 / k)
        for _ in range(iters):
            dens = w * np.exp(-0.5 * ((x[:, None] - mu) / sd) ** 2) / (sd * np.sqrt(2 * np.pi))
            tot = dens.sum(1, keepdims=True) + 1e-300
            r = dens / tot
            nk = r.sum(0) + 1e-12
            w, mu = nk / len(x), (r * x[:, None]).sum(0) / nk
            sd = np.sqrt(np.maximum((r * (x[:, None] - mu) ** 2).sum(0) / nk, 1e-6))
        ll = float(np.log(tot).sum())
        if best is None or ll > best[0]:
            best = (ll, mu, sd, w, r)
    ll, mu, sd, w, r = best
    bic = -2 * ll + (3 * k - 1) * np.log(len(x))
    return dict(bic=float(bic), mu=mu.tolist(), sd=sd.tolist(), w=w.tolist()), r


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
    row_of = np.full(len(data.units), -1)
    row_of[idx] = np.arange(len(idx))
    feats = day_features(times, t_out, ghi, data.days[d0:d1 + 1])
    X = np.array([[1, *feats[d]] for d in data.days[d0:d1 + 1]])
    relf = rel_floor(data, gid)
    front, back = facade_series(times, ghi, dni, dhi, geom, idx, "shade")
    rec = recessed_series(times, ghi, dni, dhi, geom, idx)

    def metrics(blocks, daily_m, hourly_m, days_m):
        inb = np.isin(block, blocks) & sims_sel
        m1 = inb & complete
        a0, a1 = days_m.index(FIRST), days_m.index(LAST)
        tot = lambda m: (daily_m[row_of[m]][:, a0:a1 + 1] * area[m][:, None]).sum(0)
        win = np.full(len(data.units), np.nan)
        win[idx] = daily_m[:, a0:a1 + 1].sum(1)
        bands = [solar_k(tot(m1 & (pos == "mid") & (relf > a) & (relf <= b)), X)[0] for a, b in BANDS]
        sh = hour_shares((hourly_m[row_of[m1]] * area[m1][:, None]).sum(0), times, FIRST, JAN_LAST)
        return dict(m1_solar_k=solar_k(tot(m1), X)[0], m2_band_solar_k=bands, m2_low_over_high=bands[0] / bands[-1],
                    m3_ratios=line_ratios(win, pos, gid, inb), m4_afternoon=float(sum(sh[h] for h in AFTERNOON)),
                    m4_hour_share=[float(v) for v in sh])

    out: dict = {"protocol": "docs/magok-balcony-protocol.md", "units_simulated": int(len(idx))}
    obs = {}
    for key, blocks in (("main", MAIN_BLOCKS), ("mg09", ("MG09",))):
        m1 = np.isin(block, blocks) & sims_sel & complete
        k, ci = solar_k(np.nansum(data.daily[m1][:, d0:d1 + 1], 0), X, rng, 2000)
        sh, _ = observed_hour_shares(data, m1)
        obs[key] = dict(m1_solar_k=k, m1_ci90=ci, m4_afternoon=float(sum(sh[h] for h in AFTERNOON)),
                        m3=observed_ratios(data, pos, gid, base, blocks, rng)[0])
    out["observed"] = obs

    # ---- Experiment 1: extension share
    runs = {}
    out["exp1"] = {}
    for e in EXT_GRID:
        runs[e] = simulate(idx, pos, base, front, back, rec, times, t_out, e)
        out["exp1"][str(e)] = {k: metrics(b, runs[e][1], runs[e][2], runs[e][0])
                               for k, b in (("main", MAIN_BLOCKS), ("mg09", ("MG09",)))}
        r = out["exp1"][str(e)]["main"]
        print(f"ext {e}: M1 {r['m1_solar_k']:.3f} M2 {r['m2_low_over_high']:.2f} M3 {r['m3_ratios']} "
              f"M4 {r['m4_afternoon']:.3f}", flush=True)
    m1_curve = {e: out["exp1"][str(e)]["main"]["m1_solar_k"] for e in EXT_GRID}
    ci = obs["main"]["m1_ci90"]
    inside = [e for e in EXT_GRID if ci[0] <= m1_curve[e] <= ci[1]]
    # sensitivity at ext = 0, main blocks only
    main_rows = np.array([r for r, k in enumerate(idx) if block[k] in MAIN_BLOCKS])
    sens = {}
    for kw in SENS:
        rec_s = recessed_series(times, ghi, dni, dhi, geom, idx[main_rows], **kw)
        days_m, d, h = simulate(idx[main_rows], pos, base, front[main_rows], back[main_rows], rec_s, times, t_out, 0.0)
        dfull = np.full((len(idx), len(days_m)), np.nan)
        hfull = np.full((len(idx), len(times)), np.nan)
        dfull[main_rows], hfull[main_rows] = d, h
        sens[json.dumps(kw)] = metrics(MAIN_BLOCKS, dfull, hfull, days_m)["m1_solar_k"]
        print("sens", kw, round(sens[json.dumps(kw)], 3), flush=True)
    m1_ext0_max = max([m1_curve[0.0], *sens.values()])
    out["exp1"]["judgement"] = dict(
        m1_by_ext={str(e): v for e, v in m1_curve.items()}, sensitivity_ext0=sens, ext_inside_ci=inside,
        verdict=("balcony alone cannot explain" if min([m1_curve[0.0], *sens.values()]) > ci[1] else
                 "possible but implausible (needs ext < 0.5)" if inside and max(inside) < 0.5 else
                 "possible" if inside else "no grid value inside CI, but ext=0 range reaches it"),
        m1_ext0_range=[min([m1_curve[0.0], *sens.values()]), m1_ext0_max])
    print("exp1", json.dumps(out["exp1"]["judgement"], indent=1), flush=True)

    # ---- Experiment 2: power first, then (maybe) the mixture
    sel2 = np.isin(block, MAIN_BLOCKS) & sims_sel & complete & (pos == "mid") & (relf > 0.25)
    rows2 = row_of[sel2]
    days_m = runs[1.0][0]
    a0, a1 = days_m.index(FIRST), days_m.index(LAST)
    k1, _, _ = unit_solar_k(runs[1.0][1][rows2][:, a0:a1 + 1], X)
    k0, _, _ = unit_solar_k(runs[0.0][1][rows2][:, a0:a1 + 1], X)
    delta = float(np.median(k1 - k0))
    ko, se, tt = unit_solar_k(data.daily[sel2][:, d0:d1 + 1], X)
    responsive = tt < -3
    se_med = float(np.median(se[responsive]))
    exp2 = dict(units=int(sel2.sum()), responsive=int(responsive.sum()), model_delta=delta,
                model_k_ext1_median=float(np.median(k1)), model_k_ext0_median=float(np.median(k0)),
                observed_se_median=se_med, powered=bool(delta >= 2 * se_med))
    print("exp2 power", json.dumps(exp2, indent=1), flush=True)
    units2 = np.where(sel2)[0][responsive]
    k_obs = ko[responsive]
    # normalise by line median (lines with at least 3 responsive units)
    by_line = defaultdict(list)
    for j, u in enumerate(units2):
        by_line[gid[u]].append(j)
    keep, kn, hn = [], [], []
    for g, js in by_line.items():
        if len(js) < 3:
            continue
        mk = np.median(k_obs[js])
        mh = np.median(win_obs[units2[js]])
        if mk <= 0 or mh <= 0:
            continue
        for j in js:
            keep.append(j)
            kn.append(k_obs[j] / mk)
            hn.append(win_obs[units2[j]] / mh)
    kn, hn = np.array(kn), np.array(hn)
    exp2["normalised_k_quantiles"] = np.percentile(kn, [5, 25, 50, 75, 95]).tolist()
    exp2["n_normalised"] = int(len(kn))
    exp2["spearman_k_vs_heat"] = float(np.corrcoef(np.argsort(np.argsort(kn)), np.argsort(np.argsort(hn)))[0, 1])
    if exp2["powered"]:
        x = np.clip(kn, -2, 4)
        g1, _ = gmm_bic(x, 1, rng)
        g2, resp = gmm_bic(x, 2, rng)
        hi = int(np.argmax(g2["mu"]))
        heat_hi = float(np.average(hn, weights=resp[:, hi]))
        heat_lo = float(np.average(hn, weights=resp[:, 1 - hi]))
        exp2.update(gmm1=g1, gmm2=g2, heat_high_k_group=heat_hi, heat_low_k_group=heat_lo,
                    verdict="two types supported" if g2["bic"] < g1["bic"] and heat_hi > heat_lo else "no evidence")
    else:
        exp2["verdict"] = "underpowered; descriptive only"
    out["exp2"] = exp2
    print("exp2", json.dumps({k: v for k, v in exp2.items()}, indent=1, default=float), flush=True)
    ART.mkdir(exist_ok=True)
    (ART / "magok-balcony.json").write_text(json.dumps(out, indent=1, ensure_ascii=False, default=float))
    plot(out, k1, k0, kn)


def plot(out, k1, k0, kn) -> None:
    import matplotlib

    matplotlib.use("Agg")
    import matplotlib.pyplot as plt

    fig, ax = plt.subplots(1, 3, figsize=(15, 4.2))
    obs = out["observed"]["main"]
    e = EXT_GRID
    ax[0].plot(e, [out["exp1"][str(v)]["main"]["m1_solar_k"] for v in e], "o-", label="model (shade, SHGC 0.6)")
    lo, hi = out["exp1"]["judgement"]["m1_ext0_range"]
    ax[0].vlines(0, lo, hi, color="C0", lw=4, alpha=0.4, label="ext=0, tau/depth range")
    ax[0].axhspan(*obs["m1_ci90"], color="C1", alpha=0.25, label="observed 90% CI")
    ax[0].axhline(obs["m1_solar_k"], color="C1")
    ax[0].set_xlabel("share of south facade with balcony extended")
    ax[0].set_ylabel("sun effect, K per kWh/m2/day")
    ax[0].set_title("Complex sun effect vs extension (2014 complexes)")
    ax[0].legend(fontsize=8)
    for v in (1.0, 0.0):
        ax[1].plot(range(24), np.array(out["exp1"][str(v)]["main"]["m4_hour_share"]) * 100, label=f"ext={v}")
    ax[1].axhline(2.6, color="k", lw=0.6, ls=":", label="observed 14h minimum")
    ax[1].set_xlabel("hour")
    ax[1].set_ylabel("% of January heat")
    ax[1].set_title("Diurnal shape")
    ax[1].legend(fontsize=8)
    ax[2].hist(np.clip(kn, -2, 4), bins=60, alpha=0.6, density=True, label="observed units / line median")
    ax[2].axvline(np.median(k0 / np.median(k1)), color="C3", label="model ext=0 / ext=1")
    ax[2].axvline(1, color="k", lw=0.6)
    ax[2].set_xlabel("unit sun effect / line median")
    ax[2].set_title(f"Per-unit sun effect (powered: {out['exp2']['powered']})")
    ax[2].legend(fontsize=8)
    fig.tight_layout()
    fig.savefig(ART / "magok-balcony.png", dpi=120)


if __name__ == "__main__":
    main()
