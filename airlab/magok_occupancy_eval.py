"""Stage 1 of the Magok occupancy experiment: questions 1-3 of docs/magok-occupancy-protocol.md.

    uv run python -m airlab.magok_occupancy_eval   # -> artifacts/magok-occupancy.json, artifacts/magok-occupancy.png
"""

from __future__ import annotations

import datetime as dt
import json
import sys
from collections import defaultdict

import numpy as np

from airlab import apt_rc as rc
from airlab import magok_occupancy as mo
from airlab.magok_balcony import recessed_series
from airlab.magok_data import DAY0, MAIN_BLOCKS, load
from airlab.magok_geom import sky_view, unit_geometry
from airlab.magok_rc import ART, BASES, classify, params
from airlab.magok_shade import AFTERNOON, day_features, facade_series, solar_k, weather
from airlab.magok_sky import sky_drop

SEED = 0
N_BOOT = 2000
T_OCC = 21.5
VARIANTS = {"H0": dict(away=T_OCC, absent=T_OCC), "H1": dict(away=T_OCC - 3, absent=T_OCC - 3),
            "H1b": dict(away=T_OCC - 3, absent=8.0)}
SENS = {"H1_1.5K": dict(away=T_OCC - 1.5, absent=T_OCC - 1.5), "H1_5K": dict(away=T_OCC - 5, absent=T_OCC - 5)}
SETS = (("main", MAIN_BLOCKS), ("mg09", ("MG09",)))
GROUP_NAMES = ("always_home", "middle", "away_by_day")


def eval_days() -> list[int]:
    """Day indices (from DAY0) of the evaluation period minus the holiday (questions 1-2)."""
    return [i for i in range(mo.NDAYS) if mo.FIRST <= DAY0 + dt.timedelta(days=i) <= mo.LAST
            and not mo.HOLIDAY[0] <= DAY0 + dt.timedelta(days=i) <= mo.HOLIDAY[1]]


# ---------------------------------------------------------------- schedules and simulation
def schedules(h, base, times, rows):
    """Per simulated unit: setpoint codes (0 present, 1 away by day, 2 whole-day absent) and electric gain (W),
    both aligned with weather `times` (stamp t covers the hour before t)."""
    _, absent, away = mo.occupancy(h[rows], base[rows], mo.THR)
    code = np.where(absent[:, :, None], 2, np.where(away, 1, 0)).reshape(len(rows), -1)
    elec = h[rows, 0].astype(float)
    fill = np.nanmean(elec, axis=1, keepdims=True)
    elec = np.where(np.isfinite(elec), elec, fill)
    t0 = dt.datetime.combine(DAY0, dt.time())
    stamp = {t0 + dt.timedelta(hours=k + 1): k for k in range(mo.NH)}
    ix = np.array([stamp.get(t, -1) for t in times])
    code_t = np.zeros((len(rows), len(times)), dtype=np.int8)
    gain_t = np.repeat(fill, len(times), axis=1) * 1000.0
    ok = ix >= 0
    code_t[:, ok] = code[:, ix[ok]]
    gain_t[:, ok] = elec[:, ix[ok]] * 1000.0
    return code_t, gain_t, absent


def simulate(idx, base_key, area, front, back, rec, f_front, f_back, dts, times, t_out, code_t, gain_t, v):
    groups = defaultdict(list)
    for r, k in enumerate(idx):
        groups[base_key[k]].append(r)
    daily = hourly = days = None
    for b, rows in groups.items():
        rows = np.array(rows)
        pr = params(len(rows), shgc=0.456, sky=1.0, ext=1.0, q_int=0.0)
        pr.f_sky_front, pr.f_sky_back = f_front[rows].copy(), f_back[rows].copy()
        w = rc.Weather(times, t_out, front[rows], back[rows], rec[rows], dts)
        tset = np.choose(code_t[rows], [T_OCC, v["away"], v["absent"]]).astype(float)
        q = gain_t[rows] / area[idx[rows]][:, None]
        res = rc.simulate(BASES[b], "mid", pr, w, t_set_h=tset, q_int_h=q)
        if daily is None:
            days = res.days
            daily = np.full((len(idx), len(days)), np.nan)
            hourly = np.full((len(idx), len(times)), np.nan)
        daily[rows], hourly[rows] = res.heat_kwh_m2, res.hourly_kwh_m2
    return days, daily, hourly


# ---------------------------------------------------------------- metrics
def line_norm(win, gid, sel):
    """unit / median of selected units in the same line (lines with >= 3 selected units)."""
    out = np.full(len(win), np.nan)
    for g in np.unique(gid[sel]):
        i = np.where((gid == g) & sel & np.isfinite(win))[0]
        if len(i) >= 3:
            m = np.median(win[i])
            if m > 0:
                out[i] = win[i] / m
    return out


