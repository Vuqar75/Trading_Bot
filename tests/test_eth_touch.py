import numpy as np
import pandas as pd
import unittest

from research.eth_touch import (BASE, flow_seconds, forecast, make_day, pnl,
                                second_quotes)


class TestTouch(unittest.TestCase):
    def test_boundary_and_event_lag(self):
        quotes = pd.DataFrame([[1, 99, 5, 101, 5, 24999, 24999],
                               [2, 99, 5, 101, 1, 29998, 29999],
                               [3, 102, 5, 104, 1, 29999, 30000]])
        q = second_quotes([quotes.iloc[:2].copy(), quotes.iloc[2:].copy()], 0)
        tape = pd.DataFrame(dict(agg_trade_id=[1, 2, 3], transact_time=[24999, 25000, 30000],
                                 quantity=[20, 1, 30], is_buyer_maker=[True, False, True]))
        f, gaps = flow_seconds(tape, 0)
        d = make_day(q, f)
        assert not gaps and d.loc[30, 'flow'] == 1
        self.assertAlmostEqual(d.loc[30, 'attack'], np.log(5))
        assert d.loc[30, 'momentum'] == 0 and d.loc[30, 'entry_ask'] == 104
        assert pd.isna(d.loc[30, 'target'])
        tape.agg_trade_id = [1, 3, 4]
        f, gaps = flow_seconds(tape, 0)
        assert gaps == 1 and make_day(q, f).empty


    def test_fill_costs_and_unknown(self):
        d = pd.DataFrame(dict(entry_ask=101., entry_bid=99., exit_ask=101., exit_bid=99.,
                              entry_aq=[1, 1, .01, 1], entry_bq=1, exit_aq=1, exit_bq=[1, 1, 1, 0]))
        side = pd.Series([1, -1, 1, 1])
        net, filled = pnl(d, side, 1)
        assert filled.tolist() == [True, True, False, True]
        assert net.isna().tolist() == [False, False, True, True]
        self.assertAlmostEqual(net.iloc[0], .02*(-2.04-.0005*200.0002))
        self.assertAlmostEqual(net.iloc[1], .02*(-2.04-.0005*199.9998))
        assert (pnl(d, side, 2)[0][:2] < net[:2]).all()


    def test_holdout_labels_unused(self):
        train = pd.DataFrame({k: [1., 2., 3.] for k in BASE + ['target']})
        np.testing.assert_array_equal(forecast(train, train, BASE),
                                      forecast(train, train.assign(target=-99), BASE))
