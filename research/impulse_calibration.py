"""Probability recalibration for the frozen winning action. Offline only."""
import gzip
import json
from pathlib import Path
import sys

import numpy as np
import pandas as pd
from scipy.special import softmax
from sklearn.linear_model import LogisticRegression

from research import early_impulse as core

ROOT = Path(__file__).parent


def read(path):
    return json.loads(gzip.decompress(path.read_bytes()))


def calibration_split(grid,t):
    boundary = pd.Timestamp('2023-07-01',tz='UTC')
    return grid[t+3]<boundary,(grid[t]>=boundary)&(grid[t+3].year==2023)


def oriented(prob,values):
    j,d,ev = core.choose(prob,values)
    i = np.arange(len(j))
    forward = np.where(d==1,1,2)
    cols = np.column_stack((np.zeros(len(j),int),forward,3-forward))
    p = prob[i[:,None],j[:,None],cols]
    payout = np.asarray(values)[cols,(d<0).astype(int)[:,None]]
    np.testing.assert_allclose((p*payout).sum(axis=1),ev,atol=1e-12)
    return j,d,ev,p,payout


def observations(t,x,y,mask,spec):
    idx = np.flatnonzero(mask & np.isfinite(x).all(axis=(1,2)))
    v = x[idx]
    p = core.infer(spec,v.reshape(-1,v.shape[2])).reshape(len(v),v.shape[1],3)
    j,d,ev,w,returns = oriented(p,spec['values'])
    label = y[idx,j]
    actual = np.where(label==0,0,np.where(label==np.where(d==1,1,2),1,2))
    return dict(t=t[idx],j=j,d=d,ev=ev,p=w,payout=returns,actual=actual)


def precompute(t,x,y,net):
    grid = pd.date_range('2023-01-01',periods=1096*96,freq='15min',tz='UTC')
    tr,te = calibration_split(grid,t)
    spec,_ = core.train_window(t,x,y,net,2023,tr,te)
    out = {2023:observations(t,x,y,te,spec)}
    for year in (2024,2025):
        spec = read(ROOT/f'early_model_{year}.json.gz')
        assert spec['symbols']==core.SYMBOLS and spec['test_year']==year
        out[year] = observations(t,x,y,core.split(grid,t,year)[1],spec)
    return out


def logits(p):
    if p.ndim!=2 or p.shape[1]!=3 or not np.isfinite(p).all() or (p<0).any() or not np.allclose(p.sum(axis=1),1):
        raise ValueError('expected three probabilities')
    lp = np.log(np.maximum(p,1e-15))
    return lp[:,1:]-lp[:,:1]


def calibrate(spec,p):
    return softmax(logits(p)@np.asarray(spec['weights']).T+np.asarray(spec['bias']),axis=1)


def fit(history,first):
    if history['t'].max()+3>=first:
        raise ValueError('overlapping calibration and test periods')
    x = logits(history['p'])
    model = LogisticRegression(C=1,max_iter=1000,tol=1e-8).fit(x,history['actual'])
    assert list(model.classes_)==[0,1,2]
    spec = dict(n=len(x),weights=model.coef_.tolist(),bias=model.intercept_.tolist())
    np.testing.assert_allclose(calibrate(spec,history['p']),model.predict_proba(x),atol=1e-12)
    return spec


def decide(spec,prob,values):
    # No realized prices, outcomes or future bar are arguments to this policy.
    j,side,raw,p,payout = oriented(prob,values)
    adjusted = (calibrate(spec,p)*payout).sum(axis=1)
    return j,np.where((raw>0)&(adjusted>0),side,0),adjusted


def scores(p,labels,ev):
    truth = np.eye(3)[labels]
    return dict(n=len(p),brier=float(((p-truth)**2).sum(axis=1).mean()),
                log_loss=float(-np.log(p[np.arange(len(p)),labels]).mean()),
                p_correct=float(p[:,1].mean()),rate=float(truth[:,1].mean()),
                predicted_net=float(ev.sum()))


def evaluate(grid,markets,history,test,year):
    spec = fit(history,test['t'].min())
    spec.update(year=year,calibration_start=grid[history['t'].min()].isoformat(),
                calibration_last_label=grid[history['t'].max()+3].isoformat())
    p = test['p']
    adjusted = calibrate(spec,p)
    ev = test['ev']
    revised = (adjusted*test['payout']).sum(axis=1)
    raw = ev>0
    keep = raw & (revised>0)
    old = read(ROOT/'early_hours.json.gz')[str(year)]
    by_time = {r[0]:r for r in old if r[1] is not None}
    assert len(by_time)==len(raw)
    log = []
    for i,k in enumerate(test['t']):
        ts = grid[k].isoformat()
        sym = core.SYMBOLS[test['j'][i]]
        side = int(test['d'][i])
        prev = by_time[ts]
        assert prev[1]==sym and prev[2]==(side if raw[i] else 0) and abs(prev[3]-ev[i])<1e-12
        if raw[i]:
            log.append([ts,sym,side,float(ev[i]),float(revised[i]),bool(keep[i])])
    out = dict(calibration_rows=spec['n'])
    for name,mask in [('hours',np.ones(len(p),bool)),('original',raw),('kept',keep),('removed',raw&~keep)]:
        labels = test['actual'][mask]
        a = dict(n=int(mask.sum()),counts=np.bincount(labels,minlength=3).tolist())
        if len(labels):
            a['before'] = scores(p[mask],labels,ev[mask])
            a['after'] = scores(adjusted[mask],labels,revised[mask])
        if name!='hours':
            orders = {int(test['t'][i]):(float(revised[i] if name=='kept' else ev[i]),
                       core.SYMBOLS[test['j'][i]],int(test['d'][i])) for i in np.flatnonzero(mask)}
            for scenario,cost in [('base',1),('stress',2)]:
                r = core.ledger(grid,markets,orders,cost,False)
                r['predicted_usdt'] = r.pop('predicted_bp')
                outcomes = [core.fill(markets[s],s,k,d,cost,1000)['net'] for k,(_,s,d) in orders.items()]
                assert len(outcomes)==r['n'] and abs(sum(outcomes)-r['net'])<1e-7
                r['winning'] = int(sum(v>0 for v in outcomes))
                r['losing'] = int(sum(v<0 for v in outcomes))
                a[scenario] = r
        out[name] = a
    prev = json.loads((ROOT/'early_results.json').read_text())[str(year)]
    for scenario in ('base','stress'):
        a = out['original'][scenario]
        assert all(a[k]==v for k,v in prev[scenario].items())
        assert abs(a['net']-out['kept'][scenario]['net']-out['removed'][scenario]['net'])<1e-7
    return spec,out,log


def save_results(data,obs,folder):
    grid = pd.date_range('2023-01-01',periods=len(data[0]),freq='15min',tz='UTC')
    assert grid[-1].year==2025
    markets = dict(zip(core.SYMBOLS,data[2:],strict=True))
    results = {}
    models = {}
    decisions = dict(columns=['utc','symbol','side','raw_usdt','adjusted_usdt','admitted'])
    for year in (2024,2025):
        models[year],results[year],decisions[year] = evaluate(grid,markets,obs[year-1],obs[year],year)
    for key,obj in [('models',models),('results',results),('decisions',decisions)]:
        (folder/f'calibration_{key}.json').write_text(json.dumps(obj,indent=2,allow_nan=False)+'\n')


if __name__=='__main__':
    panel = core.archives(Path(sys.argv[1]))
    save_results(panel,precompute(*core.prepare(panel)),ROOT)
