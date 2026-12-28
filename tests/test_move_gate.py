import unittest
import numpy as np
import pandas as pd
from research.move_gate import features,trade,forecast
from research.move_break import execute,triggers


class GateTest(unittest.TestCase):
    def setUp(self):
        self.v=np.tile([100.,100.,100.,100.,0.],(2000,1))

    def test_history_only(self):
        slots=np.array([1500,1560])
        x=features([self.v,self.v],slots)
        self.v[1560:,:4]*=2
        pd.testing.assert_frame_equal(x,features([self.v,self.v],slots))

    def test_holdout_labels(self):
        rng=np.random.default_rng(11)
        x=pd.DataFrame(rng.normal(size=(1600,4)))
        y=rng.normal(size=1600)*.01
        years=np.repeat([2023,2024,2025],[1000,300,300])
        pred=forecast(x,years,y)
        y[999:]*=-10
        for a,b in zip(pred,forecast(x,years,y)):
            np.testing.assert_array_equal(a,b)

    def test_mirror(self):
        for d in (1,-1):
            r=trade(self.v,0,d,1000,1)
            self.assertEqual(r['duration'],59)
            self.assertAlmostEqual(r['impact'],.04*r['qty'])
            self.assertLess(r['net'],0)

    def test_gap(self):
        self.v[3,:4]=95
        r=trade(self.v,0,1,1000,1)
        self.assertLess(r['exit'],95)
        self.assertEqual(r['reason'],'SL')

    def test_timeout(self):
        self.v[16,1]=101
        self.assertFalse(triggers(self.v,0))
        self.v[15,1]=101
        self.assertEqual(triggers(self.v,0),[(1,15,10030)])
        self.assertEqual(execute(self.v,0,0,1000,1)['duration'],45)

    def test_ambiguity(self):
        self.v[3,1:3]=[101,99]
        r=execute(self.v,0,0,1000,1)
        self.assertTrue(r['ambiguous'])
        self.assertEqual(r['reason'],'SL')
        self.assertLess(r['net'],0)

    def test_funding(self):
        self.v[1,4]=.50
        self.v[60,4]=.01
        r=trade(self.v,0,1,1000,1)
        self.assertAlmostEqual(r['funding'],-.01*r['qty'])
