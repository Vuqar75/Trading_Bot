"""Paired causal forecast benchmark. No model refit, no exchange connectivity."""
import gzip
import json
import sys
from pathlib import Path

import numpy as np
import pandas as pd
from research.move_break import execute
from research.move_gate import account, load

ROOT = Path(__file__).parent


def volatility(close, slots):
    returns = np.diff(np.log(close), prepend=np.nan)
    var = pd.Series(returns**2).rolling(60).sum().to_numpy()
    return np.sqrt(var[slots-1])


def thresholds(vol, years):
    if not np.isfinite(vol).all():
        raise ValueError('bad volatility history')
    return float(np.quantile(vol[years == 2024], .9))


def paired(grid, event, ml, control):
    weeks = grid.tz_localize(None).to_period('W-SUN')
    counts = pd.DataFrame(dict(ml=ml, hit=event & ml, control=control,
                               base=event & control)).groupby(weeks).sum().to_numpy()
    indexes = np.random.default_rng(7).integers(len(counts), size=(5000,len(counts)))
    nm, hm, nc, hc = counts[indexes].sum(axis=1).T
    use = (nm > 0) & (nc > 0)
    return dict(weeks=len(counts), replicates=int(use.sum()),
                interval_pp=np.quantile(100*(hm[use]/nm[use]-hc[use]/nc[use]),[.025,.975]).tolist())


def run(grid, v, out):
    slots = np.arange(1500,len(grid)-60,60)
    years = grid[slots].year.to_numpy()
    vol = volatility(v[:,3], slots)
    threshold = thresholds(vol, years)
    valid = years == 2025
    slots,vol = slots[valid],vol[valid]
    dates = grid[slots]
    with gzip.open(ROOT/'move_gate.json.gz') as f:
        gate = json.load(f)
    selected = pd.to_datetime([r[0] for r in gate['signals']],utc=True)
    ml = dates.isin(selected)
    assert ml.sum() == len(selected) == 1108
    control = vol>=threshold
    retrospective = np.zeros(len(slots),dtype=bool)
    retrospective[np.argsort(-vol,kind='stable')[:ml.sum()]] = True
    moves = v[slots+60,0]/v[slots+1,0]-1
    event = abs(moves)>=.006
    assert (ml & event).sum()==544 and event.sum()==2348

    def describe(mask):
        return dict(hours=int(mask.sum()), large=int((mask & event).sum()),
                    rate=float(event[mask].mean()), mean_abs_bp=float(abs(moves[mask]).mean()*10000))
    masks = dict(ml=ml, rv=control, common=ml&control, ml_only=ml&~control, rv_only=control&~ml)
    report=dict(threshold=threshold,all=describe(np.ones(len(slots),bool)),
                matched_posthoc=describe(retrospective), bootstrap=paired(dates,event,ml,control),
                forecasts={k:describe(mask) for k,mask in masks.items()},
                quarters={str(q):{k:describe(mask & (dates.quarter==q)) for k,mask in masks.items()}
                          for q in range(1,5)})
    previous=json.load(gzip.open(ROOT/'move_break.json.gz'))
    for cost in [1,2]:
        for k,mask in masks.items():
            ids=slots[mask]
            fills=[execute(v,int(t),0,1000,cost) for t in ids]
            rows=[r for r in fills if r]
            diag={metric:float(np.mean([r[metric]*10000/(r['entry']*r['qty']) for r in rows]))
                  for metric in ['gross','net']}
            diag['n']=len(rows)
            report['forecasts'][k][str(cost)]=diag
            if k not in ('ml','rv'):
                continue
            a=account(grid,v,ids,np.ones(len(ids)),cost,execute)
            if k=='ml':
                ref=previous['screened'+str(cost)]
                assert a['ledger']==ref['ledger']
            report[k+str(cost)]=a
    out.write_bytes(gzip.compress(json.dumps(report,allow_nan=False).encode(),mtime=0))


if __name__=='__main__':
    grid,bars,hashes=load(Path(sys.argv[1]))
    with gzip.open(ROOT/'v2_shock_full.json.gz') as archive:
        if hashes!=json.load(archive)['hashes']:
            raise ValueError('archive mismatch')
    run(grid,bars[1],Path(sys.argv[2]))
