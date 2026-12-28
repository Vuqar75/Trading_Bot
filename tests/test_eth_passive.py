import unittest
import numpy as np
from unittest.mock import patch
from research import eth_passive as m


class Passive(unittest.TestCase):
    def setUp(self):
        data=dict(o=np.full(100,10010),l=np.full(100,10000),h=np.full(100,10020),
                  c=np.full(100,10010),fund=np.zeros(100),vol=np.ones(100),
                  buy=np.full(100,.4),time=np.arange(100)*60000)
        ctx=patch.multiple(m,create=True,**data)
        ctx.start()
        self.addCleanup(ctx.stop)
        m.l[61]=9950

    def test_touch_is_not_fill(self):
        m.l[66]=9999
        self.assertEqual(m.path(61,1,1,True)['reason'],'expired')
        m.l[65]=9999
        self.assertEqual(m.path(61,1,1,True)['start'],65)

    def test_no_same_bar_target(self):
        m.l[63]=9999
        m.h[63]=10500
        r=m.path(61,1,1,True)
        self.assertEqual(r['reason'],'TIME')
        m.l[63]=9800
        self.assertEqual(m.path(61,1,1,True)['reason'],'SL')

    def test_gap_and_cost(self):
        m.o[64]=m.l[64]=9800
        r=m.path(61,1,1,True)
        self.assertEqual(r['end'],64)
        self.assertLess(r['exit'],9800)
        self.assertAlmostEqual(r['net'],r['exit']-r['entry']-r['fees'])

    def test_short(self):
        m.l[61]=10000
        m.h[61]=10080
        m.h[63]=10021
        r=m.path(61,-1,1,True)
        self.assertEqual(r['entry'],10020)
        self.assertEqual(r['start'],63)
        self.assertEqual(r['end'],78)

    def test_feature_causality(self):
        x=m.features(61)
        self.assertEqual(x[:2],[1,.6])
        m.c[62:]=m.h[62:]=20000
        m.buy[62:]=0
        self.assertEqual(m.features(61),x)
