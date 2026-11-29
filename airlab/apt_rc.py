"""Multi-zone RC model of one Korean apartment unit with floor heating and neighbor-aware slabs.

Each zone has five temperature states: air (+furniture), heated floor layer, the structural slab under it,
the ceiling slab over it, and interior concrete mass. Units above and below are handled with one-way
references (docs/magok-rc-protocol.md): heat sent down into the slab is metered by this unit but lost to the
unit below; the ceiling slab is warmed by the unit above, whose heated layer is assumed to track ours, and
that heat is not metered here. Many parameter samples are simulated at once as one block-diagonal system.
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

    def scaled(self, area: float) -> Envelope:
        s = area / self.area

        def f(d: dict[str, float]) -> dict[str, float]:
            return {k: v * s for k, v in d.items()}

        return Envelope(area, f(self.wall_dir), f(self.wall_ind), f(self.win_dir), f(self.win_ind),
                        self.door_ind * s, self.side_wall * s)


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


def facade_irradiance(times: list[dt.datetime], ghi, dni, dhi, lat: float, lon: float, normal_az: float,
                      horizon: np.ndarray | None = None, tz_hours: float = 9.0, sub: int = 4, sun=None) -> np.ndarray:
    """Hourly irradiance on a vertical facade facing `normal_az` (degrees from north, clockwise).

    horizon: obstruction elevation angle (radians) for relative azimuths -90..89 degrees (180 values, 1 degree
    bins; index 0 = 90 degrees to the left of the normal). Direct sun counts only when the sun is above it; the sky
    diffuse part is scaled by the vertical-surface sky view factor (0.5 when unobstructed). Each hourly value is the
    mean over `sub` instants within the preceding hour. `sun` may pass precomputed sub_suns(times, ...) output.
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
        direct += np.where(lit, dni * np.cos(alt) * np.cos(np.radians(phi)), 0) / len(sun)
    return direct + svf * dhi + 0.1 * ghi


def recessed_irradiance(times: list[dt.datetime], ghi, dni, dhi, lat: float, lon: float, normal_az: float,
                        horizon: np.ndarray | None = None, depth: float = 1.5, height: float = 2.2, tau: float = 0.70,
                        sun=None, tz_hours: float = 9.0, sub: int = 4) -> np.ndarray:
    """Irradiance reaching a window set back behind a glazed balcony: outer glass transmittance `tau`, the balcony
    slab above acts as a 2D overhang of `depth` over a window of `height`; sky seen between the skyline and the
    overhang cut-off at the window's mid-height."""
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
        direct += np.where(lit, dni * np.cos(alt) * np.cos(np.radians(phi)) * lit_frac, 0) / len(sun)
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


def _idx(z: int, state: str) -> int:
    return z * NS + STATES.index(state)


