"""Fit a direct stress-net forecast to prior out-of-sample winners only."""
from pathlib import Path
import json
import sys
import numpy as np
import pandas as pd
from sklearn.linear_model import Ridge
from sklearn.pipeline import make_pipeline
from sklearn.preprocessing import StandardScaler

from research.impulse_calibration import core, logits, precompute, ROOT


def design(w,t,x):
    idx = np.searchsorted(t,w['t'])
    assert np.array_equal(t[idx],w['t'])
    return np.column_stack((logits(w['p']),w['ev'],w['d'],x[idx,w['j']]))


def realized(w,markets):
    y = []
    for k,j,d in zip(w['t'],w['j'],w['d']):
        s = core.SYMBOLS[j]
        r = core.fill(markets[s],s,int(k),int(d),2,1000)
        y.append(r['net'] if r else 0.)
    return np.asarray(y)


def predict(spec,features):
    return features@np.asarray(spec['slope'])+spec['intercept']


def fit(history,first,t,x,markets):
    if history['t'].max()+3>=first:
        raise ValueError('overlapping outcome and test periods')
    a = design(history,t,x)
    y = realized(history,markets)
    model = make_pipeline(StandardScaler(),Ridge(alpha=100.)).fit(a,y)
    scaler,ridge = model.steps[0][1],model.steps[1][1]
    slope = ridge.coef_/scaler.scale_
    spec = dict(slope=slope.tolist(),intercept=float(ridge.intercept_-slope@scaler.mean_),
                mean=float(y.mean()),n=len(y))
    np.testing.assert_allclose(predict(spec,a),model.predict(a),atol=1e-11)
    return spec


def run(data,t,x,obs):
    grid = pd.date_range('2023-01-01',periods=len(data[0]),freq='15min',tz='UTC')
    assert grid[-1].year==2025
    markets = dict(zip(core.SYMBOLS,data[2:],strict=True))
    out = {}
    for year in (2024,2025):
        w = obs[year]
        spec = fit(obs[year-1],w['t'].min(),t,x,markets)
        pred = predict(spec,design(w,t,x))
        y = realized(w,markets)
        passed = pred>0
        original = w['ev']>0
        r = dict(model=spec,rmse={name:float(np.sqrt(np.mean((v-y)**2)))
                        for name,v in [('raw',w['ev']),('constant',spec['mean']),('direct',pred)]})
        for name,m in [('direct',passed),('shared',passed&original),('new',passed&~original)]:
            orders = {int(w['t'][i]):(float(pred[i]),core.SYMBOLS[w['j'][i]],int(w['d'][i]))
                      for i in np.flatnonzero(m)}
            a = dict(signals=len(orders),predicted=float(pred[m].sum()),stress_raw_sum=float(y[m].sum()))
            for scenario,cost in [('base',1),('stress',2)]:
                z = core.ledger(grid,markets,orders,cost,False)
                z['predicted_usdt'] = z.pop('predicted_bp')
                assert abs(z['net']-z['gross']+z['fees']+z['impact']-z['funding'])<1e-7
                if cost==2 and z['n']==len(orders):
                    assert abs(z['net']-y[m].sum())<1e-7
                a[scenario] = z
            r[name] = a
        out[year] = r
    return out


if __name__=='__main__':
    data = core.archives(Path(sys.argv[1]))
    t,x,y,net = core.prepare(data)
    result = run(data,t,x,precompute(t,x,y,net))
    (ROOT/'winner_net.json').write_text(json.dumps(result,indent=2,allow_nan=False)+'\n')
