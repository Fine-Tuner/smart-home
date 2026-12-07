"""Building footprints from V-World (국토교통부 디지털트윈국토) data API: 도로명주소 건물 LT_C_SPBD, with the building
name, its sub-name (e.g. "103동"), above-ground floors and a management number that starts with the lot code (PNU).

One complex = one box query (at most 2 km2, the API limit) around its K-apt point, a few pages of 1,000 features.
The 동 of the complex are the features whose management number starts with the registry lot's 법정동 + 본번, or whose
name contains the complex name. Key: VWORLD_KEY in .env.
"""

from __future__ import annotations

import json
import math
import re
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

import numpy as np

from airlab import osm_buildings as ob

ROOT = Path(__file__).resolve().parents[1]
API = "https://api.vworld.kr/req/data"
LAYER = "LT_C_SPBD"
MAX_HALF_M = 700.0  # half side of the query box: 1.4 km x 1.4 km = 1.96 km2 < 2 km2
RETRIES = 5


class VWorldError(RuntimeError):
    pass


def load_key() -> str | None:
    env = ROOT / ".env"
    if env.exists():
        for line in env.read_text().splitlines():
            if line.startswith("VWORLD_KEY="):
                return line.split("=", 1)[1].strip() or None
    return None


def _get(params: dict, key: str) -> dict:
    url = API + "?" + urllib.parse.urlencode(dict(params, key=key))
    last = ""
    for attempt in range(RETRIES):
        try:
            req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0 (smart-home)"})
            with urllib.request.urlopen(req, timeout=60) as resp:
                r = json.loads(resp.read().decode("utf-8"))["response"]
            if r["status"] in ("OK", "NOT_FOUND"):
                return r
            err = r.get("error") or {}
            if err.get("code") in ("INVALID_KEY", "INCORRECT_KEY", "UNAVAILABLE_KEY", "OVER_REQUEST_LIMIT"):
                raise VWorldError(f"{err.get('code')}: {err.get('text')}")
            last = str(err)
        except (urllib.error.URLError, TimeoutError, json.JSONDecodeError, KeyError) as e:
            last = type(e).__name__
        time.sleep(1 + attempt)
    raise VWorldError(last)


def box(lat: float, lon: float, half_m: float, key: str) -> list[dict]:
    """Every LT_C_SPBD feature in a square box around a point."""
    half_m = min(half_m, MAX_HALF_M)
    dlat, dlon = half_m / 110540.0, half_m / (111320.0 * math.cos(math.radians(lat)))
    out, page = [], 1
    while True:
        r = _get(dict(service="data", request="GetFeature", data=LAYER, format="json", size="1000", page=str(page),
                      crs="EPSG:4326", geomFilter=f"BOX({lon - dlon},{lat - dlat},{lon + dlon},{lat + dlat})"), key)
        if r["status"] != "OK":
            return out
        out += r["result"]["featureCollection"]["features"]
        if page >= int(r["page"]["total"]):
            return out
        page += 1


def rings(feature: dict) -> list[list[tuple[float, float]]]:
    """Outer rings (lon, lat) of a Polygon or MultiPolygon feature."""
    g = feature["geometry"]
    polys = g["coordinates"] if g["type"] == "MultiPolygon" else [g["coordinates"]]
    return [[tuple(p) for p in poly[0]] for poly in polys if poly and len(poly[0]) >= 4]


def _core(name: str) -> str:
    return re.sub(r"(아파트|\s|\(.*?\))", "", name or "")


def complex_features(features: list[dict], name: str, lot_prefix: str = "") -> list[dict]:
    """Features of one complex: management number starts with the lot's 법정동 + 본번 (15 digits), or the building
    name contains the complex name."""
    core = _core(name)
    out = []
    for f in features:
        p = f["properties"]
        sn = p.get("bd_mgt_sn") or ""
        if (lot_prefix and sn.startswith(lot_prefix)) or (core and core in _core(p.get("buld_nm") or "")):
            out.append(f)
    return out


def dong_parts(features: list[dict]) -> dict[str, dict]:
    """동 key -> {"rings": [...], "floors": int} from the features' sub-names ("103동")."""
    out: dict[str, dict] = {}
    for f in features:
        p = f["properties"]
        # the 동 is usually the sub-name ("103동"), sometimes the end of the name ("주공아파트 503동", 잠실5단지)
        k = ob.dong_no((p.get("buld_nm_dc") or "").strip(), "") or ob.dong_no((p.get("buld_nm") or "").strip(), "")
        if not k:
            continue
        d = out.setdefault(k, dict(rings=[], floors=0))
        d["rings"] += rings(f)
        d["floors"] = max(d["floors"], int(f["properties"].get("gro_flo_co") or 0))
    return out


def ring_xy(ring, lat0: float, lon0: float) -> np.ndarray:
    p = np.array(ring, float)
    return np.column_stack([(p[:, 0] - lon0) * math.cos(math.radians(lat0)) * 111320.0, (p[:, 1] - lat0) * 110540.0])


def shape_of(parts: list, lat0: float, lon0: float) -> tuple[dict, float]:
    """(osm_buildings.shape of the 동, footprint area m2), joining several rings by their hull as for OSM."""
    xy = [ring_xy(r, lat0, lon0) for r in parts]
    area = sum(ob._area(r) for r in xy)
    if len(xy) == 1:
        return ob.shape(xy[0]), area
    return ob.shape(ob.hull(np.vstack([r[:-1] for r in xy])), area), area
