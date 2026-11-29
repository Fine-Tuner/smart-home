"""Evaluate the apartment RC model against Magok household heat. Rules: docs/magok-rc-protocol.md.

uv run python -m airlab.magok_rc   # -> artifacts/magok-rc.json, artifacts/magok-rc.png
"""

from __future__ import annotations

import datetime as dt
import json
from collections import defaultdict
from pathlib import Path

import numpy as np

from airlab import apt_rc as rc
from airlab.magok_data import MAIN_BLOCKS, RAW, HeatData, load

ROOT = Path(__file__).resolve().parents[1]
ART = ROOT / "artifacts"
WEATHER = RAW / "openmeteo_magok_2025_hourly.json"
LAT, LON = 37.564, 126.822
N_PRIOR = 300
SEED = 0
BASES = {"59": rc.LH59, "84": rc.LH84}
E1_FIRST, E1_LAST = dt.date(2025, 1, 2), dt.date(2025, 2, 28)  # counter has no reading before 01-01 end
TRAIN = (dt.date(2025, 1, 2), dt.date(2025, 1, 31))
TEST = {"Feb": (dt.date(2025, 2, 1), dt.date(2025, 2, 28)), "Mar": (dt.date(2025, 3, 1), dt.date(2025, 3, 31)),
        "Apr": (dt.date(2025, 4, 1), dt.date(2025, 4, 30)), "Oct": (dt.date(2025, 10, 1), dt.date(2025, 10, 31)),
        "Nov": (dt.date(2025, 11, 1), dt.date(2025, 11, 24))}
T_SET_GRID = np.arange(19.0, 24.01, 0.5)
ACH_MULT_GRID = np.arange(0.4, 2.01, 0.2)


def params(n: int, **values) -> rc.Params:
    center = dict(u_wall_dir=0.47, u_wall_ind=0.64, u_win_dir=3.0, u_win_ind=4.3, shgc=0.6, u_roof=0.29, u_low=0.35,
                  t_ground=8.0, ach=0.5, t_set=21.5, q_int=4.4, r_hs_mult=1.0)
    center.update(values)
    return rc.Params(**{k: np.broadcast_to(np.asarray(v, float), (n,)).copy() for k, v in center.items()})


def prior(n: int, rng: np.random.Generator) -> rc.Params:
    u = rng.uniform
    wall = u(0.8, 1.3, n)
    return params(n, u_wall_dir=0.47 * wall, u_wall_ind=0.64 * wall, u_win_dir=u(2.4, 3.4, n), shgc=u(0.45, 0.7, n),
                  u_roof=0.29 * u(0.8, 1.5, n), u_low=0.35 * u(0.8, 1.5, n), t_ground=u(4, 12, n),
                  ach=u(0.2, 0.9, n), t_set=u(20, 23, n), q_int=u(3, 6, n), r_hs_mult=u(0.75, 1.35, n))


def weather_slice(w: rc.Weather, last: dt.date) -> rc.Weather:
    keep = [i for i, t in enumerate(w.time) if (t - dt.timedelta(minutes=1)).date() <= last]
    return rc.Weather([w.time[i] for i in keep], w.t_out[keep], w.sol_s[keep], w.sol_n[keep])


def classify(data: HeatData):
    """Line = same building, same ho suffix, same private area (+-1 m2). Position within the line."""
    groups: dict[tuple, list[int]] = defaultdict(list)
    by_line: dict[tuple, list[int]] = defaultdict(list)
    for i, u in enumerate(data.units):
        by_line[(u.block, u.dong, u.line)].append(i)
    for key, idx in by_line.items():
        for i in sorted(idx, key=lambda j: data.units[j].area):
            for g in (g for g in groups if g[:3] == key):
                if abs(data.units[groups[g][0]].area - data.units[i].area) <= 1.0:
                    groups[g].append(i)
                    break
            else:
                groups[key + (len([g for g in groups if g[:3] == key]),)].append(i)
    pos = np.empty(len(data.units), dtype=object)
    gid = np.empty(len(data.units), dtype=int)
    for k, (g, idx) in enumerate(groups.items()):
        floors = [data.units[i].floor for i in idx]
        lo, hi = min(floors), max(floors)
        for i in idx:
            f = data.units[i].floor
            pos[i] = "top" if f == hi else ("low_ground" if lo == 1 else "low_pilotis") if f == lo else "mid"
            gid[i] = k
    base = np.array(["59" if u.area < 72 else "84" for u in data.units])
    return pos, gid, base


