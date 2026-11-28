"""Conservation and observation-isolation contracts for the 3D transport."""
from copy import deepcopy
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

import numpy as np
from scipy import sparse
from scipy.sparse.linalg import spsolve

from airlab.twinhouse3d import transport_operator,scalar_forecast,room_ids,event,compare,CHANNELS


def two_cells(ventilated=False):
    # Unit-volume cells with one shared face; optional balanced throughflow.
    m={'owners':np.array([0,0,1]),'neighbours':np.array([1]),'volumes':np.ones(2),
       'centres':np.array([[1.,1.,1.],[2.,1.,1.]]),'face_centres':np.array([[1.5,1,1],[.5,1,1],[2.5,1,1]]),
       'area_vectors':np.array([[1.,0,0],[-1.,0,0],[1.,0,0]]),'nut':np.array([.001,.002]),
       'flux':np.array([.1,-.1,.1]) if ventilated else np.zeros(3),
       'patches':{'supply_test':(1,1),'extract_test':(2,1)} if ventilated else {'walls':(1,2)}}
    return m


class TwinHouse3DTests(unittest.TestCase):
    def test_closed_exchange_conserves_and_stays_bounded(self):
        m=two_cells();loss,source=transport_operator(m)
        np.testing.assert_allclose(np.asarray(loss.sum(axis=0)),0,atol=1e-15)
        c=spsolve(sparse.eye(2)+600*loss,np.array([400.,1400.]))
        self.assertAlmostEqual(c.sum(),1800.,places=9)
        self.assertTrue(np.all((c>=400)&(c<=1400)))
        np.testing.assert_array_equal(source,0)

    def test_balanced_ventilation_preserves_uniform_background(self):
        m=two_cells(True);loss,source=transport_operator(m)
        np.testing.assert_allclose(loss@np.ones(2),source,atol=1e-15)
        c=spsolve(sparse.eye(2)+100*loss,np.full(2,550.)+100*source*550)
        np.testing.assert_allclose(c,550,atol=1e-10)

    def test_60min_future_indoor_targets_cannot_drive_3d_forecast(self):
        original=event();changed=deepcopy(original)
        for channel in CHANNELS:changed[channel][1:]+=9000
        m=two_cells(True)
        a,proof=scalar_forecast(m,original);b,_=scalar_forecast(m,changed)
        np.testing.assert_array_equal(a,b)
        self.assertLess(proof['max_mass_balance_residual_ppm_m3_s'],1e-9)
        self.assertEqual(a.shape,(7,2))

    def test_stair_and_closed_rooms_remain_distinct(self):
        points=np.array([[1,8,1],[8,8,1],[3,6,4],[1,8,3.2],[8,4,4],[1,1,1]])
        np.testing.assert_array_equal(room_ids(points),[1,3,9,7,8,0])

    def test_checkpoint_from_another_run_is_rejected(self):
        with TemporaryDirectory() as temp:
            path=Path(temp);(path/'log.simpleFoam').write_text('Time = 1001\nTime = 1250\nEnd\n')
            with self.assertRaisesRegex(ValueError,'not recorded in the current solver run'):
                compare(path,diagnostic=True,checkpoint=500)


if __name__=='__main__':unittest.main()
