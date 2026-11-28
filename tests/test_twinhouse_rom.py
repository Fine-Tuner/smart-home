"""Independent-observation isolation and reduced dynamics regression contracts."""
from copy import deepcopy
from pathlib import Path
import json
import tempfile
import unittest
from unittest.mock import patch

import numpy as np

from airlab.twinhouse import CHANNELS
from airlab.twinhouse3d import SENSORS
from airlab.twinhouse_rom import (HELD_OUT, ReducedTransport, inputs, pod, update)
from airlab.twinhouse_bank import convergence,rescale_field
from airlab.twinhouse_unsteady import difference,validate,solve


def fixture():
    centres=np.array(SENSORS,dtype=float)
    owner=np.array([0,1,2,3,4]);neighbour=np.array([1,2,4])
    directions=centres[neighbour]-centres[owner[:3]]
    directions/=np.linalg.norm(directions,axis=1)[:,None]
    m=dict(centres=centres,volumes=np.ones(5),owners=owner,neighbours=neighbour,
           area_vectors=np.concatenate([directions,[[1,0,0],[1,0,0]]]),
           face_centres=np.concatenate([(centres[owner[:3]]+centres[neighbour])/2,centres[3:]+1]),
           flux=np.zeros(5),nut=np.ones(5)*.001,patches={'walls':(3,2)})
    e={'time':np.arange(7)*600,'CO2_SupplyAir':np.ones(7)*450,
       'o5_Vent_living_SUA_VFR':np.ones(7)*100}
    for i,name in enumerate(CHANNELS):e[name]=np.linspace(1100+100*i,650+50*i,7)
    other={**m,'nut':np.array([.005,.001,.007,.002,.01])}
    model=ReducedTransport([m,other],[.8,1.2],np.eye(5)*np.sqrt(5))
    return model,e