def observed_ratios(data: HeatData, pos, gid, base, blocks, rng, n_boot=2000):
    win = data.window(E1_FIRST, E1_LAST)
    sel = np.array([u.block in blocks for u in data.units])
    lines = {}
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
        lines[g] = [(pos[i], base[i], win[i] / m) for i in idx if pos[i] != "mid" and np.isfinite(win[i])]
    classes = ("low_ground", "low_pilotis", "top")
    out = {}
    for c in classes:
        vals = [r for v in lines.values() for p, _, r in v if p == c]
        bases = [b for v in lines.values() for p, b, _ in v if p == c]
        keys = list(lines)
        boot = []
        for _ in range(n_boot):
            pick = rng.choice(len(keys), len(keys))
            bv = [r for k in pick for p, _, r in lines[keys[k]] if p == c]
            if bv:
                boot.append(np.median(bv))
        out[c] = dict(n_units=len(vals), n_lines=sum(any(p == c for p, _, _ in v) for v in lines.values()),
                      median=float(np.median(vals)) if vals else None,
                      ci90=[float(np.percentile(boot, 5)), float(np.percentile(boot, 95))] if boot else None,
                      weight_84=float(np.mean([b == "84" for b in bases])) if bases else None)
    return out, len(lines)


def run_positions(p: rc.Params, w: rc.Weather) -> dict[tuple[str, str], rc.Result]:
    return {(b, pos): rc.simulate(env, pos, p, w) for b, env in BASES.items() for pos in rc.POSITIONS}


def window_sum(res: rc.Result, first: dt.date, last: dt.date) -> np.ndarray:
    i0, i1 = res.days.index(first), res.days.index(last)
    return res.heat_kwh_m2[:, i0:i1 + 1].sum(1)


def model_ratios(sims, obs) -> dict:
    out = {}
    for c, o in obs.items():
        if o["weight_84"] is None:
            continue
        r = 0
        for b, wgt in (("84", o["weight_84"]), ("59", 1 - o["weight_84"])):
            r = r + wgt * window_sum(sims[(b, c)], E1_FIRST, E1_LAST) / window_sum(sims[(b, "mid")], E1_FIRST, E1_LAST)
        out[c] = dict(median=float(np.median(r)), p5=float(np.percentile(r, 5)), p95=float(np.percentile(r, 95)))
    return out


def judge_e1(obs, mod) -> dict:
    ok = {c: abs(mod[c]["median"] - obs[c]["median"]) <= 0.10 for c in obs if obs[c]["median"] is not None}
    wide = {c: (mod[c]["p95"] - mod[c]["p5"]) > 0.4 for c in mod}
    verdict = "pass" if all(ok.values()) else ("partial" if any(ok.values()) else "fail")
    return dict(within_0_10=ok, model_band_wider_than_0_4=wide, verdict=verdict)


def daily_outdoor(w: rc.Weather, days: list[dt.date]) -> np.ndarray:
    acc = defaultdict(list)
    for t, v in zip(w.time, w.t_out):
        acc[(t - dt.timedelta(minutes=1)).date()].append(v)
    return np.array([np.mean(acc[d]) if d in acc else np.nan for d in days])


def nrmse(o, m) -> float:
    return float(np.sqrt(np.mean((o - m) ** 2)) / np.mean(o))


