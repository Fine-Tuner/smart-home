"""Fetch the summer weather inputs of the cooling model (docs/cooling-spec-v1.md §2.10, §8 item 3).

uv run python -m scripts.fetch_cooling_weather

Open-Meteo archive API (no key), the same request point as the 2025 file of scripts/fetch_magok.py, so Open-Meteo
returns the same grid cell (37.57469 N, 126.84 E):

- data/korea_apt/raw/openmeteo_magok_2025_precip.json: hourly precipitation for the span of
  openmeteo_magok_2025_hourly.json (2024-12-01 - 2025-11-25). That file has no precipitation, which the window rule
  (spec §1.3) needs.
- data/korea_apt/raw/openmeteo_magok_2020_summer_hourly.json: every variable of the 2025 file plus precipitation for
  the comparison summer, 2020-05-01 - 2020-10-01 (the model uses 05-08 - 09-30; the margin covers the hour stamps).
"""

from __future__ import annotations

import json
import urllib.parse
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "data" / "korea_apt" / "raw"
LAT, LON = 37.564, 126.822  # request point of scripts/fetch_magok.py (centroid of the five Magok complexes)
# scripts/fetch_magok.WEATHER_VARS, copied: importing that module needs the data.go.kr key in .env
WEATHER_VARS = (
    "temperature_2m,relative_humidity_2m,wind_speed_10m,wind_direction_10m,"
    "shortwave_radiation,direct_normal_irradiance,diffuse_radiation,cloud_cover"
)
FILES = {
    "openmeteo_magok_2025_precip.json": ("2024-12-01", "2025-11-25", "precipitation"),
    "openmeteo_magok_2020_summer_hourly.json": ("2020-05-01", "2020-10-01", WEATHER_VARS + ",precipitation"),
}


def fetch(start: str, end: str, hourly: str) -> dict:
    q = dict(latitude=LAT, longitude=LON, start_date=start, end_date=end, timezone="Asia/Seoul", hourly=hourly)
    url = "https://archive-api.open-meteo.com/v1/archive?" + urllib.parse.urlencode(q)
    with urllib.request.urlopen(url, timeout=120) as r:
        return json.loads(r.read())


def main() -> None:
    for name, (start, end, hourly) in FILES.items():
        data = fetch(start, end, hourly)
        (OUT / name).write_text(json.dumps(data) + "\n")
        h = data["hourly"]
        rain = [v for v in h["precipitation"] if v is not None]
        print(f"{name}: grid {data['latitude']}, {data['longitude']}; {len(h['time'])} hours {h['time'][0]} - "
              f"{h['time'][-1]}; precipitation {sum(rain):.0f} mm over {len(rain)} hours, "
              f"{sum(v > 0 for v in rain)} wet hours")


if __name__ == "__main__":
    main()
