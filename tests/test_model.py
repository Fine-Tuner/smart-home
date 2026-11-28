import json
from pathlib import Path
import tempfile
import unittest

import numpy as np

from airlab.cfd import ROOT, DEPTH, export_case, solved_time
from airlab.experiment import DEFAULT, Laboratory
from airlab.server import configuration


class PhysicsAndObservationTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.lab=Laboratory()
        cls.lab.modes=np.load(ROOT/"artifacts/rom.npz")["modes"]

    def test_all_cfd_cases_converged_and_balanced(self):
        for flow in (.5,1,1.5):
            report=json.loads((ROOT/"artifacts"/f"annex20-q{flow:g}-r1.json").read_text())
            self.assertTrue(report["simple_converged"])
            self.assertLess(report["relative_flux_imbalance"],1e-5)
        baseline=json.loads((ROOT/"artifacts/annex20-q1-r1.json").read_text())
        self.assertEqual(baseline["measurement_comparison"]["n"],106)

    def test_export_selects_current_run_not_stale_later_directory(self):
        with tempfile.TemporaryDirectory() as directory:
            case=Path(directory)
            for iteration in (0,100,200): (case/str(iteration)).mkdir()
            (case/"log.simpleFoam").write_text("Time = 100\nSIMPLE solution converged in 100 iterations\n")
            self.assertEqual(solved_time(case),case/"100")

    def test_unconverged_run_cannot_export(self):
        with tempfile.TemporaryDirectory() as directory:
            case=Path(directory)
            (case/"log.simpleFoam").write_text("Time = 15000\nEnd\n")
            destination=case/"result.npz"
            with self.assertRaisesRegex(ValueError,"did not converge"):
                export_case(case,destination)
            self.assertFalse(destination.exists())

    def test_source_units_and_mass_balance(self):
        source=self.lab.source(6.5,1.6)
        self.assertAlmostEqual(source@self.lab.volumes,1000/3600,places=10)
        for flow,(adv,diff) in self.lab.generators.items():
            field=self.lab.fields[flow]
            boundary=field["patch_id"]>=0
            outgoing=field["flux"][boundary].clip(0).sum()*3/DEPTH
            loss=-self.lab.volumes@(adv@np.ones(len(source)))
            self.assertAlmostEqual(loss,outgoing,places=8)
            # Internal transport redistributes mass; only open boundaries remove it.
            self.assertTrue(np.all(np.asarray(self.lab.volumes@(adv+diff))<=1e-8))

    def test_clean_room_stays_clean_and_transport_positive(self):
        clean={**DEFAULT,"rate_before":0,"rate_after":0}
        result=self.lab.simulate(clean,duration=300,initial=0)
        np.testing.assert_array_equal(result,0)
        polluted=self.lab.simulate(DEFAULT,duration=600,initial=0)
        self.assertGreaterEqual(polluted.min(),-1e-8)

    def test_time_step_refinement(self):
        case={**DEFAULT,"source_minute":5,"flow_minute":5}
        coarse=self.lab.simulate(case,duration=600)
        fine=self.lab.simulate(case,dt=1,duration=600)
        rmse=np.sqrt(((coarse-fine)**2)@self.lab.weights)
        self.assertLess(rmse.max(),2.0)

    def test_pod_orthogonal_and_scoring_matches_full_field(self):
        modes=self.lab.modes
        np.testing.assert_allclose((modes.T*self.lab.weights)@modes,np.eye(modes.shape[1]),atol=1e-8)
        case=self.lab.prepared(DEFAULT)
        result=self.lab.estimate(case,[0,4],full=True)
        direct=np.sqrt(((case["truth"]-result["estimate"])**2)@self.lab.weights)
        np.testing.assert_allclose(result["errors"],direct,atol=1e-6)

    def test_unobserved_sensors_and_truth_do_not_leak(self):
        case=self.lab.prepared(DEFAULT)
        original=self.lab.estimate(case,[0,4],full=True)["estimate"]
        changed={**case,"observations":case["observations"].copy(),"energy":case["energy"]+1e8,"projection":case["projection"]*7}
        changed["observations"][:,[1,2,3,5,6,7,8]]+=10000
        changed["truth"]=case["truth"]+10000
        alternative=self.lab.estimate(changed,[0,4],full=True)["estimate"]
        np.testing.assert_array_equal(original,alternative)

    def test_placement_reports_conditional_minimum_and_holdout_separately(self):
        result=self.lab.placement(25,1,25,4)
        self.assertTrue(result["found"])
        self.assertLessEqual(result["score_ppm"],25)
        self.assertTrue(all(row["score_ppm"]>25 for row in result["frontier"][:-1]))
        self.assertEqual(result["frontier"][-1]["count"],len(result["sensors"]))
        # A held-out source can fail even when the design suite passes. Preserve
        # that evidence rather than silently selecting sensors on the test case.
        heldout=self.lab.estimate(self.lab.prepared(DEFAULT),result["sensors"])
        self.assertGreater(heldout["metrics"]["p95_rmse_ppm"],25)

    def test_invalid_parameters_rejected(self):
        for key,value in [("noise",float('nan')),("source_x",99),("flow_before",.7),("source_minute",1.2)]:
            with self.assertRaises(ValueError): configuration({key:value})


if __name__ == "__main__": unittest.main()
