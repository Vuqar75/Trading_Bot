import unittest
import numpy as np
from research.outside_eth import fill, panel_features, limit


class TestTransfer(unittest.TestCase):
    def setUp(self):
        self.v = np.tile([2000.,2000.,2000.,2000.,0.],(80,1))

    def test_geometry(self):
        for d in (1,-1):
            price = limit(self.v,'ETHUSDT',0,d)/100
            self.assertEqual(price,2000-2*d)
            j = 2 if d==1 else 1
            self.v[1,j] = price
            self.assertIsNone(fill(self.v,'ETHUSDT',0,d,1,1000,passive=True))
            self.v[1,j] -= d*.01
            self.assertEqual(fill(self.v,'ETHUSDT',0,d,1,1000,passive=True)['reason'],'TIME')
            self.v[1,j] -= d*30
            self.assertEqual(fill(self.v,'ETHUSDT',0,d,1,1000,passive=True)['reason'],'SL')

    def test_btc_size(self):
        v = self.v.copy()
        v[:,:4] = 101000
        self.assertIsNone(fill(v,'BTCUSDT',0,1,1,1000,True))

    def test_gap(self):
        self.v[2,0] = 1900
        r = fill(self.v,'ETHUSDT',0,1,1,1000)
        self.assertEqual(r['reason'],'SL')
        self.assertLess(r['gross'],-4)

    def test_minute_funding(self):
        self.v[:,:4] = 60000
        self.v[1,4] = 100
        self.v[2,4] = 5
        r = fill(self.v,'BTCUSDT',0,-1,1,1000,True)
        self.assertAlmostEqual(r['funding'],.005)

    def test_closed(self):
        v = np.ones((40,7))
        a = panel_features(v)
        v[30:] = 10
        np.testing.assert_equal(a[:30],panel_features(v)[:30])

    def test_delayed_does_not_capture_old_price(self):
        self.v[1,:4] = 1900
        r = fill(self.v,'ETHUSDT',0,1,1,1000,delayed=True)
        self.assertEqual(r['gross'],0)
        self.assertLess(r['net'],0)
        self.v[2,2] = 1850
        self.assertEqual(fill(self.v,'ETHUSDT',0,1,1,1000,delayed=True)['reason'],'SL')

    def test_mixed_route(self):
        from research.outside_eth import ledger
        import pandas as pd
        grid = pd.date_range('2025-01-01',periods=80,freq='15min')
        signals = {0:(1,'ETHUSDT',1),4:(1,'ETHUSDT',1)}
        r = ledger(grid,{'ETHUSDT':self.v},signals,1,False,{4})
        self.assertEqual(r['n'],1)
        self.assertEqual(r['missed'],1)
