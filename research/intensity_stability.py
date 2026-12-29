"""Post-selection concentration audit on development data only."""
import json
from pathlib import Path
import sys
import numpy as np
import pandas as pd
from sklearn.ensemble import HistGradientBoostingRegressor
from research.intensity import inputs, features, select, decisions, trade, simulate


def matched(net, dates, mask):
    rng = np.random.default_rng(7)
    totals = np.zeros(5000)
    for month in range(1,13):
        pos = dates.month==month
        n = int(sum(pos & mask))
        if n:
            values = net[pos]
            ranks = rng.random((len(totals),len(values)))
            pick = np.argpartition(ranks,n-1,axis=1)[:,:n]
            totals += values[pick].sum(axis=1)
    return dict(median=float(np.median(totals)),fraction_ge=float(np.mean(totals>=net[mask].sum())))


def audit(bars,extra,h):
    v = bars[1]
    grid = pd.date_range('2023-01-01',periods=len(v),freq='min',tz='UTC')
    basic,detail = features(bars,extra)
    x = np.column_stack((basic,detail))
    idx = select(detail[:,3],np.isfinite(x).all(axis=1))
    idx = idx[(idx+1)*5+60<len(v)]
    t = (idx+1)*5
    def pnl(k,d):
        r = trade(v,int(k),d,1000,2)
        return r['net']*10000/(r['qty']*r['entry'])
    y = np.array([[pnl(k,d) for d in (1,-1)] for k in t])
    result = {'source':str(h)}
    for year in (2024,2025):
        split = grid.get_loc(pd.Timestamp(f'{year}-01-01',tz='UTC'))
        train = t+60<split
        test = (grid[t].year==year)&(grid[t+60].year==year)
        p = []
        for label in y.T:
            m = HistGradientBoostingRegressor(max_iter=60,max_leaf_nodes=7,
                min_samples_leaf=40,random_state=7,early_stopping=False)
            m.fit(x[idx[train]],label[train])
            p.append(m.predict(x[idx[test]]))
        take = decisions(np.column_stack(p))==1
        dates = grid[t[test]]
        result[year] = dict(train=int(train.sum()),events=int(test.sum()),
                            days=len(set(dates[take].date)),long_n=int(take.sum()))
        for name,c in [('base',1),('stress',2)]:
            a = simulate(grid,v,t[test],take.astype(int),c)
            net = np.array([trade(v,int(k),1,1000,c)['net'] for k in t[test]])
            assert a['n']==take.sum() and abs(net[take].sum()-a['net'])<1e-8
            a['without1'] = float(a['net']-net[take].max(initial=0))
            a['matched'] = matched(net,dates,take)
            result[year][name] = a
    return result


if __name__=='__main__':
    print(json.dumps(audit(*inputs(Path(sys.argv[1]))),indent=2,allow_nan=False))
