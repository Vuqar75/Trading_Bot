import unittest
import numpy as np
from research.shape_library import levels, scan, rr


class Shapes(unittest.TestCase):
    def setUp(self):
        self.x=np.full(60,1000.)
        self.lo=self.x-10
        self.hi=self.x+10
        self.atr=np.full(60,20.)

    def found(self,kind):
        return [p[1] for p in levels(self.lo,self.hi,self.x,self.atr) if p[0]==kind]

    def test_triangle(self):
        for i in range(3):
            self.lo[24+4*i:28+4*i]=970+10*i
            self.hi[24+4*i:28+4*i]=1030-10*i
        self.x[36]=1015
        self.assertIn(36,self.found('triangle'))
        self.hi[30]=1040
        self.assertNotIn(36,self.found('triangle'))

    def test_flag(self):
        self.x[29]=1100
        self.lo[30:36]=1060
        self.hi[30:36]=1105
        self.x[30:36]=np.linspace(1100,1070,6)
        self.x[36]=1110
        self.assertIn(36,self.found('flag'))
        self.lo[33]=1010
        self.assertNotIn(36,self.found('flag'))

    def test_shoulders(self):
        self.lo[[20,26,32]]=[970,920,972]
        self.hi[[23,29]]=1020
        self.x[34]=1025
        self.assertEqual(self.found('shoulders'),[34])
        self.x[33]=1030
        self.assertFalse(self.found('shoulders'))

    def test_mirror_prefix(self):
        rng=np.random.default_rng(7)
        c=100+np.cumsum(rng.normal(0,.25,4000))
        v=np.column_stack([c,c+.15,c-.15,c,np.zeros(len(c))])
        w=v.copy()
        w[:,:4]=200-v[:,[0,2,1,3]]
        def points(a,d):
            return {(p['kind'],p['t'],p['entry']) for p in scan(a,1,5,d)}
        full=points(v,1)
        self.assertTrue(full)
        self.assertEqual(points(v[:2800],1),{p for p in full if p[1]<=2800})
        mirrored=points(w,-1)
        self.assertTrue(any((kind,t,20000-entry) in mirrored for kind,t,entry in full))

    def test_stress_filter(self):
        self.assertLess(rr(1,10000,9900,10150),1.5)
        self.assertGreater(rr(-1,10000,10100,9700),1.5)
        self.assertEqual(rr(1,10000,10100,10200),0)

    def test_scanner_csv(self):
        import json
        import pandas as pd
        from research.shape_scan import read_csv, inspect, ROOT
        t=pd.Timestamp('2024-02-14T12:00Z')
        bars=read_csv(ROOT/'sample.csv',t)
        result=inspect(bars,0,t,json.loads((ROOT/'shape_models.json').read_text()))
        self.assertFalse(result['orders_enabled'])
        self.assertEqual(result['status'],'CANDIDATE')
        self.assertEqual(result['plans'][0]['pattern'],'flag')
        with self.assertRaises(ValueError):
            read_csv(ROOT/'sample.csv',t+pd.Timedelta(minutes=5))
