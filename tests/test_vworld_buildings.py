"""V-World road-address buildings (airlab/vworld_buildings.py) on hand-made features: no network."""
import math

from airlab import vworld_buildings as vb

LAT, LON = 37.57, 127.06


def feature(sn, name, sub, floors, dx=0.0, w=60.0, d=15.0, multi=False):
    """A w x d metre rectangle (long side east-west) centred dx metres east of (LAT, LON)."""
    kx = 1 / (111320.0 * math.cos(math.radians(LAT)))
    ky = 1 / 110540.0
    x0, x1, y0, y1 = (dx - w / 2) * kx, (dx + w / 2) * kx, -d / 2 * ky, d / 2 * ky
    ring = [[LON + x0, LAT + y0], [LON + x1, LAT + y0], [LON + x1, LAT + y1], [LON + x0, LAT + y1], [LON + x0, LAT + y0]]
    geom = dict(type="MultiPolygon", coordinates=[[ring]]) if multi else dict(type="Polygon", coordinates=[ring])
    return dict(geometry=geom, properties=dict(bd_mgt_sn=sn, buld_nm=name, buld_nm_dc=sub, gro_flo_co=floors))


def test_dong_number_in_the_name():
    parts = vb.dong_parts([feature("1", "주공아파트 503동", "", 5), feature("2", "가람아파트107동", "", 15, dx=100)])
    assert set(parts) == {"503", "107"}


FEATS = [
    feature("1123010600103540002016151", "래미안 장안아파트", "107동", 17),
    feature("1123010600103540003016199", "래미안 장안아파트", "101동", 21, dx=100, multi=True),
    feature("1123010600103540003016200", "래미안 장안아파트", "상가동", 1, dx=200),
    feature("1123010600109990001000001", "다른아파트", "101동", 15, dx=400),
    feature("1123010600103540009000001", "", "", 3, dx=300),  # same lot number, no name: kept by the lot prefix
]


def test_complex_features_by_lot_or_name():
    mine = vb.complex_features(FEATS, "래미안장안", "112301060010354")
    assert len(mine) == 4 and all(f["properties"]["buld_nm"] != "다른아파트" for f in mine)
    assert len(vb.complex_features(FEATS, "래미안장안")) == 3  # name only


def test_dong_parts_and_shape():
    parts = vb.dong_parts(vb.complex_features(FEATS, "래미안장안", "112301060010354"))
    assert set(parts) == {"107", "101"} and parts["101"]["floors"] == 21  # 상가동 and the unnamed one have no 동
    s, area = vb.shape_of(parts["107"]["rings"], LAT, LON)
    assert s["shape"] == "slab" and s["facing"] == "S" and abs(area - 900.0) < 5.0
