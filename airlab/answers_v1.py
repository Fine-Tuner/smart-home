"""Answer cards v1: the questions a resident can ask, computed for one home on the frozen model spec v1.0.

Card rules, wording and evidence labels: docs/answer-cards-v1.md. Engine and ranges: docs/model-spec-v1.md.

uv run python -m airlab.answers_v1   # example homes -> artifacts/answer-cards-v1.json, artifacts/answer-cards-v1.md
"""

from __future__ import annotations

import datetime as dt
import json
from dataclasses import replace

import numpy as np

from airlab import apt_rc as rc
from airlab import spec_v1 as s

N = 40
SEASON_DAYS = (s.SEASON[1] - s.SEASON[0]).days + 1
VENT_REGULAR = 8 / 24  # "8 hours or more a day"
# Magok measurement (docs/magok-occupancy-results.md): 2014 complexes, 411 units, 1,574 absent days; MG09 replicates
AWAY_DAY = dict(median=-0.52, p5=-0.59, p95=-0.44)
AWAY_NEXT_DAY = -0.09
LABEL = {"measured": "실측", "model": "모델 추정(미검증)", "model+measured": "모델 추정, 실측과 방향 같음"}


def _pct(x: np.ndarray, keep: np.ndarray) -> dict:
    x = x[keep]
    if x.size == 0:
        return dict(median=float("nan"), p5=float("nan"), p95=float("nan"))
    p5, p50, p95 = np.percentile(x, [5, 50, 95])
    return dict(median=float(p50), p5=float(p5), p95=float(p95))


def _season_hours(w: rc.Weather) -> np.ndarray:
    return np.array([s.SEASON[0] <= (t - dt.timedelta(minutes=1)).date() <= s.SEASON[1] for t in w.time])


def compute(home: s.Home, hh: s.Household = s.Household(), n: int = N, seed: int = s.SEED,
            w: rc.Weather | None = None) -> dict:
    old = s.apply_constants()
    try:
        return _compute(home, hh, n, seed, w or s.weather())
    finally:
        for k, v in old.items():
            setattr(rc, k, v)


