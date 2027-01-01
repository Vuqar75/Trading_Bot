import json
import unittest
import numpy as np
import pandas as pd
from research.depth_pulse import depth_features,trade,predict,ROOT


class Pulse(unittest.TestCase):
    def test_cutoff(self):
        t=pd.Timestamp('2025-01-01 12:00',tz='UTC')
        idx=t-pd.to_timedelta([125,5,4],unit='s')
        b=pd.DataFrame([[10,10,20,20],[30,10,50,50],[5,50,70,70]],index=idx)
        x,now,old=depth_features(b,t)
        self.assertEqual(now,idx[1])
        self.assertEqual(old,idx[0])
        self.assertEqual(x[0],.5)
        self.assertIsNone(depth_features(b.drop(idx[1]),t))

    def test_exit(self):
        path=np.tile([2000.,2040.,1960.],(11,1))
        for s in [1,-1]:
            self.assertEqual(trade(path,s,1)[0],'SL')
            flat=np.full((11,3),2000.)
            self.assertLess(trade(flat,s,2)[1],trade(flat,s,1)[1])
            self.assertEqual(trade(flat,s,1)[0],'TIME')
            self.assertEqual(trade(flat*4,s,1)[0],'BLOCK')

    def test_future(self):
        x=np.arange(16).reshape(8,2)
        y=np.arange(8)
        mask=y<5
        p=predict(x,y,mask)
        y[~mask]=10000
        np.testing.assert_allclose(p,predict(x,y,mask))

    def test_log(self):
        f=pd.read_csv(ROOT/'depth_pulse_test.csv',parse_dates=['time','now','old'])
        result=json.loads((ROOT/'depth_pulse.json').read_text())
        for col,delay in [('now',5),('old',125)]:
            self.assertTrue((f.time-f[col]).dt.total_seconds().between(delay,delay+60).all())
        self.assertGreaterEqual(f.time.diff().min(),pd.Timedelta(minutes=15))
        for key in ['depth','price_flow','simple','wait']:
            for mode in ['base','stress']:
                self.assertAlmostEqual(f[key+'_'+mode+'_net'].sum(),result[key][mode]['net'])
