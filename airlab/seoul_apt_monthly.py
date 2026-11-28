"""Monthly gas use of Seoul individual-heating apartments vs. weather and building attributes.

Follows docs/seoul-apt-monthly-protocol.md (fixed before fetching the gas data).

    uv run python -m scripts.fetch_seoul_apt_monthly
    uv run python -m airlab.seoul_apt_monthly
"""

from __future__ import annotations

import json
import math
import re
from collections import defaultdict
from pathlib import Path

import numpy as np

from airlab import seoul_apt as sa

ROOT = Path(__file__).resolve().parents[1]
RAW = ROOT / "data" / "seoul_apt" / "raw"
OUT = ROOT / "artifacts" / "seoul-apt-monthly.json"

SAMPLE_N = 800
SAMPLE_SEED = 0
MIN_HH = 200
LAST_YEAR = 2022
MIN_ANNUAL, MAX_ANNUAL = 25.0, 300.0
HDD_BASE = 18.0
JAN, JUL = 0, 6
EVAL_MONTHS = [m for m in range(12) if m not in (JAN, JUL)]


# ---------------------------------------------------------------- sample & location

def eligible(k: dict[str, str]) -> bool:
    year = k["k-사용검사일-사용승인일"][:4]
    try:
        hh = float(k["k-전체세대수"])
    except ValueError:
        return False
    return (k["k-난방방식"] == "개별난방" and hh >= MIN_HH and year.isdigit() and int(year) <= LAST_YEAR)


def sample_codes(kapt: list[dict[str, str]] | None = None) -> list[str]:
    kapt = kapt if kapt is not None else sa.load_kapt()
    codes = sorted(k["k-아파트코드"] for k in kapt if eligible(k))
    rng = np.random.default_rng(SAMPLE_SEED)
    return sorted(rng.choice(codes, size=min(SAMPLE_N, len(codes)), replace=False).tolist())


def parse_addr_jibun(addr: str) -> tuple[int, int] | None:
    for tok in (addr or "").split():
        m = re.fullmatch(r"(?:산)?(\d+)(?:-(\d+))?(?:번지)?", tok)
        if m:
            return int(m.group(1)), int(m.group(2) or 0)
    return None


def basis_item(response: dict) -> dict | None:
    item = (response.get("body") or {}).get("item")
    return item if isinstance(item, dict) else None


def basis_location(response: dict) -> tuple[str, str, str, str] | None:
    item = basis_item(response)
    if not item:
        return None
    bjd = str(item.get("bjdCode") or "")
    jibun = parse_addr_jibun(item.get("kaptAddr", ""))
    if len(bjd) != 10 or jibun is None:
        return None
    return bjd[:5], bjd[5:], f"{jibun[0]:04d}", f"{jibun[1]:04d}"


# ---------------------------------------------------------------- weather

def monthly_weather(path: Path = RAW / "openmeteo_seoul_2023.json") -> tuple[np.ndarray, np.ndarray]:
    d = json.loads(path.read_text())["daily"]
    days, hdd = np.zeros(12), np.zeros(12)
    for date, t in zip(d["time"], d["temperature_2m_mean"]):
        m = int(date[5:7]) - 1
        days[m] += 1
        hdd[m] += max(0.0, HDD_BASE - t)
    return days, hdd


# ---------------------------------------------------------------- dataset

def load_jsonl(path: Path) -> list[dict]:
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line]


def gas_month_total(response: dict) -> float | None:
    items = ((response.get("body") or {}).get("items") or {})
    items = items.get("item") if isinstance(items, dict) else None
    if not items:
        return None
    items = items if isinstance(items, list) else [items]
    vals = [float(i["useQty"]) for i in items if i.get("useQty") not in (None, "")]
    return sum(vals) if vals else None


def _f(x) -> float:
    try:
        return float(x)
    except (TypeError, ValueError):
        return math.nan


