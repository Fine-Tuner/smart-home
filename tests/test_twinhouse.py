"""Published-data contracts, conservation, and temporal holdout isolation."""
from collections import Counter
from copy import deepcopy
from datetime import datetime
import hashlib
import json
import unittest

import numpy as np
from scipy.linalg import expm

from airlab.cfd import ROOT
from airlab.twinhouse import aligned_data,select_events,forecast,fit,generator,CHANNELS,SPLIT
from scripts.prepare_twinhouse_data import timestamp


class TwinHouseTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.data=aligned_data();cls.events,_=select_events(cls.data)
        cls.report=json.loads((ROOT/'artifacts/twinhouse.json').read_text())

    def test_source_hashes_missing_rows_and_duplicate_join(self):
        manifest=json.loads((ROOT/'data/twinhouse/raw/provenance.json').read_text())
        self.assertEqual(manifest['license'],'CC BY-SA 4.0')
        for file in manifest['files']:
            self.assertEqual(hashlib.sha256((ROOT/'data/twinhouse/raw'/file['file']).read_bytes()).hexdigest(),file['sha256'])
        with np.load(ROOT/'artifacts/twinhouse-data.npz') as data:
            self.assertEqual(len(data['gas_time']),13387)
            self.assertTrue(np.all(np.diff(data['gas_time'])==600))
            sf6=list(data['gas_columns']).index('SF6_Kitchen')
            self.assertEqual(np.isnan(data['gas_values'][:,sf6]).sum(),1331)
            duplicate=timestamp(datetime(2019,3,18,18,10))
            self.assertEqual(Counter(data['boundary_time'])[duplicate],2)
            self.assertNotIn(duplicate,self.data['time'])
            self.assertEqual(data['gas_row'][-1],13388)

    def test_timestamp_uses_fixed_cet_across_dst(self):
        before=timestamp(datetime(2019,3,31,1,50));after=timestamp(datetime(2019,3,31,3))
        self.assertEqual(after-before,70*60)
        self.assertEqual(timestamp(datetime(2019,3,31,2,30)),1553995800)

    def test_closed_exchange_conserves_tracer_and_stays_positive(self):
        capacity=np.array([160.,20.,30.,150.])
        matrix=generator(capacity,75.,200.,[0,0,0,0])
        initial=np.array([1600.,400.,800.,600.,0.])
        final=expm(matrix*8)@initial
        self.assertAlmostEqual(capacity@initial[:4],capacity@final[:4],places=7)
        self.assertGreaterEqual(final[:4].min(),initial[:4].min()-1e-9)
        self.assertLessEqual(final[:4].max(),initial[:4].max()+1e-9)
        self.assertAlmostEqual(final[2],initial[2])

    def test_isolated_room_matches_exact_exponential(self):
        capacities=np.array([100.,20.,30.,150.])
        matrix=generator(capacities,0,0,[50,0,0,0])
        final=expm(matrix*2)@np.array([1400.,400.,400.,400.,400.])
        self.assertAlmostEqual(final[0],400+1000*np.exp(-1),places=10)

    def test_future_indoor_measurements_do_not_drive_forecast(self):
        event=next(e for e in self.events if e['split']=='holdout')
        modified=deepcopy(event)
        for channel in CHANNELS: modified[channel][1:]+=5000
        np.testing.assert_array_equal(forecast(event,[2.,100.,40.]),forecast(modified,[2.,100.,40.]))
        with self.assertRaisesRegex(ValueError,'calibration events only'): fit([event])

    def test_event_selection_and_saved_comparison_are_honest(self):
        self.assertFalse(self.report['physical_accuracy_validated'])
        self.assertIn('NOT 3D',self.report['model'])
        self.assertTrue(any(self.report['fit']['near_bound']))
        self.assertTrue(any(e['child1_rise_over_50ppm_steps'] for e in self.report['events']))
        for event,saved in zip(self.events,self.report['events']):
            self.assertEqual(len(event['time']),7)
            self.assertTrue(np.all(event['o5_CO2_dosing_flow']==0))
            self.assertTrue(np.all(event['o5_aroom_child1_win_pos']==0))
            if event['split']=='calibration': self.assertLess(event['time'][-1],SPLIT)
            else: self.assertGreaterEqual(event['time'][0],SPLIT)
            np.testing.assert_array_equal(saved['observed_ppm'],np.column_stack([event[k] for k in CHANNELS]))
        holdout=[e for e in self.report['events'] if e['split']=='holdout']
        differences=np.concatenate([np.array(e['predicted_ppm'])[1:]-np.array(e['observed_ppm'])[1:] for e in holdout])
        self.assertEqual(self.report['holdout']['channel_samples'],len(holdout)*6*5)
        self.assertAlmostEqual(self.report['holdout']['rmse_ppm'],np.sqrt(np.mean(differences**2)))


if __name__=='__main__': unittest.main()
