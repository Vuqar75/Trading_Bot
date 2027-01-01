"""Run offline with two directories of 2025 kline and bookDepth zip files."""
import hashlib
import json
import sys
from pathlib import Path

import numpy as np
import pandas as pd
from sklearn.linear_model import Ridge
from sklearn.metrics import roc_auc_score
from sklearn.pipeline import make_pipeline
from sklearn.preprocessing import StandardScaler

from research.break_exit import load, ROOT
from research.failed_break import Q, exit_price, net


def depth_features(book,t):
    def sample(cut):
        i = book.index.searchsorted(cut,side='right')-1
        if i<0 or (cut-book.index[i]).total_seconds()>60:
            return None
        b,a,b5,a5 = book.iloc[i]
        if not (0<b<=b5 and 0<a<=a5):
            return None
        return (b-a)/(b+a), b+a, (b5-a5)/(b5+a5), book.index[i]
    now,old = [sample(t-pd.Timedelta(seconds=s)) for s in (5,125)]
    if now is None or old is None:
        return None
    return [now[0],now[0]-old[0],np.log(now[1]/old[1]),now[0]-now[2]],now[3],old[3]


def trade(path,s,m):
    if not s:
        return 'WAIT',0.
    p = exit_price(-s,path[0,0],m)
    stop,tp = p*(1-.006*s),p*(1+.012*s)
    if not 20<=Q*p<=100 or net(s,p,stop,m)<-2.50:
        return 'BLOCK',0.
    for op,hi,lo in path[:-1,:3]:
        if (lo<=stop if s==1 else hi>=stop):
            return 'SL',net(s,p,min(stop,op) if s==1 else max(stop,op),m)
        if (hi>=tp if s==1 else lo<=tp):
            return 'TP',net(s,p,tp,m)
    return 'TIME',net(s,p,path[-1,0],m)


def data(bars,folder):
    records,features,paths,hashes = [],[],[],{}
    for m in range(1,13):
        for day in (1,8,15,22):
            date=f'2025-{m:02}-{day:02}'
            p=folder/f'ETHUSDT-bookDepth-{date}.zip'
            hashes[p.name]=hashlib.sha256(p.read_bytes()).hexdigest()
            df=pd.read_csv(p)
            df.timestamp=pd.to_datetime(df.timestamp,utc=True)
            book=df.pivot(index='timestamp',columns='percentage',values='depth')[[-1,1,-5,5]].sort_index()
            assert (book.index.strftime('%Y-%m-%d')==date).all()
            a=bars.reindex(pd.date_range(date,periods=1440,freq='min',tz='UTC')).to_numpy()
            for i in range(15,1440,15):
                t=pd.Timestamp(date,tz='UTC')+pd.Timedelta(minutes=i)
                d=depth_features(book,t)
                if d is None or not np.isfinite(a[i-5:i+12]).all() or min(a[i-5:i+12,4])<=0:
                    continue
                v,now,old=d
                b=a[i-5:i]
                path=a[i+1:i+12]
                move=10000*(b[-1,3]/b[0,0]-1)
                x=[move,np.linalg.norm(np.diff(np.log(np.r_[b[0,0],b[:,3]]))),
                   (b[:,1].max()-b[:,2].min())/b[0,0],2*b[:,5].sum()/b[:,4].sum()-1]
                features.append(x+v)
                records.append(dict(time=t,now=now,old=old,move=move,
                                    target=10000*(path[-1,0]/path[0,0]-1)))
                paths.append(path)
    return pd.DataFrame(records),np.asarray(features),np.asarray(paths),hashes


def predict(x,y,train):
    model=make_pipeline(StandardScaler(),Ridge(alpha=10))
    return model.fit(x[train],y[train]).predict(x[~train])


def simulate(frame,paths,side,m,label):
    results=[trade(path,int(s),m) for path,s in zip(paths,side,strict=True)]
    reasons,v=map(np.asarray,zip(*results))
    frame[label+'_reason']=reasons
    frame[label+'_net']=v
    curve=np.r_[1000,1000+v.cumsum()]
    peak=np.maximum.accumulate(curve)
    fills=np.isin(reasons,['TP','SL','TIME'])
    return dict(n=int(sum(fills)),blocks=int(sum(reasons=='BLOCK')),net=v.sum(),
                without_best=v.sum()-max(v[fills]) if any(fills) else 0.,
                dd_pct=100*max((peak-curve)/peak),
                sides=[[int(sum(fills&(side==s))),v[side==s].sum()] for s in (1,-1)],
                quarters=[v[frame.time.dt.quarter==q].sum() for q in (3,4)])


def run(bars,folder):
    df,x,paths,hashes=data(bars,folder)
    train=df.time.dt.month.le(6).to_numpy()
    assert df.time[train].max()+pd.Timedelta(minutes=11)<df.time[~train].min()
    test=df.loc[~train].copy()
    stats=dict(train=int(train.sum()),test=len(test),hashes=hashes)
    for key,z in [('price_flow',x[:,:4]),('depth',x)]:
        y=predict(z,df.target.to_numpy(),train)
        test[key]=y
        test[key+'_error']=abs(test.target-y)
        stats[key]=dict(mae=test[key+'_error'].mean(),auc=roc_auc_score(test.target>0,y),
                        min=y.min(),max=y.max())
    stats['daily_delta']=(test.depth_error-test.price_flow_error).groupby(test.time.dt.strftime('%F')).mean().to_dict()
    for key in ['price_flow','depth','simple','wait']:
        if key=='simple':
            side=np.where(abs(test.move)>=40,np.sign(test.move),0)
        elif key=='wait':
            side=np.zeros(len(test))
        else:
            side=np.where(abs(test[key])>40,np.sign(test[key]),0)
        test[key+'_side']=side
        for m,name in [(1,'base'),(2,'stress')]:
            stats.setdefault(key,{})[name]=simulate(test,paths[~train],side,m,key+'_'+name)
    test.to_csv(ROOT/'depth_pulse_test.csv',index=False)
    (ROOT/'depth_pulse.json').write_text(json.dumps(stats,indent=2)+'\n')


if __name__=='__main__':
    run(load(Path(sys.argv[1])),Path(sys.argv[2]))
