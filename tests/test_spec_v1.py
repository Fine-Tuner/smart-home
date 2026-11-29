"""Model spec v1: ranges are well formed, user answers narrow the draws, reference runs behave physically."""
import unittest

import numpy as np

from airlab import spec_v1 as s


class SpecV1Tests(unittest.TestCase):
    def test_every_era_range_is_ordered(self):
        for year in s.ERAS:
            for k, v in s.era_ranges(year).items():
                if isinstance(v, tuple) and len(v) == 2:
                    self.assertLessEqual(v[0], v[1], (year, k))

    def test_answered_inputs_override_defaults(self):
        rng = np.random.default_rng(0)
        hh = s.Household(comfort="cool", closed_rooms=2, mode="continuous", vent_use=0.0, people=1, curtain=True)
        for _ in range(20):
            d = s.draw_household(rng, hh)
            self.assertTrue(20.0 <= d["t_set"] <= 22.0)
            self.assertEqual(d["closed"], 2)
            self.assertEqual(d["vent"], 0.0)
            self.assertLessEqual(d["q_int"], 4.3 + 38 / 84)

    def test_reference_home_levers_save_and_neighbours_amplify_setpoint(self):
        r = s.run_home(s.Home(84.0, 2009, "mid"), 4)
        self.assertTrue(all(v > 0 for v in r["base_kwh_m2"]))
        self.assertTrue(all(v < 0 for v in r["setpoint_minus1"]))
        # alone, warm neighbours keep feeding this unit, so the saving exceeds the whole-building one
        self.assertLess(np.median(r["setpoint_minus1"]), np.median(r["all_setpoint_minus1"]))


if __name__ == "__main__":
    unittest.main()
