"""Replay frozen hourly forecasts; outcome calculations follow inference."""
import gzip
import json
from pathlib import Path
import sys

import numpy as np
import pandas as pd
from sklearn.metrics import roc_auc_score

from research.early_impulse import ROOT, SYMBOLS, SYMS, archives, inputs, infer, choose, labels, fill


def forecast(data,t,year):
    spec = json.loads(gzip.decompress((ROOT/f'early_model_{year}.json.gz').read_bytes()))
    assert spec['test_year']==year and spec['symbols']==SYMBOLS
    x = inputs(data,t)
    valid = np.isfinite(x).all(axis=(1,2))
    good = x[valid]
    p = infer(spec,good.reshape(-1,good.shape[-1])).reshape(len(good),len(SYMBOLS),3)
    return x,valid,p,choose(p,spec['values'])


def audit(data):
    saved = json.loads(gzip.decompress((ROOT/'early_hours.json.gz').read_bytes()))
    grid = pd.date_range('2023-01-01',periods=len(data[0]),freq='15min',tz='UTC')
    assert grid[-1].year==2025
    results = {}
    for year in (2024,2025):
        t = np.flatnonzero((grid.year==year)&(grid.minute==0))
        x,ok,p,(j,d,ev) = forecast(data,t,year)
        records = saved[str(year)]
        assert len(records)==len(t)
        assert all(r[0]==grid[k].isoformat() for k,r in zip(t,records))
        missing = []
        for n in np.flatnonzero(~ok):
            assert records[n][2]==0
            k = t[n]
            missing.append(dict(t=records[n][0],columns=np.where(~np.isfinite(x[n]))[1].tolist(),
                                no_trades=[s for s,v in zip(SYMS,data) if v[k-1,4]==0]))
        times = t[ok]
        expected = [r for n,r in enumerate(records) if ok[n]]
        np.testing.assert_allclose([r[3] for r in expected],ev,atol=1e-12,rtol=0)
        assert [r[1] for r in expected]==[SYMBOLS[i] for i in j]
        side = np.where(ev>0,d,0)
        np.testing.assert_array_equal([r[2] for r in expected],side)
        # Outcomes never enter forecast().
        target = np.stack([labels(v,times) for v in data[2:]],axis=1)
        quiet = np.abs(x[ok,:,1])<.01-1e-12
        assert not ((target>0)&~quiet).any()
        y = target[quiet]>0
        selected = np.flatnonzero(side)
        truth = target[selected,j[selected]]
        direction = np.where(side[selected]==1,1,2)
        result = dict(missing=missing,quiet_n=len(y),quiet_auc=roc_auc_score(y,p[:,:,1:].sum(axis=2)[quiet]),
                      vol_auc=roc_auc_score(y,x[ok,:,26][quiet]),
                      correct=int(sum(truth==direction)),opposite=int(sum((truth>0)&(truth!=direction))),
                      background=int(sum(truth==0)))
        for sign,key in [(1,'selected'),(-1,'inverted')]:
            rows = [fill(data[j[i]+2],SYMBOLS[j[i]],int(times[i]),int(sign*side[i]),2,1000)
                    for i in selected]
            result[key] = sum(r['net'] for r in rows if r)
        results[year] = result
    return results


if __name__=='__main__':
    print(json.dumps(audit(archives(Path(sys.argv[1]))),indent=2,allow_nan=False))
