"""Complex-specific vs archetype models: predict 2023 monthly gas from 2022 data.

Follows docs/seoul-apt-complex-protocol.md (fixed before the 2022 data were fetched).

    uv run python -m scripts.fetch_seoul_apt_monthly --complex-study
    uv run python -m airlab.seoul_apt_complex
"""

from __future__ import annotations

import json
from datetime import date
from pathlib import Path

import numpy as np

from airlab import seoul_apt as sa
from airlab import seoul_apt_monthly as sm

ROOT = Path(__file__).resolve().parents[1]
RAW = ROOT / "data" / "seoul_apt" / "raw"
OUT = ROOT / "artifacts" / "seoul-apt-complex.json"
TB = 17.0
HEATING_MONTHS = [0, 1, 2, 10, 11]
NEW_BUILD_YEAR = 2015
MODELS = ["A", "B", "C0", "C", "D"]


# ---------------------------------------------------------------- weather

def monthly_weather(times: list[str], temps: list[float], year: int, tb: float = TB) -> tuple[np.ndarray, np.ndarray]:
    days, hdd = np.zeros(12), np.zeros(12)
    for t, v in zip(times, temps):
        if int(t[:4]) == year and v is not None:
            m = int(t[5:7]) - 1
            days[m] += 1
            hdd[m] += max(0.0, tb - v)
    return days, hdd


def load_sites(path: Path = RAW / "openmeteo_sites_2022_2023.json") -> dict:
    d = json.loads(path.read_text())
    w = {k: {y: monthly_weather(s["time"], s["t"], y) for y in (2022, 2023)} for k, s in d["sites"].items()}
    return {"complex": {c: w[k] for c, k in d["complex_site"].items()}, "city_hall": w[d["city_hall"]],
            "n_sites": len(d["sites"]), "n_grid_cells": len({tuple(s["grid"]) for s in d["sites"].values()})}


# ---------------------------------------------------------------- data

def gas_matrix(path: Path, codes: list[str], areas: np.ndarray) -> np.ndarray:
    idx = {c: i for i, c in enumerate(codes)}
    Y = np.full((len(codes), 12), np.nan)
    for g in sm.load_jsonl(path):
        i = idx.get(g["kaptCode"])
        v = sm.gas_month_total(g["response"])
        if i is not None and v is not None:
            Y[i, int(g["useYm"][4:]) - 1] = v / areas[i]
    return Y


def usable(Y: np.ndarray) -> np.ndarray:
    n = np.isfinite(Y).sum(1)
    annual = np.nansum(Y, 1) * 12 / np.maximum(n, 1)
    return (n >= 11) & (annual >= sm.MIN_ANNUAL) & (annual <= sm.MAX_ANNUAL)


# ---------------------------------------------------------------- models

def fit_all(Y: np.ndarray, weather: list[tuple[np.ndarray, np.ndarray]]) -> tuple[np.ndarray, np.ndarray]:
    ab = np.array([sm.fit_signature(y, d, h)[:2] for y, (d, h) in zip(Y, weather)])
    return ab[:, 0], ab[:, 1]


def curve(a: np.ndarray, b: np.ndarray, weather: list[tuple[np.ndarray, np.ndarray]]) -> np.ndarray:
    return np.array([ai * d + bi * h for ai, bi, (d, h) in zip(a, b, weather)])


def group_medians(a, b, new, rental, train) -> tuple[np.ndarray, np.ndarray]:
    """Archetype values for every row from training rows only (b by build era, a by tenure)."""
    ga, gb = np.empty(len(a)), np.empty(len(b))
    for flag in (False, True):
        tr = train[new[train] == flag]
        gb[new == flag] = np.median(b[tr]) if len(tr) else np.median(b[train])
        tr = train[rental[train] == flag]
        ga[rental == flag] = np.median(a[tr]) if len(tr) else np.median(a[train])
    return ga, gb


def scores(Y: np.ndarray, P: np.ndarray) -> dict:
    ok = np.isfinite(Y) & np.isfinite(P)
    tot_y, tot_p = np.where(ok, Y, 0).sum(1), np.where(ok, P, 0).sum(1)
    rel = np.abs(tot_p - tot_y) / tot_y
    hm = np.zeros_like(ok)
    hm[:, HEATING_MONTHS] = True
    hy, hp = np.where(ok & hm, Y, 0).sum(1), np.where(ok & hm, P, 0).sum(1)
    return {"annual_median_rel_err": float(np.median(rel)), "annual_within_10pct": float((rel <= 0.1).mean()),
            "monthly_rmse": float(np.sqrt(((P - Y)[ok] ** 2).mean())),
            "heating_season_median_rel_err": float(np.median(np.abs(hp - hy) / hy))}


