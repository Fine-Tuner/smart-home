"""OpenStreetMap vs V-World footprints for the auto-fill, on a sample of Seoul complexes. The building registry is
the reference: its 동 list, each 동's 건축면적 (archArea) and above-ground floors.

    uv run python -m airlab.footprint_compare   # -> artifacts/footprint-compare.json (network: data.go.kr, V-World)

Per complex: how many registry 동 each source finds; footprint area / 건축면적 (closer to 1 = the outline matches
the registered building); V-World floors vs the registry; facing and plan shape where both found the 동; and how many
buildings within 400 m carry a height (for shading later).
"""

from __future__ import annotations

import json
import math
from pathlib import Path
import random
import statistics
import time

import numpy as np

from airlab import osm_buildings as ob
from airlab import vworld_buildings as vb
from airlab.magok_rc import ART
from webapp import complexes
from webapp import registry as rg

SEED, N_RANDOM, MIN_HH = 0, 20, 300
FIXED = ("A13084101", "A15005603", "A15721009")  # 래미안장안, 신길삼성, 마곡엠밸리2단지 (checked by hand before)
OUT = ART / "footprint-compare.json"
REF = Path(__file__).resolve().parents[1] / "runs" / "registry" / "compare"  # registry reference per complex
NEAR_M = 400.0


def sample() -> list:
    pool = [c for c in complexes.load().values() if c.lat and c.lon and c.households >= MIN_HH and c.code not in FIXED]
    pool.sort(key=lambda c: c.code)
    return [complexes.get(k) for k in FIXED] + random.Random(SEED).sample(pool, N_RANDOM)


def lot_prefix(raw: dict) -> str:
    lot, bjd = raw["lot"], raw["basis"].get("bjdCode", "")
    return bjd + ("2" if lot.get("platGbCd") == "1" else "1") + lot["bun"] if bjd and lot.get("bun") else ""


def angle_diff(a: float, b: float) -> float:
    return abs((a - b + 180.0) % 360.0 - 180.0)


def reference(c, data_key: str) -> dict:
    """Registry 동 (건축면적, floors), households and lot prefix of one complex, cached under runs/registry/compare."""
    path = REF / f"{c.code}.json"
    if path.exists():
        return json.loads(path.read_text())
    raw = rg.fetch_complex(c.code, data_key)
    store = rg.summarize(raw)
    ref = dict(households=sum(len(u) for u in store["units"].values()), lot=raw["lot"], prefix=lot_prefix(raw),
               dongs={d: dict(arch=v["arch"], floors=v["floors"]) for d, v in store["dongs"].items()})
    REF.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(ref, ensure_ascii=False))
    return ref


def one(c, ref: dict, vw_key: str, fp) -> dict:
    t0 = time.time()
    households = ref["households"]
    rows = {d: dict(v) for d, v in ref["dongs"].items()}
    # OpenStreetMap, as the app does it
    for d, idx in ob.match(fp, c.lat, c.lon, {d: v["arch"] for d, v in rows.items()}, households).items():
        parts = [fp.ring_xy(i, c.lat, c.lon) for i in idx]
        area = sum(ob._area(p) for p in parts)
        s = ob.shape(parts[0]) if len(parts) == 1 else ob.shape(ob.hull(np.vstack([p[:-1] for p in parts])), area)
        rows[d]["osm"] = dict(s, area=round(area, 1))
    # V-World
    half = min(vb.MAX_HALF_M, 300.0 + 6.0 * math.sqrt(max(households, 1)))
    feats = vb.box(c.lat, c.lon, half, vw_key)
    mine = vb.complex_features(feats, c.name, ref["prefix"])
    for d, part in vb.dong_parts(mine).items():
        if d in rows:
            s, area = vb.shape_of(part["rings"], c.lat, c.lon)
            rows[d]["vw"] = dict(s, area=round(area, 1), floors=part["floors"])
    # height coverage of the surroundings (shading later)
    near_osm = [i for i in fp.near(c.lat, c.lon, NEAR_M)
                if np.hypot(*fp.ring_xy(i, c.lat, c.lon)[:-1].mean(0)) <= NEAR_M]
    osm_h = sum(1 for i in near_osm if not (math.isnan(fp.height[i]) and math.isnan(fp.levels[i])))
    near_vw = [f for f in feats if np.hypot(*vb.ring_xy(vb.rings(f)[0], c.lat, c.lon)[:-1].mean(0)) <= NEAR_M]
    vw_h = sum(1 for f in near_vw if int(f["properties"].get("gro_flo_co") or 0) > 0)
    return dict(code=c.code, name=c.name, households=households, lot=ref["lot"], seconds=round(time.time() - t0),
                dongs=rows, near=dict(osm=len(near_osm), osm_height=osm_h, vw=len(near_vw), vw_floors=vw_h),
                vw_features=len(feats), vw_complex_features=len(mine))


