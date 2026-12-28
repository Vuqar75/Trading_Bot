import unittest
import numpy as np
import pandas as pd
from research.volatility_control import volatility,thresholds,paired
from research.move_attribution import split_path


class Controls(unittest.TestCase):
    def test_last_sixty_closes_only(self):
        c=np.exp(np.arange(150)*.001)
        result=volatility(c,np.array([100]))
        self.assertAlmostEqual(result[0],np.sqrt(60)*.001)
        c[100:]*=5
        np.testing.assert_allclose(result,volatility(c,np.array([100])))

    def test_threshold(self):
        years=np.array([2023,2024,2024,2025])
        self.assertAlmostEqual(thresholds(np.array([500.,1.,2.,700.]),years),1.9)

    def test_paired(self):
        dates=pd.date_range('2025-01-01',periods=2000,freq='h',tz='UTC')
        m=np.arange(len(dates))%4==1
        self.assertEqual(paired(dates,~m,m,m)['interval_pp'],[0,0])

    def test_only_open_on_deadline(self):
        v=np.tile([100.,100.,100.,100.,0.],(61,1))
        v[1,1]=100.4
        v[60,4]=.02
        r=split_path(v,0,1)
        self.assertEqual(r['side'],1)
        self.assertAlmostEqual(r['sl_effect_bp'],0.)
        v[60,1:4]=[110,90,95]
        self.assertEqual(r,split_path(v,0,1))

    def test_gap_short(self):
        v=np.tile([100.,100.,100.,100.,0.],(61,1))
        v[1,:4]=99
        v[2,:4]=102
        r=split_path(v,0,1)
        self.assertEqual(r['side'],-1)
        self.assertTrue(r['sl'])
        self.assertLess(r['sl_effect_bp'],0)

    def test_both_levels(self):
        v=np.tile([100.,100.,100.,100.,0.],(61,1))
        v[1,:4]=[100,102,98,100]
        r=split_path(v,0,1)
        self.assertTrue(r['early_stop'] and r['ambiguous'])
