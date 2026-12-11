"""Seoul district-heated complexes: K-apt monthly heat (Jan-Feb 2025) vs spec v1.

Rules: docs/seoul-dh-protocol.md. No fitting: spec v1 ranges, constants and default households as they are; the
complex composition (era, plans, floor positions, end-unit share) is set from K-apt and the building registry.
The model is computed and saved first, then the observed side.

    uv run python -m airlab.seoul_dh model            # -> artifacts/seoul-dh-model.json
    uv run python -m airlab.seoul_dh observed         # -> artifacts/seoul-dh.json (needs the model file)
    uv run python -m airlab.seoul_dh model --draws 2  # smoke run, writes nothing
"""

from __future__ import annotations

import argparse
import csv
import datetime as dt
import json
import time
from collections import Counter, defaultdict
from concurrent.futures import ProcessPoolExecutor
from dataclasses import replace
from pathlib import Path

import numpy as np

from airlab import apt_rc as rc
from airlab import spec_v1 as sv

ROOT = Path(__file__).resolve().parents[1]
RAW = ROOT / "data" / "seoul_apt" / "raw"
ART = ROOT / "artifacts"
ENERGY = RAW / "kapt_energy_monthly.jsonl"
TITLES = RAW / "dh_registry_titles.jsonl"
KAPT_CSV = RAW / "seoul_openaptinfo_OA-15818.csv"

SEED = 0
N_DRAWS = sv.N_DRAWS
N_HH = 30  # default households averaged per (draw, unit type)
CHUNK = 10  # draws per simulation call (memory)
JAN1, FEB28 = dt.date(2025, 1, 1), dt.date(2025, 2, 28)
MONTHS = ("202410", "202411", "202412", "202501", "202502", "202503", "202504")
GCAL_WON = 123_600.0  # KDHC residential 112.32 won/Mcal (2024.7-) + 10% VAT, per Gcal
UNIT_KWH = {"G": (1163.0, 1000.0), "M": (1.163, 1.0)}  # (main, sensitivity): Gcal|MWh, Mcal|kWh
R_BAND = (0.75, 1.5)
MIN_MONTHS = 4
HHLD_TOL = 0.02
FIRST_APPROVAL = dt.date(1987, 7, 1)
MAGOK = ("A15721009", "A15721011", "A15721008", "A10024426", "A15721010")
ERA_START = ((dt.date(2018, 9, 1), 2020), (dt.date(2016, 7, 1), 2017), (dt.date(2013, 9, 1), 2015),
             (dt.date(2011, 2, 1), 2012), (dt.date(2008, 8, 1), 2009), (dt.date(2001, 1, 1), 2003),
             (FIRST_APPROVAL, 1990))
GROUPS = {"1990": (1990,), "2003": (2003,), "2009-12": (2009, 2012), "2015+": (2015, 2017, 2020)}
NEW = ("2009-12", "2015+")
MIN_GROUP = 10
END_SHARE = {"계단식": 0.5, "복도식": 0.25, "혼합식": 0.375}
END_OTHER = 0.375
BANDS = (  # (K-apt household-count column, plan, area weight)
    ("k-전용면적별세대현황(60㎡이하)", 59.0, 59.0), ("k-전용면적별세대현황(60㎡~85㎡이하)", 84.0, 84.0),
    ("k-85㎡~135㎡이하", 84.0, 110.0), ("k-135㎡초과", 84.0, 150.0))
POSITIONS = ("mid", "top", "low_ground")
PLANS = (59.0, 84.0)
VACANT = sv.DEFAULT["neighbour_vacant_p"]
N_BOOT = 2000


# ---------------------------------------------------------------- inputs
def era_of(d: dt.date) -> int | None:
    for start, key in ERA_START:
        if d >= start:
            return key
    return None


def group_of(era: int | None) -> str | None:
    return next((g for g, keys in GROUPS.items() if era in keys), None)


def _date(s: str | None) -> dt.date | None:
    s = (s or "").strip()
    if len(s) == 8 and s.isdigit():
        try:
            return dt.date(int(s[:4]), int(s[4:6]), int(s[6:]))
        except ValueError:
            return None
    return None


def load_kapt() -> dict[str, dict]:
    with KAPT_CSV.open(encoding="cp949") as fh:
        return {r["k-아파트코드"]: r for r in csv.DictReader(fh)}


