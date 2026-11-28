"""Daily heating & ventilation guide for Korean apartments from public data only.

Rules are fixed in docs/apt-guide-protocol.md. Two parts:

* calibrate(): balance temperature and archetype (a, b) from the 2023 Seoul monthly gas sample.
* guide(): today's guidance from a weather + air-quality forecast and climate normals (pure function).

    uv run python -m airlab.apt_guide calibrate      # → artifacts/apt-guide-params.json
    uv run python -m airlab.apt_guide                # today's guide for an 84㎡ pre-2015 unit
"""

from __future__ import annotations

import argparse
import json
import time
import urllib.parse
import urllib.request
from datetime import date, datetime, timedelta
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
RAW = ROOT / "data" / "seoul_apt" / "raw"
PARAMS = ROOT / "artifacts" / "apt-guide-params.json"
NORMALS = RAW / "openmeteo_seoul_1996_2025.json"

TB_GRID = np.arange(10.0, 22.0 + 1e-9, 0.5)
BOOTSTRAP_N, BOOTSTRAP_SEED = 200, 0
NEW_BUILD_YEAR = 2015
SEASON_MARGIN = 2.0
PM25_MAX, PM10_MAX = 35.0, 80.0  # 환경부 예보 "보통" 상한
VENT_HOURS = range(9, 22)
INDOOR_C, CEILING_M, AIR_KJ_M3K = 22.0, 2.3, 1.2
EXCHANGES_10MIN = (1.0, 3.0)  # assumed full air changes in 10 minutes of cross ventilation
SEASON_END = (4, 30)
SEOUL = (37.57, 126.98)


# ---------------------------------------------------------------- calibration

def daily_2023(path: Path = RAW / "openmeteo_seoul_2023.json") -> tuple[np.ndarray, np.ndarray]:
    d = json.loads(path.read_text())["daily"]
    months = np.array([int(t[5:7]) - 1 for t in d["time"]])
    return months, np.array(d["temperature_2m_mean"], float)


def monthly_hdd(months: np.ndarray, temps: np.ndarray, tb: float) -> tuple[np.ndarray, np.ndarray]:
    days = np.bincount(months, minlength=12).astype(float)
    hdd = np.bincount(months, weights=np.maximum(0.0, tb - temps), minlength=12)
    return days, hdd


def _fit(Y: np.ndarray, days: np.ndarray, hdd: np.ndarray) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """Per-row least squares of y = a·days + b·hdd, ignoring NaN months. Returns a, b, SSE."""
    X = np.column_stack([days, hdd])
    a, b, sse = np.empty(len(Y)), np.empty(len(Y)), np.empty(len(Y))
    for i, y in enumerate(Y):
        ok = np.isfinite(y)
        coef, *_ = np.linalg.lstsq(X[ok], y[ok], rcond=None)
        a[i], b[i] = coef
        sse[i] = ((y[ok] - X[ok] @ coef) ** 2).sum()
    return a, b, sse


def sse_by_tb(Y: np.ndarray, months: np.ndarray, temps: np.ndarray) -> np.ndarray:
    """SSE per complex (rows) for each candidate Tb (columns)."""
    out = np.empty((len(Y), len(TB_GRID)))
    for j, tb in enumerate(TB_GRID):
        days, hdd = monthly_hdd(months, temps, tb)
        out[:, j] = _fit(Y, days, hdd)[2]
    return out


def estimate_balance(Y: np.ndarray, months: np.ndarray, temps: np.ndarray) -> dict:
    S = sse_by_tb(Y, months, temps)
    tb = float(TB_GRID[S.sum(0).argmin()])
    rng = np.random.default_rng(BOOTSTRAP_SEED)
    boot = [TB_GRID[S[rng.integers(0, len(Y), len(Y))].sum(0).argmin()] for _ in range(BOOTSTRAP_N)]
    per = TB_GRID[S.argmin(1)]
    return {"tb": tb, "ci95": [float(np.percentile(boot, 2.5)), float(np.percentile(boot, 97.5))],
            "pooled_sse": S.sum(0).tolist(), "grid": TB_GRID.tolist(),
            "per_complex": {"p25": float(np.percentile(per, 25)), "median": float(np.median(per)),
                            "p75": float(np.percentile(per, 75)), "share_at_grid_edge": float(np.isin(per, TB_GRID[[0, -1]]).mean())}}


