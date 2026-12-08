import unittest
from decimal import Decimal as D

from research.ai_bracket_selection import Candidate, choose_leverage, required_margin, select
from research.sweep_reversal_15m import BAR, Setup, adverse


class BracketSelectionTest(unittest.TestCase):
    def test_equal_notional_picks_smallest_leverage_that_fits(self):
        notional = D('84.4096')
        self.assertEqual(choose_leverage(notional, D(1000)), 1)
        self.assertEqual(choose_leverage(notional, D(50)), 2)
        self.assertIsNone(choose_leverage(notional, D(25)))
        self.assertEqual(required_margin(notional, 2), D('42.42426496'))

    def test_admission_is_causal_and_does_not_repeat_the_same_setup(self):
        first = Candidate(BAR, BAR, Setup(1, 0, D(100), D(95), D('1.5')), False)
        retest = Candidate(2 * BAR, BAR, Setup(1, BAR, D(100), D(98)), True)
        self.assertEqual(select([first, retest], [1, 99]), [(first, 1)])
        self.assertEqual(select([first, retest], [0, 99]), [(retest, 99)])
        self.assertEqual(select([first, retest], [-1, 0]), [])

    def test_target_prices_respect_the_tick_size(self):
        self.assertEqual(adverse(D('44786.25'), 1, D(0)), D('44786.3'))
        self.assertEqual(adverse(D('39000.95'), -1, D(0)), D('39000.9'))
