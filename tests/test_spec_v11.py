"""Model spec v1.1 §8 step 2: per-home layout and azimuth, and the infiltration source term. The v1.0 paths stay
bit for bit (tests/test_cool_v1.py WinterRegressionTests); here the new paths are checked against them."""

import unittest
from dataclasses import replace

import numpy as np

from airlab import apt_rc as rc
from airlab import cool_v1 as c
from airlab import spec_v1 as s

W = s.weather()


class LayoutTests(unittest.TestCase):
    def test_default_answers_return_the_lh_plan(self):
        env = rc.envelope_for(84.0)
        self.assertIs(rc.with_layout(env), env)

    def test_three_bays_moves_one_bedroom_to_the_back(self):
        env = rc.envelope_for(84.0)
        e3 = rc.with_layout(env, bays=3)
        for d0, d1 in ((env.wall_dir, e3.wall_dir), (env.win_dir, e3.win_dir)):
            self.assertAlmostEqual(sum(d0.values()), sum(d1.values()))
        k = 84.0 / rc.LH84_AREA
        self.assertAlmostEqual(env.win_dir["S"] - e3.win_dir["S"], rc.BEDROOM_WIN * k)
        back = e3.split("win_dir", "N")
        self.assertAlmostEqual(back[3] * e3.win_dir["N"], rc.BEDROOM_WIN * k)  # the moved room's window
        self.assertEqual(e3.split("win_dir", "S")[3], 0.0)
        self.assertAlmostEqual(e3.split("win_dir", "S").sum(), 1.0)

    def test_master_size(self):
        e = rc.with_layout(rc.envelope_for(59.0), master_m2=13.2)
        self.assertAlmostEqual(e.zone_frac[rc.MASTER] * 59.0, 13.2)
        self.assertAlmostEqual(e.zone_frac.sum(), 1.0)
        np.testing.assert_allclose(np.delete(e.zone_frac, 1) / np.delete(e.zone_frac, 1).sum(),
                                   np.delete(rc.ZONE_FRAC, 1) / np.delete(rc.ZONE_FRAC, 1).sum())

    def test_layout_path_with_lh_answers_matches_the_default_path(self):
        # an explicit layout that restates the LH plan goes through every split lookup and must give the same result
        old = s.apply_constants()
        try:
            env = rc.envelope_for(84.0)
            same = rc.with_layout(env, master_m2=rc.ZONE_FRAC[1] * 84.0)
            self.assertIsNotNone(same.layout)
            rng = np.random.default_rng(0)
            home = s.Home(84.0, 2009, "mid")
            rows = [(s.draw_building(rng, home), s.draw_household(rng, s.Household(), 84.0)) for _ in range(3)]
            p = s.params_for(home, rows)
            a = rc.simulate(env, "mid", p, W)
            b = rc.simulate(same, "mid", p, W)
            np.testing.assert_allclose(b.heat_kwh_m2, a.heat_kwh_m2, rtol=1e-9)
        finally:
            for k, v in old.items():
                setattr(rc, k, v)

    def test_two_bays_changes_the_result(self):
        a = s.run_home(s.Home(84.0, 2009, "mid"), 2)
        b = s.run_home(s.Home(84.0, 2009, "mid", bays=2), 2)
        self.assertNotEqual(a["base_kwh_m2"], b["base_kwh_m2"])
        self.assertEqual(b["home"]["bays"], 2)
        self.assertNotIn("bays", a["home"])


class AzimuthTests(unittest.TestCase):
    def test_default_weather_unchanged_and_east_differs(self):
        east = s.weather(90.0)
        self.assertEqual(W.front_az, 180.0)
        self.assertGreater(np.abs(east.sol_s - W.sol_s).max(), 50.0)
        np.testing.assert_array_equal(east.t_out, W.t_out)

    def test_weather_must_match_the_home(self):
        with self.assertRaises(ValueError):
            s.run_home(s.Home(84.0, 2009, "mid", front_az=90.0), 1, w=W)


class ConstantModeTests(unittest.TestCase):
    """§4.3: the v1 constants through the explicit AirIn source stay within 0.5 % of the v1.0 matrix path."""

    def test_winter(self):
        for home in (s.Home(84.0, 2009, "mid"), s.Home(59.0, 1990, "top", extended=False)):
            a = s.run_home(home, 3, w=W)
            b = s.run_home(replace(home, infil="const"), 3, w=W)
            np.testing.assert_allclose(b["base_kwh_m2"], a["base_kwh_m2"], rtol=0.005)
            np.testing.assert_allclose(b["setpoint_minus1"], a["setpoint_minus1"], atol=0.005)

    def test_cooling(self):
        home = c.Home(84.0, 2009, "mid")
        hh = c.Household(ac_rooms="living")
        a = c.run_home(home, 2, hh)
        b = c.run_home(replace(home, infil="const"), 2, hh)
        np.testing.assert_allclose(b["base_kwh_m2"], a["base_kwh_m2"], rtol=0.005)


class StackWindTests(unittest.TestCase):
    def test_winter_run_low_floor_takes_more_outdoor_air_than_top(self):
        low = s.run_home(s.Home(84.0, 2009, "low_ground", infil="v11"), 4, w=W)
        top = s.run_home(s.Home(84.0, 2009, "top", infil="v11"), 4, w=W)
        self.assertLess(low["max_residual_m3h"], 1e-6)
        self.assertGreater(np.mean(low["ach_outdoor"]), np.mean(top["ach_outdoor"]))
        self.assertGreater(np.mean(top["ach_core"]), np.mean(low["ach_core"]))
        self.assertTrue(all(np.isfinite(low["base_kwh_m2"])))


if __name__ == "__main__":
    unittest.main()
