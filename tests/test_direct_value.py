import unittest
from research.direct_value import best


class TestSelection(unittest.TestCase):
    def test_replacement(self):
        keys = [(1,'A',1),(1,'B',-1),(2,'C',1),(3,'D',-1)]
        orders,limits = best(keys,[[0,2],[3,0],[0,-1],[1,1]])
        self.assertEqual(orders,{1:(3,'B',-1),3:(1,'D',-1)})
        self.assertEqual(limits,{3})

    def test_future_candidates(self):
        keys = [(1,'A',1),(1,'A',-1),(2,'C',-1)]
        pred = [[2,1],[1,3],[55,42]]
        a,l = best(keys,pred)
        b,m = best(keys[:2],pred[:2])
        self.assertEqual(a[1],b[1])
        self.assertEqual(l,m)
