"""Offline conditional order execution, frozen ETH-transfer hours only."""
import json
from pathlib import Path
import sys

import numpy as np
from sklearn.ensemble import ExtraTreesClassifier, ExtraTreesRegressor
from sklearn.metrics import roc_auc_score

from research import route_value as rv

PARAMS = dict(n_estimators=200,min_samples_leaf=30,max_features=.8,random_state=7,n_jobs=1)


def outcome(v,sym,k,d):
    a = rv.fill(v,sym,k,d,2,1000)
    b = rv.fill(v,sym,k,d,2,1000,passive=True)
    if a is None:
        raise ValueError('unavailable market route')
    return a['net'], b['net'] if b is not None else 0., b is not None


def samples(grid,year,markets,designs):
    x,y = [],[]
    for sym,v in markets.items():
        t,f = designs[sym]
        for i in np.flatnonzero(grid[t+3].year<year):
            for side in (1,-1):
                x.append(rv.vector(f[i],side))
                y.append(outcome(v,sym,int(t[i]),side))
    return np.asarray(x),np.asarray(y)


def combine(p,limit,market_hit,market_miss,control):
    value = p*limit
    return {'control':control,
            'split_limit':np.column_stack((control[:,0],value)),
            'split_both':np.column_stack((p*market_hit+(1-p)*market_miss,value))}


def estimate(x,y,test):
    hit = y[:,2].astype(bool)
    p = ExtraTreesClassifier(**PARAMS).fit(x,hit).predict_proba(test)[:,1]
    def predict(mask,output):
        return ExtraTreesRegressor(**PARAMS).fit(x[mask],output[mask]).predict(test)
    limit = predict(hit,y[:,1])
    both = predict(slice(None),y[:,:2])
    preds = combine(p,limit,predict(hit,y[:,0]),predict(~hit,y[:,0]),both)
    return p,limit,preds


def metrics(y,actual,p,limit,preds):
    hit = actual[:,2].astype(bool)
    prior = y[:,2].mean()
    def rmse(err):
        return float(np.sqrt(np.mean(err**2)))
    out = dict(train=len(y),test=len(hit),train_rate=float(prior),
               rate=float(hit.mean()),mean_p=float(p.mean()),
               auc=float(roc_auc_score(hit,p)),brier=float(np.mean((p-hit)**2)),
               constant=float(np.mean((prior-hit)**2)),
               conditional_rmse=rmse(limit[hit]-actual[hit,1]),
               conditional_constant=rmse(y[y[:,2]==1,1].mean()-actual[hit,1]))
    for method,pred in preds.items():
        err = pred[:,1]-actual[:,1]
        out[method] = dict(market_rmse=rmse(pred[:,0]-actual[:,0]),limit_rmse=rmse(err),
                           hit_limit_rmse=rmse(err[hit]))
    top = np.argsort(p,kind='stable')[:int(np.ceil(len(p)/10))]
    mask = np.zeros(len(p),bool)
    mask[top] = True
    for name,m in [('high_miss',mask),('rest',~mask)]:
        missed = m & ~hit
        out[name] = dict(n=int(m.sum()),missed=int(missed.sum()),
                         expected_miss=float((1-p[m]).mean()),
                         missed_market=float(actual[missed,0].sum()),
                         market=float(actual[m,0].sum()),limit=float(actual[m,1].sum()))
    return out


def simulate(grid,others,signals,keys,pred):
    decision = rv.choose(pred)
    orders = {k:signals[k] for k,d in zip(keys,decision) if d>=0}
    limits = {k for k,d in zip(keys,decision) if d==1}
    result = dict(wait=int(sum(decision<0)),market=int(sum(decision==0)),limit=len(limits))
    for scenario,cost in [('base',1),('stress',2)]:
        ledger = rv.ledger(grid,others,orders,cost,False,limits)
        del ledger['predicted_bp']
        result[scenario] = ledger
    return result


def run(data):
    out = {}
    source = Path(__file__).with_name('route_value.json')
    original = json.loads(source.read_text())
    def compare(year,grid,others,signals,t,x,eth,designs):
        train,y = samples(grid,year,{'ETHUSDT':eth,**others},{'ETHUSDT':(t,x),**designs})
        keys = sorted(signals)
        test = []
        for k in keys:
            _,s,d = signals[k]
            times,f = designs[s]
            i = times.searchsorted(k)
            assert times[i]==k
            test.append(rv.vector(f[i],d))
        p,limit,preds = estimate(train,y,np.asarray(test))
        r = {name:simulate(grid,others,signals,keys,pred) for name,pred in preds.items()}
        prev = original[str(year)]['pooled']
        for label in ['base','stress']:
            assert r['control'][label]==prev[label]['account']
        for label in ['market','limit','wait']:
            assert r['control'][label]==prev[label]
        actual = np.array([outcome(others[s],s,k,d) for k in keys for _,s,d in [signals[k]]])
        r['metrics'] = metrics(y,actual,p,limit,preds)
        out[year] = r
    rv.panel(data,callback=compare)
    return out


if __name__=='__main__':
    print(json.dumps(run(rv.archives(Path(sys.argv[1]))),indent=2,allow_nan=False))
