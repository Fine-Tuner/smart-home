"""Cooling spec v1 (docs/cooling-spec-v1.md §8 item 4): the winter results stay identical after the engine change,
cooling output meets a steady-state balance, a dry coil removes no latent heat, vapour mass is conserved without
outdoor exchange, COP falls with outdoor temperature; plus checks of the new engine pieces."""
import datetime as dt
import json
import unittest
from pathlib import Path

import numpy as np

from airlab import apt_rc as rc
from airlab import cool_v1 as c
from airlab import iaq_v0 as iaq
from airlab import spec_v1 as s

FIXTURE = Path(__file__).parent / "data" / "spec_v1_regression.json"
NZ = len(rc.ZONE_FRAC)


def params(**over):
    base = dict(u_wall_dir=0.47, u_wall_ind=0.64, u_win_dir=3.0, u_win_ind=4.3, shgc=0.6, u_roof=0.29, u_low=0.35,
                t_ground=8.0, ach=0.5, t_set=25.0, q_int=2.0, r_hs_mult=1.0)
    base.update(over)
    n = max(np.size(v) for v in base.values())
    return rc.Params(**{k: np.broadcast_to(np.asarray(v, float), (n,)).copy() for k, v in base.items()})


def exterior_ua(env, p):
    """Facade + air-change conductance of an extended mid unit (as tests/test_apt_rc.py)."""
    ua = sum(p.u_wall_dir[0] * a for a in env.wall_dir.values()) + sum(p.u_win_dir[0] * a for a in env.win_dir.values())
    ua += rc.INDIRECT_FACTOR * (sum(p.u_wall_ind[0] * a for a in env.wall_ind.values())
                                + sum(p.u_win_ind[0] * a for a in env.win_ind.values()) + 2.7 * env.door_ind)
    ua += 0.5 * p.u_wall_dir[0] * env.side_wall
    return ua + rc.RHO_CP_AIR * p.ach[0] * env.area * rc.CEILING_H / 3600


def still(days=20, t_out=32.0, rh=40.0, rain=0.0, wind=0.0):
    times = [dt.datetime(2025, 7, 1) + dt.timedelta(hours=h + 1) for h in range(24 * days)]
    n = len(times)
    f = lambda x: np.full(n, float(x))  # noqa: E731
    return rc.Weather(times, f(t_out), f(0), f(0), rh=f(rh), wind=f(wind), rain=f(rain))


def cooling(S, cap=4000.0, hot_only=False, fan=0.0, allow=True):
    fpw = 181.0 / 1000 / 3600
    bf, _ = rc.coil_bypass_factor(0.72, fpw)
    capa = np.full((S, NZ), cap)
    return rc.Cooling(cap=capa, cop=np.full((S, NZ), 3.5), flow=capa * fpw, bf=np.full((S, NZ), float(bf)),
                      min_frac=np.full(S, 0.3), peak=np.full(S, 1.15), allow=np.full((S, 2, 24, NZ), allow),
                      hot_only=np.full(S, hot_only), t_on=np.full(S, 28.0), t_off=np.full(S, 26.0),
                      power_mult=np.ones(S), fan_w=np.full(S, fan))


def moisture(S, gen=0.0, ach=0.0, buffer=5.0):
    g = np.zeros((S, 2, 24, NZ))
    g[..., 1] = gen
    return rc.Moisture(gen=g, buffer=np.full(S, buffer), ach=np.full(S, ach))


class WinterRegressionTests(unittest.TestCase):
    def test_spec_v1_reference_results_identical_to_pre_cooling_engine(self):
        # tests/data/spec_v1_regression.json was written by spec_v1.run_home on the engine before the cooling
        # change (commit in the file); every number must come back bit for bit.
        fx = json.loads(FIXTURE.read_text())
        w = s.weather()
        for old in fx["runs"]:
            new = json.loads(json.dumps(s.run_home(s.Home(**old["home"]), fx["n"], s.Household(**old["household"]),
                                                   w=w), default=float))
            self.assertEqual(new, old, old["home"])


