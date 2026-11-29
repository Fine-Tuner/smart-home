"""Fetch building-registry and weather inputs for the Magok M-Valley complexes in Seoul OA-22837.

uv run python -m scripts.fetch_magok

Needs DATA_GO_KR_KEY in .env (K-apt basis V5 + 건축HUB 건축물대장). Writes data/korea_apt/raw/magok_*.json.
The hourly household energy ZIP itself (OA-22837, 571 MB) is downloaded separately into .cache/korea_apt/magok/.
"""

from __future__ import annotations

import json
import urllib.parse
import urllib.request
from pathlib import Path

from scripts.fetch_seoul_apt_monthly import BASIS, call

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "data" / "korea_apt" / "raw"

# OA-22837 block code -> K-apt complex code (matched by name and household count in OA-15818).
COMPLEXES = {
    "MG02": "A15721009",  # 마곡엠밸리2단지, 408세대, 2014
    "MG03": "A15721011",  # 마곡엠밸리3단지, 315세대, 2014
    "MG04": "A15721008",  # 마곡엠밸리4단지, 420세대, 2014
    "MG09": "A10024426",  # 마곡엠밸리9단지, 1529세대, 2021
    "MG14": "A15721010",  # 마곡엠밸리14단지, 1270세대, 2014
}
# K-apt addresses for MG02/04/14 carry block numbers (마곡동 2/4/14), not lot numbers. These lots were found by
# scanning 마곡동 700-780 in the 건축물대장 title API and matching bldNm and road address (2026-11-28).
JIBUN = {"MG02": ("0735", "0000"), "MG03": ("0736", "0000"), "MG04": ("0738", "0000"),
         "MG09": ("0744", "0000"), "MG14": ("0750", "0000")}
REGISTRY_OPS =["getBrTitleInfo", "getBrExposPubuseAreaInfo"]
WEATHER_VARS = (
    "temperature_2m,relative_humidity_2m,wind_speed_10m,wind_direction_10m,"
    "shortwave_radiation,direct_normal_irradiance,diffuse_radiation,cloud_cover"
)


def items(data: dict | None) -> list[dict]:
    if not data:
        return []
    body = data["response"]["body"]
    it = body.get("item") or (body.get("items") or {}).get("item") or []  # basis V5 uses body.item
    return [it] if isinstance(it, dict) else it



def registry(bjd: str, bun: str, ji: str, op: str) -> list[dict]:
    rows: list[dict] = []
    page = 1
    while True:
        params = dict(sigunguCd=bjd[:5], bjdongCd=bjd[5:], platGbCd="0", bun=bun, ji=ji, numOfRows="100", pageNo=str(page))
        data = call("BldRgstHubService/" + op, params)
        got = items(data)
        rows += got
        total = int(data["response"]["body"].get("totalCount") or 0) if data else 0
        if not got or len(rows) >= total:
            return rows
        page += 1


def main() -> None:
    OUT.mkdir(parents=True, exist_ok=True)
    basis = {}
    for block, code in COMPLEXES.items():
        item = items(call(BASIS, dict(kaptCode=code)))
        basis[block] = item[0] if item else {}
        print(block, basis[block].get("kaptName"), basis[block].get("kaptAddr"), flush=True)
    (OUT / "magok_kapt_basis.json").write_text(json.dumps(basis, ensure_ascii=False, indent=1))

    for block, b in basis.items():
        bun, ji = JIBUN[block]
        for op in REGISTRY_OPS:
            path = OUT / f"magok_{block}_{op}.json"
            if path.exists() and json.loads(path.read_text()):
                continue
            rows = registry(b["bjdCode"], bun, ji, op)
            path.write_text(json.dumps(rows, ensure_ascii=False))
            print(block, op, len(rows), flush=True)

    # Centroid of the five complexes (OA-15818 coordinates span 37.558-37.569 N, 126.819-126.824 E).
    q = dict(latitude=37.564, longitude=126.822, start_date="2024-12-01", end_date="2025-11-25",
             timezone="Asia/Seoul", hourly=WEATHER_VARS)
    url = "https://archive-api.open-meteo.com/v1/archive?" + urllib.parse.urlencode(q)
    with urllib.request.urlopen(url, timeout=120) as resp:
        (OUT / "openmeteo_magok_2025_hourly.json").write_bytes(resp.read())
    print("weather ok")


if __name__ == "__main__":
    main()
