import unittest

import numpy as np

from airlab import seoul_apt_complex as sc

DAYS = np.array([31, 28, 31, 30, 31, 30, 31, 31, 30, 31, 30, 31], float)
BASE = np.array([600, 500, 350, 150, 40, 5, 0, 0, 20, 150, 350, 550], float)


class WeatherTest(unittest.TestCase):
    def test_monthly_weather(self):
        days, hdd = sc.monthly_weather(["2022-01-01", "2022-01-02", "2023-01-01"], [10.0, 20.0, 0.0], 2022, tb=17)
        self.assertEqual(days[0], 2)
        self.assertEqual(hdd[0], 7.0)


class CompareTest(unittest.TestCase):
    def test_own_data_and_site_weather_win_when_buildings_differ(self):
        rng = np.random.default_rng(0)
        n = 80
        a = rng.uniform(0.06, 0.12, n)
        b = rng.uniform(0.02, 0.045, n)
        shift = rng.uniform(0.85, 1.15, n)  # site-specific coldness
        site = [{2022: (DAYS, BASE * s), 2023: (DAYS, BASE * s * 1.1)} for s in shift]
        hall = [{2022: (DAYS, BASE), 2023: (DAYS, BASE * 1.1)}] * n
        Y22 = np.array([ai * DAYS + bi * BASE * s for ai, bi, s in zip(a, b, shift)])
        Y23 = np.array([ai * DAYS + bi * BASE * s * 1.1 for ai, bi, s in zip(a, b, shift)])
        new, rental = np.zeros(n, bool), np.zeros(n, bool)
        r = sc.compare([str(i) for i in range(n)], Y22, Y23, site, hall, new, rental, repeats=1)
        self.assertLess(r["C"]["monthly_rmse"], 1e-9)
        self.assertLess(r["C"]["annual_median_rel_err"], r["D"]["annual_median_rel_err"])
        self.assertLess(r["B"]["monthly_rmse"], r["A"]["monthly_rmse"])
        self.assertAlmostEqual(r["consistency"]["corr_b_2022_2023"], 1.0)
        d = sc.decide(r)
        self.assertTrue(d["own_data_adopted"] and d["site_weather_adopted"] and d["weather_adjustment_beats_copy"])

    def test_usable(self):
        Y = np.full((3, 12), 10.0)
        Y[1, :2] = np.nan
        Y[2] = 0.1
        self.assertEqual(sc.usable(Y).tolist(), [True, False, False])


if __name__ == "__main__":
    unittest.main()
