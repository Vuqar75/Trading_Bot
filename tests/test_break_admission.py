import csv
from decimal import Decimal
import itertools
import json
from pathlib import Path
import unittest

import numpy as np
import pandas as pd

from research.break_admission import ceiling, predict

ROOT = Path(__file__).parents[1]/'research'


class Admission(unittest.TestCase):
    def test_oracle(self):
        for values in ([1,2,0,-1,-2],[2,-5,3,6,-4],[-3,-2,-1]):
            for n in range(1,len(values)+1):
                best=max(sum(v) for k in range(n,len(values)+1)
                         for v in itertools.combinations(values,k))
                self.assertEqual(ceiling(values,n),best)
        self.assertIsNone(ceiling([1,2],3))

    def test_independent_max_sum(self):
        saved=json.loads((ROOT/'break_admission.json').read_text())
        with (ROOT/'break_events.csv').open() as f:
            fills=[r for r in csv.DictReader(f) if int(r['minute'])>0]
        for label,month in [('control','2025-07'),('year','2025-01')]:
            for mode in ['base','stress']:
                # Best possible sum for each exact count, without sorting.
                best=[Decimal(0)]
                for row in fills:
                    if row['utc']<month:
                        continue
                    v=Decimal(row[mode])
                    best.append(best[-1]+v)
                    for i in range(len(best)-2,0,-1):
                        best[i]=max(best[i],best[i-1]+v)
                self.assertAlmostEqual(float(max(best[40:])),saved[label][mode]['ceiling40'],10)

    def test_future_labels(self):
        d=pd.read_csv(ROOT/'break_events.csv',parse_dates=['utc'])
        d=d[(d.open1-d.entry)*d.side>0]
        train=d[d.utc.dt.month<=6]
        test=d[d.utc.dt.month>6]
        clean=test[['utc','side','open1','entry','tp','pred_bp']]
        p,_=predict(train,clean)
        np.testing.assert_allclose(p,pd.read_csv(ROOT/'break_admission.csv').p_loss,atol=1e-10)
        with self.assertRaises(AssertionError):
            predict(train,train)

    def test_reconcile(self):
        saved=json.loads((ROOT/'break_admission.json').read_text())
        for scenario in ('model','control','wait'):
            for case in ('base','stress'):
                v=saved[scenario][case]
                self.assertAlmostEqual(v['net'],sum(v['quarter']))
                self.assertAlmostEqual(v['net'],sum(x[1] for x in v['side'].values()))
