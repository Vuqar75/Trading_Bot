"""Offline only. Read closed one-minute USD-M candles, print research plans."""
import argparse
import json
import math
from pathlib import Path

import numpy as np
import pandas as pd

from research.shape_library import scan, SYMBOLS, TICKS

ROOT=Path(__file__).parent
COLS=['asset','side','bar','distance','rr','volatility','height','gap','hour','four']
NAMES=['flag','shoulders','triangle']


def vector(p):
    return [float(p[k]) for k in COLS]+[float(p['kind']==kind) for kind in NAMES]


def predict(trees,x):
    value=trees['bias']
    for nodes in trees['trees']:
        pos=0
        for _ in range(len(nodes)):
            row=nodes[pos]
            if len(row)==1:
                value+=row[0]
                break
            f,threshold,left,right=row
            pos=left if x[f]<=threshold else right
        else:
            raise ValueError('invalid tree')
    return value


def score(bundle,p):
    x=vector(p)
    return 1/(1+math.exp(-predict(bundle['fill'],x))),predict(bundle['net'],x)


def read_csv(path,until):
    frame=pd.read_csv(path,usecols=['open_time','open','high','low','close'])
    ts=pd.to_datetime(frame.pop('open_time'),unit='ms',utc=True)
    if not ts.is_monotonic_increasing or ts.duplicated().any() or not ts.dt.floor('min').equals(ts):
        raise ValueError('need ordered UTC minutes with no duplicates')
    frame.index=ts
    start=until.floor('4h')-pd.Timedelta(days=2)
    index=pd.date_range(start,until,freq='min',inclusive='left')
    v=frame.reindex(index)[['open','high','low','close']].to_numpy(dtype=float)
    if (not np.isfinite(v).all() or (v<=0).any() or (v[:,1]<np.maximum(v[:,0],v[:,3])).any()
            or (v[:,2]>np.minimum(v[:,0],v[:,3])).any()):
        raise ValueError('missing minutes or invalid prices, supply 52+ hours before cutoff')
    return v


def inspect(v,asset,until,models):
    if until.year<2024:
        raise ValueError('no model available for this year')
    cutoff=str(min(until.year,2026)-1)
    rows=[]
    for w in [5,15]:
        if len(v)%w:
            continue
        for d in (1,-1):
            for p in scan(v,asset,w,d):
                if p['kind']=='learned' or p['t']!=len(v):
                    continue
                prob,net=score(models[cutoff],p)
                rows.append(dict(pattern=p['kind'],side='LONG' if d==1 else 'SHORT',
                    bar_min=w,earliest=(until+pd.Timedelta(minutes=1)).isoformat(),
                    expires=(until+pd.Timedelta(minutes=1+3*w)).isoformat(),
                    entry=round(p['entry']*TICKS[asset],2),stop=round(p['stop']*TICKS[asset],2),
                    target=round(p['target']*TICKS[asset],2),max_hold_min=p['distance']*w,
                    fill_probability=prob,stress_bp=net,rank=prob*net))
    rows.sort(key=lambda x:-x['rank'])
    return dict(mode='OFFLINE_RESEARCH',orders_enabled=False,trained_through=cutoff,
                symbol=SYMBOLS[asset],utc=until.isoformat(),
                status='CANDIDATE' if rows and rows[0]['stress_bp']>0 else 'WAIT',plans=rows)


if __name__=='__main__':
    cli=argparse.ArgumentParser(description=__doc__)
    cli.add_argument('symbol',choices=SYMBOLS)
    cli.add_argument('csv')
    cli.add_argument('--until',required=True,help='UTC close boundary, e.g. 2025-01-01T00:00Z')
    args=cli.parse_args()
    t=pd.Timestamp(args.until)
    if t.tzinfo is None or t.floor('5min')!=t or t>pd.Timestamp.now(tz='UTC'):
        cli.error('use an elapsed 5-minute boundary with timezone')
    t=t.tz_convert('UTC')
    models=json.loads((ROOT/'shape_models.json').read_text())
    print(json.dumps(inspect(read_csv(args.csv,t),SYMBOLS.index(args.symbol),t,models),
                     allow_nan=False,indent=2))
