"""Apartment RC: energy balance with neighbor slabs, position ordering, facade solar geometry."""
import datetime as dt
import unittest

import numpy as np

from airlab import apt_rc as rc


def params(**over):
    base = dict(u_wall_dir=0.47, u_wall_ind=0.64, u_win_dir=3.0, u_win_ind=4.3, shgc=0.6, u_roof=0.29, u_low=0.35,
                t_ground=8.0, ach=0.5, t_set=21.5, q_int=0.0, r_hs_mult=1.0)
    base.update(over)
    n = max(np.size(v) for v in base.values())
    return rc.Params(**{k: np.broadcast_to(np.asarray(v, float), (n,)).copy() for k, v in base.items()})


def still_cold(days=20, t_out=0.0):
    times = [dt.datetime(2025, 1, 1) + dt.timedelta(hours=h + 1) for h in range(24 * days)]
    n = len(times)
    return rc.Weather(times, np.full(n, t_out), np.zeros(n), np.zeros(n))


def exterior_ua(env, p):
    e = p.ext[0]
    mix = lambda d, i, o: (e * d + (1 - e) * rc.INDIRECT_FACTOR * i) if o == "S" else d
    ua = sum(mix(p.u_wall_dir[0], p.u_wall_ind[0], o) * a for o, a in env.wall_dir.items())
    ua += sum(mix(p.u_win_dir[0], p.u_win_ind[0], o) * a for o, a in env.win_dir.items())
    ua += rc.INDIRECT_FACTOR * (sum(p.u_wall_ind[0] * a for a in env.wall_ind.values())
                                + sum(p.u_win_ind[0] * a for a in env.win_ind.values()) + 2.7 * env.door_ind)
    ua += 0.5 * p.u_wall_dir[0] * env.side_wall
    return ua + rc.RHO_CP_AIR * p.ach[0] * env.area * rc.CEILING_H / 3600


