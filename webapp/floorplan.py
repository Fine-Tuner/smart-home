"""A home's own floor plan as data: rooms, what each outer wall touches, windows (docs/model-spec-v1.1.md §2).

Drawn once per home in the editor (templates/plan_edit.html), over the household's own plan image if they have one;
the image never leaves the device, only this JSON is stored. Everything the drawing and the window advice need is
derived here, so the same data can later feed the model (room shares, facade areas by direction, core walls).

Coordinates are millimetres, x to the right, y down the screen; the bottom edge ("S") is the front: the wall with
the main living-room windows. Rooms are axis-aligned rectangles; a room side is "outer" where no other room touches
it, and the household says what that outer part touches.
"""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass
from pathlib import Path

KINDS = {  # kind -> (label, zone of the 5-zone model or None when not heated private area)
    "living": ("거실", 0), "kitchen": ("주방·식당", 0), "master": ("안방", 1), "bed": ("방", 2),
    "bath": ("욕실", 4), "entry": ("현관·복도", 4), "dress": ("드레스룸", 4), "other": ("기타 방", 4),
    "balcony": ("발코니(비확장)", None),
}
EXPOSURE = {"out": "바깥", "core": "계단·엘리베이터", "nb": "옆집", "corr": "복도"}
SIDES = ("N", "E", "S", "W")
SNAP = 50.0  # mm: rooms closer than this count as touching
LIMITS = dict(rooms=24, windows=40, size=(500.0, 25000.0), span=40000.0)
WIN_H = {"S": 2.2, "N": 1.2, "E": 1.2, "W": 1.2}  # default window heights (m): full-height front, sill elsewhere
STORE = Path(__file__).resolve().parents[1] / "runs" / "webapp"


class PlanError(ValueError):
    pass


@dataclass(frozen=True)
class Room:
    id: str
    kind: str
    name: str
    x: float
    y: float
    w: float
    h: float
    sides: dict  # side -> exposure of its outer part

    def edge(self, side: str) -> tuple[float, float, float, str]:
        """(fixed coordinate, start, end, axis) of one side: axis "x" means the side runs along x."""
        if side == "N":
            return self.y, self.x, self.x + self.w, "x"
        if side == "S":
            return self.y + self.h, self.x, self.x + self.w, "x"
        if side == "W":
            return self.x, self.y, self.y + self.h, "y"
        return self.x + self.w, self.y, self.y + self.h, "y"


@dataclass(frozen=True)
class Window:
    room: str
    side: str
    at: float  # centre along the side, 0-1
    w: float  # m
    h: float  # m
    open: bool = True


@dataclass(frozen=True)
class Plan:
    rooms: tuple[Room, ...]
    windows: tuple[Window, ...]
    template: str = ""

    def room(self, rid: str) -> Room:
        return next(r for r in self.rooms if r.id == rid)


# ---------------------------------------------------------------- parse / store
def _num(v, lo: float, hi: float, what: str) -> float:
    try:
        f = float(v)
    except (TypeError, ValueError) as e:
        raise PlanError(f"{what}: 숫자가 아니에요") from e
    if not lo <= f <= hi:
        raise PlanError(f"{what}: {lo:g}–{hi:g} 사이여야 해요")
    return f