def summarize(runs: list[dict]) -> dict:
    out = dict(complexes=len(runs))
    n = sum(len(r["dongs"]) for r in runs)
    out["dongs"] = n
    for src in ("osm", "vw"):
        got = [v[src] | dict(arch=v["arch"]) for r in runs for v in r["dongs"].values() if src in v]
        ratio = [g["area"] / g["arch"] for g in got if g["arch"] > 0]
        out[src] = dict(matched=len(got), share=round(len(got) / n, 3) if n else 0,
                        complexes_all=sum(1 for r in runs if r["dongs"] and all(src in v for v in r["dongs"].values())),
                        complexes_none=sum(1 for r in runs if r["dongs"] and not any(src in v for v in r["dongs"].values())),
                        area_ratio_median=round(statistics.median(ratio), 3) if ratio else None,
                        area_within_20pct=round(sum(0.8 <= x <= 1.25 for x in ratio) / len(ratio), 3) if ratio else None,
                        shapes={k: sum(g["shape"] == k for g in got) for k in ("slab", "tower", "other")},
                        facing_filled=sum(bool(g["facing"]) for g in got))
    vw_fl = [(v["vw"]["floors"], v["floors"]) for r in runs for v in r["dongs"].values() if "vw" in v and v["floors"]]
    out["vw"]["floors_equal_registry"] = round(sum(a == b for a, b in vw_fl) / len(vw_fl), 3) if vw_fl else None
    both = [v for r in runs for v in r["dongs"].values() if "osm" in v and "vw" in v]
    slabs = [v for v in both if v["osm"]["shape"] == "slab" and v["vw"]["shape"] == "slab"]
    out["both"] = dict(n=len(both), shape_agree=round(sum(v["osm"]["shape"] == v["vw"]["shape"] for v in both) / len(both), 3)
                       if both else None,
                       facing_agree=round(sum(v["osm"]["facing"] == v["vw"]["facing"] for v in both) / len(both), 3)
                       if both else None,
                       slab_az_diff_median=round(statistics.median(angle_diff(v["osm"]["az"], v["vw"]["az"]) for v in slabs), 1)
                       if slabs else None, slab_pairs=len(slabs))
    tot = {k: sum(r["near"][k] for r in runs) for k in ("osm", "osm_height", "vw", "vw_floors")}
    out["near_height_share"] = dict(osm=round(tot["osm_height"] / tot["osm"], 3) if tot["osm"] else None,
                                    vw=round(tot["vw_floors"] / tot["vw"], 3) if tot["vw"] else None)
    return out


def main() -> None:
    data_key, vw_key, fp = rg.load_key(), vb.load_key(), ob.footprints()
    if not (data_key and vw_key and fp):
        raise SystemExit("needs DATA_GO_KR_KEY, VWORLD_KEY and .cache/osm/seoul_buildings.npz")
    runs, failed = [], []
    for c in sample():
        try:
            r = one(c, reference(c, data_key), vw_key, fp)
            runs.append(r)
            m = r["dongs"].values()
            print(f"{c.name}: 동 {len(r['dongs'])}, OSM {sum('osm' in v for v in m)}, V-World {sum('vw' in v for v in m)}"
                  f" ({r['seconds']}s)", flush=True)
        except (rg.RegistryError, vb.VWorldError) as e:
            failed.append(dict(code=c.code, name=c.name, error=str(e)))
            print(f"{c.name}: failed {e}", flush=True)
    out = dict(summary=summarize(runs), failed=failed, runs=runs)
    OUT.write_text(json.dumps(out, ensure_ascii=False, indent=1))
    print(json.dumps(out["summary"], ensure_ascii=False, indent=1))


if __name__ == "__main__":
    main()
