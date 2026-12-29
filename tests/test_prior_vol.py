import unittest
import numpy as np
from research.prior_vol import trailing, statistics, net


class PriorVol(unittest.TestCase):
    def test_last_closed_and_future(self):
        p = np.ones((3,150))
        p[:,96]=2
        p[:,97:]=400
        self.assertAlmostEqual(trailing(p,np.array([97]))[0],np.log(2))
        np.testing.assert_allclose(trailing(p[:,:97],np.array([97])),trailing(p,np.array([97])))
        with self.assertRaises(ValueError):
            trailing(p,np.array([96]))

    def test_no_hits(self):
        s=statistics(np.zeros(3,bool),np.array([1,0,1],bool))
        self.assertIsNone(s['precision'])
        self.assertEqual(s['recall'],0)

    def test_remove_best_day(self):
        r=net(np.array([96,97,200]),np.array([5.,-4.,2.]))
        self.assertEqual(r['without_best_day'],1.)
