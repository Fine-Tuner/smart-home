"""Building geometry for Magok units: facade azimuth and obstruction horizon from OpenStreetMap footprints.

Protocol: docs/magok-shade-protocol.md. Footprints: data/korea_apt/raw/osm_magok_buildings.json
(OpenStreetMap contributors, ODbL). Heights of the Magok buildings come from 건축물대장 (heit).
"""

from __future__ import annotations

import json
import math
import re
from collections import defaultdict
from dataclasses import dataclass
from itertools import product
from pathlib import Path

import numpy as np

from airlab.magok_data import BLOCKS, RAW, Unit

OSM = RAW / "osm_magok_buildings.json"
LAT0, LON0 = 37.565, 126.825
LEVEL_H, DEFAULT_H = 3.0, 6.0
RADIUS = 400.0
WINDOW_Z = 1.2
MIN_ASPECT = 1.3  # below this the long side is arbitrary; assume a south front (protocol amendment)
OVERPASS_QUERY = '[out:json][timeout:90];way["building"](37.545,126.800,37.580,126.850);out tags geom;'


def to_xy(lat, lon):
    return ((np.asarray(lon) - LON0) * math.cos(math.radians(LAT0)) * 111320.0, (np.asarray(lat) - LAT0) * 110540.0)


@dataclass
class Building:
    poly: np.ndarray  # (k, 2) closed ring, metres east/north
    height: float
    name: str
    height_source: str

    @property
    def area(self) -> float:
        x, y = self.poly[:, 0], self.poly[:, 1]
        return abs(float(np.sum(x[:-1] * y[1:] - x[1:] * y[:-1]))) / 2

    @property
    def centroid(self) -> np.ndarray:
        return self.poly[:-1].mean(0)


def load_buildings(path: Path = OSM) -> list[Building]:
    out = []
    for e in json.loads(path.read_text())["elements"]:
        g = e.get("geometry")
        if not g or len(g) < 4:
            continue
        x, y = to_xy([p["lat"] for p in g], [p["lon"] for p in g])
        t = e.get("tags", {})
        h, src = None, "default"
        try:
            h, src = float(re.findall(r"[\d.]+", t["height"])[0]), "osm_height"
        except (KeyError, IndexError, ValueError):
            try:
                h, src = float(t["building:levels"]) * LEVEL_H, "osm_levels"
            except (KeyError, ValueError):
                h = DEFAULT_H
        out.append(Building(np.column_stack([x, y]), h, t.get("name", ""), src))
    return out


def registry_dongs(block: str) -> dict[str, dict]:
    rows = json.loads((RAW / f"magok_{block}_getBrTitleInfo.json").read_text())
    out = {}
    for r in rows:
        m = re.match(r"(\d+)동$", r["dongNm"])
        if r["mainAtchGbCd"] == "0" and m:
            out[m.group(1)] = dict(height=float(r["heit"]), floors=int(r["grndFlrCnt"]), arch_area=float(r["archArea"]))
    return out


def match_block(block: str, buildings: list[Building]) -> dict[str, int]:
    """Registry dong number -> OSM building index. Picks the spatially compact candidate set whose footprint areas
    best match the registry when a dong number appears more than once nearby."""
    reg = registry_dongs(block)
    cand = defaultdict(list)
    for i, b in enumerate(buildings):
        num = b.name.rstrip("동").strip()
        if num in reg:
            cand[num].append(i)
    names = [k for k in reg if cand[k]]
    best, best_cost = None, math.inf
    # anchor on each candidate of the rarest name, then take the nearest candidate of every other name
    anchor = min(names, key=lambda k: len(cand[k]))
    for a in cand[anchor]:
        pick = {anchor: a}
        c0 = buildings[a].centroid
        for k in names:
            if k != anchor:
                pick[k] = min(cand[k], key=lambda i: np.linalg.norm(buildings[i].centroid - c0))
        spread = max(np.linalg.norm(buildings[i].centroid - c0) for i in pick.values())
        mismatch = sum(abs(math.log(buildings[pick[k]].area / reg[k]["arch_area"])) for k in pick)
        cost = mismatch + spread / 200.0
        if cost < best_cost:
            best, best_cost = pick, cost
    return best or {}


def front_frame(poly: np.ndarray):
    """Minimum-area bounding rectangle. Returns (centre, normal, axis, half_len, half_depth); the normal points to
    the more southern long side, the axis runs left to right for a viewer facing the front."""
    pts = poly[:-1]
    best = None
    for deg in np.arange(0, 180, 0.5):
        a = math.radians(deg)
        u = np.array([math.cos(a), math.sin(a)])
        v = np.array([-u[1], u[0]])
        pu, pv = pts @ u, pts @ v
        area = np.ptp(pu) * np.ptp(pv)
        if best is None or area < best[0]:
            best = (area, u, v, pu, pv)
    _, u, v, pu, pv = best
    if np.ptp(pu) < np.ptp(pv):
        u, v, pu, pv = v, -u, pv, -pu
    centre = u * (pu.max() + pu.min()) / 2 + v * (pv.max() + pv.min()) / 2
    normal = v if v[1] < 0 else -v
    axis = np.array([-normal[1], normal[0]])  # normal rotated +90 degrees: west to east for a south face
    return centre, normal, axis, np.ptp(pu) / 2, np.ptp(pv) / 2


def azimuth(vec: np.ndarray) -> float:
    return math.degrees(math.atan2(vec[0], vec[1])) % 360


