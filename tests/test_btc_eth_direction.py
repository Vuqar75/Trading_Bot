import unittest
from decimal import Decimal as D

from research.btc_eth_direction import Market, classify, pair, policy_results
from research.btc_eth_direction_protected import plan_for_direction
from research.sweep_reversal_15m import MINUTE, Setup


class MatchedDirectionTest(unittest.TestCase):
    def test_mirrored_price_move_and_realized_costs_use_same_window(self):
        rows = [(i * MINUTE, D(2000 + i), D(2000 + i), D(2000 + i), D(2000 + i)) for i in range(250)]
        outcomes = pair(rows, [], 0, 250 * MINUTE, Market('ETHUSDT', D('.01'), D(20)), True)
        long, short = outcomes['LONG'], outcomes['SHORT']
        self.assertEqual(long['opened_ms'], short['opened_ms'])
        self.assertEqual(long['closed_ms'], short['closed_ms'])
        self.assertEqual(long['quantity'], short['quantity'])
        self.assertEqual(long['raw_gross'], -short['raw_gross'])
        for trade in (long, short):
            self.assertGreater(trade['impact'], 0)
            self.assertEqual(trade['net'], trade['raw_gross'] - trade['impact'] - trade['fees'] + trade['funding'])

    def test_wait_and_overlapping_positions(self):
        fill = {'opened_ms': 10, 'closed_ms': 20, 'raw_gross': D(1), 'raw_bps': D(100),
                'net': D('.8'), 'fees': D('.15'), 'impact': D('.05'), 'funding': D(0)}
        events = [{'time': 'one', 'stress': {'LONG': fill}}, {'time': 'two', 'stress': {'LONG': fill}}]
        self.assertEqual(policy_results(events, 'stress', [0, 0])['net'], 0)
        picked = policy_results(events, 'stress', [1, 1])
        self.assertEqual((picked['paired_count'], picked['closed'], picked['net']), (2, 1, D('.8')))

    def test_signed_expected_return_routes_both_ways(self):
        self.assertEqual([classify(x, 1) for x in (-20.1, -20, 20, 20.1)], [-1, 0, 0, 1])
        self.assertEqual([classify(x, -1) for x in (-21, 0, 21)], [1, 0, -1])

    def test_inverse_direction_reflects_stop_around_known_close(self):
        setup = Setup(1, 0, D('2000.02'), D('1997.01'))
        self.assertEqual(plan_for_direction(setup, 1, D('2000.03')), setup)
        inverse = plan_for_direction(setup, -1, D('2000.03'))
        self.assertEqual((inverse.side, inverse.stop), (-1, D('2003.05')))

    def test_exported_tree_prediction_checks_shape_and_uses_threshold(self):
        from research.eth_direction_candidate import predict
        model = {'feature_count': 1, 'baseline': 5.0, 'trees': [[[0, 3.0, 1, 2], 2.0, -2.0]]}
        self.assertEqual(predict(model, [3.0]), 7.0)
        self.assertEqual(predict(model, [3.001]), 3.0)
        with self.assertRaises(ValueError):
            predict(model, [float('nan')])