def main() -> None:
    rng = np.random.default_rng(SEED)
    data = load()
    pos, gid, base = classify(data)
    w_all = rc.load_openmeteo(WEATHER, LAT, LON)
    w_e1 = weather_slice(w_all, E1_LAST)
    out: dict = {"protocol": "docs/magok-rc-protocol.md", "seed": SEED}

    # --- Evaluation 1: floor position, prior only ---
    obs_main, n_lines = observed_ratios(data, pos, gid, base, MAIN_BLOCKS, rng)
    obs_09, n_lines_09 = observed_ratios(data, pos, gid, base, ("MG09",), rng)
    p_prior = prior(N_PRIOR, rng)
    sims = run_positions(p_prior, w_e1)
    mod_main = model_ratios(sims, obs_main)
    out["e1"] = dict(lines_used=n_lines, observed=obs_main, model=mod_main, judgement=judge_e1(obs_main, mod_main),
                     mg09=dict(lines_used=n_lines_09, observed=obs_09, model=model_ratios(sims, obs_09)))
    print("E1", json.dumps(out["e1"], indent=1), flush=True)

    # --- Aux: unit interpretation (prior center) ---
    sims_c = run_positions(params(1), w_e1)
    win = data.window(E1_FIRST, E1_LAST)
    sel = np.array([u.block in MAIN_BLOCKS for u in data.units]) & (pos == "mid") & np.isfinite(win)
    area = np.array([u.area for u in data.units])
    obs_int = win[sel] / area[sel]
    w84 = float(np.mean(base[sel] == "84"))
    mod_mid = w84 * window_sum(sims_c[("84", "mid")], E1_FIRST, E1_LAST)[0] + (1 - w84) * window_sum(
        sims_c[("59", "mid")], E1_FIRST, E1_LAST)[0]
    out["unit_check"] = dict(model_mid_kwh_m2=float(mod_mid), observed_mid_median_if_gcal=float(np.median(obs_int) * 1163),
                             observed_mid_median_if_mwh=float(np.median(obs_int) * 1000),
                             observed_mid_mean_if_gcal=float(np.mean(obs_int) * 1163),
                             observed_mid_mean_if_mwh=float(np.mean(obs_int) * 1000))
    print("unit check", out["unit_check"], flush=True)

    # --- Evaluation 2: complex daily heat vs weather ---
    main_sel = np.array([u.block in MAIN_BLOCKS for u in data.units])
    days = data.days
    valid = np.isfinite(data.daily[main_sel])
    share = valid.mean(0)
    a_main = area[main_sel]
    obs_day = np.where(share >= 0.95, np.nansum(np.where(valid, data.daily[main_sel], 0), 0) /
                       np.maximum((valid * a_main[:, None]).sum(0), 1), np.nan)
    wts = defaultdict(float)
    for b, p_, a in zip(base[main_sel], pos[main_sel], a_main):
        wts[(b, p_)] += a / a_main.sum()
    grid_t, grid_m = np.meshgrid(T_SET_GRID, ACH_MULT_GRID, indexing="ij")
    p_grid = params(grid_t.size, t_set=grid_t.ravel(), ach=0.5 * grid_m.ravel())
    sims_g = run_positions(p_grid, w_all)
    mdays = sims_g[("84", "mid")].days
    mod_day = sum(wt * sims_g[k].heat_kwh_m2 for k, wt in wts.items())  # (grid, model day)
    di = np.array([mdays.index(d) for d in days])
    mod_day = mod_day[:, di]
    t_out = daily_outdoor(w_all, days)

    def mask(first, last):
        return np.array([first <= d <= last for d in days]) & np.isfinite(obs_day)

    tr = mask(*TRAIN)
    o = obs_day[tr]
    k = (mod_day[:, tr] @ o) / (mod_day[:, tr] ** 2).sum(1)
    sse = ((k[:, None] * mod_day[:, tr] - o) ** 2).sum(1)
    best = int(np.argmin(sse))
    rc_pred = k[best] * mod_day[best]
    hdd_best = None
    for tb in np.arange(8.0, 24.01, 0.25):
        x = np.maximum(0, tb - t_out[tr])
        A = np.column_stack([np.ones_like(x), x])
        coef, *_ = np.linalg.lstsq(A, o, rcond=None)
        e = ((A @ coef - o) ** 2).sum()
        if coef[1] >= 0 and (hdd_best is None or e < hdd_best[0]):
            hdd_best = (e, tb, coef)
    _, tb, (ha, hb) = hdd_best
    hdd_pred = ha + hb * np.maximum(0, tb - t_out)
    persist = np.concatenate([[np.nan], obs_day[:-1]])
    res2 = {}
    all_test = np.zeros(len(days), bool)
    for name, (f, l) in TEST.items():
        m = mask(f, l)
        all_test |= m
        if m.sum() == 0:
            continue
        mp = m & np.isfinite(persist)
        res2[name] = dict(days=int(m.sum()), obs_mean=float(obs_day[m].mean()), rc=nrmse(obs_day[m], rc_pred[m]),
                          hdd=nrmse(obs_day[m], hdd_pred[m]),
                          persist=nrmse(obs_day[mp], persist[mp]) if mp.any() else None)
    m = all_test
    mp = m & np.isfinite(persist)
    res2["all_test"] = dict(days=int(m.sum()), rc=nrmse(obs_day[m], rc_pred[m]), hdd=nrmse(obs_day[m], hdd_pred[m]),
                            persist=nrmse(obs_day[mp], persist[mp]),
                            rc_sum_err=float(rc_pred[m].sum() / obs_day[m].sum() - 1),
                            hdd_sum_err=float(hdd_pred[m].sum() / obs_day[m].sum() - 1))
    rc_wins = res2["all_test"]["rc"] <= 0.9 * res2["all_test"]["hdd"]
    out["e2"] = dict(train_days=int(tr.sum()), rc_fit=dict(t_set=float(p_grid.t_set[best]), ach=float(p_grid.ach[best]),
                                                           scale_k=float(k[best]),
                                                           t_set_at_grid_edge=bool(p_grid.t_set[best] in (T_SET_GRID[0], T_SET_GRID[-1])),
                                                           ach_at_grid_edge=bool(p_grid.ach[best] in (0.5 * ACH_MULT_GRID[0], 0.5 * ACH_MULT_GRID[-1]))),
                     hdd_fit=dict(tb=float(tb), a=float(ha), b=float(hb)), test=res2,
                     verdict="RC adopted" if rc_wins else "HDD sufficient")
    print("E2", json.dumps(out["e2"], indent=1), flush=True)

    # --- Aux: diurnal shape in January (share of daily heat by hour) ---
    jh = data.jan_hourly[main_sel]
    dh = np.diff(jh, axis=1)
    okh = np.isfinite(dh) & (dh >= 0)
    obs_h = np.where(okh, dh, 0).sum(0) / np.maximum((okh * a_main[:, None]).sum(0), 1)  # hour h+1 of January
    obs_prof = np.array([np.nanmean(obs_h[24 + hh - 1::24][:29]) for hh in range(24)])
    jan_idx = [i for i, t in enumerate(w_all.time) if t.month == 1 and 2 <= t.day <= 30 and t.year == 2025]
    mod_h = sum(wt * sims_g[k_].hourly_kwh_m2[best] for k_, wt in wts.items())
    mod_prof = np.array([np.mean([mod_h[i] for i in jan_idx if w_all.time[i].hour == hh]) for hh in range(24)])
    out["aux_diurnal"] = dict(hour=list(range(24)), observed_share=(obs_prof / obs_prof.sum()).round(4).tolist(),
                              model_share=(mod_prof / mod_prof.sum()).round(4).tolist())

    # --- Aux: household spread as effective setpoint offsets (mid units, centre model) ---
    ratio = []
    for g in np.unique(gid[main_sel]):
        idx = np.where((gid == g) & main_sel & (pos == "mid") & np.isfinite(win))[0]
        if len(idx) >= 3 and np.median(win[idx]) > 0:
            ratio += list(win[idx] / np.median(win[idx]))
    ratio = np.array(ratio)
    at_mult1 = np.isclose(p_grid.ach, 0.5)
    curve = sum(wt * window_sum(sims_g[(b, "mid")], E1_FIRST, E1_LAST) for (b, p_), wt in wts.items() if p_ == "mid")
    curve = curve[at_mult1]
    ts = p_grid.t_set[at_mult1]
    ref = np.interp(21.5, ts, curve)
    q = np.percentile(ratio, [5, 25, 50, 75, 95])
    out["aux_household"] = dict(n=int(len(ratio)), ratio_quantiles_p5_25_50_75_95=q.round(3).tolist(),
                                share_below_0_5=float(np.mean(ratio < 0.5)),
                                setpoint_offset_quantiles=(np.interp(q * ref, curve, ts) - 21.5).round(2).tolist(),
                                note="offsets outside the 19-24 C grid are clipped at the grid edge")

    ART.mkdir(exist_ok=True)
    (ART / "magok-rc.json").write_text(json.dumps(out, indent=1, ensure_ascii=False))
    plot(days, obs_day, rc_pred, hdd_pred, out)
    print("wrote", ART / "magok-rc.json")