def _compute(home, hh, n, seed, w) -> dict:
    rng = np.random.default_rng(seed)
    env = rc.envelope_for(home.area)
    bld = [s.draw_building(rng, home) for _ in range(n)]
    user = [s.draw_household(rng, hh, home.area) for _ in range(n)]
    nbh = [s.draw_household(rng, s.Household(), home.area) for _ in range(n)]
    vacant = rng.random(n) < s.DEFAULT["neighbour_vacant_p"]
    vacant_t = rng.uniform(*s.DEFAULT["vacant_t"], n)
    r = s.era_ranges(home.year)
    win_new = [_u2(rng, r["u_win_replaced"]) for _ in range(n)]

    mid = replace(home, position="mid", end_unit=False)
    pn = s.params_for(mid, list(zip(bld, nbh)))
    tset_n = np.array([s.setpoint_series(w.time, h["t_set"], h["mode"]) for h in nbh])
    nb_air, nb_heat = rc.neighbour_series(env, pn, w, t_set_h=tset_n)
    nb_air[vacant], nb_heat[vacant] = vacant_t[vacant, None, None], vacant_t[vacant, None, None]

    def window(b, u):
        b = dict(b, u_win_dir=u)
        if not home.extended:  # inner sash of an unextended balcony replaced as well (approximation)
            b["u_win_ind"] = min(b["u_win_ind"], u)
        return b

    v11 = home.window_state != "v1"  # model-spec-v1.1 §10: the card runs to "full" from the household's own state

    def full(b):
        return window(dict(b, u_win_ind=b["u_win_ind0"]), b["u_win_new"])

    def original(b):
        return dict(b, u_win_dir=b["u_win_dir0"], u_win_ind=b["u_win_ind0"])

    variants = {
        "base": lambda b, h, i: (b, h),
        "minus1": lambda b, h, i: (b, {**h, "t_set": h["t_set"] - 1.0}),
        "day_off": lambda b, h, i: (b, {**h, "mode": "weekday_day_off"}),
        "day_setback": lambda b, h, i: (b, {**h, "mode": "weekday_day_setback"}),
        "close_room": lambda b, h, i: (b, {**h, "closed": min(h["closed"] + 1, 2)}),
        "vent_off": lambda b, h, i: (b, {**h, "vent": 0.0}),
        "vent_regular": lambda b, h, i: (b, {**h, "vent": VENT_REGULAR}),
        "window": (lambda b, h, i: (full(b), h)) if v11 else (lambda b, h, i: (window(b, win_new[i]), h)),
    }
    if v11 and home.window_state == "unknown":  # the card's premise is "창이 원래 창일 때": start from original
        variants["window_from"] = lambda b, h, i: (original(b), h)
    rows, tsets = [], []
    for f in variants.values():
        for i, (b, h) in enumerate(zip(bld, user)):
            b2, h2 = f(b, h, i)
            rows.append((b2, h2))
            tsets.append(s.setpoint_series(w.time, h2["t_set"], h2["mode"]))
    p = s.params_for(home, rows)
    k = len(variants)
    tsets = np.array(tsets)
    res = rc.simulate(env, home.position, p, w, t_set_h=tsets, nb_air=np.tile(nb_air, (k, 1, 1)),
                      nb_heated=np.tile(nb_heat, (k, 1, 1)), record_zones=True)
    tot = dict(zip(variants, s.season_kwh_m2(res).reshape(k, n)))
    hours = _season_hours(w)
    zone_t = res.zone_air_h[:, hours].mean(1).reshape(k, n, s.NZ)  # season mean air temperature per room
    zt = dict(zip(variants, zone_t))
    # whole building lowers 1 K (neighbours mirror this unit)
    pb = s.params_for(home, rows[:2 * n])
    every = s.season_kwh_m2(rc.simulate(env, home.position, pb, w, t_set_h=tsets[:2 * n])).reshape(2, n)
    # same home and household at the other positions of the line
    pos_tot = {}
    for pos in ("mid", "top", "low_ground"):
        if pos == home.position:
            pos_tot[pos] = tot["base"]
            continue
        hp = replace(home, position=pos)
        pp = s.params_for(hp, rows[:n])
        rr = rc.simulate(env, pos, pp, w, t_set_h=tsets[:n], nb_air=nb_air, nb_heated=nb_heat)
        pos_tot[pos] = s.season_kwh_m2(rr)

    base = tot["base"]
    keep = base >= s.MIN_BASE
    ch = {v: tot[v] / np.where(keep, base, np.nan) - 1 for v in variants}
    out = dict(home=home.__dict__, household=hh.__dict__, n=n, season_days=SEASON_DAYS,
               base_kwh_m2=s.summary(base), n_low_base=int((~keep).sum()))
    cards = {}

    # 1. away for a day or more: measured, not modelled
    daily = np.median(base) / SEASON_DAYS
    cards["away_days"] = dict(evidence=LABEL["measured"], effect=AWAY_DAY, next_day=AWAY_NEXT_DAY,
                              kwh_m2_saved_per_day=-AWAY_DAY["median"] * daily)

    # 2. weekday daytime off / setback
    cards["day_away"] = dict(evidence=LABEL["model+measured"], off=_pct(ch["day_off"], keep),
                             setback=_pct(ch["day_setback"], keep),
                             already=sum(h["mode"] != "continuous" for h in user) / n)

    # 3. setpoint -1 K, alone and whole building
    every_ch = every[1] / every[0] - 1
    cards["setpoint"] = dict(evidence=LABEL["model"], alone=_pct(ch["minus1"], keep),
                             building=_pct(every_ch, np.ones(n, bool)),
                             living_room_t=s.summary(zt["base"][:, 0]),
                             living_room_t_after=s.summary(zt["minus1"][:, 0]))

    # 4. close one more unused room
    rows_change = np.array([min(h["closed"] + 1, 2) != h["closed"] for h in user])
    z_closed = np.array([s.ZONE_CLOSE_ORDER[min(h["closed"], 1)] for h in user])
    t_closed = zt["close_room"][np.arange(n), z_closed]
    t_living = zt["close_room"][:, 0]
    cards["close_room"] = dict(evidence=LABEL["model"] + ", 닫은 방 누설은 가정(D)",
                               effect=_pct(ch["close_room"], keep & rows_change),
                               closed_room_t=s.summary(t_closed[rows_change]) if rows_change.any() else None,
                               gap_to_living=s.summary((t_living - t_closed)[rows_change]) if rows_change.any() else None,
                               applicable=bool(rows_change.any()))

    # 5. ventilation habit: regular (8 h+) vs off
    if r["mech_installed"]:
        v = tot["vent_off"] / np.where(tot["vent_regular"] >= s.MIN_BASE, tot["vent_regular"], np.nan) - 1
        cards["ventilation"] = dict(evidence=LABEL["model"], applicable=True,
                                    regular_vs_off=_pct(v, np.isfinite(v)), current_vs_off=_pct(ch["vent_off"], keep))
    else:
        cards["ventilation"] = dict(applicable=False, reason="2006년 이전 승인 단지라 세대 환기장치 의무가 없었다")

    # 6. windows
    if v11:  # model-spec-v1.1 §10.2: from the household's state ("모름" -> original, the card's premise) to "full"
        r_era = s.era_ranges(home.year)
        start = home.window_state
        open_ = start in ("original", "unknown") or (start == "balcony" and not home.extended)
        if r_era["u_win_replaced"] != r_era["u_win_dir"] and open_:
            frm = tot.get("window_from", base)
            eff = tot["window"] / np.where(keep, frm, np.nan) - 1
            cards["windows"] = dict(evidence=LABEL["model"] + (", 비확장은 근사" if not home.extended else ""),
                                    applicable=True, effect=_pct(eff, keep), start=start)
        else:
            cards["windows"] = dict(applicable=False, reason="이미 전부 교체했거나, 원래 창이 교체 창과 성능 차이가 작다")
    elif np.median([b["u_win_dir"] for b in bld]) > np.median(win_new) + 0.2 and not home.window_replaced:
        cards["windows"] = dict(evidence=LABEL["model"] + (", 비확장은 근사" if not home.extended else ""),
                                applicable=True, effect=_pct(ch["window"], keep))
    else:
        cards["windows"] = dict(applicable=False, reason="이미 교체했거나, 원래 창이 교체 창과 성능 차이가 작다")

    # 7. compare with the other positions of the same building
    ok_mid = pos_tot["mid"] >= s.MIN_BASE
    rel = {pos: _pct(pos_tot[pos] / np.where(ok_mid, pos_tot["mid"], np.nan), ok_mid) for pos in pos_tot}
    cards["compare"] = dict(evidence="층 위치 효과는 마곡에서 최상층 맞음, 1층은 모델이 낮게 냄",
                            vs_mid=rel, base_kwh_m2=s.summary(base))

    # 8. ranking of seasonal actions by median saving
    actions = {"설정온도 1도 낮추기": cards["setpoint"]["alone"]["median"],
               "평일 낮 끄기": cards["day_away"]["off"]["median"]}
    if cards["close_room"]["applicable"]:
        actions["안 쓰는 방 하나 더 잠그기"] = cards["close_room"]["effect"]["median"]
    if cards["ventilation"]["applicable"]:
        actions["환기장치 끄기(지금 습관 대비)"] = cards["ventilation"]["current_vs_off"]["median"]
    if cards["windows"]["applicable"]:
        actions["창 교체"] = cards["windows"]["effect"]["median"]
    cards["ranking"] = dict(evidence="각 카드의 중앙값", order=sorted(
        ((a, v) for a, v in actions.items() if np.isfinite(v)), key=lambda x: x[1]))
    out["cards"] = cards
    return out


