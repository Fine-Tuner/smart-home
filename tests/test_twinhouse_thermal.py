"""Thermal grey-box: energy conservation, equilibrium, and information boundaries."""
from datetime import datetime
import unittest
from unittest.mock import patch

import numpy as np

from airlab import twinhouse_thermal as th


def params(coupled=True):
    return th.start(coupled)


class TwinHouseThermalTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.data = th.load()
        cls.train = th.segment(cls.data, *th.TRAIN)
        cls.test = th.segment(cls.data, *th.TEST)
        cls.airflow = th.airflow_coefficients()

    def test_geometry_matches_published_air_bodies(self):
        v = th.volumes()
        self.assertAlmostEqual(v[7:].sum(), th.ATTIC_M3, places=6)
        self.assertAlmostEqual(v[[0, 1, 4, 5, 6]].sum(), 164.0, delta=.1)  # Table 12 ground body
        np.testing.assert_allclose(th.shared_wall_areas(), th.shared_wall_areas().T)
        self.assertTrue(np.all(th.ceiling_areas()[:7, :7] == 0))

    def test_internal_links_conserve_energy(self):
        p = params() | {f'UA_{r}': 0. for r in th.ROOM_NAMES}
        with patch.object(th, 'U_FLOOR', 0.):
            m = th.Thermal(p, self.airflow)
            A, _ = m.continuous(np.zeros(7), .5, 1.)
        C = np.concatenate([m.Ca, m.Cm])
        np.testing.assert_allclose(C@A, 0, atol=1e-9)

    def test_uniform_temperature_is_equilibrium(self):
        m = th.Thermal(params(), self.airflow)
        A, B = m.continuous(np.array([100, 46, 54, 50, 50, 51, 49.]), 1., 1.)
        u = np.zeros(len(th.INPUTS)); u[:5] = 21.3
        np.testing.assert_allclose(A@np.full(20, 21.3)+B@u, 0, atol=1e-9)

    def test_power_heats_its_own_room_most(self):
        m = th.Thermal(params(), self.airflow)
        Phi, Gam = m.discrete((1., 1., 100., 45., 55., 50., 50., 50., 50.))
        u = np.zeros(len(th.INPUTS)); u[th.INPUTS.index('power_kitchen')] = 700
        rise = (Gam@u)[:10]
        self.assertEqual(int(np.argmax(rise)), th.ROOM_NAMES.index('kitchen'))
        self.assertGreater(rise.min(), -1e-12)

    def test_boundary_excludes_indoor_temperature(self):
        self.assertNotIn('temperature', th.boundary(self.test))

    def test_forecasts_ignore_later_indoor_temperatures(self):
        warm = th.window(self.train, len(self.train['time'])-th.BURN_IN_STEPS-1, len(self.train['time']))
        test = th.window(self.test, 0, 3*144)
        changed = {k: v.copy() for k, v in test.items()}; cut = 200
        changed['temperature'][cut:] += 5
        m = th.Thermal(params(), self.airflow)
        a, b = th.evaluate(m, warm, test), th.evaluate(m, warm, changed)
        np.testing.assert_array_equal(a['open_loop'], b['open_loop'])
        # The first daily forecast starts before the change, so it must be identical.
        np.testing.assert_array_equal(a['forecasts'][0], b['forecasts'][0])

    def test_fit_rejects_test_phase(self):
        with self.assertRaises(ValueError): th.fit(self.test, self.airflow)

    def test_window_phase_is_rejected(self):
        with self.assertRaises(ValueError):
            th.segment(self.data, datetime(2019, 3, 22, 10, 30), datetime(2019, 4, 25, 10, 30))


if __name__ == '__main__':
    unittest.main()
