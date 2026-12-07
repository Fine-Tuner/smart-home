"""Seoul building footprints from an OpenStreetMap extract (docs/model-spec-v1.1.md §1): facade azimuth and plan
shape of each apartment 동. Footprints © OpenStreetMap contributors (ODbL).

    uv run python -m airlab.osm_buildings   # .cache/osm/south-korea-latest.osm.pbf -> .cache/osm/seoul_buildings.npz

The extract is Geofabrik's south-korea-latest.osm.pbf (refresh it monthly with the registry). Only buildings inside
the Seoul box are kept, as outer rings in lon/lat with their name, house number, height and levels.
"""

from __future__ import annotations

import math
import re
import sys
from functools import lru_cache
from pathlib import Path

import numpy as np

from airlab.magok_geom import azimuth, front_frame

ROOT = Path(__file__).resolve().parents[1]
DIR = ROOT / ".cache" / "osm"
PBF = DIR / "south-korea-latest.osm.pbf"
NPZ = DIR / "seoul_buildings.npz"
BOX = (37.40, 126.70, 37.73, 127.30)  # lat0, lon0, lat1, lon1: Seoul with a margin
MIN_ASPECT = 1.3  # long side / short side: 판상형 at or above, 탑상형 below (spec v1.1 §1)
MIN_FILL = 0.7  # footprint area / bounding rectangle: below this the 동 is bent (ㄱ, ㄷ) and the rule says nothing
#   (신길삼성 1동, a 19-line corridor block, has aspect 1.01 because its footprint is bent; 2026-12-07)
SIDE_FACING = 67.5  # front more than this off south: which side is the living room is not decided by the rule
CELL = 0.005  # grid cell in degrees for radius queries
PART_GAP = 60.0  # m: same-numbered footprints this close are parts of one 동 (마곡엠밸리2단지 201동 is two ways)
DIRS = ("N", "NE", "E", "SE", "S", "SW", "W", "NW")


def extract(pbf: Path = PBF, out: Path = NPZ, box=BOX) -> int:
    import osmium

    lat0, lon0, lat1, lon1 = box
    rings, off, names, nums, height, levels = [], [0], [], [], [], []

    class H(osmium.SimpleHandler):
        def area(self, a):
            if "building" not in a.tags:
                return
            try:
                ring = next(iter(a.outer_rings()))
                pts = [(n.lon, n.lat) for n in ring]
            except (StopIteration, osmium.InvalidLocationError, RuntimeError):
                return
            if len(pts) < 4:
                return
            lo, la = pts[0]
            if not (lat0 <= la <= lat1 and lon0 <= lo <= lon1):
                return
            rings.extend(pts)
            off.append(len(rings))
            t = a.tags
            names.append(t.get("name", ""))
            nums.append(t.get("addr:housenumber", ""))
            height.append(_num(t.get("height")))
            levels.append(_num(t.get("building:levels")))

    H().apply_file(str(pbf), locations=True, idx="flex_mem")
    xy = np.array(rings, dtype=np.float64)
    np.savez_compressed(out, lonlat=xy.astype(np.float32), off=np.array(off, dtype=np.int64),
                        name=np.array(names), num=np.array(nums), height=np.array(height, np.float32),
                        levels=np.array(levels, np.float32))
    return len(names)


def _num(v) -> float:
    m = re.findall(r"[\d.]+", v or "")
    try:
        return float(m[0]) if m else math.nan
    except ValueError:
        return math.nan


class Footprints:
    """Building rings with a coarse grid for radius queries; coordinates in metres around a reference point."""

    def __init__(self, path: Path = NPZ):
        z = np.load(path)
        self.lonlat, self.off = z["lonlat"].astype(np.float64), z["off"]
        self.name, self.num = z["name"], z["num"]
        self.height, self.levels = z["height"], z["levels"]
        first = self.lonlat[self.off[:-1]]
        self.cell = {}
        for i, (lo, la) in enumerate(first):
            self.cell.setdefault((int(la / CELL), int(lo / CELL)), []).append(i)

    def __len__(self) -> int:
        return len(self.name)

    def near(self, lat: float, lon: float, radius_m: float) -> list[int]:
        k = int(radius_m / (CELL * 88000)) + 1
        ci, cj = int(lat / CELL), int(lon / CELL)
        return [i for di in range(-k, k + 1) for dj in range(-k, k + 1) for i in self.cell.get((ci + di, cj + dj), [])]

    def ring_xy(self, i: int, lat0: float, lon0: float) -> np.ndarray:
        p = self.lonlat[self.off[i]:self.off[i + 1]]
        return np.column_stack([(p[:, 0] - lon0) * math.cos(math.radians(lat0)) * 111320.0,
                                (p[:, 1] - lat0) * 110540.0])


@lru_cache(maxsize=1)
def footprints() -> Footprints | None:
    return Footprints() if NPZ.exists() else None


def _area(ring: np.ndarray) -> float:
    x, y = ring[:, 0], ring[:, 1]
    return abs(float(np.sum(x[:-1] * y[1:] - x[1:] * y[:-1]))) / 2


