"""How air moves room by room when windows open: a small airflow network and its fresh-air fill.

Rooms are nodes; they join outdoors through open windows (orifices at each window's own wind pressure, as
airlab.airing.flow_openings) and each other through open-plan gaps, open doors or closed-door cracks. The node
pressures are solved for mass balance; then the share of old air in each room is followed minute by minute:
through-flow carries the upstream room's air in, open windows also trade air with outdoors by the temperature
difference (de Gids & Phaff), and doorways trade air both ways (airlab.iaq_v0 door ranges).

This is the picture behind the window advice, run at the middle of each range: it shows which rooms the air
passes through and in what order, not a measured result.
"""

from __future__ import annotations

from dataclasses import dataclass, field

import numpy as np

from airlab import iaq_v0 as iaq
from airlab import infil

RHO = infil.RHO
CD = 0.61
DOOR_AREA = 0.8 * 2.0  # m2, an interior door
CRACK_AREA = 0.02  # m2, a closed door's undercut and gaps
OPEN_GAP_MAX = 4.0  # m2, an open-plan connection (shared wall length x 2.3 m, capped)
MIX = {"open": 600.0, "door": 300.0, "crack": 15.0}  # m3/h each way: doorway buoyancy (iaq_v0 door_open, door_closed)
MID = dict(open_frac=0.42, mult=0.75, k=0.9, g=float(infil.shield(0.75, 0.375)))  # middles of the airing ranges


@dataclass
class Window:
    id: str
    room: str
    width: float  # m
    height: float  # m
    az: float  # outward normal, degrees from north
    sr: float  # side ratio of its wall (infil.cp)


@dataclass
class Gap:
    a: str
    b: str
    kind: str  # "open" | "door" | "crack"
    length: float = 0.0  # m of shared wall (open-plan gaps)

    @property
    def area(self) -> float:
        if self.kind == "open":
            return min(self.length * 2.3, OPEN_GAP_MAX)
        return DOOR_AREA if self.kind == "door" else CRACK_AREA


@dataclass
class Result:
    rooms: list[str]
    p_room: np.ndarray  # Pa
    q_window: dict[str, float]  # m3/h, + = into the room
    q_gap: list[float]  # m3/h along each gap, + = from a to b
    times: np.ndarray  # minutes
    old: np.ndarray  # (time, room) share of the old air still in the room
    exchange: dict[str, float] = field(default_factory=dict)  # single-sided m3/h per open window


DELTA = 0.01  # Pa: below this the orifice law turns linear, so the solve stays smooth (under 1 % above 1 Pa)


def _orifice(area: float, dp):
    """m3/h through an opening: Cd A sqrt(2 dp / rho), smoothed to linear for |dp| << DELTA."""
    return CD * area * np.sqrt(2 / RHO) * 3600 * dp / np.sqrt(np.abs(dp) + DELTA)


def _slope(area: float, dp: float) -> float:
    a = abs(dp)
    return CD * area * np.sqrt(2 / RHO) * 3600 * (0.5 * a + DELTA) / (a + DELTA) ** 1.5


def solve(volumes: dict[str, float], windows: list[Window], gaps: list[Gap], u10: float, wind_dir: float,
          t_out: float, t_in: float = 22.0, minutes: float = 15.0, step_s: float = 2.0) -> Result:
    """Room pressures, flows and the old-air share over `minutes` for the open `windows`."""
    rooms = list(volumes)
    idx = {r: i for i, r in enumerate(rooms)}
    n = len(rooms)
    q_dyn = 0.5 * RHO * (MID["k"] * u10) ** 2 * MID["g"]
    p_out = {w.id: q_dyn * float(infil.cp(infil.incidence(wind_dir, w.az), w.sr)) for w in windows}
    area = {w.id: MID["open_frac"] * w.width * w.height for w in windows}

    def flows(p):
        qw = {w.id: float(_orifice(area[w.id], np.array(p_out[w.id] - p[idx[w.room]]))) for w in windows}
        qg = [float(_orifice(g.area, np.array(p[idx[g.a]] - p[idx[g.b]]))) for g in gaps]
        return qw, qg

    def balance(p):
        qw, qg = flows(p)
        res = np.zeros(n)
        for w in windows:
            res[idx[w.room]] += qw[w.id]
        for g, q in zip(gaps, qg):
            res[idx[g.a]] -= q
            res[idx[g.b]] += q
        return res

    # Newton on the node mass balances; of the full step and its halvings, keep the one with the smallest imbalance
    # (the square-root law makes full steps overshoot by about two)
    p = np.zeros(n)
    res = balance(p)
    for _ in range(100):
        if np.max(np.abs(res)) < 1e-3:
            break
        jac = np.zeros((n, n))
        for w in windows:
            i = idx[w.room]
            jac[i, i] -= _slope(area[w.id], p_out[w.id] - p[i])
        for g in gaps:
            i, j = idx[g.a], idx[g.b]
            s = _slope(g.area, p[i] - p[j])
            jac[i, i] -= s
            jac[i, j] += s
            jac[j, j] -= s
            jac[j, i] += s
        jac -= np.eye(n) * 1e-6  # rooms with no path to outdoors keep a defined pressure
        step = np.linalg.solve(jac, res)
        tries = [(p - a * step) for a in (1.0, 0.5, 0.25, 0.125, 0.0625)]
        p, res = min(((x, balance(x)) for x in tries), key=lambda t: np.max(np.abs(t[1])))
    qw, qg = flows(p)

    # fresh-air fill: upwind through-flow, single-sided exchange at open windows, two-way doorway mixing
    exch = {w.id: MID["mult"] * float(iaq.window_flow(area[w.id], u10, t_in - t_out)) for w in windows}
    vol = np.array([volumes[r] for r in rooms])
    c = np.ones(n)
    dt = step_s / 3600.0
    steps = int(minutes * 60 / step_s)
    keep = max(1, int(30 / step_s))  # every 30 s
    times, old = [0.0], [c.copy()]
    for k in range(1, steps + 1):
        dc = np.zeros(n)
        for w in windows:
            i = idx[w.room]
            dc[i] += max(qw[w.id], 0.0) * (0.0 - c[i]) + exch[w.id] * (0.0 - c[i])
        for g, q in zip(gaps, qg):
            i, j = idx[g.a], idx[g.b]
            if q > 0:
                dc[j] += q * (c[i] - c[j])
            else:
                dc[i] += -q * (c[j] - c[i])
            m = MIX[g.kind]
            dc[i] += m * (c[j] - c[i])
            dc[j] += m * (c[i] - c[j])
        c = np.clip(c + dc * dt / vol, 0.0, 1.0)
        if k % keep == 0:
            times.append(k * step_s / 60.0)
            old.append(c.copy())
    return Result(rooms, p, qw, qg, np.array(times), np.array(old), exch)


def time_to(old: np.ndarray, times: np.ndarray, share: float) -> list[float | None]:
    """Minutes until each room's old air falls to `share` (None when it does not within the run)."""
    out = []
    for r in range(old.shape[1]):
        hit = np.nonzero(old[:, r] <= share)[0]
        out.append(float(times[hit[0]]) if len(hit) else None)
    return out
