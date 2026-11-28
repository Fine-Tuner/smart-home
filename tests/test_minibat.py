"""Data provenance, comparison contracts, and saved 3-D solver evidence."""
import hashlib
import io
import json
from pathlib import Path
import tempfile
import unittest
import zipfile

import numpy as np
import openpyxl

from airlab.cfd import ROOT
from airlab.minibat import compare,measurements,metrics
from scripts.prepare_minibat_data import eligible


class MinibatDataTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.data,cls.samples=measurements()

    def test_pinned_source_archive_and_publisher_hashes(self):
        raw=ROOT/'data/minibat/raw'
        manifest=json.loads((raw/'provenance.json').read_text())
        for f in manifest['files']:
            self.assertEqual(hashlib.sha256((raw/f['file']).read_bytes()).hexdigest(),f['sha256'])
        metadata=json.loads((raw/'metadata-v3.json').read_text())
        self.assertEqual(metadata['version'],3)
        self.assertEqual(metadata['data_licence']['short_name'],'CC BY 4.0')
        hashes={f['content_details']['sha256_hash'] for f in metadata['files']}
        with zipfile.ZipFile(raw/'minibat-v3.zip') as archive:
            self.assertIsNone(archive.testzip())
            xlsx=[name for name in archive.namelist() if name.endswith('.xlsx')]
            self.assertEqual(len(xlsx),30)
            for name in xlsx: self.assertIn(hashlib.sha256(archive.read(name)).hexdigest(),hashes)

    def test_original_rows_and_values_preserved_including_missing_data(self):
        missing=0
        with zipfile.ZipFile(ROOT/'data/minibat/raw/minibat-v3.zip') as archive:
            for plane in self.data['planes']:
                workbook=openpyxl.load_workbook(io.BytesIO(archive.read(plane['file'])),read_only=True,data_only=True)
                source=list(workbook.active.values)
                self.assertEqual(len(plane['samples']),len(source)-4)
                for sample in plane['samples']:
                    row=source[sample['row']-1]
                    self.assertEqual(sample['position']+sample['velocity']+sample['reynolds_stress'],list(row[:12]))
                    missing+=any(v is None for v in sample['position'])
                workbook.close()
        self.assertGreater(missing,0)
        self.assertEqual(sum(p['rows'] for p in self.data['planes']),2464)
        self.assertEqual(len(self.samples),1419)

    def test_measurement_range_never_promotes_zero_or_missing_values(self):
        self.assertEqual(eligible([1,1,1],[0,0,0]),'below_measurement_threshold')
        self.assertEqual(eligible([1,1,1],[.1,0,0]),'below_measurement_threshold')
        self.assertEqual(eligible([1,None,1],[1,0,0]),'missing_position')
        self.assertEqual(eligible([1,1,1],[float('nan'),0,0]),'missing_velocity')
        self.assertIsNone(eligible([1,1,1],[0,-.11,0]))

    def test_vector_score_preserves_signs_and_all_three_components(self):
        observed=np.array([[1.,0,0],[0,1,0],[0,0,1]])
        score=metrics(observed,-observed)
        self.assertEqual(score['speed_rmse_m_s'],0)
        self.assertEqual(score['vector_rmse_m_s'],2)
        np.testing.assert_allclose(score['component_rmse_m_s'],[2/np.sqrt(3)]*3)

    def test_default_export_rejects_unconverged_solver(self):
        with tempfile.TemporaryDirectory() as directory:
            path=Path(directory)
            (path/'log.simpleFoam').write_text('Time = 6000\nEnd\n')
            with self.assertRaisesRegex(ValueError,'did not converge'): compare(path)
            with self.assertRaisesRegex(ValueError,'current solver log'): compare(path,5000)
            with self.assertRaisesRegex(ValueError,'Incomplete parallel checkpoint'): compare(path,6000)

    @unittest.skipUnless(any((ROOT/'artifacts'/name).exists() for name in ('minibat-coarse.json','minibat-coarse-diagnostic.json')),'Build 3D result first')
    def test_saved_comparison_covers_all_eligible_points_and_3d_field(self):
        path=ROOT/'artifacts/minibat-coarse.json'
        if not path.exists(): path=ROOT/'artifacts/minibat-coarse-diagnostic.json'
        result=json.loads(path.read_text())
        if not result['converged']:
            self.assertEqual(result['status'],'unconverged_diagnostic')
            self.assertIn('UNCONVERGED',result['validation_claim'])
        self.assertLess(result['relative_flux_imbalance'],1e-4)
        self.assertEqual(result['metrics']['n'],len(self.samples))
        self.assertEqual(result['case']['dimensions'],3)
        self.assertFalse(result['case']['fit_measurements'])
        self.assertEqual(len(result['samples']),len(self.samples))
        for actual,expected in zip(result['samples'],self.samples):
            self.assertEqual((actual['plane'],actual['row'],actual['position'],actual['observed']),
                             (expected['plane'],expected['row'],expected['position'],expected['velocity']))
        positions=np.array(result['field']['positions'])
        velocity=np.array(result['field']['velocity'])
        self.assertTrue(np.all(np.ptp(positions,axis=0)>2))
        self.assertTrue(np.all(np.std(velocity,axis=0)>1e-4))
        self.assertTrue(np.isfinite(velocity).all())
        direct=metrics(np.array([s['observed'] for s in result['samples']]),np.array([s['predicted'] for s in result['samples']]))
        self.assertAlmostEqual(direct['vector_rmse_m_s'],result['metrics']['vector_rmse_m_s'])


if __name__=='__main__': unittest.main()
