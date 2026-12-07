"""Multi-zone RC model of one Korean apartment unit with floor heating and neighbor-aware slabs.

Each zone has five temperature states: air (+furniture), heated floor layer, the structural slab under it,
the ceiling slab over it, and interior concrete mass. Units above and below are handled with one-way
references (docs/magok-rc-protocol.md): heat sent down into the slab is metered by this unit but lost to the
unit below; the ceiling slab is warmed by the unit above, whose heated layer is assumed to track ours, and
that heat is not metered here. Many parameter samples are simulated at once as one block-diagonal system.

The same engine runs the summer cooling model (docs/cooling-spec-v1.md) when simulate() gets a Cooling config: the
equipment then removes heat from the air node instead of heating the floor layer, each zone carries a water-vapour
state (docs/iaq-spec-v0.md §1.1), and windows can open. Sol-air on the roof and walls, the angle-dependent glazing
transmittance and the unextended-balcony air node are opt-in Params fields; left at None, the winter model runs exactly
as before (tests/test_cool_v1.py keeps spec_v1 results identical).
"""

from __future__ import annotations

import datetime as dt
import json
from dataclasses import dataclass, field
from pathlib import Path

import numpy as np
import scipy.sparse as sp
import scipy.sparse.linalg as spla

RHO_CP_AIR = 1.2 * 1005.0  # J/m3K
CEILING_H = 2.3  # m, clear height
DT = 600.0  # s

# Floor build-up (표준바닥구조 2013, 벽식): mortar 40 + foamed concrete 40 + resilient layer 20 + slab 210 mm.
G_FLOOR_UP = 6.4  # W/m2K, heated layer -> room (finish + surface)
R_HEATED_TO_SLAB = 0.04 / 0.16 + 0.02 / 0.04 + 0.105 / 1.6  # m2K/W, foamed concrete + resilient + half slab
R_CEILING = 0.105 / 1.6 + 0.17  # m2K/W, half slab + ceiling surface (heat flowing down)
C_HEATED = 0.04 * 2000 * 900 + 0.04 * 450 * 1000  # J/m2K
C_SLAB = 0.21 * 2200 * 900
C_AIR = RHO_CP_AIR * CEILING_H + 10e3  # air plus furniture (build() recomputes from CEILING_H and FURNITURE_C)
C_MASS = 2.0 * 0.08 * 2200 * 900  # interior concrete walls per m2 floor
G_MASS = 2.0 * 8.0  # W/m2K per m2 floor
R_SE = 0.04  # exterior surface resistance, m2K/W (ISO 6946)
H_R = 4.2  # exterior long-wave coefficient 4*eps*sigma*T^3, eps 0.9 at 273 K
INDIRECT_FACTOR = 0.5  # unheated balcony / stair hall sits halfway between inside and outside
DOOR_FLOW = 60.0  # m3/h between the living zone and each other zone
SOLAR_TO_AIR = 0.5  # share of transmitted solar landing on the air node; the rest goes to the heated floor
FURNITURE_C = 10e3  # J/m2K of floor, lumped with the air node
U_PARTY = 2.6  # W/m2K, 200 mm RC party wall with two interior surface resistances (0.13 + 0.125 + 0.13)
STATES = ("air", "heated", "slab", "ceiling", "mass")
NS = len(STATES)
# --- summer additions (docs/cooling-spec-v1.md); used only when the matching Params / simulate() options are set ---
BAL_DEPTH = 1.5  # m, unextended balcony depth (LH plan, spec §2.4)
BAL_TAU = 0.70  # solar transmittance of the balcony's outer glazing (spec §2.4)


@dataclass(frozen=True)
class Envelope:
    """Envelope areas (m2) of one unit by element and orientation, from LH 2020 Tables 3.22/3.24."""

    area: float
    wall_dir: dict[str, float]
    wall_ind: dict[str, float]
    win_dir: dict[str, float]
    win_ind: dict[str, float]
    door_ind: float
    side_wall: float  # gable wall, exterior only for end units
    layout: Layout | None = None  # per-home rooms (model spec v1.1 §2.2); None = the LH plan (ZONE_FRAC, splits)

    def scaled(self, area: float) -> Envelope:
        s = area / self.area

        def f(d: dict[str, float]) -> dict[str, float]:
            return {k: v * s for k, v in d.items()}

        return Envelope(area, f(self.wall_dir), f(self.wall_ind), f(self.win_dir), f(self.win_ind),
                        self.door_ind * s, self.side_wall * s, self.layout)

    @property
    def zone_frac(self) -> np.ndarray:
        return ZONE_FRAC if self.layout is None else np.array(self.layout.zone_frac)

    def split(self, kind: str, orient: str) -> np.ndarray:
        """(zone,) shares of the `kind` element ("wall_dir", "wall_ind", "win_dir", "win_ind") facing `orient`
        ("S" front, "N" back, "E"/"W" side)."""
        if self.layout is not None:
            for k, o, v in self.layout.splits:
                if k == kind and o == orient:
                    return np.array(v)
        return facade_split(orient)


@dataclass(frozen=True)
class Layout:
    zone_frac: tuple[float, ...]
    splits: tuple[tuple[str, str, tuple[float, ...]], ...]  # (kind, orient, zone shares)


LH59 = Envelope(
    59.0,
    wall_dir={"S": 8.58, "N": 9.732},
    wall_ind={"E": 2.5836, "W": 5.556, "S": 4.47, "N": 19.1976},
    win_dir={"S": 12.54, "N": 1.44},
    win_ind={"E": 3.6, "S": 3.45},
    door_ind=2.42 + 1.47,
    side_wall=15.54,
)
LH84 = Envelope(
    84.6782,
    wall_dir={"S": 10.716, "N": 15.696},
    wall_ind={"E": 3.414, "W": 3.084, "S": 5.6868, "N": 14.356},
    win_dir={"S": 15.18, "N": 2.52},
    win_ind={"S": 3.45},
    door_ind=2.42 + 1.89,
    side_wall=18.42,
)


def envelope_for(area: float) -> Envelope:
    return (LH59 if area < 72 else LH84).scaled(area)


# Zones: living+kitchen, master bedroom, bedroom 2, bedroom 3, bath+entry+hall.
ZONE_FRAC = np.array([0.38, 0.17, 0.12, 0.11, 0.22])
SOUTH_SPLIT = ZONE_FRAC[:4] / ZONE_FRAC[:4].sum()  # front rooms share the south facade
NORTH_SPLIT = np.array([0.4, 0, 0, 0, 0.6])
SIDE_SPLIT = np.array([0, 0, 0, 0.5, 0.5])  # east/west and gable


def facade_split(orient: str) -> np.ndarray:
    if orient == "S":
        return np.append(SOUTH_SPLIT, 0.0)
    if orient == "N":
        return NORTH_SPLIT
    return SIDE_SPLIT


# One front bedroom of the LH 84.68 m2 4-bay plan (LH 2020 Fig. 3.1): 3.16 m wide, 1.8 x 2.2 m window, 2.2 m height.
LH84_AREA = 84.6782
BEDROOM_WIN = 1.8 * 2.2
BEDROOM_WALL = 3.16 * 2.2 - BEDROOM_WIN
MASTER = 1
BACK_ROOMS = {4: (), 3: (3,), 2: (2, 3)}  # bedrooms that move to the back facade (model spec v1.1 §2.2)


def with_layout(env: Envelope, bays: int = 4, master_m2: float | None = None) -> Envelope:
    """The envelope with the user's plan answers (model spec v1.1 §2.2).

    master_m2: master bedroom area; the other zones keep their LH ratios and fill the rest. bays: 3 moves bedroom 3,
    2 moves bedrooms 2 and 3 to the back; each moved room takes one LH bedroom's window and wall (scaled by unit
    area) from the front direct facade to the back direct facade, and its share of the back goes to that room.
    4 bays and no master answer return env itself (the v1.0 plan)."""
    if bays == 4 and master_m2 is None:
        return env
    zf = ZONE_FRAC.copy()
    if master_m2 is not None:
        f = master_m2 / env.area
        if not 0.05 < f < 0.5:
            raise ValueError(f"master bedroom {master_m2} m2 in a {env.area} m2 unit")
        rest = np.delete(ZONE_FRAC, MASTER)
        zf = np.insert(rest * (1 - f) / rest.sum(), MASTER, f)
    moved = BACK_ROOMS[bays]
    k = env.area / LH84_AREA
    m_wall, m_win = len(moved) * BEDROOM_WALL * k, len(moved) * BEDROOM_WIN * k
    wall_dir, win_dir = dict(env.wall_dir), dict(env.win_dir)
    if wall_dir.get("S", 0.0) <= m_wall or win_dir.get("S", 0.0) <= m_win:
        raise ValueError("front facade too small for the moved bedrooms")
    n0_wall, n0_win = wall_dir.get("N", 0.0), win_dir.get("N", 0.0)
    wall_dir["S"] -= m_wall
    win_dir["S"] -= m_win
    wall_dir["N"] = n0_wall + m_wall
    win_dir["N"] = n0_win + m_win
    front = [z for z in range(4) if z not in moved]
    south = np.zeros(len(zf))
    south[front] = zf[front] / zf[front].sum()

    def back(a0, am):
        v = a0 * NORTH_SPLIT
        for z in moved:
            v[z] += am / len(moved)
        return v / v.sum()

    splits = []
    for kind, d in (("wall_dir", wall_dir), ("wall_ind", env.wall_ind), ("win_dir", win_dir),
                    ("win_ind", env.win_ind)):
        for o in d:
            if o == "S":
                v = south
            elif o == "N" and kind == "wall_dir" and moved:
                v = back(n0_wall, m_wall)
            elif o == "N" and kind == "win_dir" and moved:
                v = back(n0_win, m_win)
            elif o == "N":
                v = NORTH_SPLIT
            else:
                v = SIDE_SPLIT
            splits.append((kind, o, tuple(float(x) for x in v)))
    return Envelope(env.area, wall_dir, dict(env.wall_ind), win_dir, dict(env.win_ind), env.door_ind,
                    env.side_wall, Layout(tuple(float(x) for x in zf), tuple(splits)))


