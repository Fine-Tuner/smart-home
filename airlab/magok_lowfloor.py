"""Extra heat of the lowest unit in each line: occupant, conduction or stack infiltration.

Rules: docs/magok-lowfloor-protocol.md (including amendment 1: variants go in through the existing apt_rc inputs).

uv run python -m airlab.magok_lowfloor   # -> artifacts/magok-lowfloor.json, artifacts/magok-lowfloor.png
"""

from __future__ import annotations

import datetime as dt
import json
import time
from collections import defaultdict
from dataclasses import dataclass

import numpy as np

from airlab import apt_rc as rc
from airlab.magok_balcony import BANDS
from airlab.magok_data import MAIN_BLOCKS, load
from airlab.magok_geom import registry_dongs, sky_view, unit_geometry
from airlab.magok_rc import ART, BASES, WEATHER, classify, params
from airlab.magok_shade import facade_series, line_ratios, rel_floor, solar_k
from airlab.magok_sky import sky_drop

FIRST, LAST = dt.date(2025, 1, 2), dt.date(2025, 2, 28)
MAR = (dt.date(2025, 3, 1), dt.date(2025, 3, 31))
NOV = (dt.date(2025, 11, 1), dt.date(2025, 11, 24))
RUN_A = (dt.datetime(2024, 12, 1, 1), dt.date(2025, 3, 31))  # Dec spin-up .. March
RUN_B = (dt.datetime(2025, 10, 1, 1), dt.date(2025, 11, 24))  # Oct spin-up .. November
SUN_MULT = 0.40
SHGC = 0.456
T_IN = 21.5
STACK_DT, STACK_N = 20.0, 0.65
GRIDS = {"VB": [round(x, 2) for x in np.arange(0, 4.01, 0.5)],
         "VC": [round(x, 2) for x in np.arange(0, 0.801, 0.05)],
         "VS": [round(x, 2) for x in np.arange(0, 2.001, 0.1)]}
LOW = ("low_ground", "low_pilotis")
N_BOOT = 2000
SEED = 0
VALID_SHARE = 0.95


# ---------------------------------------------------------------- weather
def load_weather(start: dt.datetime, last: dt.date):
    h = json.loads(WEATHER.read_text())["hourly"]
    times = [dt.datetime.fromisoformat(t) for t in h["time"]]
    keep = [i for i, t in enumerate(times) if t >= start and (t - dt.timedelta(minutes=1)).date() <= last]
    arr = {k: np.array([np.nan if v is None else v for v in h[k]], float)[keep] for k in h if k != "time"}
    return [times[i] for i in keep], arr


def day_table():
    """Daily mean outdoor temperature, horizontal sun (kWh/m2) and mean 10 m wind over the whole weather file."""
    h = json.loads(WEATHER.read_text())["hourly"]
    acc = defaultdict(lambda: [[], [], []])
    for t, a, g, w in zip(h["time"], h["temperature_2m"], h["shortwave_radiation"], h["wind_speed_10m"]):
        d = (dt.datetime.fromisoformat(t) - dt.timedelta(minutes=1)).date()
        acc[d][0].append(a)
        acc[d][1].append(g or 0.0)
        acc[d][2].append(w)
    return {d: (float(np.mean(v[0])), float(np.sum(v[1])) / 1000, float(np.mean(v[2]))) for d, v in acc.items()}


def stack_loss(t_out: np.ndarray) -> np.ndarray:
    """W/m2 of floor per unit of theta (air changes per hour at 20 K) for a unit with stack scale 1."""
    d = np.maximum(0.0, T_IN - t_out)
    return rc.RHO_CP_AIR * rc.CEILING_H / 3600 * (d / STACK_DT) ** STACK_N * d


# ---------------------------------------------------------------- setup
@dataclass
class Ctx:
    data: object
    pos: np.ndarray
    gid: np.ndarray
    base: np.ndarray
    block: np.ndarray
    floor: np.ndarray
    area: np.ndarray
    lo: np.ndarray
    second: np.ndarray
    relf: np.ndarray
    stack_s: np.ndarray
    dong_h: np.ndarray
    sims_sel: np.ndarray
    win_obs: np.ndarray
    complete: np.ndarray
    idx: np.ndarray  # simulated units
    row_of: np.ndarray
    fsf: np.ndarray
    fsb: np.ndarray
    ua_ach: dict