def load_energy() -> dict[str, dict[str, dict]]:
    out: dict[str, dict[str, dict]] = defaultdict(dict)
    for line in ENERGY.read_text(encoding="utf-8").splitlines():
        r = json.loads(line)
        out[r["kaptCode"]][r["reqDate"]] = r["response"]["body"].get("item") or {}
    return out


def load_titles() -> dict[str, dict]:
    if not TITLES.exists():
        return {}
    return {r["kaptCode"]: r for r in map(json.loads, TITLES.read_text(encoding="utf-8").splitlines())}


def unit_of(months: dict[str, dict]) -> dict:
    """Protocol §단위 판정: heat (won) = a + s * hheat over months with hheat > 0; r = s / GCAL_WON."""
    pts = [(float(m.get("hheat") or 0), float(m.get("heat") or 0)) for ym, m in months.items() if ym in MONTHS]
    pts = [(q, w) for q, w in pts if q > 0]
    if len(pts) < MIN_MONTHS:
        return dict(unit=None, why=f"{len(pts)} months")
    q, w = np.array(pts).T
    s = float(np.polyfit(q, w, 1)[0])
    r = s / GCAL_WON
    if R_BAND[0] <= r <= R_BAND[1]:
        return dict(unit="G", r=r, n=len(pts))
    if R_BAND[0] <= r * 1000 <= R_BAND[1]:
        return dict(unit="M", r=r, n=len(pts))
    return dict(unit=None, r=r, n=len(pts), why="r out of band")


def composition(kapt: dict, title: dict) -> dict:
    """Area weights over (plan, position, end) and the era of one complex (protocol §모델 예측)."""
    rows = [t for t in title.get("title", []) if int(t.get("hhldCnt") or 0) > 0]
    pms = [d for d in (_date(t.get("pmsDay")) for t in rows) if d]
    approval = Counter(pms).most_common(1)[0][0] if pms else None
    hh = sum(int(t["hhldCnt"]) for t in rows)
    pos = Counter()
    for t in rows:
        n, h = int(t.get("grndFlrCnt") or 0), int(t["hhldCnt"])
        if n >= 3:
            pos["top"] += h / n
            pos["low_ground"] += h / n
            pos["mid"] += h * (n - 2) / n
        elif n > 0:
            pos["low_ground"] += h
    tot = sum(pos.values())
    pos = {k: v / tot for k, v in pos.items()} if tot else {}
    plan = Counter()
    for col, p, a in BANDS:
        plan[p] += float(kapt.get(col) or 0) * a
    ptot = sum(plan.values())
    plan = {k: v / ptot for k, v in plan.items()} if ptot else {}
    end = END_SHARE.get((kapt.get("k-복도유형") or "").strip(), END_OTHER)
    w = {}
    for p, wp in plan.items():
        for q, wq in pos.items():
            for e, we in ((True, end), (False, 1 - end)):
                if wp * wq * we > 0:
                    w[(p, q, e)] = wp * wq * we
    floors = max((int(t.get("grndFlrCnt") or 0) for t in rows), default=0)
    return dict(approval=approval.isoformat() if approval else None, era=era_of(approval) if approval else None,
                hhld_title=hh, weights=w, end_share=end, floors=floors,
                hall=(kapt.get("k-복도유형") or "").strip(), large_share=_large_share(kapt))


def _large_share(kapt: dict) -> float:
    n = [float(kapt.get(col) or 0) for col, _, _ in BANDS]
    return (n[2] + n[3]) / sum(n) if sum(n) else 0.0


def complexes() -> list[dict]:
    """Every target complex with its inputs and the inclusion checks (protocol §대상)."""
    kapt, energy, titles = load_kapt(), load_energy(), load_titles()
    out = []
    for code, months in energy.items():
        k = kapt.get(code)
        if k is None or k["k-단지분류(아파트,주상복합등등)"] != "아파트":
            continue
        heat = k["k-난방방식"].strip()
        jan, feb = (float(months.get(m, {}).get("hheat") or 0) for m in ("202501", "202502"))
        n_pos = sum(1 for m in MONTHS if float(months.get(m, {}).get("hheat") or 0) > 0)
        u = unit_of(months)
        t = titles.get(code, {})
        comp = composition(k, t) if "title" in t else None
        lot = t.get("lot") or {}
        priv = float(k.get("k-주거전용면적") or 0)
        c = dict(code=code, name=k["k-아파트명"], heat=heat, magok=code in MAGOK, priv_m2=priv,
                 jan_feb=jan + feb, months_pos=n_pos, unit=u, comp=comp,
                 lot_same=bool(lot.get("same")) if lot else False)
        why = []
        if not (jan > 0 and feb > 0 and n_pos >= MIN_MONTHS):
            why.append("months")
        if u["unit"] is None:
            why.append("unit")
        if comp is None or not lot.get("same"):
            why.append("registry")
        elif comp["era"] is None:
            why.append("pre-1987" if comp["approval"] else "no approval date")
        if comp is not None and not comp["weights"]:  # no K-apt area-band counts: no plan to model (1 complex)
            why.append("no area bands")
        if priv <= 0:
            why.append("area")
        c["excluded"] = why
        if u["unit"] and priv > 0 and jan > 0 and feb > 0:
            main, sens = UNIT_KWH[u["unit"]]
            c["q"], c["q_sens"] = (jan + feb) * main / priv, (jan + feb) * sens / priv
        out.append(c)
    return out