POSITIONS = ("mid", "low_ground", "low_pilotis", "top")


@dataclass
class Params:
    """One value per sample (arrays of equal length)."""

    u_wall_dir: np.ndarray
    u_wall_ind: np.ndarray
    u_win_dir: np.ndarray
    u_win_ind: np.ndarray
    shgc: np.ndarray
    u_roof: np.ndarray
    u_low: np.ndarray
    t_ground: np.ndarray  # unheated space under a ground-floor unit, degC
    ach: np.ndarray
    t_set: np.ndarray
    q_int: np.ndarray  # W/m2
    r_hs_mult: np.ndarray
    side_frac: np.ndarray = field(default=None)  # share of the gable wall counted as exterior
    ext: np.ndarray = field(default=None)  # share of the south direct facade with the balcony extended (1 = LH plan)
    sky: np.ndarray = field(default=None)  # 1 = include long-wave loss to the sky (ISO 13790), 0 = off
    f_sky_front: np.ndarray = field(default=None)  # sky view factor of the front facade (0.5 unobstructed)
    f_sky_back: np.ndarray = field(default=None)
    u_door: np.ndarray = field(default=None)  # entrance door to the stair hall (indirect), W/m2K
    u_side: np.ndarray = field(default=None)  # gable wall; defaults to u_wall_dir
    tb_ua: np.ndarray = field(default=None)  # linear thermal bridges, W/K per m2 of floor, on the air node
    # --- model spec v1 (docs/model-spec-v1.md); defaults keep the earlier Magok runs unchanged ---
    zone_on: np.ndarray = field(default=None)  # (sample, zone) 1 = heating valve open, 0 = room not heated
    u_part: np.ndarray = field(default=None)  # interior partition between each room and the living zone, W/m2K
    party: np.ndarray = field(default=None)  # party wall area to a side neighbour, as a share of the gable area
    indirect: np.ndarray = field(default=None)  # per-sample INDIRECT_FACTOR; None = module value at build time
    door_flow: np.ndarray = field(default=None)  # per-sample DOOR_FLOW (m3/h); None = module value at build time
    # --- cooling spec v1 (docs/cooling-spec-v1.md §1.2); None = off, so the winter model is unchanged ---
    alpha_roof: np.ndarray = field(default=None)  # roof solar absorptance: sol-air on the top-floor roof (§2.2)
    alpha_wall: np.ndarray = field(default=None)  # direct exterior wall solar absorptance: sol-air (§2.2)
    iam_w: np.ndarray = field(default=None)  # (sample, len(IAM_CURVES)) weights; windows see Weather.sol_win (§2.3)
    bal_u: np.ndarray = field(default=None)  # outer glazing U of an unextended balcony: balcony air node on (§2.4)
    bal_alpha: np.ndarray = field(default=None)  # balcony floor solar absorptance
    bal_ach: np.ndarray = field(default=None)  # balcony air change with outdoors, windows closed, 1/h

    def __post_init__(self) -> None:
        if self.zone_on is None:
            self.zone_on = np.ones((len(self.u_wall_dir), len(ZONE_FRAC)))
        if self.u_part is None:
            self.u_part = np.zeros_like(self.u_wall_dir)
        if self.party is None:
            self.party = np.zeros_like(self.u_wall_dir)
        if self.u_door is None:
            self.u_door = np.full_like(self.u_wall_dir, 2.7)
        if self.u_side is None:
            self.u_side = self.u_wall_dir.copy()
        if self.tb_ua is None:
            self.tb_ua = np.zeros_like(self.u_wall_dir)
        if self.side_frac is None:
            self.side_frac = np.full_like(self.u_wall_dir, 0.5)
        if self.ext is None:
            self.ext = np.ones_like(self.u_wall_dir)
        if self.sky is None:
            self.sky = np.zeros_like(self.u_wall_dir)
        if self.f_sky_front is None:
            self.f_sky_front = np.full_like(self.u_wall_dir, 0.5)
        if self.f_sky_back is None:
            self.f_sky_back = np.full_like(self.u_wall_dir, 0.5)

    @property
    def n(self) -> int:
        return len(self.u_wall_dir)


@dataclass
class Weather:
    time: list[dt.datetime]  # hourly, local time, value = mean over the preceding hour
    t_out: np.ndarray
    sol_s: np.ndarray  # W/m2 on the front (south) facade; (hour,) or per sample (sample, hour)
    sol_n: np.ndarray  # W/m2 on the back (north) facade; same shape rules
    sol_r: np.ndarray | None = None  # W/m2 reaching a south window behind an unextended balcony; None = sol_s
    dt_sky: np.ndarray | None = None  # (hour,) air minus sky temperature, K; None = 0
    # --- summer fields (cooling spec v1); unused by the winter model ---
    sol_h: np.ndarray | None = None  # (hour,) global horizontal irradiance, W/m2 (roof sol-air)
    sol_win: np.ndarray | None = None  # (curve, facade, hour) window irradiance after the angle modifier of each
    #                                    IAM_CURVES entry; facade 0 front, 1 back, 2 behind an unextended balcony
    rh: np.ndarray | None = None  # (hour,) outdoor relative humidity, %
    wind: np.ndarray | None = None  # (hour,) 10 m wind speed, m/s
    rain: np.ndarray | None = None  # (hour,) precipitation, mm
    # --- model spec v1.1: the front facade's azimuth behind sol_s / sol_n, and the wind direction ---
    front_az: float = 180.0  # degrees from north, clockwise
    wind_dir: np.ndarray | None = None  # (hour,) direction the 10 m wind comes from, degrees


def sun_position(times: list[dt.datetime], lat: float, lon: float, tz_hours: float = 9.0):
    """Solar altitude and azimuth (radians, azimuth clockwise from north) at the given local times."""
    phi = np.radians(lat)
    doy = np.array([t.timetuple().tm_yday for t in times])
    hour = np.array([t.hour + t.minute / 60 for t in times])
    b = np.radians(360 * (doy - 81) / 364)
    eot = 9.87 * np.sin(2 * b) - 7.53 * np.cos(b) - 1.5 * np.sin(b)
    solar_time = hour + (4 * (lon - 15 * tz_hours) + eot) / 60
    w = np.radians(15 * (solar_time - 12))
    d = np.radians(23.45 * np.sin(np.radians(360 * (284 + doy) / 365)))
    sin_alt = np.sin(phi) * np.sin(d) + np.cos(phi) * np.cos(d) * np.cos(w)
    alt = np.arcsin(np.clip(sin_alt, -1, 1))
    # east/north components of the unit vector toward the sun
    east = -np.cos(d) * np.sin(w)
    north = np.sin(d) * np.cos(phi) - np.cos(d) * np.sin(phi) * np.cos(w)
    return alt, np.arctan2(east, north) % (2 * np.pi)


def vertical_irradiance(times: list[dt.datetime], ghi, dni, dhi, lat: float, lon: float, tz_hours: float = 9.0):
    """Hourly irradiance on vertical south and north facades (isotropic sky, ground albedo 0.2)."""
    mid = [t - dt.timedelta(minutes=30) for t in times]
    alt, az = sun_position(mid, lat, lon, tz_hours)
    up = np.sin(alt) > 0.01
    cos_s = np.cos(alt) * -np.cos(az)  # facade normal pointing south (azimuth 180)
    diffuse = 0.5 * dhi + 0.1 * ghi
    sol_s = diffuse + np.where(up, dni * np.clip(cos_s, 0, None), 0)
    sol_n = diffuse + np.where(up, dni * np.clip(-cos_s, 0, None), 0)
    return sol_s, sol_n