def setup() -> Ctx:
    data = load()
    pos, gid, base = classify(data)
    geom = unit_geometry(data.units)
    n = len(data.units)
    block = np.array([u.block for u in data.units])
    floor = np.array([u.floor for u in data.units])
    area = np.array([u.area for u in data.units])
    lo = np.zeros(n, int)
    for g in np.unique(gid):
        m = gid == g
        lo[m] = floor[m].min()
    second = (floor == lo + 1) & (pos == "mid")
    dongs = {b: {k.zfill(4): v for k, v in registry_dongs(b).items()} for b in set(block)}
    dong_h = np.array([dongs[u.block][u.dong]["height"] for u in data.units])
    fh = np.array([dongs[u.block][u.dong]["height"] / dongs[u.block][u.dong]["floors"] for u in data.units])
    h, h1, hnp = (floor - 1) * fh, (lo - 1) * fh, dong_h / 2
    with np.errstate(divide="ignore", invalid="ignore"):
        s = np.where(hnp > h1, np.clip((hnp - h) / (hnp - h1), 0, 1), 0.0)
    win_obs = data.window(FIRST, LAST)
    d0, d1 = (FIRST - data.days[0]).days, (LAST - data.days[0]).days
    complete = np.isfinite(data.daily[:, d0:d1 + 1]).all(1)
    sims_sel = geom.matched & np.isfinite(win_obs) & np.isin(pos, rc.POSITIONS)
    idx = np.where(sims_sel)[0]
    row_of = np.full(n, -1)
    row_of[idx] = np.arange(len(idx))
    fsf, fsb = np.full(n, 0.5), np.full(n, 0.5)
    fsf[idx], fsb[idx] = sky_view(geom.front_h[idx]), sky_view(geom.back_h[idx])
    ua_ach = {}
    for b, env in BASES.items():
        g_out = rc.build(env, "mid", params(1))[2][0]
        ua = sum(g_out[rc._idx(z, "air")] for z in range(len(rc.ZONE_FRAC)))
        ua_ach[b] = float(ua / (rc.RHO_CP_AIR * env.area * rc.CEILING_H / 3600))  # air changes per unit of theta
    ctx = Ctx(data, pos, gid, base, block, floor, area, lo, second, rel_floor(data, gid), s, dong_h, sims_sel,
              win_obs, complete, idx, row_of, fsf, fsb, ua_ach)
    ctx._geom = geom
    return ctx


class Runner:
    """Holds per-unit facade irradiance for one weather run and simulates subsets of units under a variant."""

    def __init__(self, ctx: Ctx, start: dt.datetime, last: dt.date):
        self.ctx = ctx
        self.times, w = load_weather(start, last)
        self.t_out = w["temperature_2m"]
        self.dts = sky_drop(self.times)
        t0 = time.time()
        self.front, self.back = facade_series(self.times, w["shortwave_radiation"], w["direct_normal_irradiance"],
                                              w["diffuse_radiation"], ctx._geom, ctx.idx, "shade")
        print(f"facade series {start.date()}..{last}: {time.time() - t0:.0f}s", flush=True)
        self.stack = stack_loss(self.t_out)

    def hours_until(self, last: dt.date) -> int:
        return sum(1 for t in self.times if (t - dt.timedelta(minutes=1)).date() <= last)

    def run(self, units: np.ndarray, variant: str, theta: float, sun: float, last: dt.date | None = None):
        """Daily heat (kWh/m2) for `units` as {date: column} via (days, array)."""
        c = self.ctx
        nh = len(self.times) if last is None else self.hours_until(last)
        groups = defaultdict(list)
        for r, k in enumerate(units):
            groups[(c.base[k], c.pos[k])].append(r)
        out = days = None
        for (b, p), rows in groups.items():
            rows = np.array(rows)
            ks = units[rows]
            pr = params(len(rows), shgc=SHGC * sun, sky=1.0, ext=1.0)
            pr.f_sky_front, pr.f_sky_back = c.fsf[ks].copy(), c.fsb[ks].copy()
            low = np.isin(c.pos[ks], LOW).astype(float)
            q_h = None
            if variant == "VB":
                pr.t_set = T_IN + theta * low
            elif variant == "VC":
                pr.ach = 0.5 + theta * c.ua_ach[b] * low
            elif variant == "VS":
                q_h = -theta * (c.stack_s[ks] ** STACK_N)[:, None] * self.stack[None, :nh]
            rr = c.row_of[ks]
            w = rc.Weather(self.times[:nh], self.t_out[:nh], self.front[rr, :nh], self.back[rr, :nh], None,
                           self.dts[:nh])
            res = rc.simulate(BASES[b], p, pr, w, q_int_h=q_h)
            if out is None:
                days = res.days
                out = np.full((len(units), len(days)), np.nan)
            out[rows] = res.heat_kwh_m2
        return days, out