def dong_no(name: str, num: str) -> str:
    """'래미안장안 103동' / '가람아파트107동' / '제503동' / addr:housenumber '103' -> the number; a lone letter name
    ('A동', '가동') -> the letter; '' otherwise ('상가동', '관리동')."""
    name = name or ""
    m = re.search(r"(\d{1,4})\s*동\s*$", name)
    if m:
        return m.group(1)
    m = re.fullmatch(r"\s*([A-Za-z]|[가-하])\s*동\s*", name)
    if m:
        return m.group(1).upper()
    return (num or "").strip() if re.fullmatch(r"\d{1,4}", (num or "").strip()) else ""


def _parts(items: list[tuple[int, np.ndarray, float]]) -> list[tuple[tuple[int, ...], np.ndarray, float]]:
    """Same-numbered footprints within PART_GAP of each other joined into one 동: (indices, centre, total area)."""
    groups: list[list[tuple[int, np.ndarray, float]]] = []
    for it in items:
        near = [g for g in groups if any(np.linalg.norm(it[1] - o[1]) <= PART_GAP for o in g)]
        merged = [it] + [o for g in near for o in g]
        groups = [g for g in groups if g not in near] + [merged]
    out = []
    for g in groups:
        area = sum(o[2] for o in g)
        centre = sum(o[1] * o[2] for o in g) / area if area > 0 else g[0][1]
        out.append((tuple(sorted(o[0] for o in g)), centre, area))
    return out


def hull(points: np.ndarray) -> np.ndarray:
    """Closed convex hull ring (monotone chain) of footprint parts, for the facing and aspect of the whole 동."""
    pts = sorted(set(map(tuple, np.round(points, 3))))
    if len(pts) < 3:
        return np.array(pts + pts[:1])

    def half(seq):
        out: list = []
        for p in seq:
            while len(out) >= 2 and ((out[-1][0] - out[-2][0]) * (p[1] - out[-2][1])
                                     - (out[-1][1] - out[-2][1]) * (p[0] - out[-2][0])) <= 0:
                out.pop()
            out.append(p)
        return out

    ring = half(pts)[:-1] + half(pts[::-1])[:-1]
    return np.array(ring + ring[:1], float)


def match(fp: Footprints, lat: float, lon: float, dongs: dict[str, float], households: int) -> dict[str, tuple]:
    """Registry 동 key -> footprint indices (one 동 can be several ways). Candidates within a radius that grows with
    the complex (a fixed 400 m found 40 of 84 동 at Helio City, spec v1.1 §1); among same-numbered candidates, the
    compact set whose areas best match the registry 건축면적 (0.5-2x) wins, as in airlab/magok_geom.match_block."""
    radius = 350.0 + 8.0 * math.sqrt(max(households, 1))
    raw: dict[str, list[tuple[int, np.ndarray, float]]] = {}
    for i in fp.near(lat, lon, radius):
        k = dong_no(str(fp.name[i]), str(fp.num[i]))
        if k in dongs:
            ring = fp.ring_xy(i, lat, lon)
            c = ring[:-1].mean(0)
            if np.hypot(*c) <= radius:
                raw.setdefault(k, []).append((i, c, _area(ring)))
    cand = {k: _parts(v) for k, v in raw.items()}
    if not cand:
        return {}
    def misfit(k, o) -> float:  # footprint area vs the registry 건축면적, in log units
        return abs(math.log(o[2] / dongs[k])) if dongs[k] > 0 and o[2] > 0 else 0.0

    anchor = min(cand, key=lambda k: len(cand[k]))
    best, best_cost = {}, math.inf
    for a in cand[anchor]:
        pick = {anchor: a}
        for k, opts in cand.items():
            if k != anchor:  # nearest by distance and area together, so a small shed of the same number loses
                pick[k] = min(opts, key=lambda o: misfit(k, o) + float(np.linalg.norm(o[1] - a[1])) / 200.0)
        spread = max(float(np.linalg.norm(o[1] - a[1])) for o in pick.values())
        cost = sum(misfit(k, o) for k, o in pick.items()) + spread / 200.0
        if cost < best_cost:
            best, best_cost = pick, cost
    return {k: o[0] for k, o in best.items() if dongs[k] <= 0 or 0.5 <= o[2] / dongs[k] <= 2.0}


def shape(ring: np.ndarray, area: float | None = None) -> dict:
    """Front azimuth (the more southern long side, degrees from north), aspect ratio, how much of its bounding
    rectangle the footprint fills, the plan shape ("slab" 판상형 | "tower" 탑상형 | "other" bent) and the 8-point
    facing when the rule can tell the front (판상형, front within 67.5 degrees of south). area: the parts' total
    when ring is their hull."""
    _, normal, _, half_len, half_depth = front_frame(ring)
    az = azimuth(normal)
    aspect = half_len / half_depth if half_depth > 0 else math.inf
    fill = (area if area is not None else _area(ring)) / (4 * half_len * half_depth) if half_len * half_depth > 0 else 0.0
    kind = "other" if fill < MIN_FILL else "slab" if aspect >= MIN_ASPECT else "tower"
    facing = DIRS[int(round(az / 45.0)) % 8] if kind == "slab" and abs(az - 180.0) <= SIDE_FACING else ""
    return dict(az=round(az, 1), aspect=round(aspect, 2), fill=round(fill, 2), shape=kind, facing=facing)


if __name__ == "__main__":
    if not PBF.exists():
        sys.exit(f"missing {PBF}: download Geofabrik south-korea-latest.osm.pbf there first")
    print(extract(), "buildings in the Seoul box ->", NPZ)
