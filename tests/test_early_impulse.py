import gzip
import json
import unittest

import numpy as np
import pandas as pd

from research.early_impulse import ROOT, labels, inputs, choose, split, infer


class EarlyTest(unittest.TestCase):
    def test_closed_bars(self):
        rng = np.random.default_rng(7)
        v = rng.uniform(100,102,size=(15,120,7))
        v[:,:,1] += 4
        v[:,:,2] -= 4
        t = np.array([100,104])
        x = inputs(v,t)
        v[:,104:] *= 10
        np.testing.assert_array_equal(x,inputs(v,t))
        v[:,100:] *= 11
        np.testing.assert_array_equal(x[:1],inputs(v,t)[:1])
        np.testing.assert_allclose(x[:1],inputs(v,t[:1]),rtol=0,atol=1e-15)

    def test_onset(self):
        v = np.full((8,7),100.)
        t = np.array([4])
        for price,label in [(101.,1),(99.,2),(100.4,0)]:
            v[7,0] = price
            self.assertEqual(labels(v,t)[0],label)
        v[7,0] = 103.
        v[4,1] = 101.
        self.assertEqual(labels(v,t)[0],0)
        v[4,1] = 100.
        v[1,3] = 98.
        self.assertEqual(labels(v,t)[0],0)

    def test_split(self):
        grid = pd.date_range('2023-12-31 23:00',periods=10,freq='15min')
        tr,te = split(grid,np.array([0,1,4]),2024)
        np.testing.assert_array_equal(tr,[True,False,False])
        np.testing.assert_array_equal(te,[False,False,True])

    def test_side_and_wait(self):
        p = np.array([[[1,0,0],[1,0,0]],[[0,1,0],[0,0,1]]])
        j,d,v = choose(p,[[-.1,-.2],[1,-1],[-1,2]])
        self.assertLess(v[0],0)
        self.assertEqual((j[1],d[1],v[1]),(1,-1,2))

    def test_saved_models(self):
        for year in (2024,2025):
            spec = json.loads(gzip.decompress((ROOT/f'early_model_{year}.json.gz').read_bytes()))
            self.assertEqual(spec['test_year'],year)
            p = infer(spec,np.zeros((2,34)))
            np.testing.assert_allclose(p.sum(axis=1),1)
            with self.assertRaises(ValueError):
                infer(spec,np.full((1,34),np.nan))

    def test_truncated_inference(self):
        from research.early_audit import forecast
        rng = np.random.default_rng(15)
        v = rng.uniform(100,101,size=(15,125,7))
        v[:,:,1] += 2
        v[:,:,2] -= 2
        t = np.array([120])
        a = forecast(v,t,2025)
        b = forecast(v[:,:120],t,2025)
        np.testing.assert_array_equal(a[2],b[2])
        np.testing.assert_array_equal(a[3][2],b[3][2])