def build(env: Envelope, position: str, p: Params, fixed_nb: bool = False):
    """Per-sample matrices for C dT/dt = K T + g_out*T_out + g_grd*T_ground + s_s*I_s + s_n*I_n + q0 + Q
    (+ g_nb_air*T_nb_air + g_nb_heat*T_nb_heated when fixed_nb).

    fixed_nb=False: neighbours mirror this unit (the unit below's air and the unit above's heated layer track ours).
    fixed_nb=True: neighbours are boundaries with their own temperatures (model spec v1), so a change in this
    unit's operation does not change theirs."""
    if position not in POSITIONS:
        raise ValueError(position)
    nz = len(ZONE_FRAC)
    n = nz * NS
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
    for z, frac in enumerate(ZONE_FRAC):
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
        elif fixed_nb:
            K[:, ic, ic] -= g_hs
            g_nb_heat[:, ic] += g_hs
        else:
            ref(ic, ih, g_hs)  # unit above heats our ceiling slab; its heated layer tracks ours
        # exterior envelope and air exchange, all on the air node
        ua = np.zeros(S)
        for o, ar in env.wall_dir.items():
            e = p.ext if o == "S" else 1.0
            ua += (e * p.u_wall_dir + (1 - e) * INDIRECT_FACTOR * p.u_wall_ind) * ar * facade_split(o)[z]
        for o, ar in env.win_dir.items():
            e = p.ext if o == "S" else 1.0
            ua += (e * p.u_win_dir + (1 - e) * INDIRECT_FACTOR * p.u_win_ind) * ar * facade_split(o)[z]
        for o, ar in env.wall_ind.items():
            ua += INDIRECT_FACTOR * p.u_wall_ind * ar * facade_split(o)[z]
        for o, ar in env.win_ind.items():
            ua += INDIRECT_FACTOR * p.u_win_ind * ar * facade_split(o)[z]
        ua += INDIRECT_FACTOR * p.u_door * env.door_ind * NORTH_SPLIT[z] / NORTH_SPLIT.sum()
        ua += p.side_frac * p.u_side * env.side_wall * SIDE_SPLIT[z]
        ua += p.tb_ua * a
        g_party = p.party * U_PARTY * env.side_wall * SIDE_SPLIT[z]
        if fixed_nb:
            K[:, ia, ia] -= g_party
            g_nb_air[:, ia] += g_party
        f_of = {"S": p.f_sky_front, "N": p.f_sky_back}
        sky_ua = p.side_frac * p.u_side * env.side_wall * SIDE_SPLIT[z] * (p.f_sky_front + p.f_sky_back) / 2
        for elems, u in ((env.wall_dir, p.u_wall_dir), (env.win_dir, p.u_win_dir)):
            for o, ar in elems.items():
                e = p.ext if o == "S" else 1.0
                sky_ua = sky_ua + e * u * ar * facade_split(o)[z] * f_of.get(o, 0.5)
        lw[:, ia] += p.sky * R_SE * H_R * sky_ua
        ua += RHO_CP_AIR * p.ach * vol * frac / 3600
        K[:, ia, ia] -= ua
        g_out[:, ia] += ua
        # solar through windows: half to air, half to the heated floor surface
        for o, ar in list(env.win_dir.items()) + [(k, INDIRECT_FACTOR * v) for k, v in env.win_ind.items()]:
            share = p.shgc * ar * facade_split(o)[z]
            tgt = s_s if o == "S" else s_n if o == "N" else None
            if tgt is None:
                continue
            tgt[:, ia] += SOLAR_TO_AIR * share
            tgt[:, ih] += (1 - SOLAR_TO_AIR) * share
        for o, ar in env.win_dir.items():  # unextended part of the south direct glazing sees sol_r instead
            if o == "S":
                moved = p.shgc * ar * facade_split(o)[z] * (1 - p.ext)
                for i, f in ((ia, SOLAR_TO_AIR), (ih, 1 - SOLAR_TO_AIR)):
                    s_s[:, i] -= f * moved
                    s_r[:, i] += f * moved
        q0[:, ia] += p.q_int * a
    for z in range(1, nz):
        link(_idx(0, "air"), _idx(z, "air"), RHO_CP_AIR * door_flow / 3600)
        # partition walls: two walls of clear height and the side of a square room
        link(_idx(0, "air"), _idx(z, "air"), p.u_part * 2 * np.sqrt(env.area * ZONE_FRAC[z]) * CEILING_H)
    return K, C, g_out, g_grd, s_s, s_n, s_r, lw, q0, g_nb_air, g_nb_heat


@dataclass
class Hydro:
    """Unit-level hydronic on/off control (docs/magok-mech-protocol.md): one air sensor in zone 0, a deadband,
    and fixed manifold valves, so every zone gets k * area * max(0, t_water - T_heated) while the unit is on."""

    t_water: np.ndarray  # (sample,) mean loop water temperature, degC
    k_pipe: np.ndarray  # (sample,) pipe -> heated layer conductance, W/m2K
    deadband: np.ndarray  # (sample,) half-width, K


@dataclass
class Result:
    days: list[dt.date]
    heat_kwh_m2: np.ndarray  # (sample, day) metered heat per m2 of private area
    t_air: np.ndarray  # (sample, day) daily mean air temperature, area-weighted
    hourly_kwh_m2: np.ndarray  # (sample, hour) metered heat per m2, aligned with Weather.time
    zone_air_h: np.ndarray | None = None  # (sample, hour, zone) air temperature at the end of each hour
    zone_heated_h: np.ndarray | None = None  # (sample, hour, zone) heated-layer temperature at the end of each hour
    zone_heat_kwh_m2: np.ndarray | None = None  # (sample, zone) heat over the run per m2 of unit area


