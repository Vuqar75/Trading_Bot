import unittest

import numpy as np

from research.cross_venue_scalp import QUARTER, SEC, paired_edges, replay, scan


class CrossVenueScalpTest(unittest.TestCase):
    def books(self):
        grid = 600*SEC + np.arange(600)*QUARTER
        def book(mid):
            return {'timestamp':grid.copy(),'valid':np.ones(len(grid),dtype=bool),
                    'bid_price':mid-.01,'ask_price':mid+.01,
                    'bid_amount':np.ones(len(grid))*10,'ask_amount':np.ones(len(grid))*10}
        mid = np.full(len(grid),100.)
        return grid,book(mid),book(mid.copy())

    def test_pair_books_do_not_compare_asynchronous_quotes(self):
        _, a, b = self.books()
        b['timestamp'][2] -= QUARTER+1
        mask, x, y = paired_edges(a,b)
        self.assertFalse(mask[2])
        self.assertTrue(np.isnan(x[2]) and np.isnan(y[2]))

    def test_latency_rejects_expired_edge(self):
        grid,a,b=self.books()
        b['bid_price'][:2]+=1
        b['ask_price'][:2]+=1
        result = replay(grid,a,b,scan(a,b)[1],.01,.01,5,1,500000,.00005)
        self.assertEqual(result['skips'],{'edge_disappeared_before_execution':1})
        self.assertEqual(result['fills'],[])

    def test_both_legs_and_fees_are_accounted(self):
        grid,a,b=self.books()
        b['bid_price'][:9]+=1
        b['ask_price'][:9]+=1
        trade,=replay(grid,a,b,scan(a,b)[1],.01,.01,5,2,500000,.00005)['fills']
        self.assertEqual((trade['long_venue'],trade['reason']),('binance-futures','TP'))
        self.assertAlmostEqual(trade['net'],trade['gross']-trade['fee'])
        self.assertGreater(trade['net'],0)
        self.assertLessEqual(trade['qty']*max(trade['long_in'],trade['short_in']),100)
