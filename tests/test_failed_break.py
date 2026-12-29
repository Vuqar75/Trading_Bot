from types import SimpleNamespace
import unittest

import numpy as np
import pandas as pd

from research.failed_break import signal,replay,net
from research.break_tape import resolve


class TestBreak(unittest.TestCase):
    def test_divergence(self):
        a = np.tile([2000.,2010,1990,2000,10,5],(35,1))
        b = a.copy()
        a[-1,1] = 2015
        self.assertEqual(signal(a,b)[:3],(-1,2010,1990))
        self.assertIsNone(signal(a,a))
        a[-1,1:3] = [2010,1985]
        self.assertEqual(signal(a,b)[:3],(1,1990,2010))

    def test_strict_and_stop_first(self):
        a = np.tile([2001.,2011,2000],(13,1))
        self.assertEqual(replay(a,1,2000,2010)[0],'EXPIRED')
        a[1,2]=1999
        self.assertEqual(replay(a,1,2000,2010),('TP',1,2010))
        a[1,2]=1980
        self.assertEqual(replay(a,1,2000,2010)[0],'SL')

    def test_slippage(self):
        for s in (1,-1):
            self.assertLess(net(s,2000,2000,2),net(s,2000,2000,1))
            self.assertLess(net(s,2000,2000,1),0)

    def test_tape(self):
        q = pd.DataFrame(dict(agg_trade_id=range(6),price=[2001,1999,1999,1999,2012,2001],
                              quantity=[1,1,.01,1,1,1],transact_time=[1,60001,61000,62000,63000,720001],
                              is_buyer_maker=[True]*6))
        row = SimpleNamespace(side=1,entry=2000,open1=2001,tp=2010)
        a = resolve(q,row,0)
        self.assertEqual((a['result'],a['entry_id']),('TP',3))
        self.assertEqual(resolve(q.drop(2),row,0)['result'],'UNKNOWN')
        q.loc[3,'is_buyer_maker']=False
        self.assertEqual(resolve(q,row,0)['result'],'EXPIRED')
