"""python -m research.failed_break MINUTE_DIR OUTPUT_DIR"""
import hashlib
import json
import math
import sys
from pathlib import Path

import numpy as np
import pandas as pd
from sklearn.linear_model import Ridge
from sklearn.pipeline import make_pipeline
from sklearn.preprocessing import StandardScaler

Q = .020


def load(root, sym, hashes):
    parts = []
    for year in range(2023, 2026):
        for month in range(1, 13):
            p = root/f'{sym}USDT-1m-{year}-{month:02}.zip'
            hashes[p.name] = hashlib.sha256(p.read_bytes()).hexdigest()
            parts.append(pd.read_csv(p,usecols=[0,1,2,3,4,5,9]))
    f = pd.concat(parts)
    f.columns = ['t','o','h','l','c','v','buy']
    f.index = pd.to_datetime(f.pop('t'),unit='ms',utc=True)
    assert f.index.is_unique and f.index.is_monotonic_increasing
    ix = pd.date_range('2023-01-01','2026-01-01',freq='min',inclusive='left',tz='UTC')
    return f.where(f.v>0).reindex(ix).to_numpy()


def signal(e,b):
    levels = []
    for a in (e,b):
        levels.append((a[:30,1].max(),a[:30,2].min(),a[30:,1].max(),a[30:,2].min()))
    hi,lo,h,l = levels[0]
    bh,bl,x,y = levels[1]
    close = e[-1,3]
    short = h>=hi*1.001 and x<=bh
    long = l<=lo*.999 and y>=bl
    if not lo<close<hi or short==long:
        return
    side,entry,tp,ext = (1,lo,hi,l) if long else (-1,hi,lo,h)
    vol = e[30:,4].sum()
    features = [side,side*(entry-ext)/entry,side*(close-entry)/entry,(hi-lo)/entry,
                side*(close/e[30,0]-1),side*(b[-1,3]/b[30,0]-1),
                vol*6/e[:30,4].sum(),side*(2*e[30:,5].sum()/vol-1),
                np.std(np.diff(np.log(e[:30,3])))]
    return side,entry,tp,features


def exit_price(s,out,m):
    adverse = out*(1-s*.0005*m)
    return (math.floor if s==1 else math.ceil)(adverse*100)/100


def net(s,p,out,m):
    fill = exit_price(s,out,m)
    return Q*((fill-p)*s-.0005*m*(fill+p))


def replay(a,s,p,tp):
    if (a[1,0]-p)*s<=0:
        return 'CROSSED',0,0
    stop = p*(1-s*.0065)
    for i in range(1,4):
        if (a[i,2]<p if s==1 else a[i,1]>p):
            break
    else:
        return 'EXPIRED',0,0
    for j in range(i,12):
        op,hi,lo = a[j,:3]
        if (lo<=stop if s==1 else hi>=stop):
            worst = min(stop,op) if s==1 else max(stop,op)
            return 'SL',i,stop if j==i else worst
        if j>i and (hi>=tp if s==1 else lo<=tp):
            return 'TP',i,tp
    return 'TIME',i,a[12,0]


def run(root,out):
    hashes = {}
    e,b = [load(root,s,hashes) for s in ('ETH','BTC')]
    start = pd.Timestamp('2023-01-01',tz='UTC')
    rows, xx = [], []
    skipped = 0
    for i in range(45,len(e)-12,15):
        if not (np.isfinite(e[i-35:i+13]).all() and np.isfinite(b[i-35:i]).all()):
            skipped += 1
            continue
        sig = signal(e[i-35:i],b[i-35:i])
        if sig is None:
            continue
        s,p,tp,features = sig
        if not 20<=p*Q<=100 or net(s,p,p*(1-s*.0065),2)<-2.5:
            continue
        reason,minute,price = replay(e[i:i+13],s,p,tp)
        xx.append(features)
        rows.append(dict(utc=str(start+pd.Timedelta(minutes=i)),side=s,entry=p,tp=tp,
                         open1=e[i+1,0],reason=reason,minute=minute,exit_ref=price,
                         base=net(s,p,price,1) if minute else 0,
                         stress=net(s,p,price,2) if minute else 0))
    df = pd.DataFrame(rows)
    train = df.utc.str[:4]<'2025'
    X = np.array(xx)
    model = make_pipeline(StandardScaler(),Ridge(alpha=10))
    model.fit(X[train],(df.stress*10000/(Q*df.entry))[train])
    test = df[~train].copy()
    test['pred_bp'] = model.predict(X[~train])
    test.to_csv(out/'break_events.csv',index=False)
    result = dict(training=int(train.sum()), skipped=skipped, hashes=hashes)
    for model_name,group in [('all',test),('ml',test[test.pred_bp>0])]:
        info = result[model_name] = dict(signals=len(group),reasons=group.reason.value_counts().to_dict())
        for mode in ('base','stress'):
            f = group[group.minute>0]
            v = f[mode]
            curve = np.r_[1000,1000+v.cumsum()]
            peak = np.maximum.accumulate(curve)
            info[mode] = dict(n=len(f),net=v.sum(),dd_pct=max((peak-curve)/peak)*100,
                              without_best=v.sum()-v.max() if len(f) else 0,
                              half=[v[f.utc.str[5:7]<= '06'].sum(),v[f.utc.str[5:7]> '06'].sum()],
                              sides={str(s):[int((f.side==s).sum()),v[f.side==s].sum()] for s in (1,-1)})
        print(model_name,info)
    (out/'break_summary.json').write_text(json.dumps(result,indent=2)+'\n')


if __name__ == '__main__':
    run(*map(Path,sys.argv[1:]))
