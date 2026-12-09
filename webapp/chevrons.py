"""Pixel chevrons along the air's way through the home (the window card's small drawing). The way is a path of
horizontal and vertical legs from the window the wind comes in by to the one it leaves by, so every chevron
turns in quarter turns and its cells stay on the pixel grid. Colour goes from fresh blue at the window in to
sun yellow at the window out; each lights up a little after the one before it (components.css `.plan__chev`)."""

from __future__ import annotations

import math

CELL = 1.0  # drawing units per pixel cell
GAP = 7.5  # between chevrons along the way
SPRITE = (  # pointing right (+x), centred on the origin
    "##....",
    ".##...",
    "..##..",
    "...##.",
    "..##..",
    ".##...",
    "##....",
)
FROM, TO = (0x9F, 0xE3, 0xFF), (0xFF, 0xD2, 0x7A)  # --level-good → --sun


def _path() -> str:
    h, w = len(SPRITE), len(SPRITE[0])
    out = ""
    for y, row in enumerate(SPRITE):
        for x, c in enumerate(row):
            if c == "#":
                out += f"M{(x - w / 2) * CELL:.2f} {(y - h / 2) * CELL:.2f}h{CELL}v{CELL}h-{CELL}z"
    return out


PATH = _path()


def _mid(w: dict) -> tuple[float, float, bool]:
    """Window midpoint, and whether it sits on a top/bottom wall (horizontal)."""
    return (w["x1"] + w["x2"]) / 2, (w["y1"] + w["y2"]) / 2, abs(w["y1"] - w["y2"]) < 1e-6


def route(a: dict, b: dict) -> list[tuple[float, float]]:
    """Horizontal and vertical legs from window a to window b."""
    ax, ay, ah = _mid(a)
    bx, by, bh = _mid(b)
    if ah and bh:  # top/bottom to top/bottom: down, across halfway, down
        my = (ay + by) / 2
        pts = [(ax, ay), (ax, my), (bx, my), (bx, by)]
    elif not ah and not bh:  # side to side
        mx = (ax + bx) / 2
        pts = [(ax, ay), (mx, ay), (mx, by), (bx, by)]
    elif ah:  # top/bottom to a side wall
        pts = [(ax, ay), (ax, by), (bx, by)]
    else:  # side wall to top/bottom
        pts = [(ax, ay), (bx, ay), (bx, by)]
    clean = [pts[0]]
    for p in pts[1:]:
        if math.dist(p, clean[-1]) > 1e-6:
            clean.append(p)
    return clean


def place(pts: list[tuple[float, float]]) -> list[dict]:
    legs = list(zip(pts, pts[1:]))
    total = sum(math.dist(p, q) for p, q in legs)
    if total < GAP:
        return []
    marks, s, k = [], GAP * 0.6, 0
    n = int((total - GAP * 0.9) / GAP) + 1
    while s < total - GAP * 0.3:
        walked = 0.0
        for (x0, y0), (x1, y1) in legs:
            seg = math.dist((x0, y0), (x1, y1))
            if walked + seg >= s:
                f = (s - walked) / seg
                rot = round(math.degrees(math.atan2(y1 - y0, x1 - x0)) / 90) * 90
                t = k / max(1, n - 1)
                col = "#%02x%02x%02x" % tuple(round(FROM[i] + (TO[i] - FROM[i]) * min(1, t)) for i in range(3))
                marks.append(dict(x=round(x0 + (x1 - x0) * f, 2), y=round(y0 + (y1 - y0) * f, 2), rot=rot % 360,
                                  color=col, delay=round(k * 0.14 - 3, 2)))
                break
            walked += seg
        s += GAP
        k += 1
    return marks


def view(drawing: dict, pick) -> list[dict]:
    """Chevrons for the drawing's picked windows, in through the windward one; none without a wind direction."""
    picked = [w for w in drawing["windows"] if w["id"] in pick and w.get("arrow")]
    ins = [w for w in picked if w["arrow"]["dir"] == "in"]
    outs = [w for w in picked if w["arrow"]["dir"] == "out"]
    if not ins or not outs:
        return []
    return place(route(ins[0], outs[0]))
