"""Facing and plan shape from footprints, 동 matching, and their use in the auto-fill (no OSM file needed)."""
import math

import numpy as np
import pytest

from airlab import osm_buildings as ob
from tests.test_registry import HOME, magok_raw
from webapp import registry as rg
from webapp import scope
from webapp.engine import parse


def rect(w, d, deg=0.0, cx=0.0, cy=0.0):
    """Closed ring of a w x d rectangle, long side w along east-west, rotated counter-clockwise by deg."""
    a = math.radians(deg)
    pts = np.array([(-w / 2, -d / 2), (w / 2, -d / 2), (w / 2, d / 2), (-w / 2, d / 2), (-w / 2, -d / 2)])
    rot = np.array([[math.cos(a), -math.sin(a)], [math.sin(a), math.cos(a)]])
    return pts @ rot.T + (cx, cy)


def test_shape_and_facing():
    assert ob.shape(rect(60, 15)) == dict(az=180.0, aspect=4.0, fill=1.0, shape="slab", facing="S")
    assert ob.shape(rect(60, 15, 40))["facing"] == "SE"  # front turned 40 degrees towards the east
    assert ob.shape(rect(60, 15, -40))["facing"] == "SW"
    side = ob.shape(rect(60, 15, 80))
    assert side["shape"] == "slab" and side["facing"] == ""  # 80 degrees off south: front side not decided
    tower = ob.shape(rect(30, 28))
    assert tower["shape"] == "tower" and tower["facing"] == ""
    bent = np.array([(0, 0), (60, 0), (60, 12), (12, 12), (12, 60), (0, 60), (0, 0)], float)  # an L-shaped 동
    assert ob.shape(bent)["shape"] == "other" and ob.shape(bent)["facing"] == ""


def test_dong_number_from_tags():
    assert ob.dong_no("래미안장안 103동", "") == "103"
    assert ob.dong_no("103 동", "") == "103"
    assert ob.dong_no("", "103") == "103"
    assert ob.dong_no("A동", "") == "A"
    assert ob.dong_no("상가", "") == "" and ob.dong_no("", "103-1") == ""


class FakeFootprints:
    """Rings already in metres around (0, 0); every building is 'near'."""

    def __init__(self, rings, names):
        self.rings, self.name, self.num = rings, np.array(names), np.array([""] * len(names))

    def near(self, lat, lon, radius_m):
        return list(range(len(self.rings)))

    def ring_xy(self, i, lat0, lon0):
        return self.rings[i]


def test_match_prefers_the_compact_set_with_matching_areas():
    rings = [rect(60, 15, cx=0, cy=0), rect(60, 15, cx=80, cy=0), rect(60, 15, cx=300, cy=300), rect(10, 10, cx=0, cy=60)]
    fp = FakeFootprints(rings, ["101동", "102동", "101동", "102동"])
    m = ob.match(fp, 0.0, 0.0, {"101": 900.0, "102": 900.0}, households=400)
    assert m == {"101": (0,), "102": (1,)}  # the far 101 and the tiny 102 lose
    assert ob.match(fp, 0.0, 0.0, {"103": 900.0}, households=400) == {}


def test_a_dong_drawn_in_two_parts_is_one_dong():
    halves = [rect(30, 15, cx=-15), rect(30, 15, cx=15)]
    fp = FakeFootprints(halves, ["101동", "101동"])
    assert ob.match(fp, 0.0, 0.0, {"101": 900.0}, households=400) == {"101": (0, 1)}  # each half alone is 0.5x
    whole = ob.hull(np.vstack([h[:-1] for h in halves]))
    s = ob.shape(whole, sum(ob._area(h) for h in halves))
    assert s["shape"] == "slab" and s["facing"] == "S" and s["fill"] == pytest.approx(1.0)


@pytest.fixture()
def store():
    return rg.summarize(magok_raw())


def test_footprint_fills_facing_and_firms_up_the_end_unit(store):
    store["dongs"]["201"]["osm"] = dict(az=150.0, aspect=3.2, shape="slab", facing="SE")
    r = rg.lookup(store, "201", "404")
    assert r["fill"]["facing"] == "SE" and r["fill"]["shape"] == "slab" and r["osm"]
    assert any("남동쪽" in n for n in r["notes"])
    assert any(n.endswith("끝 세대") for n in r["notes"])  # no "(추정)" once the footprint says 판상형


def test_tower_footprint_asks_the_end_unit_and_notes_the_plan(store):
    store["dongs"]["201"]["osm"] = dict(az=180.0, aspect=1.05, shape="tower", facing="")
    r = rg.lookup(store, "201", "404")
    assert "end_unit" in r["ask"] and "facing" not in r["fill"] and r["fill"]["shape"] == "tower"
    assert any("탑상형" in n for n in scope.fit_notes(parse(HOME | {"shape": "tower"})))
    assert parse(HOME | {"shape": "round"})["shape"] == ""


def test_add_osm_without_footprints_marks_the_store(store, monkeypatch):
    monkeypatch.setattr(ob, "footprints", lambda: None)
    assert rg.add_osm(store, 37.5, 126.8)["osm"] == dict(version=0, matched=0)
