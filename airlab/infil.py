"""Hourly air leakage of one apartment unit from stack effect and wind (docs/model-spec-v1.1.md §4).

One pressure node per unit. It is joined to outdoors through each exterior face (C_ext, split by face area) and to
the stair/lift core through the interior chain (C_int: entrance door, hall, lift doors and shaft in series, §4.1).
Neighbouring units are left out (§4.4). Pressures are relative to the outdoor static pressure at the unit's height:

    face j:  P_j    = 1/2 rho (k(H) U10)^2 Cp_j(theta) g
    core:    P_core = -dP_s + 1/2 rho (k(H) U10)^2 Cp_in,   dP_s = 3460 (h_NPL - h) (1/T_out - 1/T_bldg)

Every path carries Q = C sgn(dp) |dp|^n (m3/h, positive into the unit). The unit pressure is found each hour by
bisection on the mass balance. Nothing here is fitted to a measurement: the ranges in RANGES and ACH50 are §4.2.

The unit is taken to sit at the building air temperature T_bldg (the fixed neighbours' air), so the flows do not
depend on this unit's own operation and can be computed before the heat balance runs.
"""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np

from airlab import apt_rc as rc

RHO = 1.2  # kg/m3 (§4.2)
STACK_K = 3460.0  # Pa K / m: g P_atm / R_air
CORE_ZONE = 4  # bath + entry + hall: air from the core comes in through the entrance door (§4.1)

# Face-averaged pressure coefficients C_pR (roof-height reference) of isolated rectangular blocks, Akins, Peterka &
# Cermak 1979, as tabulated in EnergyPlus CPHighRiseWall (AirflowNetwork Solver.cpp). Rows: side ratio SR = width
# of the adjacent face / width of this face, 0.25, 1, 4 (clamped outside). Columns: incidence 0..180 deg, step 30.
CP_ANGLES = np.arange(0.0, 181.0, 30.0)
CP_SR = np.array([0.25, 1.0, 4.0])
CP_TABLE = np.array([
    [0.60, 0.54, 0.23, -0.25, -0.61, -0.55, -0.51],
    [0.60, 0.48, 0.04, -0.56, -0.56, -0.42, -0.37],
    [0.60, 0.44, -0.26, -0.70, -0.53, -0.32, -0.22],
])
# Plan aspect (long / short side) behind the Cp rows of §4.2: slab front/back SR 0.25, slab sides SR 4, tower SR 1.
ASPECT = {"slab": 4.0, "tower": 1.0}

# §4.2 ranges. ACH50 by approval-era key: v1 natural infiltration x 20, 2009+ lower bound 1 from measured units.
ACH50 = {1990: (5.0, 13.0), 2003: (2.0, 8.0), 2009: (1.0, 8.0), 2012: (1.0, 8.0),
         2015: (1.0, 6.0), 2017: (1.0, 6.0), 2020: (1.0, 6.0)}
RANGES = dict(
    phi_apartment=(0.35, 0.75),  # envelope share of unit leakage, concrete party walls (K-apt 단지분류 아파트)
    phi_mixed=(0.05, 0.30),  # dry party walls (주상복합)
    n=(0.60, 0.70),
    s=(0.10, 0.60),  # thermal draft coefficient
    npl_tall=(0.30, 0.50),  # h_NPL / H, 30 floors and over
    npl=(0.30, 0.60),  # 29 floors and under
    f_core=(0.50, 0.90),  # core air temperature: T_out + f (T_bldg - T_out), D
    dco2_core=(0.0, 200.0),  # ppm over outdoors in core air, D (IAQ hookup)
    g_full=(0.25, 0.50),  # shielding factor when upwind neighbours are as tall as us or taller
    terrain=(0.0, 1.0),  # 0 = urban (alpha 0.33, delta 460 m), 1 = suburban (alpha 0.22, delta 370 m)
)
TALL_FLOORS = 30
# Reference runs have no site: upwind neighbours of similar height, the common case (TN44 "uniformly sheltered").
# An assumption of the reference runs only; a real site takes h/H from OSM by wind direction (§1).
REF_H_RATIO = (0.5, 1.0)


# ---------------------------------------------------------------- wind
def incidence(wind_from, normal_az):
    """Angle (deg, 0..180) between the direction the wind comes from and a face's outward normal."""
    return np.abs((np.asarray(wind_from, float) - normal_az + 180.0) % 360.0 - 180.0)


def cp(theta, sr: float):
    """Face-averaged Cp at incidence theta (deg) for side ratio sr, linear in angle and in sr (clamped 0.25-4)."""
    sr = float(np.clip(sr, CP_SR[0], CP_SR[-1]))
    row = np.array([np.interp(sr, CP_SR, CP_TABLE[:, j]) for j in range(len(CP_ANGLES))])
    return np.interp(np.abs(theta), CP_ANGLES, row)


