import unittest

import numpy as np
import pandas as pd

from research.v2_portfolio import BAR, features, fills, summarize


class PortfolioTests(unittest.TestCase):
    def setUp(self):
        index = pd.date_range('2023-01-01',freq=BAR,periods=256,tz='UTC')
        prices = np.linspace(100,105,len(index))
        self.bars = pd.DataFrame(dict(open=prices,high=prices+.2,low=prices-.2,close=prices,
                                       volume=4.,taker_buy_volume=2.),index=index)

    def test_no_unclosed_candle(self):
        slot = self.bars.index[128]
        earlier = features(self.bars).loc[slot]
        self.assertFalse(earlier.isna().any())
        self.bars.loc[slot:,'close'] *= 1.5
        pd.testing.assert_series_equal(earlier,features(self.bars).loc[slot])

    def test_both_sides_stop_before_target_and_delay(self):
        self.bars.loc[:,['open','close','high','low']] = 100.
        self.bars.iloc[128,0] = 200
        self.bars.loc[self.bars.index[129],['high','low']] = [110,90]
        for side in (1,-1):
            trade = fills(self.bars,'ETHUSDT',self.bars.index[[128]],np.array([.005]),side,True).iloc[0]
            self.assertEqual(trade.reason,'SL')
            self.assertAlmostEqual(trade.entry,100+.04*side)
            self.assertLessEqual(trade.entry*trade.qty,100)
            self.assertGreaterEqual(trade.net,-2.5)
            self.assertAlmostEqual(trade.net,trade.qty*side*(trade.exit-trade.entry)-trade.fees)

    def test_time_exit_and_no_overlap(self):
        selected = fills(self.bars,'ETHUSDT',self.bars.index[[128,144]],np.array([.1,.1]),1,False)
        self.assertEqual(selected.reason.tolist(),['TIME','TIME'])
        self.assertLessEqual(selected.exit.iloc[0], self.bars.open.iloc[143])
        self.assertEqual(summarize(selected)['count'],2)

    def test_account_enforces_daily_and_total_loss_limits(self):
        from research.v2_portfolio import bounded_account
        rows = pd.DataFrame({'time': pd.date_range('2024-01-01',periods=72,freq='4h',tz='UTC'),
                             'symbol':'ETHUSDT', 'qty':1., 'entry':90., 'unit_risk':2.,
                             'net':-2., 'fees':.1})
        account = bounded_account(rows)
        self.assertEqual(len(account),25)
        self.assertEqual(account.net.sum(),-50.)
        self.assertNotIn(5,account.index)
        self.assertIn(6,account.index)