def to_data_days(ctx: Ctx, units, days, vals, into: np.ndarray | None = None) -> np.ndarray:
    D = np.full((len(ctx.data.units), len(ctx.data.days)), np.nan) if into is None else into
    di = {d: i for i, d in enumerate(ctx.data.days)}
    cols = [(j, di[d]) for j, d in enumerate(days) if d in di]
    src, dst = zip(*cols)
    D[np.ix_(units, dst)] = vals[:, src]
    return D


def window_total(ctx: Ctx, D: np.ndarray) -> np.ndarray:
    d0, d1 = (FIRST - ctx.data.days[0]).days, (LAST - ctx.data.days[0]).days
    out = np.full(len(D), np.nan)
    out[ctx.idx] = D[ctx.idx, d0:d1 + 1].sum(1)
    return out


# ---------------------------------------------------------------- metrics
def line_table(ctx: Ctx, win: np.ndarray, sel: np.ndarray) -> dict:
    """Lines used by the floor-position ratios (same rules as RC evaluation 1)."""
    out = {}
    for g in np.unique(ctx.gid[sel]):
        idx = np.where((ctx.gid == g) & sel)[0]
        if len(idx) < 6:
            continue
        mids = idx[(ctx.pos[idx] == "mid") & np.isfinite(win[idx])]
        if len(mids) < 3:
            continue
        m = float(np.median(win[mids]))
        if m > 0:
            out[g] = (m, idx)
    return out


def valid_days(ctx: Ctx, lines: dict, days: list[dt.date]) -> list[dt.date]:
    units = np.concatenate([idx for _, idx in lines.values()])
    di = [(d - ctx.data.days[0]).days for d in days]
    share = np.isfinite(ctx.data.daily[np.ix_(units, di)]).mean(0)
    return [d for d, s in zip(days, share) if s >= VALID_SHARE]


class Aggregates:
    """Per-line sums behind R(d), the second-unit ratios and the mid gradient, so line bootstraps are cheap."""

    def __init__(self, ctx: Ctx, D: np.ndarray, win: np.ndarray, lines: dict, days: list[dt.date]):
        di = [(d - ctx.data.days[0]).days for d in days]
        L = len(lines)
        self.b_sum, self.b_cnt = np.zeros((L, len(days))), np.zeros((L, len(days)))
        self.m_sum, self.m_cnt = np.zeros((L, len(days))), np.zeros((L, len(days)))
        self.second: list[np.ndarray] = []
        self.grad = np.zeros((L, 5))  # n, sum z, sum r, sum z^2, sum z r
        for l, (m, idx) in enumerate(lines.values()):
            x = D[np.ix_(idx, di)] / m
            low = np.isin(ctx.pos[idx], LOW)
            mid = ctx.pos[idx] == "mid"
            for mask, s, c in ((low, self.b_sum, self.b_cnt), (mid, self.m_sum, self.m_cnt)):
                xm = x[mask]
                s[l] = np.nansum(xm, 0)
                c[l] = np.isfinite(xm).sum(0)
            ok = np.isfinite(win[idx])
            sec = idx[ctx.second[idx] & ok]
            self.second.append(win[sec] / m)
            g = idx[mid & ~ctx.second[idx] & ok]
            z, r = ctx.relf[g], win[g] / m
            self.grad[l] = (len(g), z.sum(), r.sum(), (z * z).sum(), (z * r).sum())

    def ratio(self, w: np.ndarray) -> np.ndarray:
        with np.errstate(invalid="ignore", divide="ignore"):
            return (w @ self.b_sum / (w @ self.b_cnt)) / (w @ self.m_sum / (w @ self.m_cnt))

    def second_median(self, w: np.ndarray) -> float:
        vals = np.concatenate([np.repeat(v, int(k)) for v, k in zip(self.second, w) if k > 0 and len(v)])
        return float(np.median(vals)) if len(vals) else float("nan")

    def slope(self, w: np.ndarray) -> float:
        n, sz, sr, szz, szr = w @ self.grad
        return float((n * szr - sz * sr) / (n * szz - sz * sz))


