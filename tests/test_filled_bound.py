import unittest
import numpy as np
from research.filled_bound import breakdown


class TestBound(unittest.TestCase):
    def test_groups(self):
        h = np.array([True,True,False,False])
        a = breakdown(np.array([-5,-5,3,4]),np.array([-2,1,0,0]),h)
        self.assertEqual([a[k] for k in 'ABCD'],[0,7,6,8])
        b = breakdown(np.array([1,2,-3,-4]),np.array([3,4,0,0]),h,a['groups'])
        self.assertEqual(b['previous'],-7)
        self.assertEqual(b['B'],7)

    def test_unfilled(self):
        with self.assertRaises(AssertionError):
            breakdown(np.array([1]),np.array([2]),np.array([False]))
