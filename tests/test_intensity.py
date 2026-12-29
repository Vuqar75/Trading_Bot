import unittest
import numpy as np
from research.intensity import ratio,features,select,decisions


class Intensity(unittest.TestCase):
    def test_median_only_previous(self):
        a = ratio(np.arange(1.,75.))
        self.assertTrue(np.isnan(a[:72]).all())
        self.assertEqual(a[72],73/36.5)

    def test_new_crossings(self):
        x = np.ones(40)
        x[[1,2,5,13,14,15,29,31]] = 3
        valid = np.ones(40,bool)
        valid[29] = False
        self.assertEqual(select(x,valid).tolist(),[1,13,31])

    def test_closed(self):
        v = np.ones((2,400,5))
        f = np.ones((2,400,3))
        f[1,374,0] = 16.
        before = features(v,f)
        self.assertEqual(before[1][74,3],4)
        self.assertEqual(before[1][74,5],.8)
        f[:,375:] = 27
        v[:,375:] = 500
        for a,b in zip(before,features(v,f)):
            np.testing.assert_array_equal(a[:75],b[:75])

    def test_direction(self):
        p = np.array([[0,-1],[-1,2],[3,1],[-1,-2]])
        self.assertEqual(decisions(p).tolist(),[0,-1,1,0])