def parse(data: dict) -> Plan:
    """Validate untrusted JSON from the editor."""
    if not isinstance(data, dict):
        raise PlanError("평면 형식이 아니에요")
    raw_rooms, raw_wins = data.get("rooms", []), data.get("windows", [])
    if not isinstance(raw_rooms, list) or not isinstance(raw_wins, list):
        raise PlanError("평면 형식이 아니에요")
    if not raw_rooms or len(raw_rooms) > LIMITS["rooms"] or len(raw_wins) > LIMITS["windows"]:
        raise PlanError(f"방은 1–{LIMITS['rooms']}개, 창은 {LIMITS['windows']}개까지예요")
    rooms, ids = [], set()
    lo, hi = LIMITS["size"]
    for i, r in enumerate(raw_rooms):
        if not isinstance(r, dict):
            raise PlanError("방 형식이 아니에요")
        rid = str(r.get("id") or f"r{i}")[:16]
        if rid in ids:
            raise PlanError("방 id가 겹쳐요")
        ids.add(rid)
        kind = r.get("kind") if r.get("kind") in KINDS else "other"
        sides = r.get("sides") or {}
        sides = {s: (sides.get(s) if sides.get(s) in EXPOSURE else "out") for s in SIDES}
        name = str(r.get("name") or KINDS[kind][0]).strip()[:12] or KINDS[kind][0]
        rooms.append(Room(rid, kind, name, _num(r.get("x"), -LIMITS["span"], LIMITS["span"], "방 위치"),
                          _num(r.get("y"), -LIMITS["span"], LIMITS["span"], "방 위치"),
                          _num(r.get("w"), lo, hi, "방 폭(mm)"), _num(r.get("h"), lo, hi, "방 깊이(mm)"), sides))
    wins = []
    for w in raw_wins:
        if not isinstance(w, dict) or w.get("room") not in ids or w.get("side") not in SIDES:
            raise PlanError("창이 방의 벽에 붙어 있지 않아요")
        wins.append(Window(str(w["room"]), w["side"], _num(w.get("at", 0.5), 0.0, 1.0, "창 위치"),
                           _num(w.get("w"), 0.3, 12.0, "창 폭(m)"), _num(w.get("h", WIN_H[w["side"]]), 0.3, 3.0, "창 높이(m)"),
                           bool(w.get("open", True))))
    if not any(KINDS[r.kind][1] is not None for r in rooms):
        raise PlanError("발코니 말고 방이 하나는 있어야 해요")
    return Plan(tuple(rooms), tuple(wins), str(data.get("template", ""))[:24])


def to_json(p: Plan) -> dict:
    return dict(template=p.template,
                rooms=[dict(id=r.id, kind=r.kind, name=r.name, x=r.x, y=r.y, w=r.w, h=r.h, sides=dict(r.sides))
                       for r in p.rooms],
                windows=[dict(room=w.room, side=w.side, at=w.at, w=w.w, h=w.h, open=w.open) for w in p.windows])


def key(p: Plan) -> str:
    return hashlib.sha256(json.dumps(to_json(p), sort_keys=True).encode()).hexdigest()[:16]


def save(p: Plan, store: Path | None = None) -> str:
    k = key(p)
    store = STORE if store is None else store
    store.mkdir(parents=True, exist_ok=True)
    (store / f"plan-{k}.json").write_text(json.dumps(to_json(p), ensure_ascii=False))
    return k


def load(k: str, store: Path | None = None) -> Plan | None:
    if not k or not k.isalnum() or len(k) != 16:
        return None
    f = (STORE if store is None else store) / f"plan-{k}.json"
    if not f.exists():
        return None
    try:
        return parse(json.loads(f.read_text()))
    except (PlanError, json.JSONDecodeError):
        return None


# ---------------------------------------------------------------- geometry
def _overlap(a0: float, a1: float, b0: float, b1: float) -> float:
    return max(0.0, min(a1, b1) - max(a0, b0))


def outer_segments(p: Plan, room: Room, side: str) -> list[tuple[float, float]]:
    """Intervals (mm, along the side) that no other room touches."""
    c, s0, s1, axis = room.edge(side)
    opposite = {"N": "S", "S": "N", "E": "W", "W": "E"}[side]
    covered = []
    for o in p.rooms:
        if o.id == room.id:
            continue
        oc, o0, o1, oaxis = o.edge(opposite)
        if oaxis == axis and abs(oc - c) <= SNAP:
            a, b = max(s0, o0), min(s1, o1)
            if b > a:
                covered.append((a, b))
    covered.sort()
    free, pos = [], s0
    for a, b in covered:  # walk the covered intervals in order and keep the gaps
        if a > pos:
            free.append((pos, a))
        pos = max(pos, b)
    if pos < s1:
        free.append((pos, s1))
    return [(a, b) for a, b in free if b - a > SNAP]