def regress(R: np.ndarray, feats: np.ndarray) -> np.ndarray:
    ok = np.isfinite(R)
    c, *_ = np.linalg.lstsq(feats[ok], R[ok], rcond=None)
    return c


def design(dtab: dict, days: list[dt.date], wind: bool = False) -> np.ndarray:
    rows = [[1.0, -dtab[d][0], dtab[d][1]] + ([dtab[d][2]] if wind else []) for d in days]
    return np.array(rows)


def band_ratio(ctx: Ctx, D: np.ndarray, blocks, dtab) -> float:
    """M2 lowest / highest relative-height band sun effect (mid units with complete heat data), as in magok_sky."""
    days = [ctx.data.days[0] + dt.timedelta(days=i) for i in range((FIRST - ctx.data.days[0]).days,
                                                                     (LAST - ctx.data.days[0]).days + 1)]
    X = np.array([[1, dtab[d][0], dtab[d][1]] for d in days])
    d0 = (FIRST - ctx.data.days[0]).days
    m1 = np.isin(ctx.block, blocks) & ctx.sims_sel & ctx.complete & (ctx.pos == "mid")
    ks = []
    for a, b in BANDS:
        m = m1 & (ctx.relf > a) & (ctx.relf <= b)
        tot = (D[m][:, d0:d0 + len(days)] * ctx.area[m][:, None]).sum(0)
        ks.append(solar_k(tot, X)[0])
    return float(ks[0] / ks[-1])


def metrics(ctx: Ctx, D: np.ndarray, win: np.ndarray, blocks, dtab, days_sets: dict, rng=None, n_boot=0,
            lines_win: np.ndarray | None = None) -> dict:
    sel = np.isin(ctx.block, blocks) & ctx.sims_sel
    lines = line_table(ctx, ctx.win_obs if lines_win is None else lines_win, sel)
    # the line set is fixed by observed data; the normaliser m comes from the series being measured
    lines = {g: (float(np.median(win[idx[(ctx.pos[idx] == "mid") & np.isfinite(win[idx])]])), idx)
             for g, (_, idx) in lines.items()}
    out = {"lines": len(lines)}
    one = np.ones(len(lines))
    boots = None
    if n_boot:
        boots = [np.bincount(rng.integers(0, len(lines), len(lines)), minlength=len(lines)).astype(float)
                 for _ in range(n_boot)]
    for name, days in days_sets.items():
        agg = Aggregates(ctx, D, win, lines, days)
        for tag, wind in (("", False), ("_wind", True)):
            X = design(dtab, days, wind)
            c = regress(agg.ratio(one), X)
            r = dict(beta_T=float(c[1]), beta_I=float(c[2]), a=float(c[0]), days=len(days),
                     mean_R=float(np.nanmean(agg.ratio(one))))
            if wind:
                r["beta_wind"] = float(c[3])
            if boots is not None:
                bs = np.array([regress(agg.ratio(w), X) for w in boots])
                r["beta_T_ci90"] = np.percentile(bs[:, 1], [5, 95]).tolist()
                if wind:
                    r["beta_wind_ci90"] = np.percentile(bs[:, 3], [5, 95]).tolist()
            out[f"L1_{name}{tag}"] = r
        if name == "janfeb":
            out["R_daily"] = agg.ratio(one).tolist()
            out["L2a_second"] = agg.second_median(one)
            out["L2b_mid_slope"] = agg.slope(one)
            out["n_second"] = int(sum(len(v) for v in agg.second))
            if boots is not None:
                out["L2a_ci90"] = np.percentile([agg.second_median(w) for w in boots], [5, 95]).tolist()
                out["L2b_ci90"] = np.percentile([agg.slope(w) for w in boots], [5, 95]).tolist()
    out["L3_ratios"] = line_ratios(win, ctx.pos, ctx.gid, sel)
    out["L3_m2_low_over_high"] = band_ratio(ctx, D, blocks, dtab)
    return out