def _group(values: np.ndarray, mask: np.ndarray) -> dict:
    v = values[mask]
    return {"n": int(mask.sum()), "median": float(np.median(v)), "p25": float(np.percentile(v, 25)), "p75": float(np.percentile(v, 75))}


def calibrate() -> dict:
    from airlab import seoul_apt_monthly as sm

    units = sm.load_clean_units()
    Y = np.array([u["y"] for u in units])
    months, temps = daily_2023()
    bal = estimate_balance(Y, months, temps)
    days, hdd = monthly_hdd(months, temps, bal["tb"])
    a, b, _ = _fit(Y, days, hdd)
    new = np.array([u["year"] >= NEW_BUILD_YEAR for u in units])
    rental = np.array([u["cat"]["tenure"] == "임대" for u in units])
    params = {
        "source": "2023 Seoul individual-heating apartments, post-hoc clean sample (docs/seoul-apt-monthly-results.md)",
        "n_complexes": len(units),
        "balance": bal,
        "slope_b_kwh_m2_K_day": {"before_2015": _group(b, ~new), "from_2015": _group(b, new)},
        "base_a_kwh_m2_day": {"rental": _group(a, rental), "other": _group(a, ~rental)},
    }
    PARAMS.parent.mkdir(parents=True, exist_ok=True)
    PARAMS.write_text(json.dumps(params, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return params


# ---------------------------------------------------------------- public inputs

def _get_json(url: str, params: dict) -> dict:
    req = urllib.request.Request(url + "?" + urllib.parse.urlencode(params), headers={"User-Agent": "indoor-air-lab"})
    with urllib.request.urlopen(req, timeout=30) as resp:
        return json.loads(resp.read())


def load_normals(path: Path = NORMALS) -> tuple[list[date], np.ndarray]:
    if not path.exists():
        data = _get_json("https://archive-api.open-meteo.com/v1/archive", {
            "latitude": SEOUL[0], "longitude": SEOUL[1], "start_date": "1996-01-01", "end_date": "2025-12-31",
            "daily": "temperature_2m_mean", "timezone": "Asia/Seoul"})
        path.write_text(json.dumps(data) + "\n")
    d = json.loads(path.read_text())["daily"]
    pairs = [(date.fromisoformat(t), v) for t, v in zip(d["time"], d["temperature_2m_mean"]) if v is not None]
    return [p[0] for p in pairs], np.array([p[1] for p in pairs], float)


def fetch_live(lat: float = SEOUL[0], lon: float = SEOUL[1]) -> tuple[dict, dict]:
    common = {"latitude": lat, "longitude": lon, "timezone": "Asia/Seoul"}
    forecast = _get_json("https://api.open-meteo.com/v1/forecast", dict(common, hourly="temperature_2m", forecast_days=7))
    aq = _get_json("https://air-quality-api.open-meteo.com/v1/air-quality", dict(common, hourly="pm10,pm2_5", forecast_days=2))
    return forecast, aq


_CACHE: dict = {}


def fetch_live_cached(lat: float = SEOUL[0], lon: float = SEOUL[1], ttl_s: float = 3600) -> tuple[dict, dict]:
    key = (round(lat, 2), round(lon, 2))
    hit = _CACHE.get(key)
    if hit and time.time() - hit[0] < ttl_s:
        return hit[1]
    value = fetch_live(lat, lon)
    _CACHE[key] = (time.time(), value)
    return value


# ---------------------------------------------------------------- guide (pure)

def window_samples(dates: list[date], temps: np.ndarray, day: date, half: int = 7) -> np.ndarray:
    """Normal-period temperatures within ±half days of the same calendar date in every year."""
    index = {d: i for i, d in enumerate(dates)}
    out = []
    for year in sorted({d.year for d in dates}):
        try:
            centre = day.replace(year=year)
        except ValueError:  # 29 Feb
            centre = date(year, 2, 28)
        for k in range(-half, half + 1):
            i = index.get(centre + timedelta(days=k))
            if i is not None:
                out.append(temps[i])
    return np.array(out)


def daily_means(hourly: dict, key: str = "temperature_2m") -> list[tuple[date, float]]:
    by_day: dict[date, list[float]] = {}
    for t, v in zip(hourly["time"], hourly[key]):
        if v is not None:
            by_day.setdefault(date.fromisoformat(t[:10]), []).append(v)
    return [(d, float(np.mean(v))) for d, v in sorted(by_day.items()) if len(v) == 24]


def season_end(today: date) -> date:
    end = date(today.year, *SEASON_END)
    return end if today <= end else date(today.year + 1, *SEASON_END)


def _rng3(x: float, p: dict) -> dict:
    return {"median": x * p["median"], "low": x * p["p25"], "high": x * p["p75"]}


def ventilation(aq: dict, forecast: dict, day: date, area: float, heating_today_kwh: float) -> dict:
    temp = {t: v for t, v in zip(forecast["hourly"]["time"], forecast["hourly"]["temperature_2m"])}
    rows = []
    for t, pm10, pm25 in zip(aq["hourly"]["time"], aq["hourly"]["pm10"], aq["hourly"]["pm2_5"]):
        hour = int(t[11:13])
        if t[:10] == day.isoformat() and hour in VENT_HOURS and pm10 is not None and pm25 is not None and t in temp:
            rows.append({"hour": hour, "pm10": float(pm10), "pm25": float(pm25), "temp_c": float(temp[t]),
                         "ok": pm25 <= PM25_MAX and pm10 <= PM10_MAX})
    if not rows:
        return {"status": "no_data"}
    ok = [r for r in rows if r["ok"]]
    best = max(ok, key=lambda r: (r["temp_c"], -r["pm25"])) if ok else min(rows, key=lambda r: r["pm25"])
    per_exchange = area * CEILING_M * AIR_KJ_M3K * max(0.0, INDOOR_C - best["temp_c"]) / 3600
    ten = [per_exchange * n for n in EXCHANGES_10MIN]
    return {"status": "ok" if ok else "short_only", "hour": best["hour"], "pm25": best["pm25"], "pm10": best["pm10"],
            "temp_c": best["temp_c"], "ok_hours": [r["hour"] for r in ok], "hours": rows,
            "kwh_per_exchange": per_exchange, "kwh_10min": ten,
            "pct_of_today_heating": [100 * k / heating_today_kwh for k in ten] if heating_today_kwh > 0 else None}


def guide(params: dict, forecast: dict, aq: dict, normals: tuple[list[date], np.ndarray], *, area: float = 84.0,
          year_built: int = 2005, tenure: str = "분양", price_per_mj: float | None = None, today: date | None = None) -> dict:
    tb = params["balance"]["tb"]
    pb = params["slope_b_kwh_m2_K_day"]["from_2015" if year_built >= NEW_BUILD_YEAR else "before_2015"]
    pa = params["base_a_kwh_m2_day"]["rental" if tenure == "임대" else "other"]
    days = daily_means(forecast["hourly"])
    today = today or days[0][0]
    days = [(d, t) for d, t in days if d >= today][:7]
    ndates, ntemps = normals

    week = []
    for d, t in days:
        normal = window_samples(ndates, ntemps, d)
        hdd, nhdd = max(0.0, tb - t), float(np.maximum(0.0, tb - normal).mean())
        week.append({"date": d.isoformat(), "mean_c": t, "normal_mean_c": float(normal.mean()), "hdd": hdd, "normal_hdd": nhdd,
                     "heating_kwh": _rng3(area * hdd, pb),
                     "vs_normal_pct": 100 * (hdd / nhdd - 1) if nhdd > 0.5 else None})
    first = week[0]
    heat_today = first["heating_kwh"]["median"]
    wk_hdd, wk_norm = sum(w["hdd"] for w in week), sum(w["normal_hdd"] for w in week)

    # setpoint −1°C: Tb shifts by −1 (degree-day assumption)
    cut_today = area * pb["median"] * float(np.clip(tb - first["mean_c"], 0, 1))
    end = season_end(today)
    season_cut, season_heat = 0.0, 0.0
    d = today
    while d <= end:
        normal = window_samples(ndates, ntemps, d)
        season_cut += float(np.clip(tb - normal, 0, 1).mean())
        season_heat += float(np.maximum(0.0, tb - normal).mean())
        d += timedelta(days=1)
    setpoint = {"today_kwh": cut_today, "today_pct": 100 * cut_today / heat_today if heat_today > 0 else None,
                "season_end": end.isoformat(), "season_kwh": _rng3(area * season_cut, pb),
                "season_pct": 100 * season_cut / season_heat if season_heat > 0 else None}
    if price_per_mj:
        setpoint["season_won"] = {k: v * 3.6 * price_per_mj for k, v in setpoint["season_kwh"].items()}

    next_mean = float(np.mean([w["mean_c"] for w in week]))
    status = ("heating" if next_mean < tb - SEASON_MARGIN else "off" if next_mean > tb + SEASON_MARGIN else "shoulder")
    return {
        "inputs": {"area_m2": area, "year_built": year_built, "tenure": tenure, "price_per_mj": price_per_mj, "today": today.isoformat()},
        "archetype": {"tb_c": tb, "slope_b": pb, "base_a": pa, "n_complexes": params["n_complexes"]},
        "season": {"status": status, "next7_mean_c": next_mean, "tb_c": tb, "margin_c": SEASON_MARGIN},
        "today": dict(first, base_kwh=_rng3(area, pa)),
        "week": week,
        "week_vs_normal_pct": 100 * (wk_hdd / wk_norm - 1) if wk_norm > 0.5 else None,
        "setpoint_minus_1c": setpoint,
        "ventilation": ventilation(aq, forecast, today, area, heat_today),
        "assumptions": {"indoor_c": INDOOR_C, "ceiling_m": CEILING_M, "exchanges_per_10min": EXCHANGES_10MIN,
                        "pm25_max": PM25_MAX, "pm10_max": PM10_MAX, "vent_hours": [VENT_HOURS.start, VENT_HOURS.stop - 1]},
    }


def live_guide(**kw) -> dict:
    if not PARAMS.exists():
        raise FileNotFoundError("run `uv run python -m airlab.apt_guide calibrate` first")
    params = json.loads(PARAMS.read_text())
    forecast, aq = fetch_live_cached()
    result = guide(params, forecast, aq, load_normals(), **kw)
    result["sources"] = {"forecast": "Open-Meteo Forecast API", "air_quality": "Open-Meteo Air Quality API (CAMS)",
                         "normals": "Open-Meteo Historical (ERA5) 1996–2025", "location": "서울시청 37.57N 126.98E",
                         "retrieved": datetime.now().isoformat(timespec="minutes")}
    return result


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("command", nargs="?", default="guide", choices=["guide", "calibrate"])
    ap.add_argument("--area", type=float, default=84.0)
    ap.add_argument("--year", type=int, default=2005)
    ap.add_argument("--tenure", default="분양", choices=["분양", "임대", "기타"])
    ap.add_argument("--price-per-mj", type=float, default=None)
    args = ap.parse_args()
    if args.command == "calibrate":
        p = calibrate()
        print(json.dumps({k: p[k] for k in p if k != "balance"} | {"tb": p["balance"]["tb"], "tb_ci95": p["balance"]["ci95"]},
                         ensure_ascii=False, indent=2))
        return
    g = live_guide(area=args.area, year_built=args.year, tenure=args.tenure, price_per_mj=args.price_per_mj)
    print(json.dumps({k: v for k, v in g.items() if k != "week"} | {"week": [{k: w[k] for k in ("date", "mean_c", "vs_normal_pct")} for w in g["week"]]},
                     ensure_ascii=False, indent=2, default=float))


if __name__ == "__main__":
    main()