def plot(days, obs, rc_pred, hdd_pred, out) -> None:
    import matplotlib

    matplotlib.use("Agg")
    import matplotlib.pyplot as plt

    fig, ax = plt.subplots(1, 3, figsize=(16, 4.5), gridspec_kw=dict(width_ratios=[2.2, 1, 1]))
    ax[0].plot(days, obs, "k.", ms=3, label="observed")
    ax[0].plot(days, rc_pred, "-", lw=1, label="RC (fit on Jan)")
    ax[0].plot(days, hdd_pred, "-", lw=1, label="HDD (fit on Jan)")
    ax[0].axvspan(*TRAIN, color="0.9")
    ax[0].set_ylabel("daily heat per m² (meter unit)")
    ax[0].legend(fontsize=8)
    ax[0].set_title("Complex daily heat (MG02/03/04/14)")
    e1 = out["e1"]
    cls = [c for c in ("low_ground", "low_pilotis", "top") if e1["observed"][c]["median"] is not None]
    x = np.arange(len(cls))
    ob = [e1["observed"][c]["median"] for c in cls]
    ci = np.array([e1["observed"][c]["ci90"] for c in cls]).T
    md = [e1["model"][c]["median"] for c in cls]
    band = np.array([[e1["model"][c]["p5"], e1["model"][c]["p95"]] for c in cls]).T
    ax[1].errorbar(x - 0.1, ob, yerr=[np.array(ob) - ci[0], ci[1] - np.array(ob)], fmt="ko", label="observed (90% CI)")
    ax[1].errorbar(x + 0.1, md, yerr=[np.array(md) - band[0], band[1] - np.array(md)], fmt="s", label="model prior (5–95%)")
    ax[1].axhline(1, color="0.7", lw=0.8)
    ax[1].set_xticks(x, cls)
    ax[1].set_title("Jan–Feb heat / mid-floor median")
    ax[1].legend(fontsize=8)
    d = out["aux_diurnal"]
    ax[2].plot(d["hour"], d["observed_share"], "k-", label="observed")
    ax[2].plot(d["hour"], d["model_share"], "-", label="RC (constant setpoint)")
    ax[2].set_title("January diurnal share")
    ax[2].set_xlabel("hour ending")
    ax[2].legend(fontsize=8)
    fig.tight_layout()
    fig.savefig(ART / "magok-rc.png", dpi=130)


if __name__ == "__main__":
    main()
