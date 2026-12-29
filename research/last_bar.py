"""Incremental information in the last completed candle. Zero-latency sensitivity."""
import json
from pathlib import Path
import sys

import numpy as np
from sklearn.ensemble import ExtraTreesRegressor

from research.conditional_fill import PARAMS, outcome, rv


def candle(v,k,d):
    o,h,l,c,n,q,buy = v[k]
    r = c/o-1
    return [r,(h-l)/o,(c-l)/(h-l) if h>l else .5,buy/q if q else .5,np.log1p(n),d*r]


def augmented(f,d,btc,v,k):
    return np.r_[rv.vector(f,d),candle(btc,k,d),candle(v,k,d)]


def run(data,callback=None):
    result = {}
    def assess(year,grid,others,signals,t,x,eth,designs):
        rows,targets = [],[]
        market = {'ETHUSDT':eth,**others}
        for s,(times,features) in {'ETHUSDT':(t,x),**designs}.items():
            for i in np.flatnonzero(grid[times+3].year<year):
                k = int(times[i])
                for d in (1,-1):
                    rows.append(augmented(features[i],d,data[0],market[s],k))
                    targets.append(outcome(market[s],s,k,d)[0])
        train = np.stack(rows)
        keys = sorted(signals)
        test = []
        for k in keys:
            _,s,d = signals[k]
            u,z = designs[s]
            i = u.searchsorted(k)
            assert u[i]==k
            test.append(augmented(z[i],d,data[0],others[s],k))
        test = np.stack(test)
        assert test.shape[1]==31
        forecasts = {}
        for name,end in [('original',19),('updated',31)]:
            forecasts[name] = ExtraTreesRegressor(**PARAMS).fit(
                train[:,:end],targets).predict(test[:,:end])
        actual = np.array([outcome(others[s],s,k,d) for k in keys for _,s,d in [signals[k]]])
        y = actual[:,0]
        missing = actual[:,2]==0
        out = dict(n=len(keys),misses=int(missing.sum()))
        for name,p in forecasts.items():
            keep = p>0
            chosen = {k:signals[k] for k,q in zip(keys,keep) if q}
            r = dict(selected=len(chosen),misses_selected=int(sum(missing&keep)),
                     mae=float(np.abs(p-y).mean()),rmse=float(np.sqrt(np.mean((p-y)**2))),
                     forecast=float(p[keep].sum()),miss_net=float(y[keep&missing].sum()),
                     hit_net=float(y[keep&~missing].sum()))
            for label,c in [('base',1),('stress',2)]:
                a = rv.ledger(grid,others,chosen,c,False)
                del a['predicted_bp']
                if c==2 and a['dd']<5 and not a['daily_skip']:
                    assert abs(a['net']-y[keep].sum())<1e-7
                r[label]=a
            out[name]=r
        if callback:
            callback(year,grid,others,signals,keys,forecasts["original"])
        result[year]=out
    rv.panel(data,callback=assess)
    return result


if __name__=='__main__':
    print(json.dumps(run(rv.archives(Path(sys.argv[1]))),indent=2,allow_nan=False))
