import unittest
import numpy as np
from research.side_bound import summarize


class UpperBound(unittest.TestCase):
    def test_ceiling(self):
        r = summarize(np.array([[-2.,-3.],[4.,-1.],[0.,-1.]]),
                      np.array([[True,True],[False,True],[False,False]]))
        self.assertEqual(r['none'],2)
        self.assertEqual(r['double_stop'],1)
        self.assertAlmostEqual(r['best'],r['negative']+r['positive'])
        p = r['breakeven_accuracy']
        self.assertAlmostEqual(p*r['best']+(1-p)*r['worst'],0)

    def test_same(self):
        a = np.ones((4,2))
        self.assertIsNone(summarize(a,a.astype(bool))['breakeven_accuracy'])
