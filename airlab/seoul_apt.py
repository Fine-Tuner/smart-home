"""How much of Seoul apartment heat use do public building attributes explain?

Follows docs/seoul-apt-archetype-protocol.md (fixed before the join and scoring).

    uv run python -m scripts.fetch_seoul_apt_energy
    uv run python -m airlab.seoul_apt
"""

from __future__ import annotations

import csv
import json
import math
import re
from collections import Counter, defaultdict
from dataclasses import dataclass, field
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
RAW = ROOT / "data" / "seoul_apt" / "raw"
OUT = ROOT / "artifacts" / "seoul-apt-archetype.json"

AREA_SECTIONS = ["1구간", "2구간", "3구간", "4구간", "5구간", "6구간"]
ERA_BINS = [(0, 1989, "~1989"), (1990, 1999, "1990-99"), (2000, 2005, "2000-05"),
            (2006, 2009, "2006-09"), (2010, 2014, "2010-14"), (2015, 2020, "2015-20")]
LAST_YEAR = 2020
MAX_HEAT = 1000.0


# ---------------------------------------------------------------- loading

def load_kapt(path: Path = RAW / "seoul_openaptinfo_OA-15818.csv") -> list[dict[str, str]]:
    text = path.read_bytes().decode("cp949")
    return list(csv.DictReader(text.splitlines()))


def load_energy(path: Path = RAW / "land_seoul_energy_2021.jsonl") -> list[dict]:
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line]


# ---------------------------------------------------------------- join

def normalize_name(name: str) -> str:
    name = re.sub(r"\([^)]*\)", "", name or "")
    name = re.sub(r"아파트|\s", "", name)
    return name.lower()


def parse_jibun(text: str) -> tuple[int, int | None] | None:
    """'857' -> (857, None); '12-3' -> (12, 3); '우리유앤미아파트' -> None."""
    m = re.match(r"^\s*(?:산\s*)?(\d+)(?:\s*-\s*(\d+))?", text or "")
    if not m:
        return None
    return int(m.group(1)), (int(m.group(2)) if m.group(2) else None)


@dataclass
class Match:
    energy: dict
    kapt: dict[str, str] | None
    method: str  # "jibun" | "name" | "none"


def join(energy: list[dict], kapt: list[dict[str, str]]) -> list[Match]:
    by_dong: dict[tuple[str, str], list[dict[str, str]]] = defaultdict(list)
    for k in kapt:
        by_dong[(k["주소(시군구)"], k["주소(읍면동)"])].append(k)
    out = []
    for e in energy:
        cands = by_dong.get((e["sggNm"], e["bjdongNm"]), [])
        bobn = int(e["complex"]["bobn"] or 0)
        bubn = int(e["complex"]["bubn"] or 0)
        hit = []
        for k in cands:
            j = parse_jibun(k["나머지주소"])
            if j and j[0] == bobn and (j[1] is None or j[1] == bubn):
                hit.append(k)
        if len(hit) == 1:
            out.append(Match(e, hit[0], "jibun"))
            continue
        en = normalize_name(e["complex"]["orgBldNm"])
        hit = [k for k in cands
               if (kn := normalize_name(k["k-아파트명"])) and en and (kn == en or kn in en or en in kn)]
        if len(hit) == 1:
            out.append(Match(e, hit[0], "name"))
        else:
            out.append(Match(e, None, "none"))
    return out


# ---------------------------------------------------------------- rows

def era(year: int) -> str | None:
    for lo, hi, label in ERA_BINS:
        if lo <= year <= hi:
            return label
    return None


def _f(x: str) -> float:
    try:
        return float(x)
    except (TypeError, ValueError):
        return math.nan


@dataclass
class Dataset:
    group: list[str] = field(default_factory=list)
    cat: dict[str, list[str]] = field(default_factory=lambda: defaultdict(list))
    num: dict[str, list[float]] = field(default_factory=lambda: defaultdict(list))
    heat: list[float] = field(default_factory=list)
    elec: list[float] = field(default_factory=list)


