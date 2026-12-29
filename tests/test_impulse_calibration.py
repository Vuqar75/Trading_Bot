import unittest
import numpy as np

from research.impulse_calibration import calibrate,decide,fit,logits,oriented,read,ROOT,core


class Calibration(unittest.TestCase):
    def test_swapped_classes(self):
        p = np.array([[[.1,.8,.1]],[[.1,.1,.8]]])
        values = [[-1,-1],[3,-1],[-1,3]]
        j,d,ev,prob,payout = oriented(p,values)
        np.testing.assert_array_equal(d,[1,-1])
        np.testing.assert_allclose(prob,[[.1,.8,.1]]*2)
        np.testing.assert_allclose(payout,[[-1,3,-1]]*2)

    def test_no_new_entry(self):
        spec = dict(weights=[[0,0]]*3,bias=[0,10,0])
        p = np.array([[[.99,.01,0.]],[[0.,0.,1.]]])
        j,d,ev = decide(spec,p,[[-1,-1],[3,-2],[-1,3]])
        self.assertTrue((ev>0).all())
        self.assertEqual(d.tolist(),[0,-1])

    def test_strict_cutoff(self):
        with self.assertRaises(ValueError):
            fit(dict(t=np.array([7])),10)

    def test_bad_input(self):
        with self.assertRaises(ValueError):
            logits(np.array([[.1,.2,.3]]))
        with self.assertRaises(ValueError):
            logits(np.array([[np.nan,.2,.8]]))

    def test_saved_veto(self):
        import json
        weights = json.loads((ROOT/'calibration_models.json').read_text())
        for year in ['2024','2025']:
            spec = read(ROOT/f'early_model_{year}.json.gz')
            p = np.array([[[.3,.55,.15]],[[.4,.15,.45]]])
            _,raw,raw_ev = core.choose(p,spec['values'])
            _,d,ev = decide(weights[year],p,spec['values'])
            self.assertTrue(np.all((d==0)|(d==raw)))
            self.assertTrue(np.all((d==0)==((ev<=0)|(raw_ev<=0))))
