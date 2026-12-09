import unittest

import numpy as np

from research.eth_micro_scalp import SEC, next_quote, simulate


class EthScalpTest(unittest.TestCase):
    def quotes(self, gap=False):
        receipts = np.arange(100, 226, dtype=np.int64) * SEC
        if gap:
            receipts = receipts[(receipts <= 110*SEC) | (receipts >= 114*SEC)]
        bids = np.full(len(receipts), 1999.99)
        asks = np.full(len(receipts), 2000.01)
        sizes = np.ones(len(receipts))
        return receipts, bids, asks, sizes, sizes

    def test_late_quote_is_not_used_for_entry_or_exit(self):
        self.assertIsNone(next_quote(np.array([12*SEC]), 10*SEC))
        self.assertEqual(next_quote(np.array([11*SEC]), 10*SEC), 0)

    def test_two_minute_time_exit_pays_spread_and_both_fees(self):
        for orientation in (-1, 1):
            row, = simulate(self.quotes(), [(101*SEC, 1)], orientation, 500000, .00005)['fills']
            self.assertEqual(row['reason'], 'TIME')
            self.assertEqual((row['entry_us'], row['exit_us']), (102*SEC, 223*SEC))
            self.assertEqual(row['mid_gross'], 0)
            self.assertLess(row['net'], 0)
            self.assertAlmostEqual(row['net'], -row['spread_and_impact']-row['fee'])

    def test_missing_book_interval_keeps_outcome_unknown(self):
        row, = simulate(self.quotes(gap=True), [(101*SEC, 1)], -1, 500000, .00005)['fills']
        self.assertEqual(row['status'], 'unknown_exit')
        self.assertNotIn('net', row)
