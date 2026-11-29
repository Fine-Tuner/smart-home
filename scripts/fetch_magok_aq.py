"""Fetch hourly outdoor PM2.5 for the heating-season weather site (docs/iaq-spec-v0.md §2.1).

uv run python -m scripts.fetch_magok_aq

Open-Meteo air-quality API (CAMS reanalysis/forecast archive, no key). Same coordinates as the weather file of
airlab.spec_v1. Writes data/korea_apt/raw/openmeteo_magok_2024_25_aq.json. AirKorea station data would be better
(measured) but needs a data.go.kr key; this is the v0 stand-in.
"""

from __future__ import annotations

import json
import urllib.parse
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "data" / "korea_apt" / "raw" / "openmeteo_magok_2024_25_aq.json"
LAT, LON = 37.5675, 126.8274  # airlab.spec_v1.LAT, LON


def main() -> None:
    q = urllib.parse.urlencode({"latitude": LAT, "longitude": LON, "hourly": "pm2_5,pm10",
                                "start_date": "2024-12-01", "end_date": "2025-02-28", "timezone": "Asia/Seoul"})
    with urllib.request.urlopen(f"https://air-quality-api.open-meteo.com/v1/air-quality?{q}", timeout=60) as r:
        data = json.loads(r.read())
    OUT.write_text(json.dumps(data) + "\n")
    pm = [v for v in data["hourly"]["pm2_5"] if v is not None]
    print(f"{OUT.name}: {len(data['hourly']['time'])} hours, {len(pm)} with PM2.5, mean {sum(pm) / len(pm):.1f} ug/m3")


if __name__ == "__main__":
    main()