# ---------------------------------------------------------------- fitting
def fit_ratios(ctx: Ctx, D: np.ndarray, sel: np.ndarray) -> dict:
    win = window_total(ctx, D)
    return line_ratios(win, ctx.pos, ctx.gid, sel)


def fit_variant(ctx, runner, D0, variant, sun, obs_r, units_main):
    c = ctx
    if variant == "VS":
        affected = units_main[c.stack_s[units_main] > 0]
    else:
        affected = units_main[np.isin(c.pos[units_main], LOW)]
    sel = np.isin(c.block, MAIN_BLOCKS) & c.sims_sel
    table = []
    for th in GRIDS[variant]:
        if th == 0:
            r = fit_ratios(c, D0, sel)
        else:
            days, vals = runner.run(affected, variant, th, sun, last=LAST)
            D = to_data_days(c, affected, days, vals, D0.copy())
            r = fit_ratios(c, D, sel)
        sse = (r["low_ground"] - obs_r["low_ground"]) ** 2 + (r["low_pilotis"] - obs_r["low_pilotis"]) ** 2
        table.append(dict(theta=th, sse=float(sse), **{k: float(v) for k, v in r.items()}))
        print(f"  {variant} sun={sun} theta={th}: ground {r['low_ground']:.3f} pilotis {r['low_pilotis']:.3f} "
              f"top {r['top']:.3f}", flush=True)
    best = min(table, key=lambda t: t["sse"])
    return best["theta"], table, affected


# ---------------------------------------------------------------- behaviour proxy
def occupancy_compare(ctx: Ctx) -> dict:
    from airlab import magok_occupancy as occ

    stage0 = json.loads((ART / "magok-occupancy-stage0.json").read_text())
    q1, q2 = stage0["thr_0.2"]["tercile_cuts_day_away_share"]
    h = occ.joined(ctx.data.units)
    cdays = occ.classification_days()
    elec_cls = h[:, 0].reshape(len(h), occ.NDAYS, 24)[:, cdays]
    elec_ok = np.isnan(elec_cls).mean((1, 2)) < 0.05
    night = elec_cls[:, :, 2:5].reshape(len(h), -1)
    base = np.nanpercentile(np.where(np.isfinite(night), night, np.nan), 25, axis=1)
    _, absent_day, away = occ.occupancy(h, base, occ.THR)
    ab, aw = absent_day[:, cdays], away[:, cdays]
    vacant = ab.mean(1) >= 0.5
    day_away = aw[:, :, 10:17].mean((1, 2))
    hot = np.nansum(h[:, 2].reshape(len(h), occ.NDAYS, 24)[:, cdays], 2).mean(1)
    out = {"tercile_cuts": [q1, q2]}
    for key, blocks in (("main", MAIN_BLOCKS), ("mg09", ("MG09",))):
        inb = np.isin(ctx.block, blocks) & ctx.sims_sel & elec_ok
        r = {}
        for name, m in (("bottom", np.isin(ctx.pos, LOW)), ("mid", ctx.pos == "mid")):
            mm = inb & m
            nv = mm & ~vacant
            r[name] = dict(units=int(mm.sum()), vacant_share=float(vacant[mm].mean()),
                           day_away_median=float(np.median(day_away[nv])),
                           always_home_share=float(np.mean(day_away[nv] <= q1)),
                           away_by_day_share=float(np.mean(day_away[nv] > q2)),
                           hot_water_per_day_median=float(np.median(hot[nv])))
        out[key] = r
    return out


