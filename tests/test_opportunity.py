import unittest
import numpy as np
from research.opportunity import admission,volatility


class Opportunity(unittest.TestCase):
    def test_admit(self):
        pred = np.array([[1,2],[4,-1],[-1,-2]])
        got = admission(np.array([.75,.7499,.9]),pred)
        np.testing.assert_array_equal(got,[[1,2],[0,0],[-1,-2]])

    def test_close_window(self):
        v = np.ones((100,4))
        v[60:,3] = 2
        v[61:,3] = 9
        self.assertAlmostEqual(volatility(v,np.array([61]))[0],np.log(2))