def outer_length(p: Plan, room: Room, side: str) -> float:
    """mm of this side that no other room touches."""
    return sum(b - a for a, b in outer_segments(p, room, side))


def neighbour_room(p: Plan, room: Room, side: str, at: float) -> Room | None:
    """The room on the other side of `side` at position `at` (0-1), if any (e.g. a balcony in front)."""
    c, s0, s1, axis = room.edge(side)
    pos = s0 + at * (s1 - s0)
    opposite = {"N": "S", "S": "N", "E": "W", "W": "E"}[side]
    for o in p.rooms:
        if o.id == room.id:
            continue
        oc, o0, o1, oaxis = o.edge(opposite)
        if oaxis == axis and abs(oc - c) <= SNAP and o0 <= pos <= o1:
            return o
    return None


def side_az(side: str, facing: float) -> float:
    """Outward normal azimuth of a plan side when the front ("S", bottom) faces `facing`."""
    return {"S": facing, "N": facing + 180.0, "E": facing - 90.0, "W": facing + 90.0}[side] % 360.0


def summary(p: Plan, area_answer: float | None = None, extended: bool | None = None) -> dict:
    """Derived values: heated area, zone shares, outer wall by exposure and direction, and the area check."""
    heated = [r for r in p.rooms if KINDS[r.kind][1] is not None]
    area = sum(r.w * r.h for r in heated) / 1e6
    zone = [0.0] * 5
    beds = sorted((r for r in heated if r.kind == "bed"), key=lambda r: -r.w * r.h)
    for r in heated:
        z = KINDS[r.kind][1]
        if r.kind == "bed":
            z = 2 if beds.index(r) == 0 else 3
        zone[z] += r.w * r.h / 1e6
    exposure = {k: 0.0 for k in EXPOSURE}
    by_side = {s: 0.0 for s in SIDES}
    for r in p.rooms:
        for s in SIDES:
            L = outer_length(p, r, s) / 1000
            exposure[r.sides[s]] += L
            if r.sides[s] == "out":
                by_side[s] += L
    check = None
    if area_answer:
        # 전용면적 excludes extended balconies, which the drawn rooms include: 1.0-1.4 x when extended
        hi = 1.4 if extended is not False else 1.1
        ratio = area / area_answer
        check = dict(ratio=round(ratio, 2), ok=0.9 <= ratio <= hi, lo=round(0.9 * area_answer),
                     hi=round(hi * area_answer))
    return dict(area=round(area, 1), zone_m2=[round(z, 1) for z in zone], exposure_m=exposure,
                outer_m=by_side, check=check, windows=len(p.windows))


# ---------------------------------------------------------------- starting shapes (our own simplified drawings)
def _r(i, kind, x, y, w, h, name="", **sides):
    return dict(id=f"r{i}", kind=kind, name=name or KINDS[kind][0], x=x, y=y, w=w, h=h,
                sides={s: sides.get(s, "out") for s in SIDES})


def _w(room, side, w, at=0.5, h=None):
    return dict(room=room, side=side, at=at, w=w, h=h if h is not None else WIN_H[side], open=True)


