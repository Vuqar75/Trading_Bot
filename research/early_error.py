"""Frozen-decision stress payoff attribution specified at a9e3f59."""
import gzip
import json
from pathlib import Path
import sys
import numpy as np
import pandas as pd

from research.early_impulse import ROOT, SYMS, archives, fill, labels


def attribution(data):
    log = json.loads(gzip.decompress((ROOT/'early_hours.json.gz').read_bytes()))
    ref = json.loads((ROOT/'early_results.json').read_text())
    start = pd.Timestamp('2023-01-01',tz='UTC')
    out = {}
    for year in ('2024','2025'):
        model = json.loads(gzip.decompress((ROOT/f'early_model_{year}.json.gz').read_bytes()))
        sums = np.zeros((3,4))
        for stamp,sym,d,ev,*_ in log[year]:
            if d==0:
                continue
            k = int((pd.Timestamp(stamp)-start)/pd.Timedelta(minutes=15))
            v = data[SYMS.index(sym)]
            c = int(labels(v,np.array([k]))[0])
            payout = model['values'][c][int(d<0)]
            actual = fill(v,sym,k,d,2,1000)['net']
            group = 0 if not c else (1 if c==(1 if d>0 else 2) else 2)
            sums[group] += [1,ev,payout,actual]
        n,p,q,r = sums.sum(axis=0)
        assert n==ref[year]['stress']['n'] and abs(r-ref[year]['stress']['net'])<1e-7
        assert abs((p-q)+(q-r)-(p-r))<1e-9
        out[year] = dict(forecast=p,realized_classes=q,actual=r,class_gap=p-q,
                         payout_gap=q-r,groups=dict(zip(['background','correct','reverse'],sums.tolist())))
    return out


if __name__=='__main__':
    print(json.dumps(attribution(archives(Path(sys.argv[1]))),indent=2))
