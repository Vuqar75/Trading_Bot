import unittest

import numpy as np

from research.eth_micro_scalp import Execution, SEC
from research.liquidation_scalp import trigger, windows
from research.scalp_eth_maker import simulate_maker


class LiquidationScalpTest(unittest.TestCase):
    def test_use_only_arrived_liquidations_and_change_of_flow(self):
        tape = (np.array([2, 10, 16, 21])*SEC,
                np.array([100., 200., 50., 99999.]), np.array([1, 1, -1, 1]))
        total, recent, signed, count = windows(tape, np.array([20])*SEC)
        self.assertEqual((total[0], recent[0], signed[0], count[0]), (250.,50.,150.,2))

    def test_direction_is_symmetric_and_rejects_accelerating_liquidations(self):
        selected, direction = trigger(np.array([100,100,100,100]), np.array([20,20,50,20]),
                                      np.array([90,-90,90,50]), np.array([2,2,2,2]),
                                      np.array([11,-11,13,25]), 90)
        self.assertEqual(selected.tolist(), [True,True,False,False])
        self.assertEqual(direction[selected].tolist(), [1,-1])

    def maker_fill(self, trades):
        origin = 3600*SEC
        times = origin+np.arange(130)*SEC
        bids = np.full(len(times), 100.)
        asks = bids+.01
        size = np.full(len(times), 5.)
        stamps, prices, volumes, buyer_maker = map(np.array, zip(*trades))
        tape = (origin+stamps*SEC, prices, volumes, buyer_maker)
        fill = simulate_maker((times, bids, asks, size, size), tape, [(origin+SEC, 1)],
                              1, SEC, SEC, 0., Execution(), strict_first=True,
                              target_pct=.004)['fills'][0]
        for key in ('entry_us', 'exit_us'):
            if key in fill:
                fill[key] -= origin
        return fill

    def test_first_partial_entry_not_replaced_by_later_full_cross(self):
        fill = self.maker_fill([(3, 99.99, .1, True), (4, 99.98, 4., True)])
        self.assertEqual(fill['status'], 'unknown_entry')
        self.assertEqual(fill['entry_us'], 3*SEC)

    def test_target_requires_strict_passage_of_full_40bp_limit(self):
        fill = self.maker_fill([(3, 99.99, 2., True), (7, 100.40, 4., False),
                                (8, 100.41, 4., False)])
        self.assertEqual((fill['reason'], fill['exit_us']), ('TP', 9*SEC))
        self.assertAlmostEqual(fill['exit'], 100.40)

    def test_target_cross_during_cancel_race_is_unknown(self):
        fill = self.maker_fill([(3, 99.99, 2., True), (123, 100.41, 4., False)])
        self.assertEqual(fill['status'], 'unknown_exit')
        self.assertEqual(fill['detail'], 'target_cancel_race')
