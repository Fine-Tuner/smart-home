"""Which windows to open: how fast a set of open windows changes a unit's air (docs/model-spec-v1.1.md §5, §6).

Single-sided openings use de Gids & Phaff (airlab.iaq_v0.window_flow, times its 0.5-1.0 multiplier). Windows on
the front and the back together add the wind-driven cross flow of the BS 5925 series form (iaq_v0.cross_flow)
with the v1.1 §5 wind values: dCp = |Cp_front(theta) - Cp_back(theta)| x shielding, and the wind speed at roof
height. As in airlab.iaq_v0, the opening set gets the larger of the two. Uncertain inputs are sampled and every
answer is a 5-95 % range (§6); nothing here is fitted to a measurement.
"""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np

from airlab import iaq_v0 as iaq
from airlab import infil

H_RANGE = (30.0, 75.0)  # m roof height when the building is unknown: 10-25 floors (assumption)
SR = 0.25  # front/back walls of a slab (§4.2); plan questions are asked of slab units
WEAK_PAIR = 0.10  # unshielded |dCp| below this: wind along the facade, the pair barely helps


@dataclass
class Draws:
    """Per-sample uncertain inputs, shared by every opening set so that sets compare on equal terms."""

    area: dict[str, np.ndarray]  # window id -> open area, m2
    mult: np.ndarray  # de Gids & Phaff multiplier
    g: np.ndarray  # shielding of the wind pressure difference
    k: np.ndarray  # roof-height wind over the 10 m wind
    wind_dir: np.ndarray | None  # per-sample wind direction when the hour's direction is unknown


def draw(windows: dict[str, str], n: int = 400, seed: int = 0, height: float | None = None,
         wind_dir_known: bool = True) -> Draws:
    """windows: id -> side ("front" | "back" | "side"). Back windows (kitchen and the like) take the IAQ v0
    back-sash range, the others one sliding sash of a room (iaq_v0.R)."""
    rng = np.random.default_rng(seed)
    area = {w: rng.uniform(*(iaq.R["back_window_area"] if side == "back" else iaq.R["window_area"]), n)
            for w, side in sorted(windows.items())}
    mult = rng.uniform(*iaq.R["window_mult"], n)
    g = infil.shield(rng.uniform(*infil.REF_H_RATIO, n), rng.uniform(*infil.RANGES["g_full"], n))
    h = rng.uniform(*H_RANGE, n) if height is None else np.full(n, float(height))
    k = infil.k_height(h, rng.uniform(*infil.RANGES["terrain"], n))
    wd = None if wind_dir_known else rng.uniform(0.0, 360.0, n)
    return Draws(area, mult, g, k, wd)


def cp_pair(front_az: float, wind_dir):
    """(Cp of the front wall, Cp of the back wall) for wind from wind_dir (deg)."""
    return (infil.cp(infil.incidence(wind_dir, front_az), SR),
            infil.cp(infil.incidence(wind_dir, front_az + 180.0), SR))


def flow(open_: dict[str, str], d: Draws, front_az: float, u10: float, wind_dir: float | None, d_t: float):
    """(sample,) airflow through the open windows, m3/h. open_: id -> side."""
    if not open_:
        return np.zeros_like(d.mult)
    single = sum(d.mult * iaq.window_flow(d.area[w], u10, d_t) for w in open_)
    fronts = [w for w, s in open_.items() if s == "front"]
    backs = [w for w, s in open_.items() if s == "back"]
    if not fronts or not backs:
        return single
    wd = d.wind_dir if wind_dir is None else wind_dir
    cf, cb = cp_pair(front_az, wd)
    dcp = np.abs(cf - cb) * d.g
    a_f = sum(d.area[w] for w in fronts)
    a_b = sum(d.area[w] for w in backs)
    return np.maximum(single, iaq.cross_flow(a_f, a_b, u10, d.k, dcp))


def windward(front_az: float, wind_dir: float | None) -> str | None:
    """Which side the air comes in through when front and back are both open: "front", "back", or None when the
    wind runs along the facade (or its direction is unknown)."""
    if wind_dir is None:
        return None
    cf, cb = cp_pair(front_az, wind_dir)
    if abs(float(cf - cb)) < WEAK_PAIR:
        return None
    return "front" if cf > cb else "back"


def minutes(q: np.ndarray, volume: float) -> dict:
    """Time for one air change of `volume` (m3): 5 / 50 / 95 % in minutes."""
    t = volume / np.maximum(q, 1e-9) * 60.0
    p5, p50, p95 = np.percentile(t, [5, 50, 95])
    return dict(p5=float(p5), median=float(p50), p95=float(p95))


# ---------------------------------------------------------------- windows on any wall (drawn plans, webapp/floorplan.py)
CD = 0.61  # sharp-edged opening (BRE Digest 210), as iaq_v0.CROSS_CD
OPEN_FRAC = (0.35, 0.5)  # open share of a sliding window's frame opening (one sash open, frame and screen off)


@dataclass(frozen=True)
class Opening:
    id: str
    width: float  # m, frame opening
    height: float  # m
    az: float  # outward normal of its wall, degrees from north
    sr: float  # side ratio of its wall for the Cp row (infil.cp)


def draw_openings(openings: list[Opening], n: int = 400, seed: int = 0, height: float | None = None,
                  wind_dir_known: bool = True) -> Draws:
    """Draws for drawn windows: each one's open area is a share of its own frame opening."""
    rng = np.random.default_rng(seed)
    area = {o.id: rng.uniform(*OPEN_FRAC, n) * o.width * o.height for o in sorted(openings, key=lambda o: o.id)}
    mult = rng.uniform(*iaq.R["window_mult"], n)
    g = infil.shield(rng.uniform(*infil.REF_H_RATIO, n), rng.uniform(*infil.RANGES["g_full"], n))
    h = rng.uniform(*H_RANGE, n) if height is None else np.full(n, float(height))
    k = infil.k_height(h, rng.uniform(*infil.RANGES["terrain"], n))
    wd = None if wind_dir_known else rng.uniform(0.0, 360.0, n)
    return Draws(area, mult, g, k, wd)


def flow_openings(open_: list[Opening], d: Draws, u10: float, wind_dir: float | None, d_t: float):
    """(total (sample,) m3/h, per-window (sample, window) m3/h, + = in) for any set of open windows.

    Wind: the unit is one pressure node joined to each window's outdoor pressure 1/2 rho (k U10)^2 g Cp(theta_i)
    through an orifice (Cd A sqrt(2 dp / rho)), solved for the unit pressure as infil.solve does; with one window
    this gives no through-flow. Temperature: each window's single-sided de Gids & Phaff flow. The set gets the larger
    of the two totals, as airing.flow does for a front-back pair."""
    if not open_:
        z = np.zeros_like(d.mult)
        return z, z[:, None]
    single = sum(d.mult * iaq.window_flow(d.area[o.id], u10, d_t) for o in open_)
    wd = d.wind_dir if wind_dir is None else np.full_like(d.mult, float(wind_dir))
    q_dyn = 0.5 * infil.RHO * (d.k * u10) ** 2 * d.g  # (S,)
    cps = np.column_stack([infil.cp(infil.incidence(wd, o.az), o.sr) for o in open_])  # (S, P)
    c = np.column_stack([CD * d.area[o.id] * np.sqrt(2 / infil.RHO) * 3600 for o in open_])  # m3/h per Pa^0.5
    _, q = infil.solve(c, (q_dyn[:, None] * cps)[:, None, :], np.full(len(d.mult), 0.5))
    q = q[:, 0, :]
    wind = np.clip(q, 0, None).sum(1)
    return np.maximum(single, wind), q