def compare(codes, Y22, Y23, site, hall, new, rental, repeats=5) -> dict:
    """site/hall: per-row {2022: (days, hdd), 2023: (days, hdd)}. Returns scores per model and consistency."""
    s22, s23 = [w[2022] for w in site], [w[2023] for w in site]
    h22, h23 = [w[2022] for w in hall], [w[2023] for w in hall]
    a_h, b_h = fit_all(Y22, h22)
    a_s, b_s = fit_all(Y22, s22)
    preds = {"C0": curve(a_h, b_h, h23), "C": curve(a_s, b_s, s23), "D": Y22.copy()}
    runs = {m: [] for m in MODELS}
    for seed in range(repeats):
        PA, PB = np.empty_like(Y23), np.empty_like(Y23)
        for test in sa.group_folds(np.asarray(codes), 5, seed):
            train = np.setdiff1d(np.arange(len(codes)), test)
            ga, gb = group_medians(a_h, b_h, new, rental, train)
            PA[test] = curve(ga[test], gb[test], [h23[i] for i in test])
            ga, gb = group_medians(a_s, b_s, new, rental, train)
            PB[test] = curve(ga[test], gb[test], [s23[i] for i in test])
        runs["A"].append(scores(Y23, PA))
        runs["B"].append(scores(Y23, PB))
    for m in ("C0", "C", "D"):
        runs[m].append(scores(Y23, preds[m]))
    res = {m: {k: float(np.mean([r[k] for r in rs])) for k in rs[0]} for m, rs in runs.items()}
    a23, b23 = fit_all(Y23, s23)
    res["consistency"] = {"corr_b_2022_2023": float(np.corrcoef(b_s, b23)[0, 1]),
                          "corr_a_2022_2023": float(np.corrcoef(a_s, a23)[0, 1]),
                          "median_abs_change_b": float(np.median(np.abs(b23 - b_s) / b_s))}
    return res


def decide(r: dict) -> dict:
    return {
        "own_data_adopted": r["consistency"]["corr_b_2022_2023"] >= 0.5
        and r["C"]["annual_median_rel_err"] <= 0.7 * r["A"]["annual_median_rel_err"],
        "site_weather_adopted": r["B"]["monthly_rmse"] < r["A"]["monthly_rmse"] and r["C"]["monthly_rmse"] < r["C0"]["monthly_rmse"],
        "weather_adjustment_beats_copy": r["C"]["annual_median_rel_err"] < r["D"]["annual_median_rel_err"]
        and r["C"]["monthly_rmse"] < r["D"]["monthly_rmse"],
        "data_consistent": r["consistency"]["corr_b_2022_2023"] >= 0.5,
    }


# ---------------------------------------------------------------- run

def run() -> dict:
    units = sm.load_clean_units()
    w = load_sites()
    units = [u for u in units if u["code"] in w["complex"]]
    codes = [u["code"] for u in units]
    areas = np.array([u["area"] for u in units])
    Y23 = np.array([u["y"] for u in units])
    Y22 = gas_matrix(RAW / "bld_gas_2022.jsonl", codes, areas)
    keep = usable(Y22) & usable(Y23)
    idx = np.flatnonzero(keep)
    site = [w["complex"][codes[i]] for i in idx]
    hall = [w["city_hall"]] * len(idx)
    new = np.array([units[i]["year"] >= NEW_BUILD_YEAR for i in idx])
    rental = np.array([units[i]["cat"]["tenure"] == "임대" for i in idx])
    res = compare([codes[i] for i in idx], Y22[idx], Y23[idx], site, hall, new, rental)
    hdd = np.array([s[2023][1].sum() for s in site])
    return {
        "counts": {"clean_with_coords": len(units), "with_2022_gas_months": int((np.isfinite(Y22).sum(1) > 0).sum()),
                   "analysis": int(keep.sum())},
        "weather": {"sites": w["n_sites"], "grid_cells": w["n_grid_cells"], "tb": TB,
                    "hdd17_2023_site": {"min": float(hdd.min()), "median": float(np.median(hdd)), "max": float(hdd.max())},
                    "hdd17_2023_city_hall": float(w["city_hall"][2023][1].sum()),
                    "hdd17_2022_city_hall": float(w["city_hall"][2022][1].sum())},
        "results": res,
        "decision": decide(res),
    }


def main() -> None:
    result = run()
    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text(json.dumps(result, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(result, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