class TwinHouseROMTests(unittest.TestCase):
    def test_extension_preserves_time_history_and_initial_conditions(self):
        with tempfile.TemporaryDirectory() as tmp:
            path=Path(tmp);(path/'system').mkdir();(path/'0').mkdir()
            (path/'transient.json').write_text(json.dumps(dict(duration_seconds=300,dt_seconds=.5)))
            (path/'system/controlDict').write_text('startFrom startTime; endTime 300; deltaT 0.5; restartOnOutput true;')
            (path/'log.pimpleFoam').write_text('Time = 300\nEnd\n')
            (path/'0/U').write_text('original initial velocity')
            with self.assertRaisesRegex(ValueError,'overwrite'):solve(path)
            with patch('airlab.twinhouse_unsteady.completed_windows'),patch('airlab.twinhouse_unsteady.docker') as run:
                solve(path,600)
                self.assertIn('>> log.pimpleFoam',run.call_args.args[1])
            self.assertEqual((path/'log.pimpleFoam').read_text(),'Time = 300\nEnd\n')
            self.assertEqual((path/'0/U').read_text(),'original initial velocity')
            self.assertEqual(json.loads((path/'transient.json').read_text()),dict(duration_seconds=600,dt_seconds=.5))
            self.assertIn('startFrom latestTime;', (path/'system/controlDict').read_text())
            self.assertIn('endTime 600;', (path/'system/controlDict').read_text())

    def test_transient_validation_accepts_cold_start_and_rejects_mismatched_flux(self):
        field=dict(volumes=np.ones(2),velocity=np.ones((2,3))*.1,
                   temperature=np.ones(2)*294,nut=np.ones(2)*.001,flux=np.zeros(2),
                   owners=np.array([0,1]),neighbours=np.array([1]),centres=np.zeros((2,3)))
        settings=dict(source='same',checkpoint='0',duration_seconds=300)
        with tempfile.TemporaryDirectory() as tmp:
            coarse=Path(tmp)/'coarse';fine=Path(tmp)/'fine'
            for case in [coarse,fine]:
                for name in ['system/fvSchemes','system/fvSolution','constant/transportProperties','constant/turbulenceProperties','constant/fvOptions','constant/g','0/U','0/T','0/k','0/epsilon','0/p_rgh','0/nut','0/alphat']:
                    p=case/name;p.parent.mkdir(parents=True,exist_ok=True);p.write_text('same')
            def completed(path):return {**settings,'dt_seconds':1 if path==coarse else .5},[field,field],'hash'
            with patch('airlab.twinhouse_unsteady.completed_windows',side_effect=completed):
                self.assertTrue(validate(coarse,fine)[0]['accepted'])
                (fine/'0/phi').write_text('saved flux')
                with self.assertRaisesRegex(ValueError,'initial flux'):validate(coarse,fine)
                (coarse/'0/phi').write_text('saved flux')
                self.assertTrue(validate(coarse,fine)[0]['accepted'])
                (fine/'0/U').write_text('changed initial velocity')
                with self.assertRaisesRegex(ValueError,'initial state'):validate(coarse,fine)

    def test_mean_flow_check_weights_volume_and_checks_turbulence(self):
        a=dict(volumes=np.array([1.,3.]),velocity=np.array([[.1,0,0],[.1,0,0]]),
               temperature=np.array([294.,294.]),nut=np.array([.001,.001]))
        b=deepcopy(a);b['velocity'][1,0]+=.004
        d=difference(a,b)
        self.assertTrue(d['accepted'])
        self.assertAlmostEqual(d['velocity_rms_m_s'],np.sqrt(.75)*.004)
        b['nut']*=2
        self.assertFalse(difference(a,b)['accepted'])
        b=deepcopy(a);b['temperature']+=.2
        self.assertFalse(difference(a,b)['accepted'])

    def test_cfd_gate_requires_both_stopping_reason_and_residuals(self):
        fields=['Ux','Uy','Uz','p_rgh','T','k','epsilon']
        log='Time = 100\n'+''.join(f'Solving for {k}, Initial residual = 1e-8, Final residual = 1e-10\n' for k in fields)
        self.assertFalse(convergence(log)['accepted'])
        self.assertTrue(convergence(log+'SIMPLE solution converged in 100 iterations')['accepted'])
        self.assertFalse(convergence((log+'SIMPLE solution converged').replace('for Ux, Initial residual = 1e-8','for Ux, Initial residual = 0.1'))['accepted'])
        repeated=log.replace('for p_rgh, Initial residual = 1e-8','for p_rgh, Initial residual = 0.01')
        repeated+='Solving for p_rgh, Initial residual = 1e-9, Final residual = 1e-10\nSIMPLE solution converged'
        self.assertFalse(convergence(repeated)['accepted'])

    def test_boundary_scaling_preserves_dimensions_and_list_counts(self):
        text='dimensions [0 1 -1 0 0 0 0];\ninternalField nonuniform List<vector>\n2\n(\n(1 2 3)\n(4 5 6)\n)\n;\nvalue uniform (1 0 0);'
        scaled=rescale_field(text,2.)
        self.assertIn('dimensions [0 1 -1 0 0 0 0];',scaled)
        self.assertIn('List<vector>\n2\n(\n(2 4 6)\n(8 10 12)',scaled)
        self.assertIn('value uniform (2 0 0);',scaled)

    def test_all_held_out_values_including_initial_are_inert(self):
        model,e=fixture();altered=deepcopy(e)
        for i in HELD_OUT:altered[CHANNELS[i]][:]=np.nan
        a=model.reconstruct(inputs(e,100.));b=model.reconstruct(inputs(altered,100.))
        for key in a:np.testing.assert_array_equal(a[key],b[key])
        a,_=model.full_forecast(inputs(e,100.));b,_=model.full_forecast(inputs(altered,100.))
        np.testing.assert_array_equal(a,b)

    def test_filter_is_causal(self):
        model,e=fixture();altered=deepcopy(e)
        altered[CHANNELS[1]][4:]+=9000;altered[CHANNELS[4]][4:]+=8000
        a=model.reconstruct(inputs(e,100.));b=model.reconstruct(inputs(altered,100.))
        np.testing.assert_array_equal(a['coefficients'][:4],b['coefficients'][:4])
        self.assertGreater(np.linalg.norm(a['coefficients'][4]-b['coefficients'][4]),1)

    def test_full_rank_reduced_transport_matches_finite_volumes(self):
        model,e=fixture();allowed=inputs(e,100.)
        a=model.reconstruct(allowed)['uncorrected']@model.modes.T
        b,balance=model.full_forecast(allowed)
        np.testing.assert_allclose(a,b,rtol=1e-11,atol=1e-8)
        self.assertLess(balance,1e-9)

    def test_pod_preserves_weighted_inner_product(self):
        X=np.random.default_rng(3).normal(size=(8,30));v=np.arange(1,9.)
        basis,energy=pod(X,v,8)
        np.testing.assert_allclose((basis.T*(v/v.sum()))@basis,np.eye(8),atol=1e-12)
        self.assertAlmostEqual(energy,1.)

    def test_joseph_update_matches_scalar_solution_and_handles_missing(self):
        x=np.array([0.]);P=np.array([[4.]]);H=np.array([[1.]])
        a,C=update(x,P,H,np.array([10.]),1.)
        np.testing.assert_allclose(a,[8.]);np.testing.assert_allclose(C,[[.8]])
        b,D=update(a,C,H,np.array([np.nan]),1.)
        np.testing.assert_array_equal(a,b);np.testing.assert_array_equal(C,D)
        model,e=fixture();cov=model.reconstruct(inputs(e,100.))['covariance']
        self.assertGreaterEqual(min(np.linalg.eigvalsh(p).min() for p in cov),-1e-9)

    def test_operating_factor_uses_explicit_bank_reference(self):
        _,e=fixture()
        self.assertEqual(inputs(e,80.)['flow'],1.25)
        self.assertEqual(inputs(e,100.)['flow'],1.)


if __name__=='__main__':unittest.main()