def g1(ratio, grp, gid, sel, rng=None):
    med = [float(np.nanmedian(ratio[sel & (grp == g)])) for g in range(3)]
    key = med[2] / med[0]
    if rng is None:
        return dict(group_median=med, away_over_home=key)
    lines = np.unique(gid[sel & np.isfinite(ratio)])
    if not len(lines):
        return dict(group_median=med, away_over_home=key, ci90=[np.nan, np.nan], n_lines=0)
    members = {g: np.where((gid == g) & sel & np.isfinite(ratio))[0] for g in lines}
    bs = []
    for _ in range(N_BOOT):
        pick = np.concatenate([members[g] for g in rng.choice(lines, len(lines))])
        a, b = ratio[pick][grp[pick] == 2], ratio[pick][grp[pick] == 0]
        if len(a) and len(b):
            bs.append(np.median(a) / np.median(b))
    return dict(group_median=med, away_over_home=key, ci90=np.percentile(bs, [5, 95]).tolist(), n_lines=int(len(lines)))


def afternoon_share(hourly_sum, hour_of_reading):
    tot = np.nansum(hourly_sum)
    return float(sum(np.nansum(hourly_sum[hour_of_reading == h]) for h in AFTERNOON) / tot)


def g3(q, absent, sel_rows, rng=None):
    """q, absent: (row, day) over the evaluation days. Returns absence effect pieces (see protocol amendment 1)."""
    q, absent = q[sel_rows], absent[sel_rows]
    n, nd = absent.shape
    after = np.zeros_like(absent)
    run_pos = np.zeros(absent.shape, dtype=int)  # 1-based position inside an absence run
    run_len = np.zeros(absent.shape, dtype=int)
    for i in range(n):
        d = 0
        while d < nd:
            if absent[i, d]:
                e = d
                while e < nd and absent[i, e]:
                    e += 1
                run_pos[i, d:e] = np.arange(1, e - d + 1)
                run_len[i, d:e] = e - d
                if e < nd:
                    after[i, e] = True
                d = e
            else:
                d += 1
    present = ~absent & ~after
    r = np.array([np.mean(q[present[:, d], d]) if present[:, d].any() else np.nan for d in range(nd)])
    k = np.nansum(np.where(present, q, 0), 1) / np.nansum(np.where(present, r[None, :], 0), 1)
    e = k[:, None] * r[None, :]
    has = absent.any(1) & np.isfinite(k)

    def eff(mask, rows):
        m = mask[rows]
        den = np.nansum(e[rows][m])
        return float(np.nansum(q[rows][m]) / den - 1) if den > 0 else np.nan

    def all_pieces(rows):
        net_mask = absent | after
        return dict(absent=eff(absent, rows), one_day=eff(absent & (run_len == 1), rows),
                    day2_plus=eff(absent & (run_pos >= 2), rows), day_after=eff(after, rows), net=eff(net_mask, rows))

    rows = np.where(has)[0]
    out = all_pieces(rows)
    per_hh = [np.nansum(q[i][absent[i]]) / np.nansum(e[i][absent[i]]) - 1 for i in rows if np.nansum(e[i][absent[i]]) > 0]
    out.update(households=int(len(rows)), absent_days=int(absent[rows].sum()),
               household_median=float(np.median(per_hh)))
    if rng is not None:
        bs = defaultdict(list)
        for _ in range(N_BOOT):
            pick = rng.choice(rows, len(rows))
            for kk, vv in all_pieces(pick).items():
                bs[kk].append(vv)
        out["ci90"] = {kk: np.nanpercentile(vv, [5, 95]).tolist() for kk, vv in bs.items()}
    return out


