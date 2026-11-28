"""Grey-box conservation, screening rules and information boundaries."""
from copy import deepcopy
import json
import unittest

import numpy as np
from scipy.linalg import expm

from airlab.cfd import ROOT
from airlab.twinhouse import CHANNELS, aligned_data, observed, select_events
from airlab.twinhouse_greybox import (ASSIMILATED, HELD_OUT, assimilate, boundary, capacity, evaluation_b,
                                      fit, forecast, generator, metrics, screen, start, volumes)


class TwinHouseGreyBoxTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.events, _ = select_events(aligned_data())
        cls.kept, cls.excluded = screen(cls.events)
        cls.holdout = [e for e in cls.kept if e['split'] == 'holdout']

    def test_volumes_match_published_air_bodies(self):
        v = volumes()
        self.assertAlmostEqual(v[0]+v[1]+v[2], 164.0, delta=.1)  # Table 12 ground
        self.assertAlmostEqual(v[3], 19.34, delta=.05)
        self.assertAlmostEqual(v[4]+v[5], 151.72, places=6)
        self.assertTrue(np.all(v > 0))

    def test_closed_system_conserves_mass_and_stays_bounded(self):
        cap = volumes()
        M = generator(cap, [0]*7, .5, dict(k_door=80., k_kitchen_closed=5., k_trapdoor=30., k_upper=60.))
        x0 = np.array([1500., 600., 900., 400., 2000., 700., 450.])
        x = expm(M*6)@x0
        self.assertAlmostEqual(cap@x0[:6], cap@x[:6], places=6)
        self.assertGreaterEqual(x[:6].min(), x0[:6].min()-1e-9)
        self.assertLessEqual(x[:6].max(), x0[:6].max()+1e-9)
        self.assertEqual(x[6], x0[6])

    def test_constant_supply_flushes_every_zone_to_supply(self):
        M = generator(volumes(), [100, 46, 54, 50, 50, 51, 49], 0., dict(k_door=80., k_kitchen_closed=5., k_trapdoor=30., k_upper=60.))
        x = expm(M*400)@np.array([1500., 600., 900., 400., 2000., 700., 450.])
        np.testing.assert_allclose(x[:6], 450., atol=1e-6)

    def test_screening_counts_match_protocol(self):
        split = [e['split'] for e in self.kept]
        self.assertEqual(split.count('calibration'), 4)
        self.assertEqual(split.count('holdout'), 6)
        self.assertEqual(self.excluded, {'interpolated_linear_co2': 4, 'source_room_rise_over_50ppm': 7})

    def test_screening_rules_on_synthetic_events(self):
        base = deepcopy(self.holdout[0])
        linear = deepcopy(base)
        for k in CHANNELS: linear[k] = np.linspace(900, 800, 7)
        rising = deepcopy(base); rising['CO2_Child1'] = rising['CO2_Child1'].copy(); rising['CO2_Child1'][3] += 200
        kept, excluded = screen([base, linear, rising])
        self.assertEqual(len(kept), 1)
        self.assertEqual(excluded, {'interpolated_linear_co2': 1, 'source_room_rise_over_50ppm': 1})

    def test_boundary_carries_no_indoor_co2(self):
        self.assertFalse(any(k in boundary(self.holdout[0]) for k in CHANNELS))
        self.assertTrue(np.all(np.isfinite(capacity(boundary(self.holdout[0])))))

    def test_forecast_ignores_future_indoor_co2(self):
        e = self.holdout[0]; changed = deepcopy(e)
        for k in CHANNELS: changed[k] = changed[k].copy(); changed[k][1:] += 500
        np.testing.assert_array_equal(forecast(e, start()), forecast(changed, start()))

    def test_assimilation_never_reads_held_out_channels(self):
        e = self.holdout[0]; blind = deepcopy(e)
        for i in HELD_OUT: blind[CHANNELS[i]] = np.full(7, np.nan)
        a = evaluation_b([e], start(), {})['per_event'][0]['predictions_ppm']
        b = evaluation_b([blind], start(), {})['per_event'][0]['predictions_ppm']
        for key in ['kalman', 'prior', 'greybox']:
            np.testing.assert_array_equal(np.array(a[key]), np.array(b[key]))

    def test_future_assimilated_observations_do_not_change_past(self):
        e = self.holdout[0]; y = observed(e)[:, ASSIMILATED]; changed = y.copy(); changed[4:] += 300
        a = assimilate(boundary(e), y, start()); b = assimilate(boundary(e), changed, start())
        np.testing.assert_array_equal(a['kalman'][:4], b['kalman'][:4])
        np.testing.assert_array_equal(a['prior'][:5], b['prior'][:5])

    def test_fit_rejects_holdout_events(self):
        with self.assertRaises(ValueError): fit(self.holdout)

    def test_zero_kitchen_leak_reproduces_v1(self):
        e = self.holdout[0]
        np.testing.assert_array_equal(forecast(e, start()), forecast(e, {**start(), 'k_kitchen_leak': 0.}))

    def test_kitchen_leak_alone_is_exact_exponential_decay_to_supply(self):
        cap = volumes(); p = dict(k_door=0., k_kitchen_closed=0., k_trapdoor=0., k_upper=0., k_kitchen_leak=12.)
        x = expm(generator(cap, [0]*7, 0., p)*2)@np.array([800., 800., 800., 1400., 800., 800., 450.])
        self.assertAlmostEqual(x[3], 450+950*np.exp(-12*2/cap[3]), places=9)
        np.testing.assert_allclose(x[[0, 1, 2, 4, 5]], 800.)

    def test_stored_scores_recompute(self):
        path = ROOT/'artifacts/twinhouse-greybox.json'
        if not path.exists(): self.skipTest('Run python -m airlab.twinhouse_greybox first')
        report = json.loads(path.read_text())
        hold = [e for e in report['events'] if e['split'] == 'holdout']
        target = np.concatenate([np.array(e['observations_ppm'])[1:] for e in hold])
        for name, score in report['evaluation_a']['scores'].items():
            prediction = np.concatenate([np.array(e['predictions_ppm'][name])[1:] for e in hold])
            self.assertAlmostEqual(metrics(prediction, target)['rmse_ppm'], score['rmse_ppm'], places=9)
        self.assertFalse(report['physical_accuracy_validated'])


if __name__ == '__main__':
    unittest.main()
