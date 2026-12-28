import unittest
import numpy as np
from research.v2_shock_full import events, plan, levels, simulate


class TestShock(unittest.TestCase):
    def setUp(self):
        self.v = np.tile([100.,100.,100.,100.,0.],(90,1))
        self.v[15,:4] = 97
        self.v[16:,:4] = 98
        self.w = self.v.copy()
        self.w[15,:4] = 97.5

    def test_causal_trigger_and_tie(self):
        self.assertEqual(list(events([self.v,self.w])),[(15,0,1)])
        self.assertEqual(list(events([self.w,self.v])),[(15,1,1)])
        self.assertEqual(list(events([self.v,self.v])),[(15,0,1)])
        self.assertEqual(list(events([self.v[:16],self.w[:16]])),[(15,0,1)])
        self.assertEqual(list(events([self.v[:15],self.w[:15]])),[])

    def test_no_future_confirmation(self):
        k,sl = plan(self.v,15,1,.01)
        self.assertEqual(k,18)
        self.assertEqual((k,sl),plan(self.v[:17],15,1,.01))
        self.v[17:,:4] = 2
        self.assertEqual((k,sl),plan(self.v,15,1,.01))

    def test_mirror_and_stop_first(self):
        for s in [1,-1]:
            a,b = levels(98,1,s)
            self.assertEqual((196-a,196-b),levels(98,1,-s))
            self.v[18,1:3] = [105,90]
            r = simulate(self.v,18,97,1,s,.01,20,1,1000)
            self.assertEqual(r['reason'],'SL')
            self.assertAlmostEqual(r['net'],r['qty']*s*(r['exit']-r['entry'])-r['fees'])
            self.assertLessEqual(-r['net'],2.5)

    def test_exit_deadline_only_uses_open(self):
        self.v[19,4] = .02
        r = simulate(self.v,18,97,1,1,.01,20,1,1000)
        self.assertEqual(r['reason'],'TIME')
        self.assertLess(r['funding'],0)
        self.v[48,1:4] = [1000,1,50]
        self.assertEqual(r,simulate(self.v,18,97,1,1,.01,20,1,1000))

    def test_btc_cap(self):
        self.assertEqual(simulate(self.v,18,97,1,1,.01,100,1,1000)['reason'],'size')
        self.assertIn('net',simulate(self.v,18,97,1,1,.01,50,1,1000))

    def test_rally_and_invalidation(self):
        self.v[:,:4] = 200-self.v[:,:4]
        self.assertEqual(list(events([self.v,self.v])),[(15,0,-1)])
        self.assertEqual(plan(self.v,15,-1,.01)[0],18)
        self.v[16,3] = 99
        self.assertIsNone(plan(self.v,15,-1,.01))

    def test_gap_and_ledger(self):
        self.v[19,:4] = 94
        trade = simulate(self.v,18,97,1,1,.01,20,2,1000)
        self.assertLess(trade['exit'],94)
        self.assertEqual(trade['minutes'],1)
        self.assertAlmostEqual(trade['net'],trade['gross']-trade['fees']-trade['execution']+trade['funding'])

    def test_event_cooldown(self):
        self.v[35,:4] = 93
        self.v[75,:4] = 87
        self.assertEqual([i for i,_,_ in events([self.v,self.v])],[15,75])