# Glazing angle modifiers (docs/cooling-spec-v1.md §2.3): SHGC(theta) / SHGC(0) for direct sun at the incidence
# angles IAM_ANGLES, and the hemispherical (diffuse) ratio. ASHRAE Handbook Fundamentals 2017/2021 ch. 15 Table 10,
# centre of glass: 5a double clear, 25a double low-e, 29b triple clear. 0-40 degrees run linearly from 1.0, 80-90
# degrees linearly to 0.
IAM_ANGLES = (0.0, 40.0, 50.0, 60.0, 70.0, 80.0, 90.0)
IAM_CURVES = {
    "5a": ((1.0, 0.97, 0.93, 0.84, 0.66, 0.34, 0.0), 0.87),
    "25a": ((1.0, 0.98, 0.93, 0.83, 0.66, 0.34, 0.0), 0.88),
    "29b": ((1.0, 0.95, 0.90, 0.79, 0.57, 0.26, 0.0), 0.84),
}
IAM_KEYS = tuple(IAM_CURVES)


def iam_direct(theta_deg, curve: str):
    """Direct-beam angle modifier of an IAM_CURVES entry at incidence angle theta (degrees)."""
    return np.interp(theta_deg, IAM_ANGLES, IAM_CURVES[curve][0])


def facade_irradiance(times: list[dt.datetime], ghi, dni, dhi, lat: float, lon: float, normal_az: float,
                      horizon: np.ndarray | None = None, tz_hours: float = 9.0, sub: int = 4, sun=None,
                      iam: str | None = None) -> np.ndarray:
    """Hourly irradiance on a vertical facade facing `normal_az` (degrees from north, clockwise).

    horizon: obstruction elevation angle (radians) for relative azimuths -90..89 degrees (180 values, 1 degree
    bins; index 0 = 90 degrees to the left of the normal). Direct sun counts only when the sun is above it; the sky
    diffuse part is scaled by the vertical-surface sky view factor (0.5 when unobstructed). Each hourly value is the
    mean over `sub` instants within the preceding hour. `sun` may pass precomputed sub_suns(times, ...) output.
    iam: an IAM_CURVES key; the result is then the irradiance a window passes relative to normal incidence (direct
    times the angle modifier, sky and ground diffuse times the hemispherical ratio).
    """
    h = np.zeros(180) if horizon is None else np.clip(horizon, 0, np.pi / 2)
    rel = np.radians(np.arange(-90, 90) + 0.5)
    svf = float(np.sum(np.cos(rel) * (np.pi / 4 - h / 2 - np.sin(2 * h) / 4)) * np.radians(1) / np.pi)
    n = len(times)
    direct = np.zeros(n)
    sun = sun if sun is not None else sub_suns(times, lat, lon, tz_hours, sub)
    for alt, az in sun:
        phi = (np.degrees(az) - normal_az + 180) % 360 - 180
        front = (np.abs(phi) < 90) & (np.sin(alt) > 0.01)
        idx = np.clip(np.floor(phi + 90).astype(int), 0, 179)
        lit = front & (alt > h[idx])
        if iam is None:
            direct += np.where(lit, dni * np.cos(alt) * np.cos(np.radians(phi)), 0) / len(sun)
        else:
            cos_i = np.clip(np.cos(alt) * np.cos(np.radians(phi)), 0, 1)
            beam = dni * cos_i * iam_direct(np.degrees(np.arccos(cos_i)), iam)
            direct += np.where(lit, beam, 0) / len(sun)
    if iam is not None:
        return direct + IAM_CURVES[iam][1] * (svf * dhi + 0.1 * ghi)
    return direct + svf * dhi + 0.1 * ghi


def recessed_irradiance(times: list[dt.datetime], ghi, dni, dhi, lat: float, lon: float, normal_az: float,
                        horizon: np.ndarray | None = None, depth: float = 1.5, height: float = 2.2, tau: float = 0.70,
                        sun=None, tz_hours: float = 9.0, sub: int = 4, iam: str | None = None) -> np.ndarray:
    """Irradiance reaching a window set back behind a glazed balcony: outer glass transmittance `tau`, the balcony
    slab above acts as a 2D overhang of `depth` over a window of `height`; sky seen between the skyline and the
    overhang cut-off at the window's mid-height. iam: as in facade_irradiance, applied to the inner window (the outer
    glass keeps the constant tau)."""
    h = np.zeros(180) if horizon is None else np.clip(horizon, 0, np.pi / 2)
    rel = np.radians(np.arange(-90, 90) + 0.5)
    cap = np.arctan(0.5 * height * np.cos(rel) / depth)  # cut-off elevation along each ray (profile geometry)
    G = lambda x: x / 2 + np.sin(2 * x) / 4
    svf = float(np.sum(np.cos(rel) * np.clip(G(cap) - G(np.minimum(h, cap)), 0, None)) * np.radians(1) / np.pi)
    sun = sun if sun is not None else sub_suns(times, lat, lon, tz_hours, sub)
    direct = np.zeros(len(times))
    for alt, az in sun:
        phi = (np.degrees(az) - normal_az + 180) % 360 - 180
        front = (np.abs(phi) < 90) & (np.sin(alt) > 0.01)
        idx = np.clip(np.floor(phi + 90).astype(int), 0, 179)
        with np.errstate(divide="ignore", invalid="ignore"):
            tan_profile = np.tan(alt) / np.cos(np.radians(phi))
        lit_frac = np.clip(1 - depth * np.nan_to_num(tan_profile, nan=1e9) / height, 0, 1)
        lit = front & (alt > h[idx])
        if iam is None:
            direct += np.where(lit, dni * np.cos(alt) * np.cos(np.radians(phi)) * lit_frac, 0) / len(sun)
        else:
            cos_i = np.clip(np.cos(alt) * np.cos(np.radians(phi)), 0, 1)
            beam = dni * cos_i * lit_frac * iam_direct(np.degrees(np.arccos(cos_i)), iam)
            direct += np.where(lit, beam, 0) / len(sun)
    if iam is not None:
        return tau * (direct + IAM_CURVES[iam][1] * (svf * dhi + 0.1 * ghi))
    return tau * (direct + svf * dhi + 0.1 * ghi)


def sky_temperature_drop(t_air, rh, cloud_cover):
    """Air minus sky temperature (K): Clark & Allen sky emissivity (the EnergyPlus default) with cloud cover in %."""
    a, b = 17.62, 243.12
    g = np.log(np.clip(rh, 1, 100) / 100) + a * t_air / (b + t_air)
    t_dew = b * g / (a - g)
    n = np.clip(cloud_cover, 0, 100) / 10
    eps = (0.787 + 0.764 * np.log((t_dew + 273.15) / 273.0)) * (1 + 0.0224 * n - 0.0035 * n ** 2 + 0.00028 * n ** 3)
    t_k = t_air + 273.15
    return t_k * (1 - np.clip(eps, 0, 1) ** 0.25)


def sub_suns(times: list[dt.datetime], lat: float, lon: float, tz_hours: float = 9.0, sub: int = 4):
    """Sun positions at `sub` evenly spaced instants inside each preceding hour."""
    return [sun_position([t - dt.timedelta(minutes=60 * (k + 0.5) / sub) for t in times], lat, lon, tz_hours)
            for k in range(sub)]


def load_openmeteo(path: Path, lat: float, lon: float) -> Weather:
    h = json.loads(path.read_text())["hourly"]
    times = [dt.datetime.fromisoformat(t) for t in h["time"]]
    arr = {k: np.array([np.nan if v is None else v for v in h[k]], dtype=float) for k in h if k != "time"}
    s, n = vertical_irradiance(times, arr["shortwave_radiation"], arr["direct_normal_irradiance"],
                               arr["diffuse_radiation"], lat, lon)
    return Weather(times, arr["temperature_2m"], s, n)


# ---------------------------------------------------------------- moist air (cooling spec v1 §2.9)
P_ATM = 101325.0  # Pa
CP_DA, CP_V, H_WE = 1.00484e3, 1.85895e3, 2.50094e6  # EnergyPlus psychrometric constants, J/kgK and J/kg


def p_sat(t):
    """Saturation vapour pressure, Pa: the Magnus form of airlab.iaq_v0.p_sat."""
    return 610.94 * np.exp(17.625 * t / (t + 243.04))


def w_from_pv(pv):
    """Humidity ratio (kg/kg dry air) from vapour pressure (Pa)."""
    return 0.621945 * pv / (P_ATM - pv)


def pv_from_w(w):
    return w * P_ATM / (0.621945 + w)


def w_sat(t):
    return w_from_pv(p_sat(t))


def enthalpy(t, w):
    """Moist-air enthalpy, J/kg dry air."""
    return CP_DA * t + w * (H_WE + CP_V * t)


def h_fg(t):
    """Latent heat carried by a kg of vapour at t in the enthalpy above, J/kg."""
    return H_WE + CP_V * t


def rho_dry(t, pv):
    """Dry-air density, kg/m3."""
    return (P_ATM - pv) / (287.042 * (t + 273.15))


