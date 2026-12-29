import unittest
import numpy as np
import pandas as pd
from research.breadth import signals, fill, simulate


class Breadth(unittest.TestCase):
    def test_symmetry_and_time(self):
        for direction in (-1,1):
            p = np.full((6,15),100.)
            p[3] += direction*2
            p[4] += direction*1.5
            t,d,x = signals(p)
            self.assertEqual((t[0],d[0]),(75,-direction))
            p[5] = 123.
            np.testing.assert_array_equal(x[0],signals(p)[2][0])
            p[2,10] = np.nan
            self.assertNotIn(75,signals(p)[0])

    def test_no_deceleration(self):
        p = np.full((5,15),100.)
        p[-1] = 102.
        self.assertEqual(len(signals(p)[0]),0)

    def test_delayed_entry_and_funding(self):
        v = np.tile([100.,100.,100.,100.,0.],(120,1))
        v[1:15,2] = 80
        v[15,4] = 9.
        v[16,4] = .01
        r = fill(v,0,1,1000,1)
        self.assertEqual(r['duration'],45)
        self.assertAlmostEqual(r['funding'],-.01*r['qty'])
        a = simulate(pd.date_range('2025-01-01',periods=len(v),freq='min'),v,[0,15,30],[1,1,1],1)
        self.assertEqual(a['n'],1)