def dong_height_compare(ctx: Ctx) -> dict:
    sel = np.isin(ctx.block, MAIN_BLOCKS) & ctx.sims_sel
    lines = line_table(ctx, ctx.win_obs, sel)
    per = defaultdict(list)
    hgt = {}
    for m, idx in lines.values():
        for i in idx:
            if ctx.pos[i] in LOW and np.isfinite(ctx.win_obs[i]):
                key = (ctx.block[i], ctx.data.units[i].dong)
                per[key].append(ctx.win_obs[i] / m)
                hgt[key] = ctx.dong_h[i]
    keys = [k for k in per if len(per[k]) >= 3]
    r = np.array([np.median(per[k]) for k in keys])
    h = np.array([hgt[k] for k in keys])
    rank = lambda v: np.argsort(np.argsort(v))
    rho = float(np.corrcoef(rank(r), rank(h))[0, 1]) if len(keys) > 2 else float("nan")
    return dict(dongs=len(keys), height_range_m=[float(h.min()), float(h.max())], spearman=rho,
                rows=[dict(dong="|".join(k), height=float(hh), median_bottom_ratio=float(rr), n=len(per[k]))
                      for k, hh, rr in zip(keys, h, r)])


# ---------------------------------------------------------------- main
def judge(obs: dict, mod: dict) -> dict:
    o1, o2 = obs["L1_janfeb"], obs
    lo, hi = o1["beta_T_ci90"]
    betas = {v: mod[v]["L1_janfeb"]["beta_T"] for v in ("VB", "VC", "VS")}
    out = {"separable_by_L1": not all(lo <= b <= hi for b in betas.values())}
    verdicts = {}
    for v in ("VB", "VC", "VS"):
        l1 = lo <= betas[v] <= hi if out["separable_by_L1"] else None
        a, b = o2["L2a_ci90"]
        l2 = a <= mod[v]["L2a_second"] <= b
        top_ok = abs(mod[v]["L3_ratios"]["top"] - obs["L3_ratios"]["top"]) <= 0.10
        ground_ok = abs(mod[v]["L3_ratios"]["low_ground"] - obs["L3_ratios"]["low_ground"]) <= 0.10
        pil_ok = abs(mod[v]["L3_ratios"]["low_pilotis"] - obs["L3_ratios"]["low_pilotis"]) <= 0.10
        hits = [x for x in (l1, l2) if x is not None]
        if len(hits) == 2:
            verdict = "supported" if all(hits) else "partial" if any(hits) else "rejected"
        else:  # L1 not usable: only L2 decides, at most partial
            verdict = "partial" if l2 else "rejected"
        if verdict == "supported" and not top_ok:
            verdict = "partial"
        verdicts[v] = dict(L1_in_ci=l1, L2a_in_ci=bool(l2), top_within_0_10=bool(top_ok),
                           ground_within_0_10=bool(ground_ok), pilotis_within_0_10=bool(pil_ok), verdict=verdict)
    out["variants"] = verdicts
    sup = [v for v, r in verdicts.items() if r["verdict"] == "supported"]
    if len(sup) == 1:
        out["reading"] = f"{sup[0]} explains the extra heat of the lowest units"
    elif len(sup) > 1:
        out["reading"] = f"not separable among {sup}"
    else:
        dist = {v: abs(betas[v] - obs["L1_janfeb"]["beta_T"]) + abs(mod[v]["L2a_second"] - obs["L2a_second"])
                for v in betas}
        out["reading"] = f"no variant supported; closest {min(dist, key=dist.get)}; not a single cause or outside the model"
    return out


