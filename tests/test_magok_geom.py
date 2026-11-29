"""Facade irradiance with obstructions, and footprint geometry helpers."""
import datetime as dt
import math
import unittest

import numpy as np

from airlab import apt_rc as rc
from airlab import magok_geom as mg

TIMES = [dt.datetime(2025, 1, 15) + dt.timedelta(hours=h + 1) for h in range(24)]
ONES = np.ones(24)


class FacadeIrradianceTests(unittest.TestCase):
    def test_open_south_facade_matches_vertical_irradiance(self):
        ghi, dni, dhi = 300 * ONES, 600 * ONES, 100 * ONES
        s, _ = rc.vertical_irradiance(TIMES, ghi, dni, dhi, 37.56, 126.82)
        f = rc.facade_irradiance(TIMES, ghi, dni, dhi, 37.56, 126.82, 180.0, sub=1)
        np.testing.assert_allclose(f, s, rtol=1e-4)  # 1-degree sky-view quadrature

    def test_full_obstruction_leaves_only_ground_reflection(self):
        ghi, dni, dhi = 300 * ONES, 600 * ONES, 100 * ONES
        f = rc.facade_irradiance(TIMES, ghi, dni, dhi, 37.56, 126.82, 180.0, np.full(180, math.pi / 2))
        np.testing.assert_allclose(f, 0.1 * ghi, atol=1e-9)

    def test_low_obstruction_blocks_winter_morning_not_noon(self):
        ghi, dni, dhi = 0 * ONES, 800 * ONES, 0 * ONES
        h = np.radians(np.full(180, 20.0))  # 20 degree skyline; January noon sun is ~31 degrees
        f = rc.facade_irradiance(TIMES, ghi, dni, dhi, 37.56, 126.82, 180.0, h)
        open_ = rc.facade_irradiance(TIMES, ghi, dni, dhi, 37.56, 126.82, 180.0)
        noon = TIMES.index(dt.datetime(2025, 1, 15, 13))
        nine = TIMES.index(dt.datetime(2025, 1, 15, 10))
        self.assertAlmostEqual(f[noon], open_[noon], delta=1e-6)
        self.assertEqual(f[nine], 0.0)
        self.assertGreater(open_[nine], 0.0)

    def test_balcony_recess_cuts_winter_noon_beam_by_overhang_shadow(self):
        ghi, dni, dhi = 0 * ONES, 800 * ONES, 0 * ONES
        open_ = rc.facade_irradiance(TIMES, ghi, dni, dhi, 37.56, 126.82, 180.0, sub=1)
        rec = rc.recessed_irradiance(TIMES, ghi, dni, dhi, 37.56, 126.82, 180.0, sub=1, tau=1.0)
        noon = TIMES.index(dt.datetime(2025, 1, 15, 13))
        alt, az = rc.sun_position([TIMES[noon] - dt.timedelta(minutes=30)], 37.56, 126.82)
        phi = math.radians(math.degrees(az[0]) - 180)
        lit = 1 - 1.5 * math.tan(alt[0]) / math.cos(phi) / 2.2
        self.assertAlmostEqual(rec[noon] / open_[noon], lit, places=6)
        self.assertTrue(0.4 < lit < 0.7)

    def test_balcony_recess_sees_less_sky(self):
        ghi, dni, dhi = 0 * ONES, 0 * ONES, 100 * ONES
        rec = rc.recessed_irradiance(TIMES, ghi, dni, dhi, 37.56, 126.82, 180.0, tau=1.0)
        self.assertLess(rec[0], 50.0)
        self.assertGreater(rec[0], 15.0)

    def test_sky_view_open_vertical_is_half(self):
        self.assertAlmostEqual(float(mg.sky_view(np.zeros(180))), 0.5, places=4)
        self.assertAlmostEqual(float(mg.sky_view(np.full(180, math.pi / 2))), 0.0, places=6)


class FootprintTests(unittest.TestCase):
    def test_east_west_slab_faces_south(self):
        poly = np.array([[0, 0], [60, 0], [60, 12], [0, 12], [0, 0]], float)
        centre, normal, axis, half_len, half_dep = mg.front_frame(poly)
        self.assertAlmostEqual(mg.azimuth(normal), 180.0, places=6)
        self.assertAlmostEqual(axis[0], 1.0, places=6)  # line 1 at the west end
        self.assertAlmostEqual(half_len, 30.0, places=6)
        self.assertAlmostEqual(half_dep, 6.0, places=6)

    def test_building_due_south_sets_horizon(self):
        # 30 m tall block 50 m south of the observer, 200 m wide
        a = np.array([[-100, -50], [100, -50], [100, -70]], float)
        b = np.array([[100, -50], [100, -70], [-100, -70]], float)
        t = mg.ray_hits(np.array([0.0, 0.0]), 180.0, a, b)
        h = mg.horizon(t, np.full(3, 30.0), z=0.0)
        self.assertAlmostEqual(h[90], math.atan2(30, 50 / math.cos(math.radians(0.5))), places=6)
        self.assertEqual(h[0], 0.0)  # ray along the facade (89.5 degrees off) misses


if __name__ == "__main__":
    unittest.main()