# ---------------------------------------------------------------- model
_W: dict = {}


def _init() -> None:
    sv.apply_constants()
    _W["w"] = sv.weather(180.0)


def _buildings(era: int, window_replaced: bool, n_draws: int) -> list[dict]:
    """One envelope set per draw, shared by every unit type and complex of the era."""
    ref = sv.Home(84.0, era, "mid", extended=era >= 2009, window_replaced=window_replaced)
    return [sv.draw_building(np.random.default_rng([SEED, era, int(window_replaced), i]), ref)
            for i in range(n_draws)]


def type_job(job) -> tuple:
    """Mean Jan 1 - Feb 28 kWh/m2 over N_HH default households, per draw, for one unit type and draw chunk."""
    era, plan, pos, end, wr, d0, d1, n_draws = job
    t0 = time.time()
    w = _W["w"]
    home = sv.Home(plan, era, pos, extended=era >= 2009, end_unit=end, window_replaced=wr)
    env = sv.envelope(home)
    blds = _buildings(era, wr, n_draws)[d0:d1]
    rng = np.random.default_rng([SEED, era, int(plan), POSITIONS.index(pos), int(end), int(wr), d0])
    n = len(blds) * N_HH
    bld = [b for b in blds for _ in range(N_HH)]
    user = [sv.draw_household(rng, sv.Household(), plan) for _ in range(n)]
    nbh = [sv.draw_household(rng, sv.Household(), plan) for _ in range(n)]
    vacant = rng.random(n) < VACANT
    vacant_t = rng.uniform(*sv.DEFAULT["vacant_t"], n)
    pn = sv.params_for(replace(home, position="mid", end_unit=False), list(zip(bld, nbh)))
    tn = np.array([sv.setpoint_series(w.time, h["t_set"], h["mode"]) for h in nbh])
    nb_air, nb_heat = rc.neighbour_series(env, pn, w, t_set_h=tn)
    nb_air[vacant], nb_heat[vacant] = vacant_t[vacant, None, None], vacant_t[vacant, None, None]
    p = sv.params_for(home, list(zip(bld, user)))
    tu = np.array([sv.setpoint_series(w.time, h["t_set"], h["mode"]) for h in user])
    res = rc.simulate(env, home.position, p, w, t_set_h=tu, nb_air=nb_air, nb_heated=nb_heat)
    a0, a1 = res.days.index(JAN1), res.days.index(FEB28)
    v = res.heat_kwh_m2[:, a0:a1 + 1].sum(1).reshape(len(blds), N_HH).mean(1)
    return (era, plan, pos, end, wr), d0, v.tolist(), time.time() - t0


def model(n_draws: int = N_DRAWS, workers: int = 5) -> dict:
    eras = sorted({k for keys in GROUPS.values() for k in keys})
    kinds = [(e, False) for e in eras] + [(e, True) for e in (1990, 2003)]  # R3: windows replaced
    jobs = [(e, p, q, end, wr, d0, min(d0 + CHUNK, n_draws), n_draws)
            for e, wr in kinds for p in PLANS for q in POSITIONS for end in (False, True)
            for d0 in range(0, n_draws, CHUNK)]
    vals: dict[tuple, np.ndarray] = {}
    with ProcessPoolExecutor(workers, initializer=_init) as ex:
        for key, d0, v, sec in ex.map(type_job, jobs):
            arr = vals.setdefault(key, np.full(n_draws, np.nan))
            arr[d0:d0 + len(v)] = v
            print(f"{key} draws {d0}-{d0 + len(v) - 1}: median {np.median(v):.1f} ({sec:.0f}s)", flush=True)
    return {"|".join(map(str, k)): v.tolist() for k, v in vals.items()}