def vapour_to_w(t, v):
    """Humidity ratio from vapour density v (g/m3, the airlab.iaq_v0 state) at t."""
    return w_from_pv(v * (t + 273.15) / 2.1674)


def w_from_tdb_twb(tdb, twb):
    """Humidity ratio from dry and wet bulb (EnergyPlus PsyWFnTdbTwbPb)."""
    ws = w_sat(twb)
    return ((2501 - 2.326 * twb) * ws - 1.006 * (tdb - twb)) / (2501 + 1.86 * tdb - 4.186 * twb)


_T_GRID = np.arange(-40.0, 80.0001, 0.005)
_H_SAT = enthalpy(_T_GRID, w_sat(_T_GRID))


def t_sat_from_h(h):
    """Temperature of saturated air with enthalpy h (inverse of enthalpy(t, w_sat(t)), tabulated)."""
    return np.interp(h, _H_SAT, _T_GRID)


# ---------------------------------------------------------------- room air conditioners (cooling spec v1 §2.6, §2.9)
RATED_INDOOR = (26.7, 19.4)  # dry / wet bulb at rating, degC (EnergyPlus Coil:Cooling:DX:SingleSpeed)
CAP_29, POW_29 = 1.077, 0.914  # ISO 16358-1 Table 1 defaults: capacity and power at 29 C over 35 C
CD = 0.25  # ISO 16358-1 degradation coefficient of cyclic operation
# ISO 16358-1:2013 Table 3, reference outdoor temperature bins for cooling (1,817 h) and the defined load line:
# 0 at 20 C, full capacity at 35 C (Formula 2)
ISO_BIN_T = np.arange(21.0, 36.0)
ISO_BIN_H = np.array([100, 139, 165, 196, 210, 215, 210, 181, 150, 120, 75, 35, 11, 6, 4], float)


def cap_factor(t_out):
    """Full-load capacity at outdoor t over the 35 C rating: linear through ISO 16358-1 defaults, held at 20/40 C."""
    t = np.clip(t_out, 20.0, 40.0)
    return 1.0 + (CAP_29 - 1.0) / (29.0 - 35.0) * (t - 35.0)


def power_factor(t_out):
    t = np.clip(t_out, 20.0, 40.0)
    return 1.0 + (POW_29 - 1.0) / (29.0 - 35.0) * (t - 35.0)


def part_load_mult(plr, min_frac, peak):
    """COP multiplier at part-load ratio plr (load over full capacity at that outdoor temperature).

    Between min_frac and 1: a parabola through 1.0 at plr 0 and 1 with its top, `peak`, at 0.5 (spec §2.6 gives only
    the 50 % peak, 1.0-1.3, D). Below min_frac the unit cycles at min_frac: ISO 16358-1 PLF = 1 - CD (1 - X), X = load
    over the minimum capacity."""
    x = np.clip(plr, min_frac, 1.0)
    m = 1.0 + (peak - 1.0) * (1.0 - ((x - 0.5) / 0.5) ** 2)
    cyc = 1.0 - CD * (1.0 - np.clip(plr / min_frac, 0.0, 1.0))
    return np.where(plr < min_frac, m * cyc, m)


def cop_from_cspf(cspf, min_frac, peak):
    """Rated full-load COP at 35 C that gives this CSPF when the model's COP curve is run over the ISO 16358-1
    bins and load line (spec §2.6). COP scales linearly with it, so the inversion is closed form."""
    cspf, min_frac, peak = (np.asarray(x, float) for x in (cspf, min_frac, peak))
    load = (ISO_BIN_T - 20.0) / 15.0  # over full capacity at 35 C
    cap = cap_factor(ISO_BIN_T)
    q = np.minimum(load, cap)  # above full capacity the unit delivers its capacity (ISO Formula 5)
    plr = q / cap
    shape = cap / power_factor(ISO_BIN_T) * part_load_mult(plr, min_frac[..., None], peak[..., None])
    return cspf * (ISO_BIN_H * q / shape).sum(-1) / (ISO_BIN_H * q).sum()


def coil_rated_outlet(shr, flow_per_w):
    """Coil outlet (t, w) and inlet (t, w, h) at the rating (RATED_INDOOR, full capacity) for a rated sensible heat
    ratio and rated air flow per W of capacity (m3/s per W)."""
    t_in, twb = RATED_INDOOR
    w_in = w_from_tdb_twb(t_in, twb)
    rho = rho_dry(t_in, pv_from_w(w_in))
    dh = 1.0 / (np.asarray(flow_per_w, float) * rho)  # J/kg of enthalpy drop at full capacity
    h_in = enthalpy(t_in, w_in)
    w_out = w_in - (1.0 - np.asarray(shr, float)) * dh / h_fg(t_in)
    t_out = (h_in - dh - H_WE * w_out) / (CP_DA + CP_V * w_out)
    return t_out, w_out, t_in, w_in, h_in


def coil_rating_valid(shr, flow_per_w):
    """False where the rated outlet would lie at or above saturation: EnergyPlus rejects such a rating (no ADP)."""
    t_out, w_out, *_ = coil_rated_outlet(shr, flow_per_w)
    return pv_from_w(w_out) < p_sat(t_out)


def coil_bypass_factor(shr, flow_per_w):
    """Bypass factor and apparatus dew point (degC) of a DX coil at its rating (RATED_INDOOR, full capacity) from
    the rated sensible heat ratio and the rated air flow per W of capacity (m3/s per W): EnergyPlus ADP/BF method.
    The coil line from the inlet through the outlet state is extended to the first crossing with saturation."""
    shr, flow_per_w = np.broadcast_arrays(np.asarray(shr, float), np.asarray(flow_per_w, float))
    if not np.all(coil_rating_valid(shr, flow_per_w)):
        raise ValueError("rated coil outlet at or above saturation: invalid SHR / air flow combination")
    t_out, w_out, t_in, w_in, h_in = coil_rated_outlet(shr, flow_per_w)
    slope = (w_in - w_out) / (t_in - t_out)

    def gap(t):
        return w_sat(t) - (w_out + slope * (t - t_out))

    # walk down from the outlet in 0.25 K steps to the first sign change, then bisect inside it
    grid = t_out[..., None] - 0.25 * np.arange(1, 321)
    neg = gap(grid.T).T < 0
    if not np.all(neg.any(-1)):
        raise ValueError("coil line does not reach saturation above -80 C")
    k = neg.argmax(-1)
    lo = np.take_along_axis(grid, k[..., None], -1)[..., 0]
    hi = lo + 0.25
    for _ in range(40):
        mid = 0.5 * (lo + hi)
        up = gap(mid) > 0  # still unsaturated: the crossing is below mid
        hi, lo = np.where(up, mid, hi), np.where(up, lo, mid)
    t_adp = 0.5 * (lo + hi)
    h_adp = enthalpy(t_adp, w_sat(t_adp))
    return (enthalpy(t_out, w_out) - h_adp) / (h_in - h_adp), t_adp


def coil_full_load(t_in, w_in, q_tot, m_da, bf):
    """Sensible and latent heat (W) a coil removes at full capacity q_tot (W) from inlet air (t_in, w_in) with dry
    air flow m_da (kg/s) and bypass factor bf. The coil outlet is a bf mix of inlet and ADP air; the ADP follows from
    the capacity. A coil whose ADP lies above the inlet dew point is dry: no latent removal (spec §1.3).
    Returns (sensible, latent, w_adp, wet)."""
    m = np.where(m_da > 0, m_da, 1.0) * (1.0 - bf)
    h_adp = enthalpy(t_in, w_in) - q_tot / m
    w_adp = w_sat(t_sat_from_h(h_adp))
    wet = (w_in > w_adp) & (m_da > 0)
    q_lat = np.minimum(np.where(wet, m * (w_in - w_adp) * h_fg(t_in), 0.0), q_tot)
    return q_tot - q_lat, q_lat, w_adp, wet


def _idx(z: int, state: str) -> int:
    return z * NS + STATES.index(state)


def build(env: Envelope, position: str, p: Params, fixed_nb: bool = False):
    """Per-sample matrices for C dT/dt = K T + g_out*T_out + g_grd*T_ground + s_s*I_s + s_n*I_n + q0 + Q
    (+ g_nb_air*T_nb_air + g_nb_heat*T_nb_heated when fixed_nb).

    fixed_nb=False: neighbours mirror this unit (the unit below's air and the unit above's heated layer track ours).
    fixed_nb=True: neighbours are boundaries with their own temperatures (model spec v1), so a change in this
    unit's operation does not change theirs. The summer-only terms are in _build()."""
    m = _build(env, position, p, fixed_nb)
    return tuple(m[k] for k in ("K", "C", "g_out", "g_grd", "s_s", "s_n", "s_r", "lw", "q0", "g_nb_air", "g_nb_heat"))