def _u2(rng, r):
    return float(rng.uniform(*r))


# ---------------------------------------------------------------- wording (docs/answer-cards-v1.md)
def _n(v: float) -> str:
    return f"{round(v) + 0:.0f}"


def _r(x, scale=100, unit="%"):
    return f"{_n(-x['median'] * scale)}{unit}(범위 {_n(-x['p95'] * scale)}–{_n(-x['p5'] * scale)}{unit})"


def render(out: dict) -> str:
    c = out["cards"]
    h = out["home"]
    pos = {"mid": "중간층", "top": "최상층", "low_ground": "1층(아래 주차장·창고)", "low_pilotis": "1층(필로티 위)"}
    lines = [f"### {h['area']:.0f}㎡, {h['year']}년 승인 기준, {pos[h['position']]}"
             f"{', 발코니 확장' if h['extended'] else ', 발코니 비확장'}", ""]
    a = c["away_days"]
    lines.append(f"- **며칠 비울 때 끄기** [{a['evidence']}] 끈 날은 난방이 약 {-a['effect']['median'] * 100:.0f}%"
                 f"({-a['effect']['p95'] * 100:.0f}–{-a['effect']['p5'] * 100:.0f}%) 줄어요. 돌아온 날 더 쓰는 양은 "
                 f"거의 없어요.")
    d = c["day_away"]
    lines.append(f"- **평일 낮(9–18시) 외출 때** [{d['evidence']}] 끄면 겨울 난방이 {_r(d['off'])} 줄어요. "
                 f"2–3도만 낮추면 {_r(d['setback'])}. 바닥에 열이 남아 있어서 효과가 작아요.")
    sp = c["setpoint"]
    lines.append(f"- **설정온도 1도 낮추기** [{sp['evidence']}] 우리 집만 낮추면 {_r(sp['alone'])}, 건물 전체가 낮추면 "
                 f"{_r(sp['building'])}. 차이는 위아래 이웃에게서 더 들어오는 열이에요.")
    cr = c["close_room"]
    if cr["applicable"]:
        gap = cr["gap_to_living"]["median"]
        gap_txt = "거실과 거의 차이가 없어요(이웃·옆방 열이 들어와서)" if gap < 0.75 else f"거실보다 {gap:.0f}℃쯤 낮아져요"
        lines.append(f"- **안 쓰는 방 하나 더 잠그기** [{cr['evidence']}] {_r(cr['effect'])} 줄어요. 그 방은 겨울 평균 "
                     f"약 {cr['closed_room_t']['median']:.0f}℃로, {gap_txt}.")
    v = c["ventilation"]
    if v["applicable"]:
        lines.append(f"- **환기장치** [{v['evidence']}] 하루 8시간 넘게 켜는 집이 끄면 {_r(v['regular_vs_off'])} 줄어요. "
                     f"공기질 이득은 계산에 없어요.")
    else:
        lines.append(f"- **환기장치** 해당 없음: {v['reason']}.")
    wd = c["windows"]
    if wd["applicable"]:
        lines.append(f"- **창(샷시) 교체** [{wd['evidence']}] {_r(wd['effect'])} 줄어요. 비용 회수 기간은 요금 환산이 "
                     f"없어 아직 못 내요.")
    cm = c["compare"]["vs_mid"]
    lines.append(f"- **같은 동 다른 층과 비교** [{c['compare']['evidence']}] 같은 생활이면 최상층은 중간층의 "
                 f"{cm['top']['median']:.1f}배, 1층은 {cm['low_ground']['median']:.1f}배를 써요.")
    order = ", ".join(f"{a} {-x * 100:.0f}%" for a, x in c["ranking"]["order"])
    lines.append(f"- **이 집에서 효과 큰 순서** {order}. 며칠 비울 때 끄기는 비우는 날마다 그날 난방의 절반이에요.")
    # no total kWh/m2 line: out of range in the Magok check, so v1 says % only (docs/model-spec-v1.md §6)
    return "\n".join(lines)


EXAMPLES = [
    (s.Home(84.0, 2009, "mid"), s.Household()),
    (s.Home(59.0, 1990, "top", extended=False), s.Household(people=2, comfort="warm")),
    (s.Home(84.0, 2020, "low_ground"), s.Household(people=4, vent_use=VENT_REGULAR, closed_rooms=0)),
]


def main() -> None:
    w = s.weather()
    outs = [compute(h, hh, w=w) for h, hh in EXAMPLES]
    s.ART.mkdir(exist_ok=True)
    (s.ART / "answer-cards-v1.json").write_text(json.dumps(outs, indent=1, ensure_ascii=False, default=float))
    md = "\n\n".join(render(o) for o in outs)
    (s.ART / "answer-cards-v1.md").write_text(md + "\n")
    print(md)


if __name__ == "__main__":
    main()
