from decimal import Decimal
import unittest
import json

import numpy as np
import pandas as pd

from research.break_exit import ROOT, evaluate, exit_at, vector


class ExitTests(unittest.TestCase):
    def test_delay_stop_and_gap(self):
        a=np.tile([2010.,2011,2000],(13,1))
        a[1,2]=1999
        self.assertEqual(exit_at(a,1,2000,2030,1,3),(3,'EARLY',2010))
        a[3,0]=1970
        self.assertEqual(exit_at(a,1,2000,2030,1,3),(3,'SL',1970))
        a[2,1:]=2040,1980
        self.assertEqual(exit_at(a,1,2000,2030,1,3)[1],'SL')

    def test_short(self):
        a=np.tile([1990.,1995,1980],(13,1))
        a[1,1]=2001
        a[2,2]=1950
        self.assertEqual(exit_at(a,-1,2000,1970,1,3),(2,'TP',1970))
        self.assertEqual(vector(np.tile([1990.,2001,1980,1988,100,20],(31,1)),-1,2000,1)[4],.6)

    def test_heldout_labels_cannot_change_forecasts(self):
        d=pd.read_csv(ROOT/'break_exit_test.csv',parse_dates=['utc'])
        train=d.copy()
        train.utc=train.utc-pd.Timedelta(days=181)
        train=train[train.utc.dt.month<=6]
        data=pd.concat([train,d],ignore_index=True)
        x=np.arange(len(data))[:,None]
        p=evaluate(data,x)[1].prediction
        data.loc[data.utc.dt.month>6,'stress_early']=500
        np.testing.assert_allclose(p,evaluate(data,x)[1].prediction,equal_nan=True)

    def test_bound(self):
        report=json.loads((ROOT/'break_exit_result.json').read_text())
        d=pd.read_csv(ROOT/'break_exit_test.csv')
        self.assertEqual(len(d),65)
        for mode in ('base','stress'):
            sums=[Decimal(0)]
            for value in d[mode+'_best']:
                value=Decimal(str(value))
                sums.append(sums[-1]+value)
                for k in range(len(sums)-2,0,-1):
                    sums[k]=max(sums[k],sums[k-1]+value)
            self.assertAlmostEqual(float(max(sums[40:])),report['joint40'][mode])
            self.assertTrue((d[mode+'_best']>=d[[mode,mode+'_early']].max(axis=1)).all())