def build_rows(matches: list[Match]) -> tuple[Dataset, Counter]:
    ds, drop = Dataset(), Counter()
    for m in matches:
        if m.kapt is None:
            drop["unmatched_complex"] += 1
            continue
        k = m.kapt
        year = int(k["k-사용검사일-사용승인일"][:4]) if k["k-사용검사일-사용승인일"][:4].isdigit() else None
        if year is None or year > LAST_YEAR:
            drop["approval_missing_or_after_2020"] += 1
            continue
        heating = k["k-난방방식"].strip()
        if not heating:
            drop["heating_blank"] += 1
            continue
        hh, dongs, area = _f(k["k-전체세대수"]), _f(k["k-전체동수"]), _f(k["k-주거전용면적"])
        if not (hh > 0 and dongs > 0 and area > 0):
            drop["size_missing"] += 1
            continue
        kind = k["k-단지분류(아파트,주상복합등등)"]
        kind = kind if kind in ("아파트", "주상복합") else "기타"
        tenure = k["k-세대타입(분양형태)"]
        tenure = tenure if tenure in ("분양", "임대") else "기타"
        for r in m.energy["rows"]:
            heat = r.get("thermal")
            if heat is None or not (0 < heat <= MAX_HEAT) or r.get("areaSctn") not in AREA_SECTIONS:
                drop["row_heat_invalid"] += 1
                continue
            ds.group.append(m.energy["complex"]["bldrgstPk"])
            ds.heat.append(float(heat))
            ds.elec.append(float(r["elcty"]) if r.get("elcty") is not None else math.nan)
            ds.cat["heating"].append(heating)
            ds.cat["area"].append(r["areaSctn"])
            ds.cat["era"].append(era(year))
            ds.cat["corridor"].append(k["k-복도유형"] or "기타")
            ds.cat["kind"].append(kind)
            ds.cat["tenure"].append(tenure)
            ds.cat["gu"].append(m.energy["sggNm"])
            ds.cat["era_x_heating"].append(f"{era(year)}|{heating}")
            ds.num["log_hh"].append(math.log(hh))
            ds.num["log_dongs"].append(math.log(dongs))
            ds.num["area_per_hh"].append(area / hh)
    return ds, drop


MODELS = {
    "M1": (["heating", "area"], []),
    "M2": (["heating", "area", "era", "corridor", "kind", "era_x_heating"],
           ["log_hh", "log_dongs", "area_per_hh"]),
    "M3": (["heating", "area", "era", "corridor", "kind", "era_x_heating", "tenure", "gu"],
           ["log_hh", "log_dongs", "area_per_hh"]),
}


# ---------------------------------------------------------------- model

def design(ds: Dataset, cats: list[str], nums: list[str], train: np.ndarray, idx: np.ndarray) -> np.ndarray:
    cols = []
    for c in cats:
        vals = np.asarray(ds.cat[c])
        levels = sorted(set(vals[train]))[1:]  # drop first level as reference
        cols += [(vals[idx] == lv).astype(float) for lv in levels]
    for n in nums:
        v = np.asarray(ds.num[n])
        mu, sd = v[train].mean(), v[train].std() or 1.0
        cols.append((v[idx] - mu) / sd)
    return np.column_stack(cols) if cols else np.zeros((len(idx), 0))


def ridge_fit(X: np.ndarray, y: np.ndarray, lam: float) -> tuple[float, np.ndarray]:
    xm, ym = X.mean(0), y.mean()
    Xc = X - xm
    w = np.linalg.solve(Xc.T @ Xc + lam * np.eye(X.shape[1]), Xc.T @ (y - ym)) if X.shape[1] else np.zeros(0)
    return ym - xm @ w, w


LAMBDAS = [0.01, 0.1, 1.0, 10.0, 100.0, 1000.0]


def group_folds(groups: np.ndarray, k: int, seed: int) -> list[np.ndarray]:
    uniq = np.unique(groups)
    rng = np.random.default_rng(seed)
    rng.shuffle(uniq)
    assign = {g: i % k for i, g in enumerate(uniq)}
    f = np.array([assign[g] for g in groups])
    return [np.where(f == i)[0] for i in range(k)]


def fit_predict(ds: Dataset, y: np.ndarray, model: str, train: np.ndarray, test: np.ndarray, seed: int) -> np.ndarray:
    if model == "M0":
        return np.full(len(test), y[train].mean())
    cats, nums = MODELS[model]
    groups = np.asarray(ds.group)
    # inner CV for lambda, within training rows only
    inner = group_folds(groups[train], 5, seed + 1000)
    best, best_err = LAMBDAS[0], math.inf
    for lam in LAMBDAS:
        err = 0.0
        for fold in inner:
            tr_in = np.setdiff1d(np.arange(len(train)), fold)
            a, b = train[tr_in], train[fold]
            X_a = design(ds, cats, nums, a, a)
            X_b = design(ds, cats, nums, a, b)
            c0, w = ridge_fit(X_a, y[a], lam)
            err += float(((X_b @ w + c0 - y[b]) ** 2).sum())
        if err < best_err:
            best, best_err = lam, err
    X_tr = design(ds, cats, nums, train, train)
    X_te = design(ds, cats, nums, train, test)
    c0, w = ridge_fit(X_tr, y[train], best)
    return X_te @ w + c0


def scores(y: np.ndarray, p: np.ndarray) -> dict[str, float]:
    rel = np.abs(p - y) / y
    return {
        "r2": float(1 - ((y - p) ** 2).sum() / ((y - y.mean()) ** 2).sum()),
        "rmse": float(np.sqrt(((y - p) ** 2).mean())),
        "mae": float(np.abs(y - p).mean()),
        "median_rel_err": float(np.median(rel)),
        "share_within_20pct": float((rel <= 0.2).mean()),
    }