def _build(env: Envelope, position: str, p: Params, fixed_nb: bool = False) -> dict:
    """build() plus the opt-in summer terms, as a dict.

    o_s, o_n, o_r, o_h: W per W/m2 of raw front, back, recessed and horizontal irradiance on opaque surfaces and the
    balcony floor (sol-air, spec §2.2; s_s, s_n, s_r stay the window terms). With p.bal_u set the last node is the
    unextended balcony's air (spec §2.4): the unextended share of the south direct facade then faces that node
    instead of INDIRECT_FACTOR x outdoors. bal is its index (None without it)."""
    if position not in POSITIONS:
        raise ValueError(position)
    zf = env.zone_frac
    nz = len(zf)
    balcony = p.bal_u is not None
    n = nz * NS + (1 if balcony else 0)
    ib = nz * NS if balcony else None
    S = p.n
    K = np.zeros((S, n, n))
    C = np.zeros((S, n))
    g_out = np.zeros((S, n))
    g_grd = np.zeros((S, n))
    s_s = np.zeros((S, n))
    s_n = np.zeros((S, n))
    s_r = np.zeros((S, n))
    lw = np.zeros((S, n))  # W per K of (air - sky) temperature difference, a heat loss
    q0 = np.zeros((S, n))
    g_nb_air = np.zeros((S, n))  # to the neighbour's air below (and beside, through the party wall)
    g_nb_heat = np.zeros((S, n))  # to the heated layer of the unit above
    g_nb_side = np.zeros((S, n))  # the party-wall share of g_nb_air (simulate(nb_side_air=) only)
    o_s, o_n, o_r, o_h = (np.zeros((S, n)) for _ in range(4))

    def link(i, j, g):  # two-way conductance
        K[:, i, i] -= g
        K[:, j, j] -= g
        K[:, i, j] += g
        K[:, j, i] += g

    def ref(i, j, g):  # node i sees node j as a boundary; j gets no reaction
        K[:, i, i] -= g
        K[:, i, j] += g

    vol = env.area * CEILING_H
    INDIRECT_FACTOR = globals()["INDIRECT_FACTOR"] if p.indirect is None else p.indirect  # noqa: N806
    door_flow = DOOR_FLOW if p.door_flow is None else p.door_flow
    for z, frac in enumerate(zf):
        a = env.area * frac
        ia, ih, isl, ic, im = (_idx(z, s) for s in STATES)
        C[:, ia] = (RHO_CP_AIR * CEILING_H + FURNITURE_C) * a
        C[:, ih] = C_HEATED * a
        C[:, isl] = C_SLAB * a
        C[:, ic] = C_SLAB * a
        C[:, im] = C_MASS * a
        g_hs = a / (R_HEATED_TO_SLAB * p.r_hs_mult)
        g_ceil = a / R_CEILING
        link(ia, ih, G_FLOOR_UP * a)
        link(ih, isl, g_hs)
        link(ia, ic, g_ceil)
        link(ia, im, G_MASS * a)
        # below the heated layer
        if position in ("mid", "top") and fixed_nb:
            K[:, isl, isl] -= g_ceil
            g_nb_air[:, isl] += g_ceil
        elif position in ("mid", "top"):
            ref(isl, ia, g_ceil)  # slab heats the unit below, whose air tracks ours
        else:
            r_out = 1 / p.u_low - R_HEATED_TO_SLAB * p.r_hs_mult - 0.04
            g_b = a / np.maximum(r_out, 0.2)
            K[:, isl, isl] -= g_b
            if position == "low_ground":
                g_grd[:, isl] += g_b
            else:
                g_out[:, isl] += g_b
        # above the ceiling
        if position == "top":
            g_r = a / np.maximum(1 / p.u_roof - R_CEILING - 0.04, 0.2)
            K[:, ic, ic] -= g_r
            g_out[:, ic] += g_r
            lw[:, ic] += p.sky * R_SE * H_R * p.u_roof * a
            if p.alpha_roof is not None:  # sol-air, ISO 13790 form as the sky term: alpha R_se U A I
                o_h[:, ic] += p.alpha_roof * R_SE * p.u_roof * a
        elif fixed_nb:
            K[:, ic, ic] -= g_hs
            g_nb_heat[:, ic] += g_hs
        else:
            ref(ic, ih, g_hs)  # unit above heats our ceiling slab; its heated layer tracks ours
        # exterior envelope and air exchange, all on the air node
        ua = np.zeros(S)
        sp_ = env.split
        if balcony:  # the unextended share of the south direct facade faces the balcony air node
            for o, ar in env.wall_dir.items():
                e = p.ext if o == "S" else 1.0
                ua += e * p.u_wall_dir * ar * sp_("wall_dir", o)[z]
                if o == "S":
                    link(ia, ib, (1 - e) * p.u_wall_ind * ar * sp_("wall_dir", o)[z])
            for o, ar in env.win_dir.items():
                e = p.ext if o == "S" else 1.0
                ua += e * p.u_win_dir * ar * sp_("win_dir", o)[z]
                if o == "S":
                    link(ia, ib, (1 - e) * p.u_win_ind * ar * sp_("win_dir", o)[z])
        else:
            for o, ar in env.wall_dir.items():
                e = p.ext if o == "S" else 1.0
                ua += (e * p.u_wall_dir + (1 - e) * INDIRECT_FACTOR * p.u_wall_ind) * ar * sp_("wall_dir", o)[z]
            for o, ar in env.win_dir.items():
                e = p.ext if o == "S" else 1.0
                ua += (e * p.u_win_dir + (1 - e) * INDIRECT_FACTOR * p.u_win_ind) * ar * sp_("win_dir", o)[z]
        if p.alpha_wall is not None:  # sol-air on the sunlit (extended) share of the direct walls
            for o, ar in env.wall_dir.items():
                tgt = o_s if o == "S" else o_n if o == "N" else None
                e = p.ext if o == "S" else 1.0
                if tgt is not None:
                    tgt[:, ia] += p.alpha_wall * R_SE * e * p.u_wall_dir * ar * sp_("wall_dir", o)[z]
        for o, ar in env.wall_ind.items():
            ua += INDIRECT_FACTOR * p.u_wall_ind * ar * sp_("wall_ind", o)[z]
        for o, ar in env.win_ind.items():
            ua += INDIRECT_FACTOR * p.u_win_ind * ar * sp_("win_ind", o)[z]
        ua += INDIRECT_FACTOR * p.u_door * env.door_ind * NORTH_SPLIT[z] / NORTH_SPLIT.sum()
        ua += p.side_frac * p.u_side * env.side_wall * SIDE_SPLIT[z]
        ua += p.tb_ua * a
        g_party = p.party * U_PARTY * env.side_wall * SIDE_SPLIT[z]
        if fixed_nb:
            K[:, ia, ia] -= g_party
            g_nb_air[:, ia] += g_party
            g_nb_side[:, ia] += g_party
        f_of = {"S": p.f_sky_front, "N": p.f_sky_back}
        sky_ua = p.side_frac * p.u_side * env.side_wall * SIDE_SPLIT[z] * (p.f_sky_front + p.f_sky_back) / 2
        for kind, elems, u in (("wall_dir", env.wall_dir, p.u_wall_dir), ("win_dir", env.win_dir, p.u_win_dir)):
            for o, ar in elems.items():
                e = p.ext if o == "S" else 1.0
                sky_ua = sky_ua + e * u * ar * sp_(kind, o)[z] * f_of.get(o, 0.5)
        lw[:, ia] += p.sky * R_SE * H_R * sky_ua
        ua += RHO_CP_AIR * p.ach * vol * frac / 3600
        K[:, ia, ia] -= ua
        g_out[:, ia] += ua
        # solar through windows: half to air, half to the heated floor surface
        for kind, o, ar in ([("win_dir", k, v) for k, v in env.win_dir.items()]
                            + [("win_ind", k, INDIRECT_FACTOR * v) for k, v in env.win_ind.items()]):
            share = p.shgc * ar * sp_(kind, o)[z]
            tgt = s_s if o == "S" else s_n if o == "N" else None
            if tgt is None:
                continue
            tgt[:, ia] += SOLAR_TO_AIR * share
            tgt[:, ih] += (1 - SOLAR_TO_AIR) * share
        for o, ar in env.win_dir.items():  # unextended part of the south direct glazing sees sol_r instead
            if o == "S":
                moved = p.shgc * ar * sp_("win_dir", o)[z] * (1 - p.ext)
                for i, f in ((ia, SOLAR_TO_AIR), (ih, 1 - SOLAR_TO_AIR)):
                    s_s[:, i] -= f * moved
                    s_r[:, i] += f * moved
        q0[:, ia] += p.q_int * a
    for z in range(1, nz):
        link(_idx(0, "air"), _idx(z, "air"), RHO_CP_AIR * door_flow / 3600)
        # partition walls: two walls of clear height and the side of a square room
        link(_idx(0, "air"), _idx(z, "air"), p.u_part * 2 * np.sqrt(env.area * zf[z]) * CEILING_H)
    if balcony:
        # one air node (+ light contents, as the rooms) in front of the whole south facade; outer glazing area = the
        # unit's south direct window area; floor absorbs bal_alpha of the sun that enters and misses the inner window
        a_out = env.win_dir.get("S", 0.0)
        width = (env.wall_dir.get("S", 0.0) + a_out) / CEILING_H
        u = 1 - p.ext
        C[:, ib] = (RHO_CP_AIR * CEILING_H + FURNITURE_C) * BAL_DEPTH * width
        g_b = u * (p.bal_u * a_out + RHO_CP_AIR * p.bal_ach * BAL_DEPTH * width * CEILING_H / 3600)
        K[:, ib, ib] -= g_b
        g_out[:, ib] += g_b
        lw[:, ib] += p.sky * R_SE * H_R * u * p.bal_u * a_out * p.f_sky_front
        o_s[:, ib] += u * p.bal_alpha * BAL_TAU * a_out
        o_r[:, ib] -= u * p.bal_alpha * a_out
    return dict(K=K, C=C, g_out=g_out, g_grd=g_grd, s_s=s_s, s_n=s_n, s_r=s_r, lw=lw, q0=q0, g_nb_air=g_nb_air,
                g_nb_heat=g_nb_heat, g_nb_side=g_nb_side, o_s=o_s, o_n=o_n, o_r=o_r, o_h=o_h, bal=ib)


