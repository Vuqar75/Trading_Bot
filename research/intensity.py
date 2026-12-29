"""Offline ETH burst study. No network or order transport."""
import hashlib
import json
from pathlib import Path
import sys

import numpy as np
import pandas as pd
from sklearn.ensemble import HistGradientBoostingRegressor

from research.move_gate import trade, account
from research.v2_shock_full import load


def inputs(root):
    grid, bars, hashes = load(root)
    extra = []
    for sym in ('BTCUSDT','ETHUSDT'):
        files = [root/'minute/klines'/f'{sym}-1m-{m}.zip'
                 for m in pd.period_range('2023-01','2025-12',freq='M')]
        cols = ['open_time','count','quote_volume','taker_buy_quote_volume']
        f = pd.concat([pd.read_csv(p,usecols=cols) for p in files],ignore_index=True)
        assert np.array_equal(f.open_time,grid.as_unit('ms').asi8)
        assert f.taker_buy_quote_volume.between(0,f.quote_volume).all()
        assert (f['count']>=0).all() and np.isfinite(f.values).all()
        extra.append(f[cols[1:]].to_numpy())
    h = hashlib.sha256(json.dumps(hashes,sort_keys=True).encode()).hexdigest()
    return np.stack(bars),np.stack(extra),h


def ratio(x):
    baseline = pd.Series(x).shift().rolling(72).median().to_numpy()
    return np.divide(x,baseline,out=np.full(len(x),np.nan),where=baseline>0)


def features(bars,extra):
    basic, detail = [], []
    for v, fields in zip(bars,extra):
        block = v.reshape(-1,5,5)
        close = block[:,-1,3]
        count, volume, buy = fields.reshape(-1,5,3).sum(axis=1).T
        with np.errstate(invalid='ignore',divide='ignore'):
            for lag in (1,3,12):
                basic.append(pd.Series(close).pct_change(lag,fill_method=None).to_numpy())
            basic.extend([(block[:,:,1].max(axis=1)-block[:,:,2].min(axis=1))/close,
                          buy/volume,ratio(volume)])
            detail.extend([ratio(count),ratio(volume/count),fields[4::5,0]/count])
    return np.column_stack(basic),np.column_stack(detail)


def select(intensity,valid):
    crossings = np.flatnonzero((intensity[1:]>=3)&(intensity[:-1]<3))+1
    indices = []
    for i in crossings:
        if valid[i] and (not indices or i-indices[-1]>=12):
            indices.append(i)
    return np.array(indices,dtype=int)


def simulate(grid,v,t,side,cost):
    take = side!=0
    a = account(grid,v,t[take],side[take],cost)
    rows = a.pop('ledger')
    a['long_n'] = sum(r['side']==1 for r in rows)
    a['short_n'] = len(rows)-a['long_n']
    a['h1'] = sum(r['net'] for r in rows if r['signal'][:7]<'2025-07')
    a['h2'] = a['net']-a['h1']
    a['stops'] = sum(r['reason']=='SL' for r in rows)
    assert abs(a['net']-a['gross']+a['fees']+a['impact']-a['funding'])<1e-8
    return a


def decisions(pred):
    best = pred.argmax(axis=1)
    return np.where(pred.max(axis=1)>0, 1-2*best, 0)


def run(bars,extra,h):
    v = bars[1]
    grid = pd.date_range('2023-01-01',periods=len(v),freq='min',tz='UTC')
    split = grid.get_loc(pd.Timestamp('2025-01-01',tz='UTC'))
    base,detail = features(bars,extra)
    full = np.column_stack((base,detail))
    idx = select(detail[:,3],np.isfinite(full).all(axis=1))
    idx = idx[(idx+1)*5+60<len(v)]
    t = (idx+1)*5
    assert (np.diff(t)>=60).all()
    train,test = t+60<split,t>=split
    def outcome(k,d):
        r = trade(v,int(k),d,1000,2)
        return r['net']*10000/(r['qty']*r['entry'])
    y = np.array([[outcome(k,d) for d in (1,-1)] for k in t])
    result = dict(source=str(h),train=int(train.sum()),test=int(test.sum()))
    errors = []
    choices = []
    for name,x in [('control',base),('intensity',full)]:
        p = []
        for label in y.T:
            m = HistGradientBoostingRegressor(max_iter=60,max_leaf_nodes=7,
                min_samples_leaf=40,random_state=7,early_stopping=False)
            m.fit(x[idx[train]],label[train])
            p.append(m.predict(x[idx[test]]))
        pred = np.column_stack(p)
        side = decisions(pred)
        choices.append(side)
        errors.append(((pred-y[test])**2).mean(axis=1))
        selected = side!=0
        r = dict(signals=int(selected.sum()),rmse_bp=float(np.sqrt(errors[-1].mean())))
        if selected.any():
            r['forecast_bp'] = float(pred[selected].max(axis=1).mean())
            r['actual_bp'] = float(y[test][selected, pred[selected].argmax(axis=1)].mean())
        for scenario,cost in [('base',1),('stress',2)]:
            r[scenario] = simulate(grid,v,t[test],side,cost)
        result[name] = r
    result['changed'] = int(sum(choices[0]!=choices[1]))
    result['paired_mse_delta'] = float((errors[1]-errors[0]).mean())
    return result


if __name__=='__main__':
    print(json.dumps(run(*inputs(Path(sys.argv[1]))),indent=2,allow_nan=False))
