"""Past-only monetary forecasts of market/limit returns. Development data."""
import json
import sys
from pathlib import Path

import numpy as np
from sklearn.ensemble import ExtraTreesRegressor

from research.outside_eth import archives, fill, ledger, panel
from research.route import vector


def pair(v,sym,k,d,cost=2):
    def payoff(passive):
        row = fill(v,sym,k,d,cost,1000,passive=passive)
        return 0. if row is None else row['net']
    return payoff(False),payoff(True)


def training(grid,year,sym,v,t,x):
    rows,targets = [],[]
    for i in np.flatnonzero(grid[t+3].year<year):
        k = int(t[i])
        for d in (1,-1):
            rows.append(vector(x[i],d))
            targets.append(pair(v,sym,k,d))
    return rows,targets


def choose(pred):
    # 0 market, 1 limit, -1 wait.
    return np.where(pred.max(axis=1)<=0,-1,(pred[:,1]>=pred[:,0]).astype(int))


def decompose(pred,actual):
    decision = choose(pred)
    market,limit = actual.T
    skip = -limit[decision<0].sum()
    switch = (market-limit)[decision==0].sum()
    selected = decision>=0
    chosen = actual[selected,decision[selected]]
    assert abs(chosen.sum()-limit.sum()-skip-switch)<1e-7
    return dict(market_all=float(market.sum()),limit_all=float(limit.sum()),
                skip=float(skip),switch=float(switch),net=float(chosen.sum()),
                mean_forecast=float(pred[selected].max(axis=1).mean()) if selected.any() else None,
                mean_realized=float(chosen.mean()) if len(chosen) else None)


def run(data,callback=None):
    result = {}
    def compare(year,grid,others,signals,t,x,eth,designs):
        keys = sorted(signals)
        test = []
        for k in keys:
            _,sym,d = signals[k]
            times,features = designs[sym]
            i = times.searchsorted(k)
            assert times[i]==k
            test.append(vector(features[i],d))
        rows,targets = training(grid,year,'ETHUSDT',eth,t,x)
        results = {}
        for name in ['eth','pooled']:
            if name=='pooled':
                for sym,v in others.items():
                    a,b = training(grid,year,sym,v,*designs[sym])
                    rows.extend(a)
                    targets.extend(b)
            estimator = ExtraTreesRegressor(n_estimators=200,min_samples_leaf=30,
                max_features=.8,random_state=7,n_jobs=1)
            pred = estimator.fit(np.array(rows),np.array(targets)).predict(test)
            decisions = choose(pred)
            orders = {k:signals[k] for k,d in zip(keys,decisions) if d>=0}
            limits = {k for k,d in zip(keys,decisions) if d==1}
            r = dict(train=len(rows),wait=len(keys)-len(orders),market=len(orders)-len(limits),
                     limit=len(limits))
            for scenario,cost in [('base',1),('stress',2)]:
                actual = []
                for k in keys:
                    _,s,d = signals[k]
                    actual.append(pair(others[s],s,k,d,cost))
                a = ledger(grid,others,orders,cost,False,limits)
                # Upstream direction score in bp is not a route value in USDT.
                del a['predicted_bp']
                diag = decompose(pred,np.array(actual))
                if cost==1:
                    del diag['mean_forecast']
                if a['dd']<5 and not a['daily_skip']:
                    assert abs(a['net']-diag['net'])<1e-7
                r[scenario] = dict(account=a,paired=diag)
            if callback and name=='pooled':
                callback(year,grid,others,designs,estimator,orders,limits)
            results[name] = r
        result[year] = results
    check = panel(data,True,compare)
    for name in ('delay','limit','15m'):
        actual = check if name=='15m' else {y:v.pop(name) for y,v in check.items()}
        reference = Path(__file__).with_name(f'outside_{name}.json')
        assert json.loads(json.dumps(actual))==json.loads(reference.read_text())
    return result


if __name__=='__main__':
    print(json.dumps(run(archives(Path(sys.argv[1]))),indent=2,allow_nan=False))
