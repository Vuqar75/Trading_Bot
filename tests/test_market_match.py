import unittest
import numpy as np
from research.market_match import sample


class Matched(unittest.TestCase):
    def test_groups_and_no_replacement(self):
        groups = np.array([1,1,-1,-1,2])
        chosen = np.array([True,True,True,False,False])
        values = np.array([[10,5],[-1,-2],[2,1],[2,1],[500,400]])
        totals = sample(groups,chosen,values)
        np.testing.assert_array_equal(totals,np.tile([11,4],(10000,1)))

    def test_same_draw_in_both_scenarios(self):
        groups = np.array([-1,-1])
        values = np.array([[-1,1],[3,-3]])
        totals = sample(groups,np.array([True,False]),values)
        self.assertTrue((totals.sum(axis=1)==0).all())
        self.assertAlmostEqual(totals[:,0].mean(),1.,delta=.1)