@dataclass
class Hydro:
    """Unit-level hydronic on/off control (docs/magok-mech-protocol.md): one air sensor in zone 0, a deadband,
    and fixed manifold valves, so every zone gets k * area * max(0, t_water - T_heated) while the unit is on."""

    t_water: np.ndarray  # (sample,) mean loop water temperature, degC
    k_pipe: np.ndarray  # (sample,) pipe -> heated layer conductance, W/m2K
    deadband: np.ndarray  # (sample,) half-width, K


# Hourly schedules of the summer options are day-type templates, shape (sample, 2, 24, zone): index 0 weekday,
# 1 weekend; hour-of-day h covers h:00-h+1:00 (the Weather value stamped h+1:00).
@dataclass
class Cooling:
    """Room air conditioners removing heat from the air node (docs/cooling-spec-v1.md §1.3, §2.6, §2.9).

    Per zone, an inverter unit under proportional control: full capacity at t_set + band. Capacity and COP follow
    the outdoor temperature (cap_factor, power_factor), COP the part load (part_load_mult). The coil removes vapour
    by the ADP/BF model (coil_full_load) on the same air flow; sensible heat is set by the control."""

    cap: np.ndarray  # (sample, zone) rated total capacity at 35 C, W; 0 = no unit in that zone
    cop: np.ndarray  # (sample, zone) rated full-load COP at 35 C (cop_from_cspf)
    flow: np.ndarray  # (sample, zone) coil air flow while running, m3/s
    bf: np.ndarray  # (sample, zone) coil bypass factor (coil_bypass_factor)
    min_frac: np.ndarray  # (sample,) minimum continuous capacity over full capacity
    peak: np.ndarray  # (sample,) part-load COP multiplier at 50 % load
    allow: np.ndarray  # (sample, 2, 24, zone) bool template: someone is in the room / the household lets it run
    hot_only: np.ndarray  # (sample,) bool: switch on at t_on, off below t_off; False = on whenever allowed
    t_on: np.ndarray  # (sample,) degC
    t_off: np.ndarray  # (sample,) degC
    power_mult: np.ndarray  # (sample,) outdoor-unit enclosure multiplier on compressor power
    fan_w: np.ndarray  # (sample,) electric fan power running with each operating unit, W (heat into that room)


@dataclass
class Moisture:
    """Zone water-vapour balance (airlab.iaq_v0 equations, docs/iaq-spec-v0.md §1.1) solved with the heat balance:
    buffer * V dv/dt = generation - q_out (v - v_out) - door exchange with zone 0 - coil removal."""

    gen: np.ndarray  # (sample, 2, 24, zone) template, g/h
    buffer: np.ndarray  # (sample,) effective moisture capacity over the air volume
    ach: np.ndarray  # (sample,) vapour air change with outdoors while windows are closed, 1/h


@dataclass
class Windows:
    """Window airing when the household opens windows, the room's unit is off, outdoors is d_t cooler and no rain
    falls (spec §1.3); flows by airlab.iaq_v0.window_flow / cross_flow (spec §2.5)."""

    area: np.ndarray  # (sample, zone) open area after the insect screen, m2; 0 = no window opened
    mult: np.ndarray  # (sample,) de Gids & Phaff multiplier
    back_area: np.ndarray  # (sample,) north (kitchen) opening for cross ventilation of zone 0; 0 = single-sided
    cross_k: np.ndarray  # (sample,) wind_height * sqrt(dCp)
    allow: np.ndarray  # (sample, 2, 24, zone) bool template: the household would open this window now
    d_t: float = 1.0
    # unextended balcony's outer window (spec §1.3: same rule, with the balcony as the room; it has no unit)
    bal_area: np.ndarray | None = None  # (sample,) open area after the insect screen, m2
    bal_allow: np.ndarray | None = None  # (sample, 2, 24) bool template


@dataclass
class AirIn:
    """Hourly air entering each zone from outside the unit (model spec v1.1 §4.1): from outdoors at T_out and from
    the stair/lift core at t_core. simulate() applies it as an explicit heat source on the air node with the zone
    air temperature at the start of each step (exact relaxation over the step, as the summer windows), so it stays
    out of the matrix. The air it displaces leaves at the zone's temperature. Build it with airlab.infil."""

    q_out: np.ndarray  # (sample, hour, zone) m3/h from outdoors
    q_core: np.ndarray | None = None  # (sample, hour, zone) m3/h from the core
    t_core: np.ndarray | None = None  # (sample, hour) degC


@dataclass
class CoolResult:
    elec_kwh_m2: np.ndarray  # (sample, day) compressor (x power_mult) + fans
    sens_kwh_m2: np.ndarray  # (sample, day) sensible heat removed
    lat_kwh_m2: np.ndarray  # (sample, day) latent heat removed
    fan_kwh_m2: np.ndarray  # (sample, day)
    comp_kwh_m2: np.ndarray  # (sample, day, zone) compressor electricity x power_mult
    hourly_elec_kwh_m2: np.ndarray  # (sample, hour)
    zone_v_h: np.ndarray | None = None  # (sample, hour, zone) vapour density at the end of each hour, g/m3
    zone_on_h: np.ndarray | None = None  # (sample, hour, zone) share of the hour the unit was switched on
    zone_open_h: np.ndarray | None = None  # (sample, hour, zone) share of the hour the window was open
    zone_ceil_h: np.ndarray | None = None  # (sample, hour, zone) ceiling-slab node temperature
    win_q_h: np.ndarray | None = None  # (sample, hour) mean window airflow, m3/h
    bal_h: np.ndarray | None = None  # (sample, hour) balcony air temperature
    bal_open_h: np.ndarray | None = None  # (sample, hour) share of the hour the balcony's outer window was open


@dataclass
class Result:
    days: list[dt.date]
    heat_kwh_m2: np.ndarray  # (sample, day) metered heat per m2 of private area
    t_air: np.ndarray  # (sample, day) daily mean air temperature, area-weighted
    hourly_kwh_m2: np.ndarray  # (sample, hour) metered heat per m2, aligned with Weather.time
    zone_air_h: np.ndarray | None = None  # (sample, hour, zone) air temperature at the end of each hour
    zone_heated_h: np.ndarray | None = None  # (sample, hour, zone) heated-layer temperature at the end of each hour
    zone_heat_kwh_m2: np.ndarray | None = None  # (sample, zone) heat over the run per m2 of unit area
    cool: CoolResult | None = None  # summer outputs when simulate() got a Cooling config


def _per_node(x, n: int):
    """Hourly scalar, or per-sample values repeated over each sample's n nodes."""
    return np.repeat(x, n) if np.ndim(x) else x