def simulate(env: Envelope, position: str, p: Params, w: Weather, q_max: float = 100.0, band: float = 0.5,
             t_set_h: np.ndarray | None = None, q_int_h: np.ndarray | None = None,
             hydro: Hydro | None = None, nb_air: np.ndarray | None = None, nb_heated: np.ndarray | None = None,
             record_zones: bool = False) -> Result:
    """t_set_h (sample, hour) overrides p.t_set hour by hour; q_int_h (sample, hour) adds internal gain in W/m2 of
    floor, spread over zones by area onto the air nodes (on top of p.q_int). hydro replaces the ideal per-zone
    proportional control (q_max and band are then unused). p.zone_on closes the heating of a room.

    nb_air / nb_heated: fixed neighbour temperatures, (hour, zone) or (sample, hour, zone): the air of the unit
    below (and beside) and the heated layer of the unit above, e.g. from neighbour_series(). Give both or neither;
    without them neighbours mirror this unit."""
    fixed = nb_air is not None
    if fixed != (nb_heated is not None):
        raise ValueError("give both nb_air and nb_heated, or neither")
    K, C, g_out, g_grd, s_s, s_n, s_r, lw, q0, g_nb_air, g_nb_heat = build(env, position, p, fixed_nb=fixed)
    S, n = C.shape
    blocks = [sp.csr_matrix(np.diag(C[s] / DT) - K[s]) for s in range(S)]
    lu = spla.splu(sp.block_diag(blocks, format="csc"))
    cdt = (C / DT).ravel()
    g_out, g_grd, s_s, s_n, s_r, lw, q0 = (x.ravel() for x in (g_out, g_grd, s_s, s_n, s_r, lw, q0))
    dt_sky = np.zeros(len(w.time)) if w.dt_sky is None else w.dt_sky
    sol_r = w.sol_s if w.sol_r is None else w.sol_r
    const = q0 + g_grd * np.repeat(p.t_ground, n)
    air = np.array([_idx(z, "air") for z in range(len(ZONE_FRAC))])
    heated = np.array([_idx(z, "heated") for z in range(len(ZONE_FRAC))])
    zone_a = env.area * ZONE_FRAC
    nz = len(ZONE_FRAC)
    qcap = q_max * zone_a * p.zone_on  # (sample, nz)
    if fixed:
        nb_air = np.broadcast_to(nb_air, (S, len(w.time), nz))
        nb_heated = np.broadcast_to(nb_heated, (S, len(w.time), nz))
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
        if np.ndim(i_s):  # per-sample facade irradiance
            i_s, i_n, i_r = np.repeat(i_s, n), np.repeat(i_n, n), np.repeat(i_r, n)
        if fixed:  # node index is zone * NS + state, so a per-zone value repeats over the zone's states
            nb = (g_nb_air * np.repeat(nb_air[:, h], NS, axis=1) + g_nb_heat * np.repeat(nb_heated[:, h], NS, axis=1))
            extra = nb.ravel() if extra is None else extra + nb.ravel()
        for _ in range(sub):
            ta = T.reshape(S, n)[:, air]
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
            rhs = cdt * T + g_out * to + s_s * i_s + s_n * i_n + s_r * i_r - lw * dt_sky[h] + const + Q.ravel()
            if extra is not None:
                rhs = rhs + extra
            T = lu.solve(rhs)
            heat[:, di] += q.sum(1) * DT
            hourly[:, h] += q.sum(1) * DT
            tair[:, di] += (ta * zone_a).sum(1) / env.area
            zone_heat += q * DT
            cnt[di] += 1
        if record_zones:
            Tz = T.reshape(S, n)
            z_air[:, h], z_heat[:, h] = Tz[:, air], Tz[:, heated]
    days = [day0 + dt.timedelta(days=i) for i in range(ndays)]
    return Result(days, heat / 3.6e6 / env.area, tair / np.maximum(cnt, 1), hourly / 3.6e6 / env.area,
                  z_air if record_zones else None, z_heat if record_zones else None, zone_heat / 3.6e6 / env.area)


def neighbour_series(env: Envelope, p: Params, w: Weather, **kw) -> tuple[np.ndarray, np.ndarray]:
    """Hourly (sample, hour, zone) air and heated-layer temperatures of a mid-floor neighbour run with p (whose own
    neighbours mirror it). Feed them to simulate(nb_air=, nb_heated=) to hold the neighbours fixed while this
    unit's operation changes."""
    r = simulate(env, "mid", p, w, record_zones=True, **kw)
    return r.zone_air_h, r.zone_heated_h
