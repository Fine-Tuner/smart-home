"""Window term physics, information boundaries, and NN gradient correctness."""
import unittest

import numpy as np

from airlab import twinhouse_thermal as th
from airlab import twinhouse_window as tw


class TwinHouseWindowTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.data = th.load()
        cls.train = th.segment(cls.data, *tw.TRAIN, allow_window=True)
        cls.test = th.segment(cls.data, *tw.TEST, allow_window=True)
        cls.airflow = th.airflow_coefficients()
        cls.p = th.start() | tw.WIN_START

    def test_closed_window_matches_base_model(self):
        key = (1., 1., 100., 45., 55., 50., 50., 50., 50.)
        base = th.Thermal(self.p, self.airflow).discrete(key)
        for variant in ['W1', 'W2']:
            m = tw.WindowThermal(self.p, self.airflow, variant)
            self.assertEqual(m.q_window(0., 3., 15.), 0.)
            Phi, Gam, _ = m.discrete((key[0], key[1], 0., *key[2:]))
            np.testing.assert_allclose(Phi, base[0], atol=1e-12); np.testing.assert_allclose(Gam, base[1], atol=1e-12)

    def test_open_window_cools_room_toward_outdoor(self):
        m = tw.WindowThermal(self.p, self.airflow, 'W2')
        q = m.q_window(1., 2., 15.); self.assertGreater(q, 0)
        x = np.full(20, 21.); u = np.zeros(len(th.INPUTS)); u[:5] = 21.; u[tw.TOUT] = 5.
        closed = m.discrete((1., 1., 0., 100., 45., 55., 50., 50., 50., 50.))
        opened = m.discrete((1., 1., q, 100., 45., 55., 50., 50., 50., 50.))
        cool = (opened[0]@x+opened[1]@u)-(closed[0]@x+closed[1]@u)
        self.assertLess(cool[tw.C1], 0); self.assertEqual(int(np.argmin(cool[:10])), tw.C1)

    def test_exact_open_window_step_matches_cached_form(self):
        m = tw.WindowThermal(self.p, self.airflow, 'W2')
        key = (1., 1., 37.3, 100., 45., 55., 50., 50., 50., 50.)
        u = np.random.default_rng(3).normal(10, 5, len(th.INPUTS))
        Phi, Gam, Gd = m.discrete(key); Phi2, forced, Gd2 = m.exact(key, u)
        np.testing.assert_allclose(Phi2, Phi, atol=1e-12); np.testing.assert_allclose(forced, Gam@u, atol=1e-9)
        np.testing.assert_allclose(Gd2, Gd, atol=1e-12)

    def test_window_coefficients_have_nonzero_sensitivity(self):
        """Regression: rounding q_window made the fitted window coefficients invisible to the optimizer."""
        seg = th.window(self.train, 0, 300); b = th.boundary(seg); x0 = np.concatenate([seg['temperature'][0]]*2)
        self.assertGreater(seg['window'].sum(), 0)
        for variant, name in [('W1', 'win_k'), ('W2', 'win_c')]:
            a = tw.WindowThermal(self.p, self.airflow, variant).simulate(b, x0)
            c = tw.WindowThermal(self.p | {name: self.p[name]*(1+1e-6)}, self.airflow, variant).simulate(b, x0)
            self.assertGreater(np.abs(a-c).max(), 0)

    def test_predictors_ignore_later_indoor_temperatures(self):
        warm = th.window(self.train, len(self.train['time'])-th.BURN_IN_STEPS-1, len(self.train['time']))
        test = th.window(self.test, 0, 2*144)
        joined = {k: np.concatenate([warm[k], test[k]]) for k in warm}; n0 = len(warm['time']); k = n0+20
        changed = {kk: v.copy() for kk, v in joined.items()}; changed['temperature'][k+1:] += 4
        model = tw.WindowThermal(self.p, self.airflow, 'W2')
        for unknown in [False, True]:
            a = tw.greybox_predictor(model, joined, unknown)(k, 36); b = tw.greybox_predictor(model, changed, unknown)(k, 36)
            np.testing.assert_array_equal(a, b)
        net = tw.NARX(dict(tw.NN, epochs=5)).fit(np.random.default_rng(1).normal(size=(50, 43)), np.random.default_rng(2).normal(size=(50, 10)))
        np.testing.assert_array_equal(tw.nn_predictor(net, joined)(k, 36), tw.nn_predictor(net, changed)(k, 36))

    def test_nn_gradient_matches_finite_difference(self):
        rng = np.random.default_rng(0); net = tw.NARX(dict(tw.NN, hidden=4))
        X = rng.normal(size=(7, 5)); Y = rng.normal(size=(7, 3))
        w = dict(W1=rng.normal(size=(5, 4)), b1=rng.normal(size=4), W2=rng.normal(size=(4, 3)), b2=rng.normal(size=3))
        _, g = net.loss_grad(X, Y, w)
        for k in w:
            flat = w[k].ravel()
            for i in range(flat.size):
                old = flat[i]; flat[i] = old+1e-6; lp, _ = net.loss_grad(X, Y, w)
                flat[i] = old-1e-6; lm, _ = net.loss_grad(X, Y, w); flat[i] = old
                self.assertAlmostEqual(g[k].ravel()[i], (lp-lm)/2e-6, places=5)

    def test_fit_rejects_test_half(self):
        with self.assertRaises(ValueError): tw.fit_window(self.test, self.airflow, 'W1', self.p)

    def test_window_segments_require_explicit_permission(self):
        with self.assertRaises(ValueError): th.segment(self.data, *tw.TRAIN)


if __name__ == '__main__':
    unittest.main()