def simulate(env: Envelope, position: str, p: Params, w: Weather, q_max: float = 100.0, band: float = 0.5,
             t_set_h: np.ndarray | None = None, q_int_h: np.ndarray | None = None,
             hydro: Hydro | None = None, nb_air: np.ndarray | None = None, nb_heated: np.ndarray | None = None,
             record_zones: bool = False, cool: Cooling | None = None, moist: Moisture | None = None,
             windows: Windows | None = None, air_in: AirIn | None = None,
             nb_side_air: np.ndarray | None = None) -> Result:
    """t_set_h (sample, hour) overrides p.t_set hour by hour; q_int_h (sample, hour) adds internal gain in W/m2 of
    floor, spread over zones by area onto the air nodes (on top of p.q_int). hydro replaces the ideal per-zone
    proportional control (q_max and band are then unused). p.zone_on closes the heating of a room.

    nb_air / nb_heated: fixed neighbour temperatures, (hour, zone) or (sample, hour, zone): the air of the unit
    below (and beside) and the heated layer of the unit above, e.g. from neighbour_series(). Give both or neither;
    without them neighbours mirror this unit. nb_side_air (same shapes, optional): a separate air temperature for the
    neighbour beside (party wall), so nb_air is then the unit below only (docs/magok-neighbour-protocol.md). Without
    it the run is unchanged.

    cool: summer run. The equipment picks its node: floor heating heats the heated layer (winter), air conditioners
    cool the air node; nothing heats. moist (zone vapour) is then required and windows optional; Weather needs rh,
    wind and rain. band is the cooling control band (full output at t_set + band).

    air_in: hourly zone inflows (model spec v1.1 infiltration) on top of p.ach, which then carries only the
    mechanical ventilation. The heat side only; a cooling run's vapour exchange stays moist.ach."""
    fixed = nb_air is not None
    if fixed != (nb_heated is not None):
        raise ValueError("give both nb_air and nb_heated, or neither")
    if nb_side_air is not None and not fixed:
        raise ValueError("nb_side_air needs nb_air and nb_heated")
    summer = cool is not None
    if summer and (moist is None or hydro is not None):
        raise ValueError("a cooling run needs moist and no hydro")
    if not summer and (moist is not None or windows is not None):
        raise ValueError("moist / windows are summer options: pass cool")
    m = _build(env, position, p, fixed_nb=fixed)
    K, C, g_out, g_grd, s_s, s_n, s_r, lw, q0, g_nb_air, g_nb_heat = (
        m[k] for k in ("K", "C", "g_out", "g_grd", "s_s", "s_n", "s_r", "lw", "q0", "g_nb_air", "g_nb_heat"))
    S, n = C.shape
    blocks = [sp.csr_matrix(np.diag(C[s] / DT) - K[s]) for s in range(S)]
    lu = spla.splu(sp.block_diag(blocks, format="csc"))
    cdt = (C / DT).ravel()
    g_out, g_grd, s_s, s_n, s_r, lw, q0 = (x.ravel() for x in (g_out, g_grd, s_s, s_n, s_r, lw, q0))
    dt_sky = np.zeros(len(w.time)) if w.dt_sky is None else w.dt_sky
    sol_r = w.sol_s if w.sol_r is None else w.sol_r
    const = q0 + g_grd * np.repeat(p.t_ground, n)
    nz = len(env.zone_frac)
    air = np.array([_idx(z, "air") for z in range(nz)])
    heated = np.array([_idx(z, "heated") for z in range(nz)])
    zone_a = env.area * env.zone_frac
    c_air_dt = C[:, air] / DT  # (S, nz) W/K
    qcap = q_max * zone_a * p.zone_on  # (sample, nz)
    if fixed:
        nb_air = np.broadcast_to(nb_air, (S, len(w.time), nz))
        nb_heated = np.broadcast_to(nb_heated, (S, len(w.time), nz))
    if nb_side_air is not None:
        nb_side_air = np.broadcast_to(nb_side_air, (S, len(w.time), nz))
        g_nb_side = m["g_nb_side"]
    if record_zones:
        z_air = np.zeros((S, len(w.time), nz))
        z_heat = np.zeros((S, len(w.time), nz))
    zone_heat = np.zeros((S, nz))
    t_set = p.t_set[:, None]
    T = np.repeat(p.t_set, n).astype(float)
    on = np.ones(S, dtype=bool)
    hours = len(w.time)
    sub = int(3600 / DT)
    # an hourly value stamped 00:00 belongs to the previous day
    day0 = (w.time[0] - dt.timedelta(minutes=1)).date()
    ndays = ((w.time[-1] - dt.timedelta(minutes=1)).date() - day0).days + 1
    heat = np.zeros((S, ndays))
    hourly = np.zeros((S, hours))
    tair = np.zeros((S, ndays))
    cnt = np.zeros(ndays)
    if summer:
        sm = _SummerState(env, p, w, m, cool, moist, windows, S, n, nz, ndays, hours, record_zones)
    for h in range(hours):
        d = (w.time[h] - dt.timedelta(minutes=1)).date()
        di = (d - day0).days
        to, i_s, i_n, i_r = w.t_out[h], w.sol_s[..., h], w.sol_n[..., h], sol_r[..., h]
        if t_set_h is not None:
            t_set = t_set_h[:, h:h + 1]
        extra = None
        if q_int_h is not None:
            extra = np.zeros((S, n))
            extra[:, air] = q_int_h[:, h:h + 1] * zone_a
            extra = extra.ravel()
        if summer:
            opq = sm.hour(h, d, i_s, i_n, i_r)
            if opq is not None:
                extra = opq if extra is None else extra + opq
            if p.iam_w is not None:  # windows see the angle-modified irradiance
                i_s, i_n, i_r = (p.iam_w @ w.sol_win[:, f, h] for f in range(3))
        if np.ndim(i_s):  # per-sample facade irradiance
            i_s, i_n, i_r = np.repeat(i_s, n), np.repeat(i_n, n), np.repeat(i_r, n)
        if fixed:  # node index is zone * NS + state, so a per-zone value repeats over the zone's states
            na, nh = np.repeat(nb_air[:, h], NS, axis=1), np.repeat(nb_heated[:, h], NS, axis=1)
            if n > nz * NS:  # summer balcony node: no neighbour coupling
                na, nh = (np.pad(x, ((0, 0), (0, n - nz * NS))) for x in (na, nh))
            nb = (g_nb_air * na + g_nb_heat * nh)
            if nb_side_air is not None:  # the party wall sees its own neighbour instead of the unit below
                ns = np.repeat(nb_side_air[:, h], NS, axis=1)
                if n > nz * NS:
                    ns = np.pad(ns, ((0, 0), (0, n - nz * NS)))
                nb = nb + g_nb_side * (ns - na)
            extra = nb.ravel() if extra is None else extra + nb.ravel()
        if air_in is not None:  # W/K of exact relaxation toward the inflow's mixed source temperature
            g_in = RHO_CP_AIR * air_in.q_out[:, h] / 3600  # (S, nz)
            src = g_in * to
            if air_in.q_core is not None:
                g_c = RHO_CP_AIR * air_in.q_core[:, h] / 3600
                src = src + g_c * air_in.t_core[:, h:h + 1]
                g_in = g_in + g_c
            t_in = np.where(g_in > 0, src / np.where(g_in > 0, g_in, 1.0), to)
            relax = c_air_dt * (1 - np.exp(-g_in / c_air_dt))
        for _ in range(sub):
            ta = T.reshape(S, n)[:, air]
            if summer:
                q = sm.zero_q
                Q = sm.step(T.reshape(S, n), ta, to, t_set, band)
            else:
                if hydro is None:
                    q = np.clip((t_set - ta) / band, 0, 1) * qcap
                else:
                    s = ta[:, 0]
                    lo, hi = t_set[:, 0] - hydro.deadband, t_set[:, 0] + hydro.deadband
                    on = np.where(s < lo, True, np.where(s > hi, False, on))
                    th = T.reshape(S, n)[:, heated]
                    q = on[:, None] * hydro.k_pipe[:, None] * zone_a * np.maximum(hydro.t_water[:, None] - th, 0)
                    q = q * p.zone_on
                Q = np.zeros((S, n))
                Q[:, heated] = q
            if air_in is not None:
                Q[:, air] += relax * (t_in - ta)
            rhs = cdt * T + g_out * to + s_s * i_s + s_n * i_n + s_r * i_r - lw * dt_sky[h] + const + Q.ravel()
            if extra is not None:
                rhs = rhs + extra
            T = lu.solve(rhs)
            if summer:
                sm.after(T.reshape(S, n)[:, air], to, h, di)
            heat[:, di] += q.sum(1) * DT
            hourly[:, h] += q.sum(1) * DT
            tair[:, di] += (ta * zone_a).sum(1) / env.area
            zone_heat += q * DT
            cnt[di] += 1
        if record_zones:
            Tz = T.reshape(S, n)
            z_air[:, h], z_heat[:, h] = Tz[:, air], Tz[:, heated]
            if summer:
                sm.record(Tz, h)
    days = [day0 + dt.timedelta(days=i) for i in range(ndays)]
    return Result(days, heat / 3.6e6 / env.area, tair / np.maximum(cnt, 1), hourly / 3.6e6 / env.area,
                  z_air if record_zones else None, z_heat if record_zones else None, zone_heat / 3.6e6 / env.area,
                  sm.result() if summer else None)


