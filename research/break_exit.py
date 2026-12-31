"""python -m research.break_exit /tmp/exit25"""
import hashlib
import json
import sys
from pathlib import Path

import numpy as np
import pandas as pd
from sklearn.linear_model import Ridge
from sklearn.pipeline import make_pipeline
from sklearn.preprocessing import StandardScaler

from research.failed_break import Q, net, replay
from research.break_admission import ceiling

ROOT = Path(__file__).parent


def load(root):
    expected = json.loads((ROOT/'break_summary.json').read_text())['hashes']
    frames = []
    for m in range(1,13):
        p = root/f'ETHUSDT-1m-2025-{m:02}.zip'
        assert hashlib.sha256(p.read_bytes()).hexdigest() == expected[p.name]
        frames.append(pd.read_csv(p,usecols=[0,1,2,3,4,5,9]))
    df = pd.concat(frames)
    df.columns = ['t','o','h','l','c','v','buy']
    df.index = pd.to_datetime(df.pop('t'),utc=True,unit='ms')
    assert df.index.is_unique and df.index.is_monotonic_increasing
    return df


def exit_at(a,s,p,tp,i,k):
    """Exit on open k unless protection has already closed the trade."""
    assert i+2 <= k <= 12
    stop = p*(1-.0065*s)
    for j in range(i,k):
        op,hi,lo = a[j,:3]
        if (lo<=stop if s==1 else hi>=stop):
            worst = min(op,stop) if s==1 else max(op,stop)
            return j,'SL',stop if j==i else worst
        if j>i and (hi>=tp if s==1 else lo<=tp):
            return j,'TP',tp
    op = a[k,0]
    if k<12:
        if s*(op-stop)<=0:
            return k,'SL',op
        if s*(op-tp)>=0:
            return k,'TP',tp
    return k,'EARLY' if k<12 else 'TIME',op


def vector(window,s,p,i):
    op,hi,lo,c,v,buy = window[-1]
    assert len(window)==31 and min(window[:,4])>0
    return [s,s*(c/p-1),s*(c/op-1),(hi-lo)/p,s*(2*buy/v-1),
            v/window[:-1,4].mean(),i]


def dataset(bars,signals):
    records,features = [],[]
    for r in signals.itertuples():
        s,p,tp,i = r.side,r.entry,r.tp,r.minute
        frame = bars.reindex(pd.date_range(r.utc-pd.Timedelta(minutes=30),periods=43,freq='min'))
        assert not frame.isna().any().any()
        a = frame.to_numpy()[30:]
        orig,minute,ref = replay(a,s,p,tp)
        assert (orig,minute)==(r.reason,i) and abs(ref-r.exit_ref)<1e-9
        paths = [exit_at(a,s,p,tp,i,k) for k in range(i+2,13)]
        j,reason,price = paths[-1]
        assert reason==r.reason and abs(price-r.exit_ref)<1e-8
        x = vector(frame.iloc[i:i+31].to_numpy(),s,p,i)
        features.append(x)
        record = dict(utc=r.utc,side=s,entry=p,minute=i,alive=j>i,
                      early_reason=paths[0][1],early_minute=paths[0][0],original=reason,
                      rule=j>i and x[1]<0 and x[4]<0)
        for mode,m in [('base',1),('stress',2)]:
            v = [net(s,p,px,m) for _,_,px in paths]
            assert abs(v[-1]-getattr(r,mode))<1e-9
            record.update({mode:v[-1],mode+'_early':v[0],mode+'_best':max(v)})
        records.append(record)
    return pd.DataFrame(records),np.asarray(features)


def evaluate(d,x):
    train = d.utc.dt.month.le(6)&d.alive
    test = d.utc.dt.month.gt(6)
    assert d.utc[train].max()+pd.Timedelta(minutes=12)<d.utc[test].min()
    target = (d.stress_early-d.stress)*10000/(Q*d.entry)
    model = make_pipeline(StandardScaler(),Ridge(alpha=10)).fit(x[train],target[train])
    t = d.loc[test].copy()
    t['prediction'] = np.nan
    t.loc[t.alive,'prediction'] = model.predict(x[test & d.alive])
    t['ml'] = t.prediction.gt(0)
    report = dict(training=int(train.sum()),test=len(t))
    for name in ('original','rule','ml','best','wait'):
        stats = report[name] = {}
        for mode in ('base','stress'):
            v = t[mode]
            if name in ('ml','rule'):
                v = v.where(~t[name],t[mode+'_early'])
                stats['requests']=int(t[name].sum())
                stats['early']=int((t[name]&t.early_reason.eq('EARLY')).sum())
            elif name=='best':
                v = t[mode+'_best']
            elif name=='wait':
                v = v*0
            curve = np.r_[1000,1000+v.cumsum()]
            peak = np.maximum.accumulate(curve)
            stats[mode]=dict(net=v.sum(),without_best=v.sum()-v.max(),
                             dd_pct=100*max((peak-curve)/peak),
                             quarters=[v[t.utc.dt.quarter==i].sum() for i in (3,4)],
                             sides=[v[t.side==s].sum() for s in (1,-1)])
    report["joint40"] = {m:ceiling(t[m+"_best"]) for m in ("base","stress")}
    return report,t


if __name__=='__main__':
    f = pd.read_csv(ROOT/'break_events.csv',parse_dates=['utc'])
    d,x = dataset(load(Path(sys.argv[1])),f[f.minute>0])
    report,t = evaluate(d,x)
    t.to_csv(ROOT/'break_exit_test.csv',index=False)
    (ROOT/'break_exit_result.json').write_text(json.dumps(report,indent=2)+'\n')
    for key in ('original','rule','ml','best'):
        r=report[key]
        print(key,r.get('early'),r['base']['net'],r['stress'])