# Room widths follow the LH plans looked at on 2026-12-06 (59 m2 3-bay about 10.5 m wide, 84 m2 4-bay about 14.7 m)
# and LH 2020 Fig. 3.1; the core (현관 side) is at the back left, the neighbour across it. Starting points only.
TEMPLATES = {
    "slab84_4bay": dict(label="판상형 4베이 (84㎡ 안팎)", note="앞쪽 방 3개 + 거실, 계단식", plan=dict(rooms=[
        _r(1, "bed", 0, 3000, 3170, 4200, "작은방2", W="nb"), _r(2, "bed", 3170, 3000, 3170, 4200, "작은방1"),
        _r(3, "living", 6340, 3000, 4500, 4200), _r(4, "master", 10840, 3000, 3900, 4200, E="nb"),
        _r(5, "entry", 0, 0, 3950, 3000, N="core", W="core"), _r(6, "kitchen", 3950, 0, 4160, 3000),
        _r(7, "other", 8110, 0, 2850, 3000, "알파룸"), _r(8, "bath", 10960, 0, 1780, 3000),
        _r(9, "dress", 12740, 0, 2000, 3000, E="nb")],
        windows=[_w("r1", "S", 1.8), _w("r2", "S", 1.8), _w("r3", "S", 3.3), _w("r4", "S", 2.4),
                 _w("r6", "N", 1.5), _w("r7", "N", 1.2)])),
    "slab59_3bay": dict(label="판상형 3베이 (59㎡ 안팎)", note="앞쪽 방 2개 + 거실, 계단식", plan=dict(rooms=[
        _r(1, "bed", 0, 3200, 2870, 4000, "작은방1", W="nb"), _r(2, "living", 2870, 3200, 3970, 4000),
        _r(3, "master", 6840, 3200, 3700, 4000, E="nb"),
        _r(4, "bed", 0, 0, 2870, 3200, "작은방2", W="nb"), _r(5, "kitchen", 2870, 0, 3970, 3200),
        _r(6, "entry", 6840, 0, 1900, 3200, N="core"), _r(7, "bath", 8740, 0, 1800, 3200, N="core", E="nb")],
        windows=[_w("r1", "S", 1.8), _w("r2", "S", 3.0), _w("r3", "S", 2.4), _w("r4", "N", 1.2),
                 _w("r5", "N", 1.5)])),
    "slab59_2bay": dict(label="판상형 2베이 (오래된 59㎡)", note="앞쪽 거실 + 안방, 뒤쪽 방·주방", plan=dict(rooms=[
        _r(1, "living", 0, 4800, 3900, 4200, W="nb"), _r(2, "master", 3900, 4800, 3100, 4200, E="nb"),
        _r(3, "entry", 0, 3000, 3500, 1800, W="core"), _r(4, "bath", 3500, 3000, 3500, 1800, E="nb"),
        _r(5, "bed", 0, 0, 2400, 3000, "작은방1", W="nb"), _r(6, "kitchen", 2400, 0, 2400, 3000),
        _r(7, "bed", 4800, 0, 2200, 3000, "작은방2", E="nb")],
        windows=[_w("r1", "S", 2.7), _w("r2", "S", 2.1), _w("r5", "N", 1.2), _w("r6", "N", 1.2),
                 _w("r7", "N", 1.2)])),
    "tower_corner": dict(label="탑상형 코너 세대", note="앞과 옆 두 면이 바깥", plan=dict(rooms=[
        _r(1, "bed", 0, 5000, 3200, 4400, "작은방1", W="nb"), _r(2, "living", 3200, 5000, 4500, 4400),
        _r(3, "master", 7700, 5000, 3900, 4400),
        _r(4, "entry", 0, 0, 3200, 5000, N="core", W="core"), _r(5, "kitchen", 3200, 0, 4500, 5000, N="nb"),
        _r(6, "bed", 7700, 0, 3900, 5000, "작은방2", N="nb")],
        windows=[_w("r1", "S", 1.8), _w("r2", "S", 3.3), _w("r3", "S", 2.4), _w("r3", "E", 1.5),
                 _w("r6", "E", 1.5)])),
    "corridor": dict(label="복도식", note="뒤쪽이 공용 복도", plan=dict(rooms=[
        _r(1, "living", 0, 3400, 3500, 4000, W="nb"), _r(2, "master", 3500, 3400, 3150, 4000, E="nb"),
        _r(3, "bed", 0, 0, 3150, 3400, "작은방", N="corr", W="nb"), _r(4, "kitchen", 3150, 0, 2000, 3400, N="corr"),
        _r(5, "entry", 5150, 0, 1500, 3400, N="corr", E="nb")],
        windows=[_w("r1", "S", 2.7), _w("r2", "S", 2.1), _w("r3", "N", 1.0)])),
}