def cross_validate(ds: Dataset, y: np.ndarray, model: str, repeats: int = 5) -> dict:
    groups = np.asarray(ds.group)
    runs = []
    for seed in range(repeats):
        pred = np.empty_like(y)
        for test in group_folds(groups, 5, seed):
            train = np.setdiff1d(np.arange(len(y)), test)
            pred[test] = fit_predict(ds, y, model, train, test, seed)
        runs.append(scores(y, pred))
    return {k: {"mean": float(np.mean([r[k] for r in runs])),
                "min": float(np.min([r[k] for r in runs])),
                "max": float(np.max([r[k] for r in runs]))} for k in runs[0]}


def leave_one_gu_out(ds: Dataset, y: np.ndarray, model: str = "M2") -> dict:
    gu = np.asarray(ds.cat["gu"])
    pred = np.empty_like(y)
    for g in sorted(set(gu)):
        test = np.where(gu == g)[0]
        train = np.where(gu != g)[0]
        pred[test] = fit_predict(ds, y, model, train, test, 0)
    return scores(y, pred)


def within_cell_cv(ds: Dataset, y: np.ndarray, min_complexes: int = 5) -> dict:
    cells: dict[tuple, list[float]] = defaultdict(list)
    for i in range(len(y)):
        key = (ds.cat["heating"][i], ds.cat["era"][i], ds.cat["area"][i], ds.cat["corridor"][i])
        cells[key].append(y[i])
    cvs, sizes = [], []
    for v in cells.values():
        if len(v) >= min_complexes:
            v = np.asarray(v)
            cvs.append(v.std(ddof=1) / v.mean())
            sizes.append(len(v))
    return {
        "cells": len(cvs),
        "rows_in_cells": int(sum(sizes)),
        "cv_median": float(np.median(cvs)) if cvs else math.nan,
        "cv_p25": float(np.percentile(cvs, 25)) if cvs else math.nan,
        "cv_p75": float(np.percentile(cvs, 75)) if cvs else math.nan,
    }


def group_means(ds: Dataset, y: np.ndarray, key: str) -> dict[str, dict[str, float]]:
    vals = np.asarray(ds.cat[key])
    return {lv: {"n": int((vals == lv).sum()), "mean": float(y[vals == lv].mean()),
                 "median": float(np.median(y[vals == lv]))}
            for lv in sorted(set(vals))}


# ---------------------------------------------------------------- main

def run() -> dict:
    kapt, energy = load_kapt(), load_energy()
    matches = join(energy, kapt)
    ds, drop = build_rows(matches)
    y_heat = np.asarray(ds.heat)

    def all_rows_heat(ms: list[Match]) -> list[float]:
        return [r["thermal"] for m in ms for r in m.energy["rows"]
                if r.get("thermal") is not None and 0 < r["thermal"] <= MAX_HEAT]

    matched = [m for m in matches if m.kapt is not None]
    unmatched = [m for m in matches if m.kapt is None]
    result = {
        "counts": {
            "energy_complexes": len(energy),
            "energy_complexes_with_rows": sum(1 for e in energy if e["rows"]),
            "kapt_complexes": len(kapt),
            "match_methods": dict(Counter(m.method for m in matches)),
            "dropped": dict(drop),
            "analysis_rows": len(y_heat),
            "analysis_complexes": len(set(ds.group)),
        },
        "match_bias_heat": {
            "matched_median": float(np.median(all_rows_heat(matched))),
            "unmatched_median": float(np.median(all_rows_heat(unmatched))) if all_rows_heat(unmatched) else None,
        },
        "heat_distribution": {
            "mean": float(y_heat.mean()), "sd": float(y_heat.std(ddof=1)),
            "p10": float(np.percentile(y_heat, 10)), "median": float(np.median(y_heat)),
            "p90": float(np.percentile(y_heat, 90)),
        },
        "heat_cv": {m: cross_validate(ds, y_heat, m) for m in ["M0", "M1", "M2", "M3"]},
        "heat_leave_one_gu_out_M2": leave_one_gu_out(ds, y_heat),
        "heat_within_cell": within_cell_cv(ds, y_heat),
        "heat_by": {k: group_means(ds, y_heat, k) for k in ["heating", "era", "area", "corridor", "tenure"]},
    }
    ok = ~np.isnan(np.asarray(ds.elec))
    if ok.sum() > 100:
        sub = Dataset(group=[g for g, o in zip(ds.group, ok) if o],
                      heat=[h for h, o in zip(ds.elec, ok) if o])
        for k, v in ds.cat.items():
            sub.cat[k] = [x for x, o in zip(v, ok) if o]
        for k, v in ds.num.items():
            sub.num[k] = [x for x, o in zip(v, ok) if o]
        y_e = np.asarray(sub.heat)
        result["elec_cv"] = {m: cross_validate(sub, y_e, m, repeats=2) for m in ["M0", "M2", "M3"]}
    return result


def main() -> None:
    result = run()
    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text(json.dumps(result, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(result, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
