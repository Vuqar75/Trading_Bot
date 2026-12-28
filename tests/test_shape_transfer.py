import unittest
import numpy as np
from research.pivot_plans import simulate,candles
from research.shape_library import scan


class Transfer(unittest.TestCase):
    def test_resampling(self):
        rng=np.random.default_rng(9)
        c=85+np.cumsum(rng.normal(0,.07,15000))
        v=np.column_stack([c,c+.02,c-.02,c,np.zeros(len(c))])
        for side in (-1,1):
            raw=list(scan(v,1,15,side))
            agg=list(scan(candles(v,15),1,15,side,tick=.01,aggregated=True))
            self.assertEqual(len(raw),len(agg))
            self.assertTrue(raw)
            for l,r in zip(raw,agg):
                np.testing.assert_array_equal(l.pop('shape'),r.pop('shape'))
                self.assertEqual(l,r)

    def test_exchange_steps(self):
        p=dict(t=0,asset=12,side=1,entry=1000,target=1200,stop=990,bar=15,distance=5)
        v=np.tile([10.01,10.02,9.99,10.,0.],(140,1))
        for step in (1,.1,.01):
            r=simulate(p,v,1,rules=(.01,step,step,5))
            self.assertAlmostEqual(r['qty'],10)
            self.assertLessEqual(r['qty']*10,100)
        self.assertEqual(simulate(p,v,1,rules=(.01,1,11,5))['reason'],'size')
