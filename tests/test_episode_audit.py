import unittest
import numpy as np
from research.episode_audit import extreme_days,interval,totals


class Episodes(unittest.TestCase):
    def test_uses_cross_market_median(self):
        c = np.ones((3,21*96))
        c[0,96] = 30
        c[:,4*96:] = 2
        self.assertEqual(extreme_days(c,96,21*96).tolist(),[4])

    def test_cluster(self):
        r=interval(np.array([100,196,293]),np.array([1.,-1.,2.]),np.ones(3))
        self.assertEqual(r['episodes'],2)
        self.assertEqual(r['gap'],[1.,1.])

    def test_remove_days_not_trades(self):
        a = np.array([[-3.,-2.,1.],[2.,3.,1.],[-2.,-1.,1.],[1.,2.,1.]])
        r=totals(np.array([96,97,200,301]),np.zeros(4),a,a)
        self.assertEqual(r['base']['drop_worst'],0.)
        self.assertEqual(r['base']['drop_worst5'],1.)
        self.assertEqual(r['base']['drop_best5'],-3.)
        self.assertEqual(r['gap'],2.)
