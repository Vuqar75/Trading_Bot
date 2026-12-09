import unittest

import numpy as np

from research.eth_micro_scalp import SEC
from research.scalp_spread_capture import next_cross,replay


class SpreadCaptureTest(unittest.TestCase):
    def test_strict_maker_fill_ignores_limit_touch_and_wrong_aggressor(self):
        tape=(np.array([1,2,3]),np.array([99.,98.,98.]),np.ones(3),np.array([True,False,True]))
        self.assertEqual(next_cross(tape,0,4,1,99),(3,1.))

    def test_two_passive_fills_and_uncertain_small_amount(self):
        times=600*SEC+np.arange(430)*250000
        bid=np.full(len(times),99.95); ask=np.full(len(times),100.05)
        q=(times,bid,ask,np.ones(len(times))*5,np.ones(len(times))*5)
        m=(np.array([602,604])*SEC,np.array([99.90,100.10]),np.ones(2),np.array([True,False]))
        r,=replay(q,m,[600*SEC],.01,.01,2,500000,250000,.00005)['fills']
        self.assertEqual(r['reason'],'MAKER_PAIR')
        self.assertGreater(r['net'],0)
        self.assertAlmostEqual(r['net'],r['gross']-r['fee'])
        m[2][0]=.01
        uncertain,=replay(q,m,[600*SEC],.01,.01,2,500000,250000,.00005)['fills']
        self.assertEqual(uncertain['reason'],'uncertain_first_passive_fill')
        self.assertNotIn('net',uncertain)
