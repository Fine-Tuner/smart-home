"""Model spec v1.1 §4.3: physics checks of the stack + wind leakage module (airlab.infil)."""

import unittest

import numpy as np

from airlab import apt_rc as rc
from airlab import infil

ENV = rc.LH84
FLOORS, STORY = 20, 2.8
H = FLOORS * STORY


def prm(**kw):
    base = dict(ach50=4.0, phi=0.5, n=0.65, s=0.35, npl=0.5, f_core=0.7, g_full=0.4, terrain=0.5, h_ratio=0.75)
    base.update(kw)
    return {k: np.atleast_1d(np.asarray(v, float)) for k, v in base.items()}


def run(floor, t_out, t_bldg, wind=0.0, wind_dir=180.0, faces=None, **kw):
    t_out = np.atleast_1d(np.asarray(t_out, float))
    hrs = len(t_out)
    faces = faces or infil.faces_for(ENV, 180.0, "slab", False)
    return infil.leakage(ENV, faces, prm(**kw), (floor - 1) * STORY + 1.5, H, 180.0, "slab", t_out,
                         np.full(hrs, t_bldg), np.full(hrs, wind), np.full(hrs, wind_dir))


class PhysicsTests(unittest.TestCase):
    def test_no_wind_and_no_temperature_difference_gives_no_flow(self):
        f = run(5, 20.0, 20.0)
        self.assertLess(np.abs(f.q_face).max(), 1e-9)
        self.assertLess(np.abs(f.q_core).max(), 1e-9)

    def test_winter_stack_low_unit_gets_outdoor_air_high_unit_gets_core_air(self):
        low, high = run(2, -5.0, 22.0), run(19, -5.0, 22.0)
        self.assertGreater(low.outdoor_in()[0, 0], 1.0)
        self.assertAlmostEqual(low.core_in()[0, 0], 0.0, places=9)
        self.assertGreater(high.core_in()[0, 0], 1.0)
        self.assertAlmostEqual(high.outdoor_in()[0, 0], 0.0, places=9)

    def test_exterior_share_of_the_stack_pressure_is_s(self):
        for s in (0.1, 0.35, 0.6):
            f = run(2, -5.0, 22.0, s=s)
            dps = infil.STACK_K * (0.5 * H - 4.3) * (1 / 268.15 - 1 / 295.15)
            self.assertAlmostEqual(-f.p_unit[0, 0] / dps, s, places=6)

    def test_smaller_s_less_exterior_flow(self):
        q = [run(2, -5.0, 22.0, s=s).outdoor_in()[0, 0] for s in (0.1, 0.3, 0.6)]
        self.assertLess(q[0], q[1])
        self.assertLess(q[1], q[2])

    def test_mass_balance(self):
        rng = np.random.default_rng(1)
        t_out = rng.uniform(-15, 35, 200)
        faces = infil.faces_for(ENV, 200.0, "slab", True)
        f = infil.leakage(ENV, faces, prm(), 10.0, H, 200.0, "slab", t_out, rng.uniform(15, 27, 200),
                          rng.uniform(0, 12, 200), rng.uniform(0, 360, 200))
        self.assertLess(np.abs(f.residual).max(), 1e-6)

    def test_wind_normal_to_front_enters_front_leaves_back(self):
        f = run(10, 20.0, 20.0, wind=5.0, wind_dir=180.0)
        self.assertGreater(f.q_face[0, 0, 0], 0.0)  # front
        self.assertLess(f.q_face[0, 0, 1], 0.0)  # back

    def test_summer_reverse_stack(self):
        low = run(2, 32.0, 26.0)
        self.assertGreater(low.core_in()[0, 0], 0.0)
        self.assertAlmostEqual(low.outdoor_in()[0, 0], 0.0, places=9)


class InputTests(unittest.TestCase):
    def test_wind_profile_matches_spec_numbers(self):
        # §4.2: 45 m 0.74-1.00, 75 m 0.87-1.12 (urban - suburban)
        np.testing.assert_allclose(infil.k_height(45.0, [0.0, 1.0]), [0.74, 1.00], atol=0.01)
        np.testing.assert_allclose(infil.k_height(75.0, [0.0, 1.0]), [0.87, 1.12], atol=0.01)

    def test_cp_rows(self):
        self.assertAlmostEqual(float(infil.cp(0.0, 0.25)), 0.60)
        self.assertAlmostEqual(float(infil.cp(90.0, 4.0)), -0.70)
        self.assertAlmostEqual(float(infil.cp(150.0, 1.0)), -0.42)
        self.assertAlmostEqual(float(infil.cp(45.0, 0.25)), (0.54 + 0.23) / 2)
        self.assertAlmostEqual(float(infil.cp(0.0, 0.1)), float(infil.cp(0.0, 0.25)))  # clamped
        self.assertAlmostEqual(float(infil.incidence(350.0, 10.0)), 20.0)
        self.assertAlmostEqual(float(infil.incidence(0.0, 180.0)), 180.0)

    def test_shield_breakpoints(self):
        np.testing.assert_allclose(infil.shield([0.0, 1 / 6, 0.5, 1.0, 3.0], 0.4), [1.0, 1.0, 0.6, 0.4, 0.4])

    def test_zone_allocation_keeps_the_flow(self):
        f = run(2, -5.0, 22.0, wind=4.0, wind_dir=135.0)
        a = infil.air_in(ENV, f)
        np.testing.assert_allclose(a.q_out.sum(-1), f.outdoor_in())
        np.testing.assert_allclose(a.q_core.sum(-1), f.core_in())
        for face in ("front", "back", "side"):
            self.assertAlmostEqual(infil.zone_alloc(ENV, face).sum(), 1.0)

    def test_constant_mode_is_the_v1_air_change(self):
        a = infil.constant(ENV, np.array([0.3, 0.5]), 3)
        np.testing.assert_allclose(a.q_out.sum(-1)[:, 0], [0.3, 0.5] * np.array(ENV.area * rc.CEILING_H))

    def test_draw_ranges(self):
        rng = np.random.default_rng(0)
        d = [infil.draw(rng, 2009, 20) for _ in range(200)]
        ach = np.array([x["ach50"] for x in d])
        self.assertTrue(1.0 <= ach.min() and ach.max() <= 8.0)
        self.assertTrue(all(0.3 <= x["npl"] <= 0.6 for x in d))
        tall = [infil.draw(rng, 2020, 35, "주상복합") for _ in range(200)]
        self.assertTrue(all(0.3 <= x["npl"] <= 0.5 and 0.05 <= x["phi"] <= 0.3 for x in tall))


if __name__ == "__main__":
    unittest.main()