def build(kapt=None, basis=None, gas=None) -> tuple[list[dict], dict]:
    kapt = kapt if kapt is not None else sa.load_kapt()
    basis = basis if basis is not None else load_jsonl(RAW / "kapt_basis_v5.jsonl")
    gas = gas if gas is not None else load_jsonl(RAW / "bld_gas_2023.jsonl")
    kmap = {k["k-아파트코드"]: k for k in kapt}
    months = defaultdict(lambda: [math.nan] * 12)
    for g in gas:
        v = gas_month_total(g["response"])
        if v is not None:
            months[g["kaptCode"]][int(g["useYm"][4:]) - 1] = v
    drop = defaultdict(int)
    units = []
    for b in basis:
        code, item = b["kaptCode"], basis_item(b["response"])
        if item is None or basis_location(b["response"]) is None:
            drop["no_location"] += 1
            continue
        area = _f(item.get("privArea"))
        if not area > 0:
            drop["no_area"] += 1
            continue
        y = np.asarray(months[code]) / area
        if np.isfinite(y).sum() < 11:
            drop["under_11_months"] += 1
            continue
        annual = np.nansum(y) * 12 / np.isfinite(y).sum()
        if not (MIN_ANNUAL <= annual <= MAX_ANNUAL):
            drop["annual_out_of_range"] += 1
            units.append({"code": code, "excluded_annual": float(annual)})
            continue
        k = kmap.get(code, {})
        hh = _f(item.get("kaptdaCnt")) or _f(k.get("k-전체세대수"))
        mix = np.array([_f(item.get(f)) for f in ("kaptMparea60", "kaptMparea85", "kaptMparea135", "kaptMparea136")])
        mix = np.nan_to_num(mix)
        year = int(str(item.get("kaptUsedate", "0"))[:4] or 0)
        kind = item.get("codeAptNm") if item.get("codeAptNm") in ("아파트", "주상복합") else "기타"
        tenure = item.get("codeSaleNm") if item.get("codeSaleNm") in ("분양", "임대") else "기타"
        units.append({
            "code": code, "y": y, "annual": float(annual), "area": area, "year": year,
            "cat": {"era": sa.era(year) or "unknown", "corridor": item.get("codeHallNm") or "기타",
                    "kind": kind, "tenure": tenure, "gu": k.get("주소(시군구)", "unknown")},
            "num": {"log_hh": math.log(hh), "log_dongs": math.log(max(1.0, _f(item.get("kaptDongCnt")) or 1.0)),
                    "area_per_hh": area / hh, "top_floor": _f(item.get("kaptTopFloor")) or 0.0,
                    **{f"mix{i}": float(mix[i] / mix.sum()) if mix.sum() > 0 else 0.0 for i in range(4)}},
        })
    return units, dict(drop)


# ---------------------------------------------------------------- signatures

def fit_signature(y: np.ndarray, days: np.ndarray, hdd: np.ndarray) -> tuple[float, float, float]:
    ok = np.isfinite(y)
    X = np.column_stack([days, hdd])[ok]
    (a, b), *_ = np.linalg.lstsq(X, y[ok], rcond=None)
    pred = X @ [a, b]
    r2 = 1 - ((y[ok] - pred) ** 2).sum() / ((y[ok] - y[ok].mean()) ** 2).sum()
    return float(a), float(b), float(r2)


# ---------------------------------------------------------------- models

CATS = ["era", "corridor", "kind"]
NUMS = ["log_hh", "log_dongs", "area_per_hh", "top_floor", "mix0", "mix1", "mix2", "mix3"]
CATS_PLUS = CATS + ["tenure", "gu"]


def to_dataset(units: list[dict], target: np.ndarray) -> sa.Dataset:
    ds = sa.Dataset()
    for u, t in zip(units, target):
        ds.group.append(u["code"])
        ds.heat.append(float(t))
        for c in CATS_PLUS:
            ds.cat[c].append(u["cat"][c])
        for n in NUMS:
            ds.num[n].append(u["num"][n])
    return ds


def predict(ds: sa.Dataset, y: np.ndarray, cats, nums, train, test, seed) -> np.ndarray:
    saved = dict(sa.MODELS)
    sa.MODELS["_tmp"] = (cats, nums)
    try:
        return sa.fit_predict(ds, y, "_tmp", train, test, seed)
    finally:
        sa.MODELS.clear()
        sa.MODELS.update(saved)