def k_height(height: float, terrain) -> np.ndarray:
    """Wind speed at roof height over the 10 m open-terrain (alpha 0.14, delta 270 m) value: ASHRAE profile,
    interpolated between urban (terrain 0) and suburban (terrain 1) sites (§4.2)."""
    met = (270.0 / 10.0) ** 0.14
    urban = met * (height / 460.0) ** 0.33
    suburb = met * (height / 370.0) ** 0.22
    t = np.asarray(terrain, float)
    return (1 - t) * urban + t * suburb


def shield(h_ratio, g_full):
    """Shielding factor from upwind neighbour height / own height (§4.2): 1 at <= 1/6, 0.6 at 1/2, g_full at >= 1,
    linear in between."""
    x = np.asarray(h_ratio, float)
    g_full = np.asarray(g_full, float)
    lo = np.interp(x, [1 / 6, 0.5], [1.0, 0.6])
    hi = 0.6 + (g_full - 0.6) * np.clip((x - 0.5) / 0.5, 0, 1)
    return np.where(x <= 0.5, lo, hi)


def cp_inside(wind_from, front_az: float, shape: str):
    """Core (building interior) Cp: perimeter-weighted mean of the four walls (§4.1, grade C)."""
    a = ASPECT[shape]
    long_w, short_w = a, 1.0  # front/back walls are the long ones
    tot = 0.0
    for k, w in enumerate((long_w, short_w, long_w, short_w)):
        sr = (short_w if w == long_w else long_w) / w
        tot = tot + w * cp(incidence(wind_from, front_az + 90.0 * k), sr)
    return tot / (2 * (long_w + short_w))


# ---------------------------------------------------------------- unit geometry
@dataclass(frozen=True)
class Face:
    name: str  # "front" | "back" | "side"
    normal_az: float
    share: float  # of C_ext
    sr: float


def faces_for(env: rc.Envelope, front_az: float, shape: str, end_unit: bool, side_az: float | None = None) -> list:
    """Exterior faces of one unit with C_ext shares by exterior area: front = every "S" element, back = every "N"
    element, side = the gable wall of an end unit. E/W indirect walls face the stair hall and belong to C_int."""
    def area(o):
        return sum(d.get(o, 0.0) for d in (env.wall_dir, env.wall_ind, env.win_dir, env.win_ind))

    a = ASPECT[shape]
    parts = [("front", front_az, area("S"), 1 / a), ("back", front_az + 180.0, area("N"), 1 / a)]
    if end_unit:
        parts.append(("side", front_az + 90.0 if side_az is None else side_az, env.side_wall, a))
    tot = sum(p[2] for p in parts)
    return [Face(nm, az % 360.0, ar / tot, sr) for nm, az, ar, sr in parts]


def zone_alloc(env: rc.Envelope, face: str) -> np.ndarray:
    """(zone,) share of a face's inflow by zone: the area-weighted facade split of that face's elements."""
    if face == "side":
        return rc.SIDE_SPLIT.copy()
    o = "S" if face == "front" else "N"
    v, tot = np.zeros(len(env.zone_frac)), 0.0
    for kind in ("wall_dir", "wall_ind", "win_dir", "win_ind"):
        ar = getattr(env, kind).get(o, 0.0)
        v += ar * env.split(kind, o)
        tot += ar
    return v / tot


# ---------------------------------------------------------------- solve
def solve(c: np.ndarray, p: np.ndarray, n: np.ndarray, iters: int = 64):
    """Unit pressure and path flows. c (S, P) m3/h/Pa^n, p (S, H, P) Pa path-end pressures, n (S,).
    Returns (p_unit (S, H), q (S, H, P) m3/h positive into the unit)."""
    cc, nn = c[:, None, :], n[:, None, None]

    def flow(pu):
        d = p - pu[..., None]
        return cc * np.sign(d) * np.abs(d) ** nn

    lo, hi = p.min(-1), p.max(-1)
    for _ in range(iters):
        mid = 0.5 * (lo + hi)
        net = flow(mid).sum(-1)  # decreasing in the unit pressure
        lo, hi = np.where(net > 0, mid, lo), np.where(net > 0, hi, mid)
    pu = 0.5 * (lo + hi)
    return pu, flow(pu)


@dataclass
class Flows:
    faces: list  # Face entries, in the order of q_face's last axis
    q_face: np.ndarray  # (S, H, F) m3/h, positive = into the unit
    q_core: np.ndarray  # (S, H)
    p_unit: np.ndarray  # (S, H) Pa
    t_core: np.ndarray  # (S, H) degC

    @property
    def residual(self) -> np.ndarray:
        return self.q_face.sum(-1) + self.q_core

    def outdoor_in(self) -> np.ndarray:
        return np.clip(self.q_face, 0, None).sum(-1)

    def core_in(self) -> np.ndarray:
        return np.clip(self.q_core, 0, None)