def main(limit: int | None = None) -> None:
    rng = np.random.default_rng(SEED)
    data = load()
    pos, gid, base_key = classify(data)
    z = np.load(mo.CACHE / "occupancy_groups.npz")
    assert list(z["keys"]) == [f"{u.block}|{u.dong}|{u.ho}" for u in data.units]
    grp, base = z["group"], z["base"]
    geom = unit_geometry(data.units)
    block = np.array([u.block for u in data.units])
    area = np.array([u.area for u in data.units])
    h = mo.joined(data.units)
    sim_sel = (grp >= 0) & geom.matched & np.isin(pos, ["mid"])
    idx = np.where(sim_sel)[0]
    if limit:
        keep = []
        for _, blocks in SETS:  # whole lines, so line medians exist
            cand = idx[np.isin(block[idx], blocks)]
            keep += [cand[np.isin(gid[cand], np.unique(gid[cand])[:limit])]]
        idx = np.concatenate(keep)
        sim_sel = np.zeros(len(data.units), bool)
        sim_sel[idx] = True
    times, t_out, ghi, dni, dhi = weather()
    dts = sky_drop(times)
    front, back = facade_series(times, ghi, dni, dhi, geom, idx, "shade")
    rec = recessed_series(times, ghi, dni, dhi, geom, idx)
    f_front, f_back = sky_view(geom.front_h[idx]), sky_view(geom.back_h[idx])
    code_t, gain_t, absent_all = schedules(h, base, times, idx)
    ed = eval_days()
    d0, d1 = mo.day_index(mo.FIRST), mo.day_index(mo.LAST)
    q3_days = list(range(d0, d1 + 1))
    reading_hour = np.array([t.hour for t in times])
    in_eval_t = np.array([(t - dt.timedelta(minutes=1)).date() in {DAY0 + dt.timedelta(days=i) for i in ed} for t in times])
    hw = np.nansum(h[:, 2].reshape(len(h), mo.NDAYS, 24)[:, mo.classification_days()], axis=(1, 2))
    out: dict = {"protocol": "docs/magok-occupancy-protocol.md", "stage": 1,
                 "simulated": {k: int(np.sum(np.isin(block[idx], b))) for k, b in SETS},
                 "dropped_no_geometry": {k: int(np.sum((grp >= 0) & ~geom.matched & np.isin(block, b))) for k, b in SETS}}

    # observed
    obs_daily = data.daily[:, :mo.NDAYS]
    obs_win = np.nansum(obs_daily[:, ed], 1)
    obs_heat_h = h[:, 3]
    obs_reading_hour = (np.arange(mo.NH) + 1) % 24
    obs_eval_h = np.repeat(np.isin(np.arange(mo.NDAYS), ed), 24)
    feats = day_features(times, t_out, ghi, [DAY0 + dt.timedelta(days=i) for i in ed])
    X = np.array([[1, *feats[DAY0 + dt.timedelta(days=i)]] for i in ed])

    def report(name, win, daily_rows, hourly_tot_fn, boot, per_m2):
        res = {}
        for key, blocks in SETS:
            sel = sim_sel & np.isin(block, blocks)
            ratio = line_norm(win, gid, sel)
            r = {"g1": g1(ratio, grp, gid, sel, rng if boot else None)}
            # hot-water strata (household size proxy), report only
            cuts = np.quantile(hw[sel], [1 / 3, 2 / 3])
            hws = np.digitize(hw, cuts)
            r["g1_by_hot_water_tercile"] = [g1(ratio, grp, gid, sel & (hws == s))["away_over_home"] for s in range(3)]
            r["g2_afternoon_share"] = [hourly_tot_fn(sel & (grp == g)) for g in range(3)]
            rows = np.where(np.isin(idx, np.where(sel)[0]))[0]
            r["g3"] = g3(daily_rows(idx[rows])[:, q3_days], absent_all[rows][:, q3_days], np.arange(len(rows)),
                         rng if boot else None)
            scale = area[idx[rows]][:, None] if per_m2 else 1.0
            tot = np.nansum(daily_rows(idx[rows])[:, ed] * scale, 0)
            r["g4_m1_solar_k"] = solar_k(tot, X, rng if boot else None, N_BOOT if boot else 0)
            lvl = np.nansum(daily_rows(idx[rows])[:, d0:d1 + 1], 1)
            if per_m2:
                r["g4_mid_kwh_m2"] = float(np.median(lvl))
            else:  # meter unit unresolved: Gcal or MWh
                r["g4_mid_kwh_m2_if_gcal"] = float(np.median(lvl * 1163 / area[idx[rows]]))
                r["g4_mid_kwh_m2_if_mwh"] = float(np.median(lvl * 1000 / area[idx[rows]]))
            r["_ratio"] = ratio
            res[key] = r
        return res

    row_of = np.full(len(data.units), -1)
    row_of[idx] = np.arange(len(idx))

    def obs_hourly(sel):
        s = np.nansum(obs_heat_h[sel][:, obs_eval_h] * 1.0, 0)
        return afternoon_share(s, obs_reading_hour[obs_eval_h])

    obs = report("observed", obs_win, lambda rows: obs_daily[rows], obs_hourly, True, False)
    out["observed"] = obs
    print("observed", {k: {"g1": v["g1"], "g3": {kk: v["g3"][kk] for kk in ("absent", "net", "households")}}
                       for k, v in obs.items()}, flush=True)

    model = {}
    for name, v in {**VARIANTS, **SENS}.items():
        days_m, daily_m, hourly_m = simulate(idx, base_key, area, front, back, rec, f_front, f_back, dts, times,
                                             t_out, code_t, gain_t, v)
        dix = [days_m.index(DAY0 + dt.timedelta(days=i)) for i in range(mo.NDAYS)]
        full = np.full((len(data.units), mo.NDAYS), np.nan)
        full[idx] = daily_m[:, dix]
        win = np.nansum(full[:, ed], 1)
        win[~sim_sel] = np.nan

        def mod_hourly(sel, hourly_m=hourly_m):
            s = np.nansum(hourly_m[row_of[sel]][:, in_eval_t] * area[sel][:, None], 0)
            return afternoon_share(s, reading_hour[in_eval_t])

        model[name] = report(name, win, lambda rows, full=full: full[rows], mod_hourly, False, True)
        for key, _ in SETS:
            ro, rm = obs[key]["_ratio"], model[name][key]["_ratio"]
            m = np.isfinite(ro) & np.isfinite(rm) & (ro > 0) & (rm > 0)
            c = np.corrcoef(np.log(ro[m]), np.log(rm[m]))[0, 1]
            model[name][key]["g5_r2"] = float(c ** 2)
        r = model[name]["main"]
        print(name, "G1", round(r["g1"]["away_over_home"], 3), "G2", [round(x, 3) for x in r["g2_afternoon_share"]],
              "G3", {k: round(r["g3"][k], 3) for k in ("absent", "net")}, "mid", round(r["g4_mid_kwh_m2"], 1),
              "M1", round(r["g4_m1_solar_k"][0], 2), flush=True)
    for d in (obs, *model.values()):
        for key, _ in SETS:
            d[key].pop("_ratio")
    out["model"] = model

    # judgements
    judge = {}
    for key, _ in SETS:
        o = obs[key]
        ci = o["g1"]["ci90"]
        diff = not (ci[0] <= 1 <= ci[1])
        q2 = {n: bool(ci[0] <= model[n][key]["g1"]["away_over_home"] <= ci[1]) for n in VARIANTS} if diff else None
        g3ci = o["g3"]["ci90"]["absent"]
        enough = o["g3"]["households"] >= 100 and o["g3"]["absent_days"] >= 300
        q3 = {n: bool(g3ci[0] <= model[n][key]["g3"]["absent"] <= g3ci[1]) for n in VARIANTS} if enough else None
        judge[key] = dict(q1_difference=diff, q2_in_ci=q2, q3_judged=enough, q3_in_ci=q3,
                          g1_sign=int(np.sign(o["g1"]["away_over_home"] - 1)), g3_sign=int(np.sign(o["g3"]["absent"])))
    judge["mg09_replicates"] = dict(g1=judge["main"]["g1_sign"] == judge["mg09"]["g1_sign"],
                                    g3=judge["main"]["g3_sign"] == judge["mg09"]["g3_sign"])
    out["judgement"] = judge
    print(json.dumps(judge, indent=1), flush=True)
    if limit:
        return
    ART.mkdir(exist_ok=True)
    (ART / "magok-occupancy.json").write_text(json.dumps(out, indent=1, ensure_ascii=False, default=float))
    plot(out)