def cv_target(units, target, cats, nums, repeats=5) -> dict:
    ds = to_dataset(units, target)
    y = np.asarray(target)
    runs = []
    for seed in range(repeats):
        pred = np.empty_like(y)
        for test in sa.group_folds(np.asarray(ds.group), 5, seed):
            train = np.setdiff1d(np.arange(len(y)), test)
            pred[test] = predict(ds, y, cats, nums, train, test, seed)
        r2 = 1 - ((y - pred) ** 2).sum() / ((y - y.mean()) ** 2).sum()
        rel = np.abs(pred - y) / np.abs(y)
        runs.append({"r2": r2, "rmse": float(np.sqrt(((y - pred) ** 2).mean())), "median_rel_err": float(np.median(rel))})
    return {k: {"mean": float(np.mean([r[k] for r in runs])), "min": float(np.min([r[k] for r in runs])),
                "max": float(np.max([r[k] for r in runs]))} for k in runs[0]}


def staged(units, a, b, days, hdd, repeats=5, cats=CATS) -> dict:
    Y = np.array([u["y"] for u in units])
    n = len(units)
    ds_a, ds_b = to_dataset(units, a), to_dataset(units, b)
    res = defaultdict(list)
    for seed in range(repeats):
        preds = {s: np.empty((n, 12)) for s in ("S0", "S1", "S2", "S3")}
        for test in sa.group_folds(np.asarray(ds_a.group), 5, seed):
            train = np.setdiff1d(np.arange(n), test)
            pa = predict(ds_a, a, cats, NUMS, train, test, seed)
            pb = predict(ds_b, b, cats, NUMS, train, test, seed)
            s0 = np.outer(np.full(len(test), a[train].mean()), days) + np.outer(np.full(len(test), b[train].mean()), hdd)
            s1 = np.outer(pa, days) + np.outer(pb, hdd)
            obs = Y[test]
            ratio = np.where(np.isfinite(obs[:, JAN]) & (s1[:, JAN] > 0), obs[:, JAN] / s1[:, JAN], 1.0)
            s2 = s1 * ratio[:, None]
            s3 = s2.copy()
            A = np.array([[days[JAN], hdd[JAN]], [days[JUL], hdd[JUL]]])
            for i in range(len(test)):
                rhs = obs[i, [JAN, JUL]]
                if np.all(np.isfinite(rhs)):
                    sol = np.linalg.solve(A, rhs)
                    if np.all(sol >= 0):
                        s3[i] = sol[0] * days + sol[1] * hdd
            for s, p in zip(("S0", "S1", "S2", "S3"), (s0, s1, s2, s3)):
                preds[s][test] = p
        for s, P in preds.items():
            Ye, Pe = Y[:, EVAL_MONTHS], P[:, EVAL_MONTHS]
            ok = np.isfinite(Ye)
            tot_y = np.where(ok, Ye, 0).sum(1)
            tot_p = np.where(ok, Pe, 0).sum(1)
            rel = np.abs(tot_p - tot_y) / tot_y
            res[s].append({"monthly_rmse": float(np.sqrt(((Pe - Ye)[ok] ** 2).mean())),
                           "total_median_rel_err": float(np.median(rel)),
                           "total_within_10pct": float((rel <= 0.1).mean())})
    return {s: {k: float(np.mean([r[k] for r in runs])) for k in runs[0]} for s, runs in res.items()}


def shared_jibun_codes(basis: list[dict], kapt: list[dict[str, str]]) -> set[str]:
    """Sampled complexes whose gas jibun also holds another K-apt complex (post hoc, see results doc).

    Uses the sample's own V5 locations plus OA-15818 jibuns (parseable for about half of Seoul).
    """
    kmap = {k["k-아파트코드"]: k for k in kapt}
    loc = {b["kaptCode"]: basis_location(b["response"]) for b in basis}
    count = defaultdict(set)
    for code, l in loc.items():
        if l:
            k = kmap.get(code, {})
            count[(k.get("주소(시군구)"), k.get("주소(읍면동)"), int(l[2]), int(l[3]))].add(code)
    for k in kapt:
        j = sa.parse_jibun(k["나머지주소"])
        if j:
            count[(k["주소(시군구)"], k["주소(읍면동)"], j[0], j[1] or 0)].add(k["k-아파트코드"])
    shared = set()
    for codes in count.values():
        if len(codes) > 1:
            shared |= codes
    return shared


def clean_units(units: list[dict], shared: set[str]) -> list[dict]:
    """Post-hoc filter from the results doc: apartments only, no parcel shared with another complex."""
    return [u for u in units if "y" in u and u["cat"]["kind"] == "아파트" and u["code"] not in shared]


