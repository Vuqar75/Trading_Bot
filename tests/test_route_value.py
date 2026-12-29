import unittest
import numpy as np
import pandas as pd
from research.route_value import choose,decompose,pair,training


class ValueTest(unittest.TestCase):
    def test_ties_and_wait(self):
        pred = np.array([[0,0],[-2,-1],[1,1],[1,-1],[-1,1]])
        self.assertEqual(choose(pred).tolist(),[-1,-1,1,0,1])

    def test_accounting(self):
        p = np.array([[-1,-2],[3,1],[1,2]])
        y = np.array([[5,-4],[-2,2],[1,3]])
        r = decompose(p,y)
        self.assertEqual((r['skip'],r['switch'],r['net']),(4,-4,1))
        self.assertEqual(r['mean_realized'],.5)
        self.assertIsNone(decompose(-np.ones_like(p),y)['mean_realized'])

    def test_unfilled(self):
        v = np.full((6,4),2000.)
        for side in [1,-1]:
            a,b = pair(v,'ETHUSDT',0,side)
            self.assertLess(a,0)
            self.assertEqual(b,0)

    def test_split(self):
        grid = pd.date_range('2023-12-31 23:00',periods=9,freq='15min')
        f = np.arange(32).reshape(2,16)
        v = np.full((9,4),2000.)
        a,b = training(grid,2024,'ETHUSDT',v,np.array([0,1]),f)
        self.assertEqual(len(a),2)
        v[4:] *= 2
        _,c = training(grid,2024,'ETHUSDT',v,np.array([0,1]),f)
        self.assertEqual(b,c)
