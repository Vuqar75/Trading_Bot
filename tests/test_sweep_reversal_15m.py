import unittest
from decimal import Decimal as D

from research.sweep_reversal_15m import BAR, MINUTE, Setup, adverse, play, signals


class SweepReversalTest(unittest.TestCase):
    def test_both_directions_require_a_later_closed_bar(self):
        for side in (1, -1):
            with self.subTest(side=side):
                bars = []
                for i in range(643):
                    o = D(65000 - i * 10 * side)
                    h, l, c = o + 4, o - 4, o
                    if i >= 640:
                        o = D(65000 - 639 * 10 * side)
                        if i == 640:
                            h, l, c = (o+3, o-10, o) if side == 1 else (o+10, o-3, o)
                        else:
                            h, l, c = (o+16, o-1, o+14) if side == 1 else (o+1, o-16, o-14)
                    bars.extend((i * BAR + j * MINUTE, o, h, l, c) for j in range(15))
                self.assertEqual([(t, setup.side) for t, setup in signals(bars)], [(642 * BAR, side)])
                self.assertEqual(list(signals(bars[:641*15])), [])

    def test_stop_wins_if_both_levels_are_touched(self):
        minutes = [(i*MINUTE, D(42000), D(42000), D(42000), D(42000)) for i in range(260)]
        minutes[2] = (2*MINUTE, D(42000), D(45000), D(41000), D(42000))
        result = play(minutes, [], [(MINUTE, Setup(1, 0, D(41999), D(41500)))],
                      0, 260*MINUTE, False)
        trade, = result['journal']
        self.assertEqual(trade['reason'], 'SL')
        self.assertEqual(trade['qty'], D('.002'))
        self.assertEqual(trade['gross'] - trade['fees'] + trade['funding'], result['net'])

    def test_market_price_rounds_toward_worse_fill(self):
        self.assertEqual(adverse(D('42001.23'), 1, D(0)), D('42001.3'))
        self.assertEqual(adverse(D('42001.23'), -1, D(0)), D('42001.2'))
