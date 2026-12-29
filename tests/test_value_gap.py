import unittest
from research.value_gap import summarize


class TestMissed(unittest.TestCase):
    def test_only_positive_misses(self):
        r = summarize([1,-2],[-5,3,2])
        self.assertEqual(r['top5_sum'],5)
        self.assertEqual(r['delta'],-1)
        self.assertEqual(r['delta_ex_top5'],4)

    def test_five_only(self):
        r = summarize([2],[1,2,3,4,5,6])
        self.assertEqual(r['delta_ex_top5'],1)