class CoolingEngineTests(unittest.TestCase):
    def test_steady_sensible_cooling_equals_envelope_balance(self):
        # One well-mixed unit at constant 32 C, no sun: removed sensible heat = UA (T_out - T_air) + internal gains
        # + fan heat; heat sent to the slabs comes back from the mirrored neighbours, as in the winter test.
        p, env = params(), rc.LH84
        r = rc.simulate(env, "mid", p, still(), cool=cooling(1, fan=45.0), moist=moisture(1))
        removed = r.cool.sens_kwh_m2[0, -2] * 1000 / 24 * env.area
        expect = exterior_ua(env, p) * (32.0 - r.t_air[0, -2]) + p.q_int[0] * env.area + 45.0 * NZ
        self.assertAlmostEqual(removed, expect, delta=0.01 * expect)
        self.assertTrue(np.all(r.heat_kwh_m2 == 0))  # nothing heats in a cooling run

    def test_rated_coil_reproduces_rated_shr(self):
        t_in, twb = rc.RATED_INDOOR
        w_in = rc.w_from_tdb_twb(t_in, twb)
        rho = rc.rho_dry(t_in, rc.pv_from_w(w_in))
        for shr, fpk in ((0.65, 145.0), (0.72, 181.0), (0.80, 217.0)):
            fpw = fpk / 1000 / 3600
            bf, t_adp = rc.coil_bypass_factor(shr, fpw)
            self.assertTrue(0 < bf < 1 and t_adp < t_in)
            qs, ql, _, wet = rc.coil_full_load(t_in, w_in, 3200.0, 3200.0 * fpw * rho, bf)
            self.assertTrue(wet)
            self.assertAlmostEqual(float(qs / 3200.0), shr, delta=1e-3)

    def test_impossible_rating_is_rejected(self):
        self.assertFalse(rc.coil_rating_valid(0.80, 145.0 / 1000 / 3600))  # outlet above saturation
        with self.assertRaises(ValueError):
            rc.coil_bypass_factor(0.80, 145.0 / 1000 / 3600)

    def test_dry_coil_removes_no_latent_heat(self):
        bf, _ = rc.coil_bypass_factor(0.72, 181.0 / 1000 / 3600)
        w_dry = rc.w_from_pv(0.25 * rc.p_sat(25.0))  # 25 C, 25 % RH: dew point near 4 C, below any ADP here
        qs, ql, _, wet = rc.coil_full_load(25.0, w_dry, 3200.0, 0.19, bf)
        self.assertFalse(wet)
        self.assertEqual(float(ql), 0.0)
        self.assertAlmostEqual(float(qs), 3200.0)
        # a whole run in dry air with no vapour sources: cooling but zero latent removal
        r = rc.simulate(rc.LH84, "mid", params(), still(days=5, rh=15.0), cool=cooling(1), moist=moisture(1))
        self.assertGreater(r.cool.sens_kwh_m2.sum(), 0)
        self.assertEqual(r.cool.lat_kwh_m2.sum(), 0.0)

    def test_humid_air_gives_latent_removal(self):
        r = rc.simulate(rc.LH84, "mid", params(), still(days=5, rh=75.0), cool=cooling(1), moist=moisture(1, ach=0.3))
        self.assertGreater(r.cool.lat_kwh_m2[0, 1:].sum(), 0.1 * r.cool.sens_kwh_m2[0, 1:].sum())

    def test_vapour_mass_is_conserved_without_outdoor_exchange(self):
        env, gen, days = rc.LH84, 30.0, 4
        w = still(days=days, rh=50.0)
        m = moisture(2, gen=gen, ach=0.0, buffer=8.0)
        m.gen[1] = 0.0
        r = rc.simulate(env, "mid", params(t_set=[25.0, 25.0]), w, cool=cooling(2, cap=0.0), moist=m,
                        record_zones=True)
        vol = env.area * rc.ZONE_FRAC * rc.CEILING_H * 8.0
        v0 = float(iaq.vapour_density(32.0, 50.0))
        mass = r.cool.zone_v_h[:, -1].astype(float) @ vol  # g at the end
        self.assertAlmostEqual(mass[1], v0 * vol.sum(), delta=1e-4 * mass[1])  # only moved between rooms
        self.assertAlmostEqual(mass[0] - v0 * vol.sum(), gen * 24 * days, delta=1e-4 * mass[0])
        self.assertGreater(r.cool.zone_v_h[0, -1, 1], r.cool.zone_v_h[0, -1, 3])  # source room is wetter

    def test_cop_falls_monotonically_with_outdoor_temperature(self):
        t = np.linspace(10, 50, 401)
        cop = rc.cap_factor(t) / rc.power_factor(t)
        self.assertTrue(np.all(np.diff(cop) <= 0))
        inner = (t > 20) & (t < 40)
        self.assertTrue(np.all(np.diff(cop[inner]) < 0))
        self.assertAlmostEqual(float(rc.cap_factor(29.0) / rc.power_factor(29.0)), 1.077 / 0.914)

    def test_cspf_inversion_round_trips_over_iso_bins(self):
        cspf, mf, pk = 5.0, 0.3, 1.2
        cop = float(rc.cop_from_cspf(cspf, mf, pk))
        load = (rc.ISO_BIN_T - 20) / 15
        cap = rc.cap_factor(rc.ISO_BIN_T)
        q = np.minimum(load, cap)
        cop_j = cop * cap / rc.power_factor(rc.ISO_BIN_T) * rc.part_load_mult(q / cap, mf, pk)
        self.assertAlmostEqual((rc.ISO_BIN_H * q).sum() / (rc.ISO_BIN_H * q / cop_j).sum(), cspf, places=9)
        self.assertEqual(rc.ISO_BIN_H.sum(), 1817)

    def test_part_load_curve_is_continuous_at_minimum_run(self):
        mf, pk = 0.3, 1.2
        self.assertAlmostEqual(float(rc.part_load_mult(mf - 1e-9, mf, pk)), float(rc.part_load_mult(mf, mf, pk)), 6)
        self.assertAlmostEqual(float(rc.part_load_mult(0.5, mf, pk)), pk)
        self.assertAlmostEqual(float(rc.part_load_mult(1.0, mf, pk)), 1.0)

    def test_glazing_angle_curves(self):
        self.assertEqual(float(rc.iam_direct(0.0, "25a")), 1.0)
        self.assertAlmostEqual(float(rc.iam_direct(60.0, "29b")), 0.79)
        self.assertEqual(float(rc.iam_direct(90.0, "5a")), 0.0)
        times = [dt.datetime(2025, 7, 1) + dt.timedelta(hours=h) for h in range(1, 25)]
        n = len(times)
        ghi, dni, dhi = np.full(n, 600.0), np.full(n, 500.0), np.full(n, 150.0)
        raw = rc.facade_irradiance(times, ghi, dni, dhi, c.LAT, c.LON, 180.0)
        mod = rc.facade_irradiance(times, ghi, dni, dhi, c.LAT, c.LON, 180.0, iam="25a")
        self.assertTrue(np.all(mod <= raw + 1e-9))
        self.assertGreater(mod.sum(), 0.5 * raw.sum())

    def test_roof_sol_air_warms_only_the_top_floor(self):
        sunny = still(days=6)
        sunny.sol_h = np.where(np.arange(len(sunny.time)) % 24 < 12, 800.0, 0.0)
        cool = cooling(1)
        base = rc.simulate(rc.LH84, "top", params(), sunny, cool=cool, moist=moisture(1)).cool.sens_kwh_m2.sum()
        hot = rc.simulate(rc.LH84, "top", params(alpha_roof=0.9), sunny, cool=cool, moist=moisture(1))
        self.assertGreater(hot.cool.sens_kwh_m2.sum(), base)
        mid = rc.simulate(rc.LH84, "mid", params(alpha_roof=0.9), sunny, cool=cool, moist=moisture(1))
        mid0 = rc.simulate(rc.LH84, "mid", params(), sunny, cool=cool, moist=moisture(1))
        self.assertEqual(mid.cool.sens_kwh_m2.sum(), mid0.cool.sens_kwh_m2.sum())

    def test_balcony_node_is_inert_for_an_extended_unit(self):
        w = still(days=4)
        a = rc.simulate(rc.LH84, "mid", params(), w, cool=cooling(1), moist=moisture(1))
        b = rc.simulate(rc.LH84, "mid", params(bal_u=4.0, bal_alpha=0.6, bal_ach=0.3), w, cool=cooling(1),
                        moist=moisture(1))
        np.testing.assert_allclose(b.cool.sens_kwh_m2, a.cool.sens_kwh_m2, rtol=1e-9)
        # unextended: the balcony air settles between the cooled rooms and the 32 C outdoors
        c_ = rc.simulate(rc.LH84, "mid", params(ext=0.0, bal_u=4.0, bal_alpha=0.6, bal_ach=0.3), w, cool=cooling(1),
                         moist=moisture(1), record_zones=True)
        self.assertTrue(np.all(np.isfinite(c_.cool.bal_h)))
        self.assertTrue(np.all((c_.cool.bal_h[0, 48:] < 32.0) & (c_.cool.bal_h[0, 48:] > 25.0)))

    def test_windows_open_only_when_cooler_outside_and_dry(self):
        def run(t_out, rain):
            S = 1
            win = rc.Windows(area=np.array([[0.5, 0.5, 0, 0, 0]]), mult=np.ones(S), back_area=np.zeros(S),
                             cross_k=np.ones(S), allow=np.ones((S, 2, 24, NZ), bool))
            r = rc.simulate(rc.LH84, "mid", params(q_int=8.0), still(days=3, t_out=t_out, rain=rain, wind=2.0),
                            cool=cooling(S, allow=False), moist=moisture(S), windows=win, record_zones=True)
            return r.cool.zone_open_h[0, 24:, :2].mean()
        self.assertGreater(run(20.0, 0.0), 0.5)
        self.assertEqual(run(20.0, 1.0), 0.0)  # raining every hour
        self.assertEqual(run(40.0, 0.0), 0.0)  # outdoors hotter than the rooms

    def test_unextended_top_home_smoke(self):
        # balcony node with fixed neighbours, roof sol-air and the cool-roof lever
        r = c.run_home(c.Home(59.0, 1990, "top", extended=False), 2, c.Household(ac_rooms="living"))
        self.assertTrue(all(np.isfinite(r["base_kwh_m2"])) and all(v > 0 for v in r["base_kwh_m2"]))
        self.assertTrue(all(v < 0 for v in r["all_cool_roof"]))

    def test_reference_home_smoke(self):
        r = c.run_home(c.Home(84.0, 2009, "mid"), 3, c.Household(ac_rooms="living_master"))
        self.assertTrue(all(v > 0 for v in r["base_kwh_m2"]))
        self.assertTrue(all(0 < l < sn for l, sn in zip(r["lat_kwh_m2"], r["sens_kwh_m2"])))
        self.assertTrue(all(v >= 0 for v in r["away9"]))  # leaving it on for 9 h costs more than switching off
        for k in c.CARD_LEVERS:
            if k != "cool_roof":
                self.assertEqual(len(r[k]), 3, k)


