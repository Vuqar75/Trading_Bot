import unittest
import numpy as np
from research.winner_net import design, fit, predict


class Direct(unittest.TestCase):
    def test_target_not_a_feature(self):
        t = np.array([4,8,12])
        x = np.ones((3,2,34))
        w = dict(t=np.array([8]),j=np.array([1]),ev=np.array([.1]),
                 p=np.array([[.4,.4,.2]]),d=np.array([-1]),actual=np.array([1]))
        a = design(w,t,x)
        self.assertEqual(a.shape,(1,38))
        w['actual'][0] = 2
        x[2] = 150
        x[1,0] = 10
        np.testing.assert_array_equal(a,design(w,t,x))

    def test_purge(self):
        with self.assertRaises(ValueError):
            fit({'t':np.array([30])},33,None,None,None)

    def test_payoff_units(self):
        self.assertAlmostEqual(predict(dict(slope=[.1,-.2],intercept=.01),np.array([[1,2]]))[0],-.29)