def main() -> None:
    t_start = time.time()
    rng = np.random.default_rng(SEED)
    ctx = setup()
    dtab = day_table()
    units_main = ctx.idx[np.isin(ctx.block[ctx.idx], MAIN_BLOCKS)]
    out: dict = {"protocol": "docs/magok-lowfloor-protocol.md", "units_simulated": int(len(ctx.idx)),
                 "sun_mult": SUN_MULT, "grids": GRIDS, "ua_ach_per_theta": ctx.ua_ach}

    # observed
    jf = [FIRST + dt.timedelta(days=i) for i in range((LAST - FIRST).days + 1)]
    mar = [MAR[0] + dt.timedelta(days=i) for i in range((MAR[1] - MAR[0]).days + 1)]
    nov = [NOV[0] + dt.timedelta(days=i) for i in range((NOV[1] - NOV[0]).days + 1)]
    day_sets = {}
    for key, blocks in (("main", MAIN_BLOCKS), ("mg09", ("MG09",))):
        lines = line_table(ctx, ctx.win_obs, np.isin(ctx.block, blocks) & ctx.sims_sel)
        v_jf, v_mar, v_nov = (valid_days(ctx, lines, d) for d in (jf, mar, nov))
        day_sets[key] = {"janfeb": v_jf, "all_seasons": v_jf + v_mar + v_nov}
    obs = {}
    for key, blocks in (("main", MAIN_BLOCKS), ("mg09", ("MG09",))):
        obs[key] = metrics(ctx, ctx.data.daily, ctx.win_obs, blocks, dtab, day_sets[key], rng, N_BOOT)
        obs[key]["valid_days"] = {k: len(v) for k, v in day_sets[key].items()}
    out["observed"] = {k: {kk: vv for kk, vv in v.items() if kk != "R_daily"} for k, v in obs.items()}
    print("observed main", json.dumps(out["observed"]["main"], indent=1, default=float), flush=True)

    # model runs
    runner_a = Runner(ctx, *RUN_A)
    runner_b = Runner(ctx, *RUN_B)
    obs_r = obs["main"]["L3_ratios"]
    out["fits"], out["model"], out["sensitivity_sun_1"] = {}, {}, {}

    for sun, store in ((SUN_MULT, out), (1.0, None)):
        t0 = time.time()
        units0 = ctx.idx if store is not None else units_main
        days, vals = runner_a.run(units0, "V0", 0.0, sun, last=LAST if store is None else None)
        D0 = to_data_days(ctx, units0, days, vals)
        if store is not None:
            db, vb = runner_b.run(ctx.idx, "V0", 0.0, sun)
            D0 = to_data_days(ctx, ctx.idx, db, vb, D0)
        print(f"V0 sun={sun}: {time.time() - t0:.0f}s", flush=True)
        fitted, models = {}, {}
        win0 = window_total(ctx, D0)
        models["V0"] = {k: metrics(ctx, D0, win0, b, dtab, day_sets[k] if store is not None else
                                   {"janfeb": day_sets[k]["janfeb"]})
                        for k, b in (("main", MAIN_BLOCKS), ("mg09", ("MG09",))) if store is not None or k == "main"}
        for v in ("VB", "VC", "VS"):
            th, table, _ = fit_variant(ctx, runner_a, D0, v, sun, obs_r, units_main)
            fitted[v] = dict(theta=th, at_grid_edge=th in (GRIDS[v][0], GRIDS[v][-1]), table=table)
            affected = ctx.idx[(ctx.stack_s[ctx.idx] > 0) if v == "VS" else np.isin(ctx.pos[ctx.idx], LOW)]
            if store is None:
                affected = affected[np.isin(ctx.block[affected], MAIN_BLOCKS)]
                days, vals = runner_a.run(affected, v, th, sun, last=LAST)
                D = to_data_days(ctx, affected, days, vals, D0.copy())
            else:
                days, vals = runner_a.run(affected, v, th, sun)
                D = to_data_days(ctx, affected, days, vals, D0.copy())
                db, vb = runner_b.run(affected, v, th, sun)
                D = to_data_days(ctx, affected, db, vb, D)
            win = window_total(ctx, D)
            models[v] = {k: metrics(ctx, D, win, b, dtab, day_sets[k] if store is not None else
                                    {"janfeb": day_sets[k]["janfeb"]})
                         for k, b in (("main", MAIN_BLOCKS), ("mg09", ("MG09",))) if store is not None or k == "main"}
            print(f"{v} sun={sun} theta={th}: beta_T {models[v]['main']['L1_janfeb']['beta_T']:.4f} "
                  f"L2a {models[v]['main']['L2a_second']:.3f} top {models[v]['main']['L3_ratios']['top']:.3f} "
                  f"[{time.time() - t_start:.0f}s]", flush=True)
        main_models = {v: m["main"] for v, m in models.items()}
        res = dict(fits=fitted, model={v: {k: {kk: vv for kk, vv in m.items() if kk != "R_daily"}
                                           for k, m in mm.items()} for v, mm in models.items()},
                   judgement=judge(obs["main"], main_models))
        if store is not None:
            out["fits"], out["model"], out["judgement"] = res["fits"], res["model"], res["judgement"]
            out["mg09_check"] = {
                v: dict(ground=models[v]["mg09"]["L3_ratios"]["low_ground"],
                        pilotis=models[v]["mg09"]["L3_ratios"]["low_pilotis"],
                        ground_within_0_10=abs(models[v]["mg09"]["L3_ratios"]["low_ground"]
                                               - obs["mg09"]["L3_ratios"]["low_ground"]) <= 0.10,
                        pilotis_within_0_10=abs(models[v]["mg09"]["L3_ratios"]["low_pilotis"]
                                                - obs["mg09"]["L3_ratios"]["low_pilotis"]) <= 0.10,
                        beta_T_sign_same=bool(np.sign(obs["mg09"]["L1_janfeb"]["beta_T"])
                                              == np.sign(obs["main"]["L1_janfeb"]["beta_T"])))
                for v in ("VB", "VC", "VS")}
            plot_data = dict(obs=obs["main"], models=main_models, days=day_sets["main"]["janfeb"], dtab=dtab)
        else:
            out["sensitivity_sun_1"] = res
        print("judgement sun", sun, json.dumps(res["judgement"], indent=1), flush=True)

    out["aux_occupancy"] = occupancy_compare(ctx)
    out["aux_dong_height"] = dong_height_compare(ctx)
    out["seconds"] = round(time.time() - t_start)
    ART.mkdir(exist_ok=True)
    (ART / "magok-lowfloor.json").write_text(json.dumps(out, indent=1, ensure_ascii=False, default=float))
    plot(plot_data)
    print("done", out["seconds"], "s", flush=True)