class CoolInputTests(unittest.TestCase):
    def test_answers_override_defaults(self):
        rng = np.random.default_rng(1)
        hh = c.Household(ac_rooms="three", bought="2022+", t_set="<24", on_mode="continuous", sleep="overnight",
                         day_home=True, window="closed", fan=False, people=3)
        for _ in range(10):
            d = c.draw_household(rng, hh, c.Home(84.0, 2009, "mid"))
            self.assertEqual(set(d["units"]), {c.LIVING, c.MASTER, c.BED2})
            self.assertTrue(22.0 <= d["t_set"] <= 24.0)
            self.assertFalse(d["win_day"] or d["win_night"] or d["fan"])
            for z, u in c.units(d).items():
                lo, hi = c.CSPF["2022+"][0 if u["cap"] < c.SMALL_W else 1]
                self.assertTrue(lo <= u["cspf"] <= hi)

    def test_schedules_follow_occupancy_and_sleep_rules(self):
        rng = np.random.default_rng(2)
        d = c.draw_household(rng, c.Household(ac_rooms="living_master", sleep="timer", day_home=False,
                                              away_ac="off", window="night"), c.Home(84.0, 2009, "mid"))
        d["timer"] = 2
        allow, win, gen = c.templates(d)
        self.assertFalse(allow[0, 12, c.LIVING])  # weekday noon: out, unit off
        self.assertTrue(allow[1, 12, c.LIVING])  # weekend noon: home
        self.assertEqual(list(np.where(allow[0, :, c.MASTER])[0]), [0, 23])  # 23-01 timer
        self.assertTrue(win[0, 2, c.MASTER] and not win[0, 12, c.MASTER])
        self.assertEqual(gen[0, 12, c.LIVING], c.LAUNDRY_G_DAY / 24 if d["laundry"] else 0.0)

    def test_every_coil_draw_is_a_valid_rating(self):
        rng = np.random.default_rng(3)
        for _ in range(200):
            shr, fpk = c.draw_coil(rng)
            self.assertTrue(c.R["shr"][0] <= shr <= c.R["shr"][1])
            self.assertTrue(rc.coil_rating_valid(shr, fpk / 1000 / 3600))


if __name__ == "__main__":
    unittest.main()