def _edges(buildings: list[Building], skip: int, centre: np.ndarray):
    a, b, h = [], [], []
    for i, bl in enumerate(buildings):
        if i == skip or np.linalg.norm(bl.centroid - centre) > RADIUS + 100:
            continue
        a.append(bl.poly[:-1])
        b.append(bl.poly[1:])
        h.append(np.full(len(bl.poly) - 1, bl.height))
    return np.concatenate(a), np.concatenate(b), np.concatenate(h)


def ray_hits(p: np.ndarray, normal_az: float, ea, eb):
    """Distance along each of 180 rays (relative azimuth -89.5..89.5) to each edge; inf if missed or beyond RADIUS."""
    rel = np.radians(np.arange(-90, 90) + 0.5)
    az = math.radians(normal_az) + rel
    d = np.column_stack([np.sin(az), np.cos(az)])  # (R, 2)
    e = eb - ea  # (E, 2)
    w = ea - p  # (E, 2)
    den = d[:, None, 0] * e[None, :, 1] - d[:, None, 1] * e[None, :, 0]  # cross(d, e)
    with np.errstate(divide="ignore", invalid="ignore"):
        t = (w[None, :, 0] * e[None, :, 1] - w[None, :, 1] * e[None, :, 0]) / den
        s = (w[None, :, 0] * d[:, None, 1] - w[None, :, 1] * d[:, None, 0]) / den
    ok = (np.abs(den) > 1e-9) & (t > 0.5) & (s >= 0) & (s <= 1) & (t <= RADIUS)
    return np.where(ok, t, np.inf)


def horizon(t: np.ndarray, heights: np.ndarray, z: float) -> np.ndarray:
    """Obstruction elevation (radians) per ray for an observer at height z."""
    with np.errstate(divide="ignore", invalid="ignore"):
        ang = np.where(np.isfinite(t), np.arctan2(heights[None, :] - z, t), -np.inf)
    return np.clip(ang.max(1), 0, None)


@dataclass
class UnitGeometry:
    front_az: np.ndarray  # degrees
    front_h: np.ndarray  # (unit, 180) radians
    back_h: np.ndarray
    matched: np.ndarray  # bool
    aspect: np.ndarray  # footprint long/short side
    report: dict


def unit_geometry(units: list[Unit], buildings: list[Building] | None = None) -> UnitGeometry:
    buildings = buildings or load_buildings()
    n = len(units)
    front_az = np.full(n, 180.0)
    front_h = np.zeros((n, 180))
    back_h = np.zeros((n, 180))
    matched = np.zeros(n, bool)
    aspect = np.full(n, np.nan)
    report = {"blocks": {}, "height_sources": dict(defaultdict(int))}
    src = defaultdict(int)
    for b in buildings:
        src[b.height_source] += 1
    report["height_sources"] = dict(src)
    lines_per = defaultdict(set)
    for u in units:
        lines_per[(u.block, u.dong)].add(u.line)
    for block in BLOCKS:
        reg = registry_dongs(block)
        match = match_block(block, buildings)
        report["blocks"][block] = dict(registry_dongs=len(reg), matched=len(match),
                                       area_ratio={k: round(buildings[i].area / reg[k]["arch_area"], 2)
                                                   for k, i in match.items()})
        for num, bi in match.items():
            bl = buildings[bi]
            bl.height = reg[num]["height"]
            bl.height_source = "registry"
        for num, bi in match.items():
            bl = buildings[bi]
            code = num.zfill(4)
            idx = [k for k, u in enumerate(units) if u.block == block and u.dong == code]
            if not idx:
                continue
            centre, normal, axis, half_len, half_dep = front_frame(bl.poly)
            asp = half_len / half_dep
            if asp < MIN_ASPECT:  # square-ish: keep the frame for positions, face due south
                normal, axis = np.array([0.0, -1.0]), np.array([1.0, 0.0])
                half_len = half_dep = max(half_len, half_dep)
            ea, eb, eh = _edges(buildings, bi, centre)
            nlines = max(lines_per[(block, code)])
            fh = reg[num]["height"] / reg[num]["floors"]
            cache = {}
            for k in idx:
                u = units[k]
                s = -half_len + 2 * half_len * (u.line - 0.5) / nlines
                key = u.line
                if key not in cache:
                    pf = centre + axis * s + normal * (half_dep + 0.5)
                    pb = centre + axis * s - normal * (half_dep + 0.5)
                    cache[key] = (ray_hits(pf, azimuth(normal), ea, eb), ray_hits(pb, azimuth(-normal), ea, eb))
                tf, tb = cache[key]
                z = (u.floor - 1) * fh + WINDOW_Z
                front_az[k] = azimuth(normal)
                front_h[k] = horizon(tf, eh, z)
                back_h[k] = horizon(tb, eh, z)
                matched[k] = True
                aspect[k] = asp
    return UnitGeometry(front_az, front_h, back_h, matched, aspect, report)


def sky_view(h: np.ndarray) -> np.ndarray:
    rel = np.radians(np.arange(-90, 90) + 0.5)
    return np.sum(np.cos(rel) * (np.pi / 4 - h / 2 - np.sin(2 * h) / 4), axis=-1) * np.radians(1) / np.pi


if __name__ == "__main__":
    from airlab.magok_data import registry_units

    us = list(registry_units().values())
    g = unit_geometry(us)
    print(json.dumps(g.report, indent=1, ensure_ascii=False))
    print("matched units", int(g.matched.sum()), "of", len(us))
    print("front azimuth histogram", np.histogram(g.front_az[g.matched], bins=[90, 135, 165, 195, 225, 270])[0])
    sv = sky_view(g.front_h[g.matched])
    print("front sky view P10/50/90", np.percentile(sv, [10, 50, 90]).round(3))