def complex_model(comp: dict, types: dict[str, list[float]], window_replaced: bool = False) -> np.ndarray:
    """m(c, i): area-weighted type means x (1 - vacancy), per draw."""
    out = 0.0
    for (p, q, e), w in comp["weights"].items():
        out = out + w * np.array(types[f"{comp['era']}|{p}|{q}|{e}|{window_replaced}"])
    return (1 - VACANT) * out


# ---------------------------------------------------------------- metrics
def judged(cs: list[dict]) -> list[dict]:
    return [c for c in cs if not c["excluded"] and not c["magok"] and c["heat"] == "지역난방"]


def boot_ratio(a: np.ndarray, b: np.ndarray, rng) -> tuple[float, float, float]:
    est = float(np.median(a) / np.median(b))
    bs = [np.median(rng.choice(a, len(a))) / np.median(rng.choice(b, len(b))) for _ in range(N_BOOT)]
    lo, hi = np.percentile(bs, [5, 95])
    return est, float(lo), float(hi)


def overlap(lo: float, hi: float, mlo: float, mhi: float) -> str:
    if hi < mlo:
        return "모델 높음"
    if lo > mhi:
        return "모델 낮음"
    return "포함"


def metrics(cs: list[dict], types: dict[str, list[float]], window_replaced_old: bool = False) -> dict:
    rng = np.random.default_rng(SEED + 1)
    J = judged(cs)
    by = defaultdict(list)
    for c in J:
        by[group_of(c["comp"]["era"])].append(c)

    def mvals(group):
        wr = window_replaced_old and group in ("1990", "2003")
        return np.array([complex_model(c["comp"], types, wr) for c in by[group]])  # (complex, draw)

    out = {"n": {g: len(by[g]) for g in GROUPS}, "D1": {}, "D2": {}}
    for g in GROUPS:
        if not by[g]:
            continue
        q = np.array([c["q"] for c in by[g]])
        qs = np.array([c["q_sens"] for c in by[g]])
        lo, hi = sorted((float(np.median(q)), float(np.median(qs))))
        m = np.median(mvals(g), axis=0)
        mlo, mhi = np.percentile(m, [5, 95])
        out["D1"][g] = dict(obs=[lo, hi], model=[float(mlo), float(np.median(m)), float(mhi)],
                            ratio_model_obs=float(np.median(m) / hi), side=overlap(lo, hi, mlo, mhi),
                            judged=len(by[g]) >= MIN_GROUP)
    new = [c for g in NEW for c in by[g]]
    if new:
        qn = np.array([c["q"] for c in new])
        mn = np.median(np.vstack([mvals(g) for g in NEW if by[g]]), axis=0)
        for name, g in (("D2a", "1990"), ("D2b", "2003")):
            if not by[g]:
                continue
            est, lo, hi = boot_ratio(np.array([c["q"] for c in by[g]]), qn, rng)
            mr = np.median(mvals(g), axis=0) / mn
            mlo, mhi = np.percentile(mr, [5, 95])
            out["D2"][name] = dict(obs=[est, lo, hi], model=[float(mlo), float(np.median(mr)), float(mhi)],
                                   side=overlap(lo, hi, mlo, mhi), judged=len(by[g]) >= MIN_GROUP and len(new) >= MIN_GROUP)
    return out


