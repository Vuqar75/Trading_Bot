import unittest
import numpy as np
from research.pivot_plans import scan, simulate, account


class Pivot(unittest.TestCase):
    def setUp(self):
        b=np.tile([100.,100.2,99.8,100.,0.],(180,1))
        b[150,2]=98
        b[153,1]=101
        b[156,2]=98.1
        b[158,:4]=[100,102,99.9,101.5]
        self.v=np.repeat(b,5,axis=0)
        self.p=list(scan(self.v,1,5,1))[0]

    def test_mirror(self):
        v=self.v.copy()
        v[:,:4]=200-self.v[:,[0,2,1,3]]
        short=list(scan(v,1,5,-1))[0]
        for k in ('entry','stop','target'):
            self.assertEqual(self.p[k]+short[k],20000)
        self.assertEqual(self.p['entry'],10100)
        self.assertEqual(self.p['target'],10390)

    def test_confirmation(self):
        t=self.p['t']
        self.assertEqual(t,795)
        self.assertEqual(list(scan(self.v[:t-1],1,5,1)),[])
        self.assertEqual(list(scan(self.v[:t],1,5,1)),[self.p])
        self.v[t:,:4]=250
        self.assertEqual(list(scan(self.v,1,5,1))[0],self.p)

    def test_early_break(self):
        self.v[157*5:158*5,:4]=[100,102,99,101.7]
        self.assertEqual(list(scan(self.v,1,5,1)),[])

    def test_touch_and_expiry(self):
        self.v[796:,:4]=[102,103,101,102]
        self.v[811,2]=100
        self.assertEqual(simulate(self.p,self.v,1)['reason'],'expired')
        self.v[810,2]=100
        self.assertEqual(simulate(self.p,self.v,1)['fill'],810)

    def test_no_tp_on_entry_and_first_stop(self):
        self.v[796,:4]=[102,105,100,102]
        self.assertEqual(simulate(self.p,self.v,1)['reason'],'TIME')
        self.v[796,2]=90
        self.assertEqual(simulate(self.p,self.v,1)['reason'],'SL')

    def test_gap_and_balance(self):
        self.v[796,:4]=[102,103,100,102]
        self.v[797,:4]=90
        r=simulate(self.p,self.v,2)
        self.assertLess(r['exit'],90)
        self.assertAlmostEqual(r['net'],r['gross']-r['impact']-r['fees']+r['funding'])

    def test_one_position(self):
        self.v[796,:4]=[102,103,100,102]
        r=account([self.p,self.p],[None,self.v],{0:(.5,1),1:(.5,2)},True,1)
        self.assertEqual([i['index'] for i in r['ledger']],[1])

    def test_variants(self):
        from research.pivot_choice import change
        for side in (1,-1):
            p=self.p.copy()
            if side<0:
                p.update(side=-1,**{k:20000-p[k] for k in ('entry','stop','target')})
            deep,near=change(p,'deep'),change(p,'near')
            self.assertEqual(deep['stop'],p['stop'])
            self.assertEqual(near['entry'],p['entry'])
            self.assertTrue(side*(p['entry']-deep['entry'])>0)
            self.assertTrue(side*(near['stop']-p['stop'])>0)
            for v in (deep,near):
                self.assertEqual(v['target'],p['target'])
                self.assertLess(v['risk_bp'],p['risk_bp'])