class _SummerState:
    """Per-step cooling, window and vapour bookkeeping of simulate() (spec §1.3, §2.5, §2.9)."""

    def __init__(self, env, p, w, m, cool, moist, windows, S, n, nz, ndays, hours, record):
        from airlab import iaq_v0  # the window-flow, vapour and star-solve equations of the IAQ model

        self.iaq, self.env, self.p, self.w, self.cool, self.moist, self.win = iaq_v0, env, p, w, cool, moist, windows
        self.S, self.n, self.nz, self.sub = S, n, nz, int(3600 / DT)
        self.air = np.array([_idx(z, "air") for z in range(nz)])
        self.ceil = np.array([_idx(z, "ceiling") for z in range(nz)])
        self.bal = m["bal"]
        self.o = [m[k].ravel() for k in ("o_s", "o_n", "o_r", "o_h")]
        self.has_opq = [bool(np.any(x)) for x in self.o]
        self.c_air_dt = m["C"][:, self.air] / DT  # (S, nz) W/K
        self.c_bal_dt = m["C"][:, self.bal] / DT if self.bal is not None else None
        self.vol = env.area * env.zone_frac * CEILING_H * np.ones((S, 1))
        door = DOOR_FLOW if p.door_flow is None else p.door_flow
        self.door = np.zeros((S, nz))
        self.door[:, 1:] = np.broadcast_to(np.asarray(door, float), (S,))[:, None]
        self.door_sum = self.door.copy()
        self.door_sum[:, 0] = self.door[:, 1:].sum(1)
        self.m_dt = moist.buffer[:, None] * self.vol / (DT / 3600)  # m3 per h of step
        self.q_closed = moist.ach[:, None] * self.vol
        self.has_unit = cool.cap > 0
        self.latch = np.zeros((S, nz), bool)
        self.hot = cool.hot_only[:, None]
        self.t_on, self.t_off = cool.t_on[:, None], cool.t_off[:, None]
        self.zero_q = np.zeros((S, nz))
        self.v = np.full((S, nz), float(iaq_v0.vapour_density(w.t_out[0], w.rh[0])))
        self.ext = p.ext
        e = (lambda *s: np.zeros(s))
        self.elec, self.sens, self.lat, self.fan = e(S, ndays), e(S, ndays), e(S, ndays), e(S, ndays)
        self.comp = e(S, ndays, nz)
        self.hourly = e(S, hours)
        self.record_on = record
        if record:
            f = (lambda *s: np.zeros(s, np.float32))
            self.z_v, self.z_on, self.z_open, self.z_ceil = (f(S, hours, nz) for _ in range(4))
            self.win_q, self.bal_t, self.bal_open_h = f(S, hours), f(S, hours), f(S, hours)

    def hour(self, h, d, i_s, i_n, i_r):
        """Hourly inputs; returns the opaque-surface solar term (or None)."""
        c, w = self.cool, self.w
        k = (int(d.weekday() >= 5), (w.time[h] - dt.timedelta(minutes=1)).hour)
        self.allow = c.allow[:, k[0], k[1]] & self.has_unit
        to = w.t_out[h]
        self.qtot = c.cap * cap_factor(to)
        self.cop_t = c.cop * cap_factor(to) / power_factor(to)
        self.v_out = self.iaq.vapour_density(to, w.rh[h])
        self.gen = self.moist.gen[:, k[0], k[1]]
        self.wind = w.wind[h]
        if self.win is not None:
            dry = not (w.rain is not None and w.rain[h] > 0)
            self.win_allow = self.win.allow[:, k[0], k[1]] & dry
            if self.win.bal_allow is not None:
                self.bal_allow = self.win.bal_allow[:, k[0], k[1]] & dry
        self.h = h
        raw = (i_s, i_n, i_r, w.sol_h[h] if w.sol_h is not None else 0.0)
        opq = None
        for o, has, x in zip(self.o, self.has_opq, raw):
            if has:
                t = o * _per_node(x, self.n)
                opq = t if opq is None else opq + t
        return opq

    def step(self, Tz, ta, to, t_set, band):
        """Air-node heat (S, n) for this step from the start-of-step state."""
        c = self.cool
        self.latch = np.where(ta >= self.t_on, True, np.where(ta < self.t_off, False, self.latch))
        self.latch = np.where(self.hot, self.latch, True) & self.allow
        run = self.latch
        plr = np.clip((ta - t_set) / band, 0, 1) * run
        w_in = vapour_to_w(ta, self.v)
        rho = rho_dry(ta, pv_from_w(w_in))
        qs_f, _, w_adp, wet = coil_full_load(ta, w_in, self.qtot, c.flow * rho, c.bf)
        self.plr = plr
        self.q_s = plr * qs_f
        self.k_coil = plr * wet * (1 - c.bf) * c.flow * 3600  # m3/h of air brought to the ADP humidity
        self.v_t = w_adp * rho * 1000
        self.fan_w = c.fan_w[:, None] * run
        qa = self.fan_w - self.q_s
        self.q_w = None
        Q = np.zeros((self.S, self.n))
        if self.win is not None:
            wn = self.win
            opened = self.win_allow & ~run & (to <= ta - wn.d_t)
            q_w = wn.mult[:, None] * self.iaq.window_flow(wn.area, self.wind, ta - to)
            q_x = self.iaq.cross_flow(wn.area[:, 0], np.maximum(wn.back_area, 1e-9), self.wind, wn.cross_k, 1.0)
            q_w[:, 0] = np.where(wn.back_area > 0, np.maximum(q_w[:, 0], q_x), q_w[:, 0])
            q_w = q_w * opened
            g = RHO_CP_AIR * q_w / 3600
            # exact relaxation of the air node toward outdoors over the step (stable for any flow)
            qa = qa + self.c_air_dt * (1 - np.exp(-g / self.c_air_dt)) * (to - ta)
            if self.bal is not None and wn.bal_area is not None:  # the balcony's own outer window
                tb = Tz[:, self.bal]
                self.bal_open = self.bal_allow & (to <= tb - wn.d_t)
                q_b = (1 - self.ext) * wn.mult * self.iaq.window_flow(wn.bal_area, self.wind, tb - to) * self.bal_open
                g_b = RHO_CP_AIR * q_b / 3600
                Q[:, self.bal] = self.c_bal_dt * (1 - np.exp(-g_b / self.c_bal_dt)) * (to - tb)
            self.q_w, self.opened = q_w, opened
        Q[:, self.air] = qa
        return Q

    def after(self, ta_new, to, h, di):
        """Vapour balance (implicit, star around zone 0) and the energy bookkeeping of the step."""
        c = self.cool
        q_ex = self.q_closed if self.q_w is None else self.q_closed + self.q_w
        diag = self.m_dt + q_ex + self.k_coil + self.door_sum
        rhs = self.m_dt * self.v + q_ex * self.v_out + self.gen + self.k_coil * self.v_t
        v = self.iaq.star_solve(diag, self.door, rhs)
        self.v = np.minimum(v, p_sat(ta_new) * 2.1674 / (ta_new + 273.15))  # vapour above saturation condenses
        lat = self.k_coil * np.maximum(self.v - self.v_t, 0) / 3600 * h_fg(ta_new) / 1000  # W
        q_rem = self.q_s + lat
        cop = self.cop_t * part_load_mult(self.plr, c.min_frac[:, None], c.peak[:, None])
        comp = np.where(q_rem > 0, q_rem / np.where(cop > 0, cop, 1), 0) * c.power_mult[:, None]
        fan = self.fan_w.sum(1)
        self.elec[:, di] += (comp.sum(1) + fan) * DT
        self.sens[:, di] += self.q_s.sum(1) * DT
        self.lat[:, di] += lat.sum(1) * DT
        self.fan[:, di] += fan * DT
        self.comp[:, di] += comp * DT
        self.hourly[:, h] += (comp.sum(1) + fan) * DT
        if self.record_on:
            self.z_on[:, h] += self.latch / self.sub
            if self.q_w is not None:
                self.z_open[:, h] += self.opened / self.sub
                self.win_q[:, h] += self.q_w.sum(1) / self.sub
                if self.bal is not None and self.win.bal_area is not None:
                    self.bal_open_h[:, h] += self.bal_open / self.sub

    def record(self, Tz, h):
        self.z_v[:, h] = self.v
        self.z_ceil[:, h] = Tz[:, self.ceil]
        if self.bal is not None:
            self.bal_t[:, h] = Tz[:, self.bal]

    def result(self) -> CoolResult:
        a = 3.6e6 * self.env.area
        r = CoolResult(self.elec / a, self.sens / a, self.lat / a, self.fan / a, self.comp / a, self.hourly / a)
        if self.record_on:
            r.zone_v_h, r.zone_on_h, r.zone_open_h, r.zone_ceil_h = self.z_v, self.z_on, self.z_open, self.z_ceil
            r.win_q_h = self.win_q
            if self.bal is not None:
                r.bal_h, r.bal_open_h = self.bal_t, self.bal_open_h
        return r


def neighbour_series(env: Envelope, p: Params, w: Weather, **kw) -> tuple[np.ndarray, np.ndarray]:
    """Hourly (sample, hour, zone) air and heated-layer temperatures of a mid-floor neighbour run with p (whose own
    neighbours mirror it). Feed them to simulate(nb_air=, nb_heated=) to hold the neighbours fixed while this
    unit's operation changes."""
    r = simulate(env, "mid", p, w, record_zones=True, **kw)
    return r.zone_air_h, r.zone_heated_h
