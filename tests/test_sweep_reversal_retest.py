import unittest
from decimal import Decimal as D

from research.sweep_reversal_15m import BAR, Setup
from research.sweep_reversal_retest import retests


def bar(opened, high, low, close):
    return (opened, D(close), D(high), D(low), D(close))


class ReversalRetestTest(unittest.TestCase):
    def test_retest_emits_at_candle_close_and_is_mirrored(self):
        cases = [
            (1, '95', bar(BAR, '102', '99', '101'), '98.9'),
            (-1, '105', bar(BAR, '101', '98', '99'), '101.1'),
        ]
        for side, old_stop, candle, stop in cases:
            with self.subTest(side=side):
                breakout = [(BAR, Setup(side, 0, D('100'), D(old_stop)))]
                self.assertEqual(list(retests([], breakout)), [])
                observed, = retests([candle], breakout)
                self.assertEqual(observed, (2 * BAR, Setup(side, BAR, D('100'), D(stop))))

    def test_failed_retest_cannot_be_rescued_by_later_touch(self):
        breakout = [(BAR, Setup(1, 0, D('100'), D('95')))]
        later = bar(2 * BAR, '105', '99', '102')
        for failed in (bar(BAR, '103', '99', '100'), bar(BAR, '103', '95', '102')):
            self.assertEqual(list(retests([failed, later], breakout)), [])

    def test_no_retest_after_four_closed_bars(self):
        breakout = [(BAR, Setup(1, 0, D('100'), D('95')))]
        candles = [bar(i * BAR, '105', '101', '104') for i in range(1, 5)]
        candles.append(bar(5 * BAR, '105', '99', '104'))
        self.assertEqual(list(retests(candles, breakout)), [])