def reports(cs: list[dict], types: dict[str, list[float]]) -> dict:
    rng = np.random.default_rng(SEED + 2)
    J = judged(cs)
    r: dict = {}
    # R1 corridor vs stair within the 1990 group
    g90 = [c for c in J if group_of(c["comp"]["era"]) == "1990"]
    a = [c for c in g90 if c["comp"]["hall"] == "복도식"]
    b = [c for c in g90 if c["comp"]["hall"] == "계단식"]
    if len(a) >= 3 and len(b) >= 3:
        est, lo, hi = boot_ratio(np.array([c["q"] for c in a]), np.array([c["q"] for c in b]), rng)
        mr = (np.median([complex_model(c["comp"], types) for c in a], axis=0)
              / np.median([complex_model(c["comp"], types) for c in b], axis=0))
        r["R1_corridor_over_stair_1990"] = dict(n=[len(a), len(b)], obs=[est, lo, hi],
                                                model=np.percentile(mr, [5, 50, 95]).tolist())
    # R2 low-rise vs high-rise within each group
    r["R2_floors_le10_over_ge15"] = {}
    for g in GROUPS:
        cg = [c for c in J if group_of(c["comp"]["era"]) == g]
        lo_ = [c for c in cg if c["comp"]["floors"] <= 10]
        hi_ = [c for c in cg if c["comp"]["floors"] >= 15]
        if len(lo_) >= 3 and len(hi_) >= 3:
            est, l, h = boot_ratio(np.array([c["q"] for c in lo_]), np.array([c["q"] for c in hi_]), rng)
            mr = (np.median([complex_model(c["comp"], types) for c in lo_], axis=0)
                  / np.median([complex_model(c["comp"], types) for c in hi_], axis=0))
            r["R2_floors_le10_over_ge15"][g] = dict(n=[len(lo_), len(hi_)], obs=[est, l, h],
                                                    model=np.percentile(mr, [5, 50, 95]).tolist())
    # R3 windows replaced in the old groups
    r["R3_windows_replaced"] = metrics(cs, types, window_replaced_old=True)
    # R4 Magok anchor
    r["R4_magok"] = {}
    for c in cs:
        if c["magok"] and c.get("q") is not None and c["comp"] and c["comp"]["era"]:
            m = complex_model(c["comp"], types)
            r["R4_magok"][c["name"]] = dict(obs=sorted([c["q"], c["q_sens"]]), unit=c["unit"],
                                            model=np.percentile(m, [5, 50, 95]).tolist(), era=c["comp"]["era"])
    # R5 central heating and pre-1987 complexes: observed only
    def dist(sel):
        q = np.array([c["q"] for c in sel if c.get("q") is not None])
        return dict(n=len(q), p25_50_75=np.percentile(q, [25, 50, 75]).tolist()) if len(q) else dict(n=0)
    r["R5_central"] = dist([c for c in cs if c["heat"] == "중앙난방" and c["excluded"] in ([], ["pre-1987"])])
    r["R5_pre1987"] = dist([c for c in cs if c["heat"] == "지역난방" and c["excluded"] == ["pre-1987"]])
    # R6 collection and exclusions
    r["R6"] = dict(
        fetched=Counter(c["heat"] for c in cs),
        reporting=Counter(c["heat"] for c in cs if c["months_pos"] > 0),
        exclusions=Counter(w for c in cs if c["heat"] == "지역난방" for w in c["excluded"]),
        unit=Counter(c["unit"]["unit"] or "none" for c in cs if c["months_pos"] > 0),
        r_quantiles=np.percentile([c["unit"]["r"] for c in cs if "r" in c["unit"]], [5, 25, 50, 75, 95]).tolist()
        if any("r" in c["unit"] for c in cs) else [],
        judged_by_group=Counter(group_of(c["comp"]["era"]) for c in J),
        reporting_by_group=Counter(group_of(c["comp"]["era"]) for c in cs
                                   if c["heat"] == "지역난방" and c["comp"] and c["months_pos"] > 0),
        large_share_median=float(np.median([c["comp"]["large_share"] for c in J])) if J else None)
    return r


# ---------------------------------------------------------------- main
def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("what", choices=("model", "observed"))
    ap.add_argument("--draws", type=int, default=N_DRAWS)
    ap.add_argument("--workers", type=int, default=5)
    args = ap.parse_args()
    ART.mkdir(exist_ok=True)
    if args.what == "model":
        types = model(args.draws, args.workers)
        if args.draws < N_DRAWS:
            return
        (ART / "seoul-dh-model.json").write_text(json.dumps(
            {"protocol": "docs/seoul-dh-protocol.md", "spec": "docs/model-spec-v1.md", "n_draws": args.draws,
             "n_households": N_HH, "window": [JAN1.isoformat(), FEB28.isoformat()], "types": types}, indent=1))
        return
    mfile = ART / "seoul-dh-model.json"
    if not mfile.exists():
        raise SystemExit("run the model first (protocol: model before observed)")
    types = json.loads(mfile.read_text())["types"]
    cs = complexes()
    out = {"protocol": "docs/seoul-dh-protocol.md", "model_file": mfile.name, "metrics": metrics(cs, types),
           "reports": reports(cs, types),
           "complexes": [{k: v for k, v in c.items() if k != "comp"} | {"comp": c["comp"] and {
               k: v for k, v in c["comp"].items() if k != "weights"}} for c in cs]}
    (ART / "seoul-dh.json").write_text(json.dumps(out, indent=1, ensure_ascii=False, default=float))
    m = out["metrics"]
    print("n", m["n"])
    for k, v in {**m["D1"], **m["D2"]}.items():
        print(k, v)


if __name__ == "__main__":
    main()