def plot(pd) -> None:
    import matplotlib

    matplotlib.use("Agg")
    import matplotlib.pyplot as plt

    fig, ax = plt.subplots(1, 2, figsize=(11, 4.2))
    cold = np.array([-pd["dtab"][d][0] for d in pd["days"]])
    ax[0].scatter(cold, pd["obs"]["R_daily"], s=14, color="k", label="observed")
    for v, col in (("V0", "C7"), ("VB", "C0"), ("VC", "C2"), ("VS", "C3")):
        ax[0].plot(cold, pd["models"][v]["R_daily"], ".", ms=5, color=col, label=v)
    ax[0].set_xlabel("daily mean outdoor temperature, negated (degC)")
    ax[0].set_ylabel("lowest unit / mid units, daily")
    ax[0].set_title("L1: weather response of the bottom ratio")
    ax[0].legend(fontsize=8)
    names = ["obs", "V0", "VB", "VC", "VS"]
    vals = [pd["obs"]["L2a_second"]] + [pd["models"][v]["L2a_second"] for v in names[1:]]
    ax[1].bar(range(len(names)), vals, color=["k", "C7", "C0", "C2", "C3"])
    lo, hi = pd["obs"]["L2a_ci90"]
    ax[1].axhspan(lo, hi, color="k", alpha=0.15)
    ax[1].set_xticks(range(len(names)), names)
    ax[1].set_ylim(0.8, max(vals) + 0.1)
    ax[1].set_ylabel("second unit / line mid median")
    ax[1].set_title("L2a: unit just above the lowest")
    fig.tight_layout()
    fig.savefig(ART / "magok-lowfloor.png", dpi=120)


if __name__ == "__main__":
    main()