def template(name: str) -> Plan:
    return parse(dict(TEMPLATES[name]["plan"], template=name))


def suggest(answers: dict, hall: str = "") -> list[str]:
    """Starting shapes in the order to offer them: the first is the closest guess. hall: K-apt 복도유형."""
    first = default_template(answers)
    order = [first] + [k for k in TEMPLATES if k != first]
    if hall == "복도식":
        order.remove("corridor")
        order.insert(0, "corridor")
    return order


def thumb(p: Plan, box: tuple[float, float] = (100.0, 70.0), pad: float = 4.0) -> dict:
    """A small drawing of a plan for the shape gallery: rooms, outer walls by exposure, windows."""
    x_lo, y_lo = min(r.x for r in p.rooms), min(r.y for r in p.rooms)
    width = max(r.x + r.w for r in p.rooms) - x_lo
    depth = max(r.y + r.h for r in p.rooms) - y_lo
    s = min((box[0] - 2 * pad) / width, (box[1] - 2 * pad) / depth)
    ox, oy = (box[0] - width * s) / 2, (box[1] - depth * s) / 2

    def X(v):
        return round(ox + (v - x_lo) * s, 2)

    def Y(v):
        return round(oy + (v - y_lo) * s, 2)

    rooms = [dict(x=X(r.x), y=Y(r.y), w=round(r.w * s, 2), h=round(r.h * s, 2), name=r.name) for r in p.rooms]
    walls, wins = [], []
    for r in p.rooms:
        for side in SIDES:
            c, *_, axis = r.edge(side)
            for a, b in outer_segments(p, r, side):
                xy = (X(a), Y(c), X(b), Y(c)) if axis == "x" else (X(c), Y(a), X(c), Y(b))
                walls.append(dict(zip(("x1", "y1", "x2", "y2"), xy), kind=r.sides[side]))
    for w in p.windows:
        r = p.room(w.room)
        c, s0, s1, axis = r.edge(w.side)
        mid, half = s0 + w.at * (s1 - s0), min(w.w * 500, (s1 - s0) / 2)
        xy = (X(mid - half), Y(c), X(mid + half), Y(c)) if axis == "x" else (X(c), Y(mid - half), X(c), Y(mid + half))
        wins.append(dict(zip(("x1", "y1", "x2", "y2"), xy)))
    return dict(view=f"0 0 {box[0]:g} {box[1]:g}", rooms=rooms, walls=walls, windows=wins)


def default_template(answers: dict) -> str:
    """The starting shape from what we know: 59 m2 slabs start at 3 bays, larger at 4, unless the bay answer says."""
    bays = answers.get("bays", "")
    if bays == "2":
        return "slab59_2bay"
    if bays == "3":
        return "slab59_3bay"
    if bays == "4":
        return "slab84_4bay"
    return "slab59_3bay" if float(answers.get("area") or 84) < 72 else "slab84_4bay"


