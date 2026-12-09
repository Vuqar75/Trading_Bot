import unittest

import numpy as np

from research.eth_micro_scalp import SEC
from research.liquidation_scalp import trigger, windows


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
