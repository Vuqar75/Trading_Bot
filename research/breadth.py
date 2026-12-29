"""Offline USD-M breadth on completed 15m bars, minute ETH execution."""
import hashlib
import json
from pathlib import Path
import sys

import numpy as np
import pandas as pd
from sklearn.ensemble import HistGradientBoostingRegressor

from research.v2_portfolio import RULES, read_symbol
from research.v2_shock_full import load
from research.move_gate import account, trade


def inputs(folder, minute):
    months = pd.period_range('2023-01','2025-12',freq='M').astype(str).tolist()
    hashes = {}
    prices = pd.DataFrame({s:read_symbol(folder,s,months,hashes).close for s in RULES})
    grid, bars, source = load(minute)
    assert prices.index.equals(grid[::15]) and prices.shape[1] == 15
    for name, data in zip(('BTCUSDT','ETHUSDT'),bars):
        x = prices[name].to_numpy()
        bad = np.isfinite(x) & (abs(x-data[14::15,3])>1e-7)
        prices.loc[bad,name] = np.nan
    combined = hashlib.sha256(json.dumps([hashes,source],sort_keys=True).encode()).hexdigest()
    return prices.to_numpy(), bars[1], combined


def signals(p):
    valid = np.isfinite(p).all(axis=1)
    i = np.flatnonzero(np.convolve(valid.astype(int),np.ones(5,dtype=int),'valid')==5)+4
    hour = p[i]/p[i-4]-1
    last = p[i]/p[i-1]-1
    med = np.median(hour,axis=1)
    d = np.sign(med).astype(int)
    features = [d]
    for r in (hour,last):
        oriented = d[:,None]*r
        features.extend([(oriented>0).mean(axis=1), np.median(oriented,axis=1),
                         oriented[:,1],oriented[:,0],
                         np.quantile(r,.75,axis=1)-np.quantile(r,.25,axis=1)])
    take = ((abs(med)>=.01) & (features[1]>=12/15) &
            (features[6]<=7/15) & (features[3]>0))
    return (i[take]+1)*15, -d[take], np.column_stack(features)[take]


def fill(v,t,d,equity,cost):
    k = t+15
    return trade(v,t,d,equity,cost,trigger=(k,round(v[k,0]*100)))


def simulate(grid,v,t,d,cost):
    free = 0
    def execute(v,k,side,equity,cost):
        nonlocal free
        if k<free:
            return None
        r = fill(v,k,side,equity,cost)
        if r:
            free = k+15+r['duration']
        return r
    out = account(grid,v,t,d,cost,execute)
    rows = out.pop('ledger')
    out['long_n'] = sum(r['side']==1 for r in rows)
    out['short_n'] = len(rows)-out['long_n']
    out['stops'] = sum(r['reason']=='SL' for r in rows)
    out['h1'] = sum(r['net'] for r in rows if r['signal'][:7]<'2025-07')
    out['h2'] = out['net']-out['h1']
    assert abs(out['net']-(out['gross']-out['fees']-out['impact']+out['funding']))<1e-8
    return out


def run(p,v,h):
    grid = pd.date_range('2023-01-01',periods=len(v),freq='min',tz='UTC')
    split = grid.get_loc(pd.Timestamp('2025-01-01',tz='UTC'))
    t,d,x = signals(p)
    train = t+60<split
    test = (t>=split)&(t+60<len(grid))
    rows = [fill(v,int(k),int(s),1000,2) for k,s in zip(t[train],d[train])]
    y = [r['net']*10000/(r['entry']*r['qty']) for r in rows]
    model = HistGradientBoostingRegressor(max_iter=60,max_leaf_nodes=7,min_samples_leaf=40,
                                         early_stopping=False,random_state=7)
    model.fit(x[train],y)
    pred = model.predict(x[test])
    t,d = t[test],d[test]
    result = dict(source=str(h),train=len(y),events=len(t),selected=int(sum(pred>0)))
    for name,k,s in [('reversal',t,d),('continuation',t,-d),('ml',t[pred>0],d[pred>0])]:
        result[name] = {label:simulate(grid,v,k,s,cost) for label,cost in [('base',1),('stress',2)]}
    return result


if __name__=='__main__':
    print(json.dumps(run(*inputs(Path(sys.argv[1]),Path(sys.argv[2]))),indent=2,allow_nan=False))
