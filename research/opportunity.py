"""Prior-only opportunity probabilities and unchanged outcome-based direction."""
import json
from pathlib import Path
import sys
import numpy as np
import pandas as pd
from sklearn.linear_model import LogisticRegression
from sklearn.pipeline import make_pipeline
from sklearn.preprocessing import StandardScaler
from sklearn.metrics import roc_auc_score
from research.intensity import inputs,features,select,trade
from research.eth_tail import split_year,classes,evaluate


def model():
    return make_pipeline(StandardScaler(),LogisticRegression(C=1,max_iter=1000))


def volatility(v,t):
    diff = np.diff(np.log(v[:,3]),prepend=np.nan)
    return np.sqrt(pd.Series(diff**2).rolling(60).sum().to_numpy()[t-1])


def admission(p,pred):
    return np.where(p[:,None]>=.75,pred,0.)


def run(bars,extra,h):
    v = bars[1]
    grid = pd.date_range('2023-01-01',periods=len(v),freq='min',tz='UTC')
    assert grid[-1].year==2025
    a,b = features(bars,extra)
    x = np.column_stack((a,b))
    i = select(b[:,3],np.isfinite(x).all(axis=1))
    i = i[(i+1)*5+60<len(v)]
    t,x = (i+1)*5,x[i]
    vol = volatility(v,t)[:,None]
    def net(k,d):
        row = trade(v,int(k),d,1000,2)
        return row['net']*10000/(row['entry']*row['qty'])
    y = np.array([[net(k,d) for d in (1,-1)] for k in t])
    possible = y.max(axis=1)>0
    out = dict(source=str(h))
    for year in (2024,2025):
        tr,te = split_year(grid,t,year)
        actual = possible[te]
        item = dict(n=int(te.sum()),frequency=float(actual.mean()),
                    constant=float(np.mean((possible[tr].mean()-actual)**2)))
        scores = []
        for z in y.T:
            k = classes(z[tr])
            means = np.array([z[tr][k==j].mean() for j in range(3)])
            scores.append(model().fit(x[tr],k).predict_proba(x[te])@means)
        pred = np.column_stack(scores)
        orig = pred.max(axis=1)>0
        signed = y[te][np.arange(len(pred)),pred.argmax(axis=1)]
        item['original'] = int(orig.sum())
        for key,f in [('vol',vol),('full',np.column_stack((vol,x)))]:
            p = model().fit(f[tr],possible[tr]).predict_proba(f[te])[:,1]
            drop = orig & (p<.75)
            result = evaluate(grid,v,t[te],admission(p,pred),y[te])
            result.update(auc=float(roc_auc_score(actual,p)),brier=float(np.mean((p-actual)**2)),
                          passed=int(sum(p>=.75)),removed_wins=int(sum(drop&(signed>0))),
                          removed_nonwins=int(sum(drop&(signed<=0))))
            item[key] = result
        out[year] = item
    return out


if __name__=='__main__':
    print(json.dumps(run(*inputs(Path(sys.argv[1]))),indent=2,allow_nan=False))
