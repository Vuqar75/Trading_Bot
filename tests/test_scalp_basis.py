import unittest

import numpy as np

from research.eth_micro_scalp import SEC
from research.scalp_basis import aligned_top, deviations, entry_mask


class BasisScalpTest(unittest.TestCase):
    def test_baseline_uses_only_previous_samples_and_requires_coverage(self):
        data = np.array([3.0] * 120 + [1000.0, 1000.0])
        centre, dev = deviations(data)
        self.assertTrue(np.isnan(centre[119]))
        self.assertEqual(centre[120], 3.0)
        self.assertEqual(dev[120], 997.0)
        changed = data.copy()
        changed[-1] = -90
        np.testing.assert_array_equal(deviations(changed)[0], centre)

    def test_trigger_requires_two_adjacent_points_with_same_sign(self):
        matched, side = entry_mask(np.array([30., -24., np.nan, -23., -20., 21., 22.]))
        self.assertEqual(np.flatnonzero(matched).tolist(), [4,6])
        self.assertEqual(side[matched].tolist(), [-1,1])

    def test_quote_lookup_uses_last_observed_update_and_blocks_stale(self):
        times = np.array([0, SEC, 2*SEC])
        book = times, np.array([1,2,30]), np.ones(3), np.ones(3), np.ones(3)
        valid, rows = aligned_top(book, np.array([SEC+400_000, 2*SEC-1]))
        self.assertEqual(valid.tolist(), [True,False])
        self.assertEqual(rows[1].tolist(), [2,2])

    def test_altcoin_delay_requires_btc_impulse_and_symmetric_partial_follow(self):
        from research.scalp_btc_alt import trigger

        ok, direction = trigger(np.array([12, -14, 11, 13, -18]), np.array([6, -7, 3, -1, -12]))
        self.assertEqual(ok.tolist(), [True, True, False, False, False])
        self.assertEqual(direction[ok].tolist(), [1,-1])
