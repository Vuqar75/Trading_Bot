"""ETH burst outcome distribution. Offline development years only."""
import json
from pathlib import Path
import sys

import numpy as np
import pandas as pd
from sklearn.ensemble import HistGradientBoostingRegressor
from sklearn.linear_model import LogisticRegression
from sklearn.metrics import roc_auc_score
from sklearn.pipeline import make_pipeline
from sklearn.preprocessing import StandardScaler

from research.intensity import inputs, features, select, decisions, trade, account


def classes(y):
    return (y > 0).astype(int) + (y >= 100).astype(int)


def fit(x,y,xt):
    labels = classes(y)
    assert np.array_equal(np.unique(labels),[0,1,2])
    means = np.array([y[labels==i].mean() for i in range(3)])
    clf = make_pipeline(StandardScaler(), LogisticRegression(C=1, max_iter=1000))
    p = clf.fit(x,labels).predict_proba(xt)
    ref = HistGradientBoostingRegressor(max_iter=60,max_leaf_nodes=7,
        min_samples_leaf=40,random_state=7,early_stopping=False)
    return p[:,2], p@means, ref.fit(x,y).predict(xt)


def calibration(train,actual,p):
    big = actual>=100
    prior = float(np.mean(train>=100))
    top = np.argsort(-p,kind='stable')[:int(np.ceil(len(p)*.1))]
    return dict(prior=prior,n_big=int(big.sum()),rate=float(big.mean()),p=float(p.mean()),
                auc=float(roc_auc_score(big,p)),brier=float(np.mean((p-big)**2)),
                constant=float(np.mean((prior-big)**2)),top_n=len(top),
                top_p=float(p[top].mean()),top_rate=float(big[top].mean()),
                top_net_bp=float(actual[top].mean()))


def orientation(y,p,t):
    good = (y>=100).sum(axis=1)==1
    hit = (p.argmax(axis=1)==y.argmax(axis=1)).astype(float)
    hit[p[:,0]==p[:,1]] = .5
    # Keep weeks with zero qualifying events in the resampling frame.
    group = (t-t[0])//10080
    counts = np.bincount(group,weights=good)
    correct = np.bincount(group,weights=good*hit)
    draw = np.random.default_rng(7).integers(len(counts),size=(5000,len(counts)))
    denom = counts[draw].sum(axis=1)
    ratios = correct[draw].sum(axis=1)[denom>0]/denom[denom>0]
    return dict(n=int(good.sum()),hit=float(hit[good].mean()),
                interval=np.quantile(ratios,[.025,.975]).tolist())


def evaluate(grid,v,t,pred,y):
    side = decisions(pred)
    keep = side!=0
    result = dict(signals=int(keep.sum()))
    if keep.any():
        result.update(pred_bp=float(pred[keep].max(axis=1).mean()),
                      actual_bp=float(y[keep,pred[keep].argmax(axis=1)].mean()))
    for label,cost in [('base',1),('stress',2)]:
        a = account(grid,v,t[keep],side[keep],cost)
        rows = a.pop('ledger')
        h1 = sum(r['net'] for r in rows if int(r['signal'][5:7])<7)
        a.update(h1=h1,h2=a['net']-h1,
                 without1=a['net']-max([0.]+[r['net'] for r in rows]),
                 long_n=sum(r['side']==1 for r in rows),
                 short_n=sum(r['side']==-1 for r in rows))
        assert abs(a['net']-a['gross']+a['fees']+a['impact']-a['funding'])<1e-8
        result[label] = a
    return result


def split_year(grid,t,year):
    train = grid[t+60].year<year
    test = (grid[t].year==year)&(grid[t+60].year==year)
    return train,test


def attribution(y,p,t,last):
    common = y.mean(axis=1)
    spread = (y[:,0]-y[:,1])/2
    ml = spread*np.sign(p[:,0]-p[:,1])
    follow = spread*np.sign(last)
    big = (y>=100).any(axis=1)
    result = {}
    for label,mask in [('all',np.ones(len(t),bool)),('big',big),('other',~big)]:
        result[label] = dict(n=int(mask.sum()), common=float(common[mask].mean()),
                             ml=float(ml[mask].mean()), follow=float(follow[mask].mean()),
                             chosen=float((common+ml)[mask].mean()))
    blocks = (t-t[0])//10080
    counts = np.bincount(blocks)
    draw = np.random.default_rng(7).integers(len(counts),size=(5000,len(counts)))
    total = counts[draw].sum(axis=1)
    for label,values in [('ml',ml),('follow',follow),('delta',ml-follow)]:
        sums = np.bincount(blocks,weights=values)
        samples = sums[draw].sum(axis=1)/total
        result[label+'_interval'] = np.quantile(samples,[.025,.975]).tolist()
    return result


def run(bars,extra,h):
    v = bars[1]
    grid = pd.date_range('2023-01-01',periods=len(v),freq='min',tz='UTC')
    assert grid[-1].year==2025
    base,detail = features(bars,extra)
    x = np.column_stack((base,detail))
    i = select(detail[:,3],np.isfinite(x).all(axis=1))
    i = i[(i+1)*5+60<len(v)]
    x,t = x[i],(i+1)*5
    assert np.min(np.diff(t))>=60
    def outcome(k,d):
        r = trade(v,int(k),d,1000,2)
        return r['net']*10000/(r['qty']*r['entry'])
    y = np.array([[outcome(k,d) for d in (1,-1)] for k in t])
    out = dict(source=str(h))
    for year in (2024,2025):
        tr,te = split_year(grid,t,year)
        assert max(t[tr])+60<min(t[te])
        a = dict(train=int(tr.sum()),test=int(te.sum()))
        estimates = [fit(x[tr],z[tr],x[te]) for z in y.T]
        prob,dist,direct = [np.column_stack(pair) for pair in zip(*estimates)]
        for j,name in enumerate(['long','short']):
            a[name] = calibration(y[tr,j],y[te,j],prob[:,j])
        a['attribution'] = attribution(y[te],prob,t[te],x[te,6])
        a['direction'] = orientation(y[te],prob,t[te])
        a['direct'] = evaluate(grid,v,t[te],direct,y[te])
        a['distribution'] = evaluate(grid,v,t[te],dist,y[te])
        out[year] = a
    return out


if __name__=='__main__':
    print(json.dumps(run(*inputs(Path(sys.argv[1]))),indent=2,allow_nan=False))