def leakage(env: rc.Envelope, faces: list, prm: dict, h_unit: float, height: float, front_az: float, shape: str,
            t_out, t_bldg, wind, wind_dir, h_ratio=None) -> Flows:
    """Hourly flows for S samples.

    prm: (S,) arrays ach50, phi, n, s, npl (h_NPL / H), f_core, g_full, terrain; h_ratio (S,) or (S, 360) by the
    1-degree bin of the direction the wind comes from (None: prm["h_ratio"]). t_out, wind (m/s), wind_dir (deg,
    from) are (H,); t_bldg is (H,) or (S, H)."""
    S, H = len(prm["n"]), len(t_out)
    t_out = np.asarray(t_out, float)
    t_bldg = np.broadcast_to(np.asarray(t_bldg, float), (S, H))
    vol = env.area * rc.CEILING_H
    n, s = prm["n"], prm["s"]
    c_ext = prm["phi"] * prm["ach50"] * vol / 50.0 ** n
    c_int = c_ext * (s / (1 - s)) ** n
    c = np.column_stack([c_ext * f.share for f in faces] + [c_int])
    # stack: theoretical pressure of outdoors over the core at the unit's height (positive below the NPL in winter)
    dps = STACK_K * (prm["npl"][:, None] * height - h_unit) * (1 / (t_out + 273.15) - 1 / (t_bldg + 273.15))
    q_dyn = 0.5 * RHO * (k_height(height, prm["terrain"])[:, None] * np.asarray(wind, float)) ** 2  # (S, H)
    hr = prm["h_ratio"] if h_ratio is None else h_ratio
    hr = np.asarray(hr, float)
    if hr.ndim == 2:  # by wind direction
        hr = hr[:, np.asarray(np.floor(np.asarray(wind_dir) % 360.0), int)]
    else:
        hr = np.broadcast_to(hr[:, None], (S, H))
    g = shield(hr, prm["g_full"][:, None])
    p = np.empty((S, H, len(faces) + 1))
    for j, f in enumerate(faces):
        p[..., j] = q_dyn * g * cp(incidence(wind_dir, f.normal_az), f.sr)[None, :]
    p[..., -1] = -dps + q_dyn * g * cp_inside(wind_dir, front_az, shape)[None, :]
    pu, q = solve(c, p, n)
    t_core = t_out[None, :] + prm["f_core"][:, None] * (t_bldg - t_out[None, :])
    return Flows(list(faces), q[..., :-1], q[..., -1], pu, t_core)


def air_in(env: rc.Envelope, fl: Flows) -> rc.AirIn:
    """Zone inflows for simulate(): outdoor air to the zones on each face (§2.2 split), core air to the hall zone."""
    nz = len(env.zone_frac)
    alloc = np.array([zone_alloc(env, f.name) for f in fl.faces])  # (F, nz)
    q_out = np.clip(fl.q_face, 0, None) @ alloc  # (S, H, nz)
    q_core = np.zeros(q_out.shape)
    q_core[..., CORE_ZONE] = fl.core_in()
    if nz != q_out.shape[-1]:
        raise ValueError("zone count mismatch")
    return rc.AirIn(q_out=q_out, q_core=q_core, t_core=fl.t_core)


def constant(env: rc.Envelope, ach, hours: int) -> rc.AirIn:
    """Constant mode (§4.3): the v1 per-era air change from outdoors, spread over zones by volume as in v1.0."""
    ach = np.asarray(ach, float)
    q = ach[:, None] * env.area * rc.CEILING_H * env.zone_frac[None, :]  # (S, nz)
    return rc.AirIn(q_out=np.broadcast_to(q[:, None, :], (len(ach), hours, len(env.zone_frac))))


# ---------------------------------------------------------------- parameter draws (§4.2)
def draw(rng, year: int, floors: int, kind: str = "아파트") -> dict:
    """One building's leakage parameters. kind: K-apt 단지분류 ("아파트" | "주상복합")."""
    u = lambda r: float(rng.uniform(*r))  # noqa: E731
    return dict(
        ach50=u(ACH50[year]),
        phi=u(RANGES["phi_mixed" if kind == "주상복합" else "phi_apartment"]),
        n=u(RANGES["n"]), s=u(RANGES["s"]),
        npl=u(RANGES["npl_tall" if floors >= TALL_FLOORS else "npl"]),
        f_core=u(RANGES["f_core"]), g_full=u(RANGES["g_full"]), terrain=u(RANGES["terrain"]),
        h_ratio=u(REF_H_RATIO),
    )


def stack(draws: list[dict]) -> dict:
    return {k: np.array([d[k] for d in draws], float) for k in draws[0]}