class AptRcTests(unittest.TestCase):
    def test_mid_unit_steady_heat_equals_exterior_ua(self):
        # Heat sent down to the unit below is returned by the unit above, so only the facade and air count.
        p, env = params(), rc.LH84
        r = rc.simulate(env, "mid", p, still_cold())
        watts = r.heat_kwh_m2[0, -2] * 1000 / 24 * env.area
        self.assertAlmostEqual(watts, exterior_ua(env, p) * (r.t_air[0, -2] - 0.0), delta=0.01 * watts)

    def test_unextended_balcony_steady_heat_equals_exterior_ua(self):
        p, env = params(ext=0.0), rc.LH84
        r = rc.simulate(env, "mid", p, still_cold())
        watts = r.heat_kwh_m2[0, -2] * 1000 / 24 * env.area
        self.assertAlmostEqual(watts, exterior_ua(env, p) * r.t_air[0, -2], delta=0.01 * watts)
        self.assertLess(watts, rc.simulate(env, "mid", params(), still_cold()).heat_kwh_m2[0, -2] * 1000 / 24 * env.area)

    def test_recessed_solar_input_only_reaches_unextended_glazing(self):
        w = still_cold(days=5)
        n = len(w.time)
        sunny = rc.Weather(w.time, w.t_out, np.zeros(n), np.zeros(n), np.full(n, 300.0))
        ext = rc.simulate(rc.LH84, "mid", params(), sunny).heat_kwh_m2[0, -2]
        dark = rc.simulate(rc.LH84, "mid", params(), w).heat_kwh_m2[0, -2]
        self.assertAlmostEqual(ext, dark, places=9)  # fully extended: sol_r unused
        rec = rc.simulate(rc.LH84, "mid", params(ext=0.0), sunny).heat_kwh_m2[0, -2]
        self.assertLess(rec, rc.simulate(rc.LH84, "mid", params(ext=0.0), w).heat_kwh_m2[0, -2])

    def test_sky_loss_adds_iso13790_term_at_steady_state(self):
        w = still_cold()
        n = len(w.time)
        cold_sky = rc.Weather(w.time, w.t_out, w.sol_s, w.sol_n, dt_sky=np.full(n, 10.0))
        p, env = params(sky=1.0), rc.LH84
        base = rc.simulate(env, "mid", params(), w)
        r = rc.simulate(env, "mid", p, cold_sky)
        extra = (r.heat_kwh_m2[0, -2] - base.heat_kwh_m2[0, -2]) * 1000 / 24 * env.area
        ua_sky = sum(p.u_wall_dir[0] * a * 0.5 for a in env.wall_dir.values()) + sum(
            p.u_win_dir[0] * a * 0.5 for a in env.win_dir.values()) + 0.5 * p.u_wall_dir[0] * env.side_wall * 0.5
        self.assertAlmostEqual(extra, rc.R_SE * rc.H_R * ua_sky * 10.0, delta=0.02 * extra)
        self.assertEqual(rc.simulate(env, "mid", params(), cold_sky).heat_kwh_m2[0, -2], base.heat_kwh_m2[0, -2])

    def test_sky_drop_clear_exceeds_overcast(self):
        clear = rc.sky_temperature_drop(np.array([0.0]), np.array([50.0]), np.array([0.0]))[0]
        overcast = rc.sky_temperature_drop(np.array([0.0]), np.array([50.0]), np.array([100.0]))[0]
        self.assertTrue(10 < clear < 30 and 0 <= overcast < clear)

    def test_exposed_positions_need_more_heat(self):
        w, p = still_cold(), params()
        heat = {pos: rc.simulate(rc.LH84, pos, p, w).heat_kwh_m2[0, -2] for pos in rc.POSITIONS}
        self.assertLess(heat["mid"], heat["low_ground"])
        self.assertLess(heat["low_ground"], heat["low_pilotis"])  # 8 C crawl space vs 0 C outdoors
        self.assertLess(heat["mid"], heat["top"])

    def test_no_heat_when_outdoors_is_warmer_than_setpoint(self):
        r = rc.simulate(rc.LH59, "top", params(), still_cold(days=5, t_out=25.0))
        self.assertEqual(r.heat_kwh_m2[0, 1:].sum(), 0.0)

    def test_samples_are_independent_blocks(self):
        both = rc.simulate(rc.LH84, "mid", params(t_set=[20.0, 22.0]), still_cold(days=5))
        single = rc.simulate(rc.LH84, "mid", params(t_set=22.0), still_cold(days=5))
        np.testing.assert_allclose(both.heat_kwh_m2[1], single.heat_kwh_m2[0], rtol=1e-9)

    def test_scaled_envelope_keeps_per_m2_heat(self):
        w, p = still_cold(days=5), params()
        a = rc.simulate(rc.LH84, "mid", p, w).heat_kwh_m2
        b = rc.simulate(rc.LH84.scaled(114.9), "mid", p, w).heat_kwh_m2
        np.testing.assert_allclose(a, b, rtol=1e-5)  # sparse LU round-off only

    def test_winter_noon_sun_hits_south_not_north(self):
        t = [dt.datetime(2025, 1, 15, 13, 0)]
        s, n = rc.vertical_irradiance(t, np.array([400.0]), np.array([700.0]), np.array([100.0]), 37.56, 126.82)
        self.assertGreater(s[0], 500)
        self.assertAlmostEqual(n[0], 0.5 * 100 + 0.1 * 400)

    def test_bridges_door_and_gable_enter_steady_heat(self):
        env = rc.LH84
        base = rc.simulate(env, "mid", params(), still_cold())
        p = params(tb_ua=0.15, u_door=1.8, u_side=0.3)
        r = rc.simulate(env, "mid", p, still_cold())
        dua = 0.15 * env.area + rc.INDIRECT_FACTOR * (1.8 - 2.7) * env.door_ind + 0.5 * (0.3 - 0.47) * env.side_wall
        dw = (r.heat_kwh_m2[0, -2] - base.heat_kwh_m2[0, -2]) * 1000 / 24 * env.area
        self.assertAlmostEqual(dw, dua * r.t_air[0, -2], delta=0.02 * abs(dua * r.t_air[0, -2]))

    def test_hydro_on_off_keeps_energy_balance_and_sensor_band(self):
        p, env = params(t_set=24.0), rc.LH84
        hy = rc.Hydro(t_water=np.array([42.0]), k_pipe=np.array([20.0]), deadband=np.array([0.5]))
        r = rc.simulate(env, "mid", p, still_cold(days=30), hydro=hy)
        heat_w = r.heat_kwh_m2[0, -6:-1].mean() * 1000 / 24 * env.area
        t_air = r.t_air[0, -6:-1].mean()
        self.assertAlmostEqual(heat_w, exterior_ua(env, p) * t_air, delta=0.03 * heat_w)
        self.assertGreater(heat_w, 0)
        # the living-room sensor cycles inside the band; the area mean sits near it
        self.assertLess(abs(t_air - 24.0), 1.5)

    def test_hydro_output_scales_with_water_temperature(self):
        p, env = params(t_set=40.0), rc.LH84  # unreachable setpoint: always on
        heat = []
        for tw in (35.0, 45.0):
            hy = rc.Hydro(t_water=np.array([tw]), k_pipe=np.array([20.0]), deadband=np.array([0.5]))
            heat.append(rc.simulate(env, "mid", p, still_cold(days=10), hydro=hy).heat_kwh_m2[0, -2])
        self.assertGreater(heat[1], heat[0] * 1.2)

    # --- model spec v1: fixed neighbours, partial-room heating, partitions, party walls ---

    def test_fixed_neighbours_at_own_temperatures_reproduce_the_mirror_run(self):
        env, p, w = rc.LH84, params(), still_cold(days=15)
        mirror = rc.simulate(env, "mid", p, w)
        nb_air, nb_heat = rc.neighbour_series(env, p, w)
        fixed = rc.simulate(env, "mid", p, w, nb_air=nb_air[0], nb_heated=nb_heat[0])
        self.assertAlmostEqual(fixed.heat_kwh_m2[0, -2], mirror.heat_kwh_m2[0, -2],
                               delta=0.005 * mirror.heat_kwh_m2[0, -2])

    def test_lowering_setpoint_saves_more_when_neighbours_stay(self):
        env, w = rc.LH84, still_cold(days=15)
        base = rc.simulate(env, "mid", params(t_set=22.0), w).heat_kwh_m2[0, -2]
        nb_air, nb_heat = rc.neighbour_series(env, params(t_set=22.0), w)
        both = rc.simulate(env, "mid", params(t_set=21.0), w).heat_kwh_m2[0, -2]
        alone = rc.simulate(env, "mid", params(t_set=21.0), w, nb_air=nb_air[0], nb_heated=nb_heat[0]).heat_kwh_m2[0, -2]
        self.assertLess(alone, both)  # warm neighbours feed this unit
        self.assertLess(both, base)

    def test_closed_rooms_float_between_outdoor_and_living(self):
        env, w = rc.LH84, still_cold(days=15)
        on = np.array([[1, 1, 0, 0, 1.0]])
        full = rc.simulate(env, "mid", params(u_part=2.0), w)
        p_part, p_loose = params(u_part=2.0), params(u_part=0.0)
        p_part.zone_on, p_loose.zone_on = on, on
        part = rc.simulate(env, "mid", p_part, w, record_zones=True)
        loose = rc.simulate(env, "mid", p_loose, w, record_zones=True)
        self.assertLess(part.heat_kwh_m2[0, -2], full.heat_kwh_m2[0, -2])
        t_room, t_living = part.zone_air_h[0, -1, 2], part.zone_air_h[0, -1, 0]
        self.assertGreater(t_room, 0.0)
        self.assertLess(t_room, t_living - 0.5)
        self.assertGreater(t_room, loose.zone_air_h[0, -1, 2])  # partitions carry heat into the closed room
        self.assertAlmostEqual(part.zone_heat_kwh_m2[0, 2], 0.0)

    def test_party_wall_to_colder_neighbour_adds_heat(self):
        env, w = rc.LH84, still_cold(days=15)
        nz = len(rc.ZONE_FRAC)
        cold = np.full((len(w.time), nz), 15.0)
        warm = np.full((len(w.time), nz), 30.0)
        r0 = rc.simulate(env, "mid", params(party=0.0), w, nb_air=cold, nb_heated=warm).heat_kwh_m2[0, -2]
        r1 = rc.simulate(env, "mid", params(party=1.0), w, nb_air=cold, nb_heated=warm).heat_kwh_m2[0, -2]
        self.assertGreater(r1, r0)


    def test_side_neighbour_series_splits_party_wall_from_unit_below(self):
        """nb_side_air (docs/magok-neighbour-protocol.md): equal to nb_air gives the same run bit for bit; a cold
        unit below with a warm side neighbour costs less than both cold, and more than both warm."""
        env, w = rc.LH84, still_cold(days=15)
        nz = len(rc.ZONE_FRAC)
        cold, warm = (np.full((len(w.time), nz), t) for t in (14.0, 21.0))
        heat = np.full((len(w.time), nz), 30.0)
        p = params(party=1.0)
        def run(below, side=None):
            return rc.simulate(env, "mid", p, w, nb_air=below, nb_heated=heat, nb_side_air=side).heat_kwh_m2[0]

        np.testing.assert_array_equal(run(cold), run(cold, cold))
        split, both_cold, both_warm = run(cold, warm)[-2], run(cold)[-2], run(warm)[-2]
        self.assertLess(split, both_cold)
        self.assertGreater(split, both_warm)
        with self.assertRaises(ValueError):
            rc.simulate(env, "mid", p, w, nb_side_air=cold)


if __name__ == "__main__":
    unittest.main()
