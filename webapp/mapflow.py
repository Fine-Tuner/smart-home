"""The today map's moving layer: the wind as white streaks, rain or snow falling with it, and fine dust as
specks carried along (how many and what colour from today's PM2.5). Positions are fixed per input so a page
reload draws the same picture; the motion itself is CSS (components.css `.flow`).

Units are the map's (webapp/korea.py VIEW). Wind direction is where it blows FROM (meteorological)."""

from __future__ import annotations

import math
import random

from . import korea
from .plan import CALM, compass_ko

W, H = (float(v) for v in korea.VIEW.split()[2:])
TRAVEL = 46.0  # map units a streak moves in one cycle


def _level(pm: float | None) -> str:
    return "ok" if pm is None else "good" if pm <= 15 else "ok" if pm <= 35 else "bad"


def view(wind: dict | None, sky: dict | None, pm: float | None) -> dict:
    rnd = random.Random(7)
    speed = float(wind["speed"]) if wind and wind.get("speed") is not None else 0.0
    frm = wind.get("dir") if wind else None
    calm = speed < CALM or frm is None
    if calm:
        ux, uy = 0.8, -0.6  # a slow drift so the specks still breathe
    else:
        to = math.radians((frm + 180) % 360)
        ux, uy = math.sin(to), -math.cos(to)
    dur = 6.5 if calm else max(1.8, min(6.0, 7.0 - speed * 0.9))

    def spot():
        # start upwind of the map so streaks sweep across it
        return round(rnd.uniform(-10, W + 10) - ux * TRAVEL / 2, 1), round(rnd.uniform(-10, H + 10) - uy * TRAVEL / 2, 1)

    length = min(14.0, 4.0 + speed * 1.6)
    gusts = [] if calm else [dict(x=x, y=y, x2=round(x + ux * length, 1), y2=round(y + uy * length, 1),
                                  delay=round(-rnd.uniform(0, dur), 2))
                             for x, y in (spot() for _ in range(int(min(34, 12 + speed * 4))))]
    level = _level(pm)
    specks = [dict(x=x, y=y, delay=round(-rnd.uniform(0, dur * 1.6), 2))
              for x, y in (spot() for _ in range({"good": 8, "ok": 18, "bad": 32}[level]))]

    fall = None
    kind = sky["kind"] if sky else ""
    if kind in ("rain", "storm", "snow"):
        snow = kind == "snow"
        tilt = 0.0 if calm else 0.35 * (1 if ux > 0 else -1) * min(1.0, speed / 8)
        fdur = 5.0 if snow else 0.9
        fall = dict(snow=snow, dx=round(tilt * 30, 1), dy=30.0, dur=fdur,
                    drops=[dict(x=round(rnd.uniform(0, W), 1), y=round(rnd.uniform(-30, H - 10), 1),
                                delay=round(-rnd.uniform(0, fdur), 2)) for _ in range(26 if snow else 34)])
    caption = "바람 잔잔" if calm else f"{compass_ko(frm)}풍 {speed:.1f}m/s"
    return dict(dx=round(ux * TRAVEL, 1), dy=round(uy * TRAVEL, 1), dur=dur, gusts=gusts, specks=specks,
                level=level, fall=fall, caption=caption)
