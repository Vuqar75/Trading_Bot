import unittest
from decimal import Decimal as D

from research.ai_reversal_admission import features
from research.sweep_reversal_15m import BAR, Setup


class AiReversalFeaturesTest(unittest.TestCase):
    def test_open_and_future_candles_do_not_change_admission_features(self):
        bars = [(i * BAR, D(100), D(102), D(99), D(101)) for i in range(102)]
        stamp = 100 * BAR
        setup = Setup(1, stamp - 2 * BAR, D(100), D(98))
        expected = features(bars[:100], stamp, setup)
        bars[100:] = [(i * BAR, D(1000), D(1100), D(999), D(1020)) for i in range(100, 102)]
        self.assertEqual(features(bars, stamp, setup), expected)
        self.assertEqual(expected[6:], [2, 1])

    def test_direction_controls_stop_distance_and_breakout(self):
        for side, trigger, stop in ((1, '99', '95'), (-1, '101', '105')):
            with self.subTest(side=side):
                bars = [(i * BAR, D(100), D(102), D(98), D(100)) for i in range(100)]
                stamp = 100 * BAR
                values = features(bars, stamp, Setup(side, stamp - 3 * BAR, D(trigger), D(stop)))
                self.assertEqual(values[4:], [.05, .25, 3, side])
