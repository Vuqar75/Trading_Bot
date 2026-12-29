import unittest
import numpy as np
import pandas as pd
from research.eth_tail import classes,orientation,split_year,calibration,evaluate


class TestTail(unittest.TestCase):
    def test_cutoffs(self):
        np.testing.assert_array_equal(classes(np.array([-30,0,.01,99.99,100,200])),[0,0,1,1,2,2])

    def test_year_boundaries(self):
        dates = pd.date_range('2023-12-31 22:00',periods=368*1440,freq='min',tz='UTC')
        t = np.array([59,60,120,120+366*1440-60])
        a,b = split_year(dates,t,2024)
        np.testing.assert_array_equal(a,[1,0,0,0])
        np.testing.assert_array_equal(b,[0,0,1,0])

    def test_ties_and_exclusions(self):
        y = np.array([[110,0],[0,110],[0,0],[100,110]])
        p = np.array([[.5,.5],[.1,.8],[.2,.3],[.8,.1]])
        r = orientation(y,p,np.arange(4)*60)
        self.assertEqual((r['n'],r['hit']),(2,.75))

    def test_prior(self):
        y = np.array([100.,0.,0.,0.])
        r = calibration(y,y,np.full(4,.25))
        self.assertEqual(r['constant'],r['brier'])

    def test_wait(self):
        grid = pd.date_range('2024-01-01',periods=100,freq='min')
        p = np.zeros((1,2))
        r = evaluate(grid,None,np.array([0]),p,p)
        self.assertEqual(r['base']['net'],0)

    def test_direction_attribution(self):
        from research.eth_tail import attribution
        y = np.array([[120.,-40.],[-30.,-10.],[20.,10.]])
        p = np.array([[.8,.1],[.1,.2],[.5,.5]])
        a = attribution(y,p,np.arange(3)*60,np.array([-1,1,0]))
        self.assertEqual(a['big']['ml'],80.)
        self.assertEqual(a['big']['common'],40.)
        self.assertEqual(a['other']['ml'],5.)
        self.assertEqual(a['other']['follow'],-5.)
        self.assertAlmostEqual(a['all']['chosen'],(120.-10.+15.)/3)
