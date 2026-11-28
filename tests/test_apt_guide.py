import unittest
from datetime import date, timedelta

import numpy as np

from airlab import apt_guide as ag

PARAMS = {
    "n_complexes": 10,
    "balance": {"tb": 17.0},
    "slope_b_kwh_m2_K_day": {"before_2015": {"n": 5, "median": 0.03, "p25": 0.02, "p75": 0.04},
                             "from_2015": {"n": 5, "median": 0.025, "p25": 0.02, "p75": 0.03}},
    "base_a_kwh_m2_day": {"rental": {"n": 2, "median": 0.15, "p25": 0.1, "p75": 0.2},
                          "other": {"n": 8, "median": 0.09, "p25": 0.08, "p75": 0.1}},
}


def hourly(start: date, days: int, temp_by_hour):
    times, temps = [], []
    for d in range(days):
        for h in range(24):
            times.append(f"{start + timedelta(days=d)}T{h:02d}:00")
            temps.append(temp_by_hour(d, h))
    return {"hourly": {"time": times, "temperature_2m": temps}}


def normals(mean_c: float):
    dates = [date(1996, 1, 1) + timedelta(days=i) for i in range(365 * 3)]
    return dates, np.full(len(dates), mean_c)


class BalanceTest(unittest.TestCase):
    def test_recovers_balance_temperature(self):
        rng = np.random.default_rng(1)
        days = np.arange(365)
        temps = 12 - 14 * np.cos(2 * np.pi * (days - 15) / 365) + rng.normal(0, 3, 365)
        months = np.array([(date(2023, 1, 1) + timedelta(days=int(d))).month - 1 for d in days])
        dd, hdd = ag.monthly_hdd(months, temps, 15.5)
        Y = np.array([rng.uniform(0.05, 0.1) * dd + rng.uniform(0.02, 0.04) * hdd for _ in range(40)])
        self.assertEqual(ag.estimate_balance(Y, months, temps)["tb"], 15.5)


class GuideTest(unittest.TestCase):
    def setUp(self):
        self.today = date(2026, 1, 10)
        self.fc = hourly(self.today, 7, lambda d, h: 2.0 + (5 if 12 <= h <= 15 else 0))
        times = self.fc["hourly"]["time"]
        pm = [80.0 if t[11:13] in ("14", "15") else 10.0 for t in times]
        self.aq = {"hourly": {"time": times, "pm10": pm, "pm2_5": pm}}

    def test_heating_and_setpoint(self):
        g = ag.guide(PARAMS, self.fc, self.aq, normals(-1.0), area=100, year_built=2000, today=self.today)
        mean = 2.0 + 5 * 4 / 24
        self.assertAlmostEqual(g["today"]["heating_kwh"]["median"], 100 * 0.03 * (17 - mean))
        self.assertAlmostEqual(g["today"]["vs_normal_pct"], 100 * ((17 - mean) / 18 - 1))
        self.assertAlmostEqual(g["setpoint_minus_1c"]["today_kwh"], 100 * 0.03)
        self.assertAlmostEqual(g["setpoint_minus_1c"]["season_pct"], 100 / 18)
        self.assertEqual(g["season"]["status"], "heating")

    def test_ventilation_skips_polluted_hours(self):
        g = ag.guide(PARAMS, self.fc, self.aq, normals(-1.0), area=100, today=self.today)
        v = g["ventilation"]
        self.assertEqual(v["status"], "ok")
        self.assertIn(v["hour"], (12, 13))  # warm hours 12–15, but 14–15 exceed PM limits
        self.assertAlmostEqual(v["kwh_per_exchange"], 100 * 2.3 * 1.2 * (22 - 7) / 3600)

    def test_new_build_and_mild_weather(self):
        warm = hourly(self.today, 7, lambda d, h: 22.0)
        g = ag.guide(PARAMS, warm, self.aq, normals(-1.0), area=100, year_built=2018, today=self.today)
        self.assertEqual(g["archetype"]["slope_b"]["median"], 0.025)
        self.assertEqual(g["today"]["heating_kwh"]["median"], 0.0)
        self.assertEqual(g["season"]["status"], "off")
        self.assertIsNone(g["ventilation"]["pct_of_today_heating"])


if __name__ == "__main__":
    unittest.main()