def load_clean_units() -> list[dict]:
    kapt = sa.load_kapt()
    basis = load_jsonl(RAW / "kapt_basis_v5.jsonl")
    units, _ = build(kapt, basis)
    return clean_units(units, shared_jibun_codes(basis, kapt))


def sanity_vs_2021(units: list[dict]) -> dict:
    try:
        matches = sa.join(sa.load_energy(), sa.load_kapt())
    except FileNotFoundError:
        return {}
    t21 = {}
    for m in matches:
        rows = [r for r in m.energy["rows"] if r.get("thermal")] if m.kapt else []
        if rows:
            t21[m.kapt["k-아파트코드"]] = float(np.mean([r["thermal"] for r in rows]))
    pairs = [(t21[u["code"]], u["annual"]) for u in units if u["code"] in t21]
    if len(pairs) < 10:
        return {"overlap_n": len(pairs)}
    p = np.array(pairs)
    return {"overlap_n": len(pairs), "pearson_r": float(np.corrcoef(p[:, 0], p[:, 1])[0, 1]),
            "spearman_r": float(np.corrcoef(np.argsort(np.argsort(p[:, 0])), np.argsort(np.argsort(p[:, 1])))[0, 1]),
            "median_2021_thermal": float(np.median(p[:, 0])), "median_2023_gas": float(np.median(p[:, 1]))}


def analyze(units: list[dict], days: np.ndarray, hdd: np.ndarray, cats=CATS) -> dict:
    sig = [fit_signature(u["y"], days, hdd) for u in units]
    a = np.array([s[0] for s in sig])
    b = np.array([s[1] for s in sig])
    r2s = np.array([s[2] for s in sig])
    annual = np.array([u["annual"] for u in units])
    pct = lambda x: {"p10": float(np.percentile(x, 10)), "median": float(np.median(x)), "p90": float(np.percentile(x, 90))}
    plus = cats + ["tenure", "gu"]
    return {
        "n": len(units),
        "distribution": {
            "annual_kwh_m2": pct(annual), "base_a_kwh_m2_day": pct(a), "slope_b_kwh_m2_hdd": pct(b),
            "heating_share_of_annual_median": float(np.median(b * hdd.sum() / (b * hdd.sum() + a * days.sum()))),
        },
        "signature_r2": {"median": float(np.median(r2s)), "p10": float(np.percentile(r2s, 10)), "share_ge_0_8": float((r2s >= 0.8).mean())},
        "sanity_vs_2021": sanity_vs_2021(units),
        "analysis_A": {
            "building": {"slope_b": cv_target(units, b, cats, NUMS), "base_a": cv_target(units, a, cats, NUMS),
                         "annual": cv_target(units, annual, cats, NUMS)},
            "building_plus_tenure_gu": {"slope_b": cv_target(units, b, plus, NUMS), "base_a": cv_target(units, a, plus, NUMS),
                                        "annual": cv_target(units, annual, plus, NUMS)},
        },
        "analysis_B": staged(units, a, b, days, hdd, cats=cats),
    }


def run() -> dict:
    days, hdd = monthly_weather()
    kapt = sa.load_kapt()
    basis = load_jsonl(RAW / "kapt_basis_v5.jsonl")
    units_all, drop = build(kapt, basis)
    excluded = [u for u in units_all if "excluded_annual" in u]
    units = [u for u in units_all if "y" in u]
    shared = shared_jibun_codes(basis, kapt)
    clean = clean_units(units, shared)
    return {
        "weather": {"days": days.tolist(), "hdd18": [round(x, 1) for x in hdd], "annual_hdd18": float(hdd.sum())},
        "counts": {"sampled": len(sample_codes(kapt)), "dropped": drop,
                   "excluded_annual_values": sorted(round(u["excluded_annual"], 1) for u in excluded),
                   "analysis_complexes": len(units),
                   "posthoc_removed_mixed_use_or_other": sum(u["cat"]["kind"] != "아파트" for u in units),
                   "posthoc_removed_shared_jibun": sum(u["cat"]["kind"] == "아파트" and u["code"] in shared for u in units),
                   "posthoc_clean_complexes": len(clean)},
        "preregistered": analyze(units, days, hdd),
        "posthoc_clean": analyze(clean, days, hdd, cats=[c for c in CATS if c != "kind"]),
    }


def main() -> None:
    result = run()
    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text(json.dumps(result, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(result, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
