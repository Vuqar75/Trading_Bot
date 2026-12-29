import unittest
import numpy as np
from research.reclaim import signals, trade, simulate
import pandas as pd


class Reclaim(unittest.TestCase):
    def setUp(self):
        self.v = np.tile([100.,100.1,99.9,100.,0.],(330,1))

    def test_closed_only(self):
        btc = self.v.copy()
        btc[240:255,2] = 100.
        self.v[250,2] = 99
        a = signals([btc,self.v],np.array([255]))
        self.assertEqual(a[1].tolist(),[1])
        self.v[255:] = 0
        for x,y in zip(a,signals([btc,self.v],np.array([255]))):
            np.testing.assert_array_equal(x,y)
        btc[250,2] = 99.
        self.assertEqual(len(signals([btc,self.v],np.array([255]))[0]),0)

    def test_ambiguous(self):
        self.v[1,1:3] = [102,98]
        for side in (1,-1):
            r = trade(self.v,0,side,1000,1,10000-side*100,10000+side*100)
            self.assertEqual(r['reason'],'SL')
            self.assertLess(r['net'],0)

    def test_gap(self):
        self.v[2,0] = 98
        r = trade(self.v,0,1,1000,1,9900,10100)
        self.assertLess(r['gross'],-1.9)

    def test_overlap(self):
        grid = pd.date_range('2025-01-01',periods=330,freq='min',tz='UTC')
        a = simulate(grid,self.v,[0,15,60],[1,1,1],dict.fromkeys([0,15,60],(9900,10100)),1)
        self.assertEqual(a['n'],2)
        self.assertEqual(a['exits']['TIME'],2)