# ---------------------------------------------------------------- windows for the advice
def openings(p: Plan, facing: float) -> list[dict]:
    """Each window with the wall it really opens to: through an unextended balcony it takes the balcony's outer
    wall in the same direction. Returns dicts with id, label, side, az, sr, w, h, open, room."""
    kept = []
    for i, w in enumerate(p.windows):
        r = p.room(w.room)
        if r.kind == "balcony":
            continue  # a balcony's own outer glazing is not a room window
        via = neighbour_room(p, r, w.side, w.at)
        if via is not None and via.kind != "balcony":
            continue  # an inner window onto another room
        if via is None and r.sides[w.side] not in ("out", "corr"):
            continue  # onto the core or the neighbour: not an airing window to outdoors (an open corridor counts)
        kept.append((i, w, r, via))
    per_room: dict[str, int] = {}
    for _, w, _, _ in kept:
        per_room[w.room] = per_room.get(w.room, 0) + 1
    out = []
    for i, w, r, via in kept:
        where = {"S": "앞", "N": "뒤", "E": "옆", "W": "옆"}[w.side]
        label = f"{r.name} {where + ' ' if per_room[r.id] > 1 else ''}창" + (" (발코니 너머)" if via is not None else "")
        out.append(dict(id=f"w{i}", label=label, room=r.id, side=w.side, az=side_az(w.side, facing),
                        sr=0.25 if w.side in ("N", "S") else 4.0, w=w.w, h=w.h, open=w.open,
                        front=w.side == "S", living=r.kind == "living", kitchen=r.kind == "kitchen"))
    return out


# ---------------------------------------------------------------- room network for the airflow view (airlab.roomflow)
OPEN_KINDS = {"living", "kitchen", "entry"}  # joined to each other without doors
MIN_SHARED = 600.0  # mm of shared wall for a doorway or an open-plan gap


def shared(p: Plan, a: Room, b: Room) -> tuple[float, tuple[float, float] | None]:
    """(mm of wall the two rooms share, its midpoint in mm)."""
    best, mid = 0.0, None
    for side in SIDES:
        c, s0, s1, axis = a.edge(side)
        oc, o0, o1, oaxis = b.edge({"N": "S", "S": "N", "E": "W", "W": "E"}[side])
        if oaxis == axis and abs(oc - c) <= SNAP:
            lo, hi = max(s0, o0), min(s1, o1)
            if hi - lo > best:
                best = hi - lo
                m = (lo + hi) / 2
                mid = (m, c) if axis == "x" else (c, m)
    return best, mid


def network(p: Plan, shut: set[str] = frozenset()) -> tuple[dict[str, float], list[dict]]:
    """Room volumes (m3) and the gaps between rooms: open-plan rooms join each other along their shared wall; every
    other room has one door, to the open-plan room it shares most wall with (a bath or dress room without one opens
    into the master bedroom; else the biggest neighbour). A room in `shut` has its door closed (a crack)."""
    rooms = [r for r in p.rooms if KINDS[r.kind][1] is not None]
    volumes = {r.id: r.w * r.h / 1e6 * 2.3 for r in rooms}
    gaps, seen = [], set()
    for i, a in enumerate(rooms):
        for b in rooms[i + 1:]:
            if a.kind in OPEN_KINDS and b.kind in OPEN_KINDS:
                length, mid = shared(p, a, b)
                if length >= MIN_SHARED:
                    gaps.append(dict(a=a.id, b=b.id, kind="open", length=length / 1000, mid=mid))
                    seen.add(frozenset((a.id, b.id)))
    for a in rooms:
        if a.kind in OPEN_KINDS:
            continue
        options = []
        for b in rooms:
            if b.id == a.id:
                continue
            length, mid = shared(p, a, b)
            if length >= MIN_SHARED:
                # open-plan first; a bath or dress room with none opens into the master bedroom (en suite)
                rank = 2 if b.kind in OPEN_KINDS else 1 if (a.kind in ("bath", "dress") and b.kind == "master") else 0
                options.append((rank, length, b, mid))
        if not options:
            continue
        _, length, b, mid = max(options, key=lambda o: (o[0], o[1]))
        key = frozenset((a.id, b.id))
        if key in seen:
            continue
        seen.add(key)
        gaps.append(dict(a=a.id, b=b.id, kind="crack" if a.id in shut else "door", length=length / 1000, mid=mid,
                         door=a.id))
    return volumes, gaps