def plot(out) -> None:
    import matplotlib

    matplotlib.use("Agg")
    import matplotlib.pyplot as plt

    fig, ax = plt.subplots(1, 2, figsize=(11, 4.2))
    names = ["observed", *VARIANTS]
    for j, (key, _) in enumerate(SETS):
        vals = [out["observed"][key]["g1"]["away_over_home"]] + [out["model"][n][key]["g1"]["away_over_home"]
                                                                  for n in VARIANTS]
        ax[0].bar(np.arange(len(names)) + 0.38 * j, vals, 0.38, label=key)
        ci = out["observed"][key]["g1"]["ci90"]
        ax[0].errorbar(0.38 * j, vals[0], yerr=[[vals[0] - ci[0]], [ci[1] - vals[0]]], color="k", capsize=3)
    ax[0].axhline(1, color="k", lw=0.6)
    ax[0].set_xticks(np.arange(len(names)) + 0.19, names)
    ax[0].set_ylabel("heat ratio: away-by-day / always-home")
    ax[0].set_title("Q1-2: group difference")
    ax[0].legend(fontsize=8)
    pieces = ["one_day", "day2_plus", "day_after", "net"]
    for j, n in enumerate(names):
        src = out["observed"] if n == "observed" else out["model"][n]
        ax[1].bar(np.arange(len(pieces)) + 0.2 * j, [src["main"]["g3"][p] * 100 for p in pieces], 0.2, label=n)
    ax[1].axhline(0, color="k", lw=0.6)
    ax[1].set_xticks(np.arange(len(pieces)) + 0.3, pieces)
    ax[1].set_ylabel("% change vs expected (2014 complexes)")
    ax[1].set_title("Q3: whole-day absence")
    ax[1].legend(fontsize=8)
    fig.tight_layout()
    fig.savefig(ART / "magok-occupancy.png", dpi=120)


if __name__ == "__main__":
    main(int(sys.argv[1]) if len(sys.argv) > 1 else None)
