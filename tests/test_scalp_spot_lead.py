import unittest

import numpy as np

from research.eth_micro_scalp import SEC, Execution, simulate
from research.scalp_spot_lead import features_for_grid, predict_actions


class SpotLeadTest(unittest.TestCase):
    def test_freshness_and_features_ignore_future_arrivals(self):
        time = np.arange(80, dtype=np.int64)*SEC
        bid = 2000 + np.arange(80, dtype=float)
        q = time, bid, bid+.01, np.ones(80), np.ones(80)
        keep, a = features_for_grid(q, q, np.array([61*SEC]))
        reduced = tuple(x[:62] for x in q)
        keep2, b = features_for_grid(reduced, reduced, np.array([61*SEC]))
        self.assertTrue(keep[0] and keep2[0])
        for section_a, section_b in zip(a, b, strict=True):
            for first, second in zip(section_a, section_b, strict=True):
                np.testing.assert_array_equal(first, second)

    def test_margin_limits_and_price_step_apply_to_each_asset(self):
        t = np.arange(100, 175, dtype=np.int64)*SEC
        price, size = np.full(len(t), 250.), np.ones(len(t))
        q = t, price-.01, price+.01, size, size
        amounts = []
        for leverage in (1,2):
            rules = Execution(tick=.01, step=.01, minimum=5, hold=60*SEC, collateral=60, leverage=leverage)
            r, = simulate(q, [(101*SEC, 1)], 1, 500_000, .00005, rules=rules)['fills']
            notional = r['qty']*r['entry']
            self.assertLessEqual(notional*(1/leverage+.0026), 60)
            self.assertLessEqual(notional, 100)
            self.assertEqual(r['reason'], 'TIME')
            amounts.append(notional)
        self.assertGreater(amounts[1], amounts[0])

    def test_ai_selects_both_sides_and_waits_without_positive_prediction(self):
        class Model:
            def predict(self, features):
                return np.array([2,-1,-2,3,0,-6])
        got = predict_actions(Model(), [(x,1,[4]) for x in range(3)])
        self.assertEqual([r['direction'] for r in got], [1,-1,0])

    def test_maker_cannot_fill_on_touch_or_wrong_side(self):
        from research.scalp_eth_maker import crossed

        tape = (np.array([1,2,3,4,5]), np.array([1999,2000,1999,1999,1999]),
                np.array([1,1,1,.01,1]), np.array([True,True,False,True,True]))
        self.assertEqual(crossed(tape, 1, 6, 1, 2000, .1), 5)
        self.assertIsNone(crossed(tape, 1, 4, 1, 2000, .1))
