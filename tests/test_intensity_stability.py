import unittest
import numpy as np
import pandas as pd
from research.intensity_stability import matched


class Monthly(unittest.TestCase):
    def test_matching(self):
        dates = pd.to_datetime(['2025-01-01','2025-01-02','2025-02-01','2025-02-02'])
        r = matched(np.array([-10,10,5,5]),dates,np.array([1,1,1,0],bool))
        self.assertEqual(r,dict(median=5,fraction_ge=1))

    def test_uniform(self):
        dates = pd.date_range('2024-01-01',periods=2)
        r = matched(np.array([-1,1]),dates,np.array([0,1],bool))
        self.assertAlmostEqual(r['fraction_ge'],.5,delta=.03)
