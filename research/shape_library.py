"""Offline causal BTC/ETH formation scanner. All prices inside plans are ticks."""
import gzip
import json
import sys
from collections import Counter
from pathlib import Path

import numpy as np
import pandas as pd
from sklearn.cluster import MiniBatchKMeans
from sklearn.ensemble import HistGradientBoostingClassifier, HistGradientBoostingRegressor

from research.pivot_plans import candles, pivots, TICKS, SYMBOLS, simulate, account, load


def rr(d, entry, stop, target):
    def net(p):
        out = (int(p)*(10000-d*4)+(9999 if d<0 else 0))//10000
        return d*(out-entry)-.001*(out+entry)
    if min(entry,stop,target)<=0 or d*(entry-stop)<=0 or d*(target-entry)<=0:
        return 0
    return net(target)/-net(stop)


def levels(lo,hi,c,atr):
    # Signed prices turn the short case into the same upward breakout.
    def blocks(x, size, op):
        return pd.Series(x).shift(1).rolling(size).agg(op).to_numpy()
    top,bot=blocks(hi,6,'max'),blocks(lo,6,'min')
    pole=np.roll(c,7)-np.roll(c,13)
    valid=((pole>=3*atr)&(top-bot<=.6*pole)&(bot>=np.roll(c,7)-pole/2)
           &(np.roll(c,1)<np.roll(c,6))&(c>top))
    for i in np.flatnonzero(valid):
        yield 'flag',int(i),top[i],bot[i],pole[i],12
    top,bot=blocks(hi,4,'max'),blocks(lo,4,'min')
    h1,h2=np.roll(top,8),np.roll(top,4)
    l1,l2=np.roll(bot,8),np.roll(bot,4)
    valid=((h1>h2)&(h2>top)&(l1<l2)&(l2<bot)&(top-bot<=.65*(h1-l1))&(c>top))
    for i in np.flatnonzero(valid):
        yield 'triangle',int(i),top[i],bot[i],h1[i]-l1[i],12
    p=pivots(lo)
    for n in range(2,len(p)):
        a,b,e=map(int,p[n-2:n+1])
        if not (4<=b-a<=24 and 4<=e-b<=24):
            continue
        vol=atr[e+2]
        if not np.isfinite(vol) or abs(lo[a]-lo[e])>vol or min(lo[a],lo[e])-lo[b]<.75*vol:
            continue
        u=a+1+int(np.argmax(hi[a+1:b]))
        v=b+1+int(np.argmax(hi[b+1:e]))
        if abs(hi[v]-hi[u])>vol:
            continue
        def neck(j):
            return hi[u]+(hi[v]-hi[u])*(j-u)/(v-u)
        end=min(e+13,len(c),int(p[n+1])+2 if n+1<len(p) else len(c))
        for j in range(e+1,end):
            if lo[j]<=lo[e]-.25*vol:
                break
            if c[j]>neck(j):
                if j>=e+2:
                    yield 'shoulders',j,np.ceil(neck(j)),lo[e],neck(b)-lo[b],e-a
                break
    for i in range(23,len(c),12):
        if c[i]>c[i-6] and atr[i]>0:
            yield 'learned',i,c[i]-np.ceil(.5*atr[i]),lo[i-5:i+1].min(),hi[i-23:i+1].max()-lo[i-23:i+1].min(),12


def scan(v,asset,width,d,*,tick=None,aggregated=False):
    tick=TICKS[asset] if tick is None else tick
    stride=width if aggregated else 1
    b=np.rint((v[:,:4] if aggregated else candles(v,width))/tick).astype(np.int64)
    lo,hi=(b[:,2],b[:,1]) if d==1 else (-b[:,1],-b[:,2])
    close=b[:,3]*d
    previous=np.r_[close[0],close[:-1]]
    atr=pd.Series(np.maximum(hi,previous)-np.minimum(lo,previous)).rolling(14).mean().values
    for kind,i,neck,edge,height,hold in levels(lo,hi,close,atr):
        t=(i+1)*width
        if t<720 or i<24 or atr[i]<=0:
            continue
        entry=d*int(neck)
        stop=d*int(np.floor(edge-.25*atr[i]))
        target=d*int(np.floor(neck+height))
        ratio=rr(d,entry,stop,target)
        if ratio<1.5:
            continue
        def context(size):
            k=t//size*size
            return d*(v[k//stride-1,3]/v[(k-size)//stride-1,3]-1)
        seq=close[i-23:i+1]
        yield dict(kind=kind,asset=asset,side=d,bar=width,t=t,distance=hold,
                   horizon=t+1+width*(3+hold),entry=entry,stop=stop,target=target,
                   rr=ratio,volatility=atr[i]/entry,height=height/atr[i],
                   gap=(close[i]-neck)/atr[i],hour=context(60),four=context(240),
                   shape=(seq-seq.min())/max(1,np.ptp(seq)))


def evaluate(plans,bars,years,learned):
    ordered=sorted(plans,key=lambda p:p['t'])
    labels=[simulate(p,bars[p['asset']],2) for p in ordered]
    x=pd.get_dummies(pd.DataFrame(ordered)[['asset','side','bar','distance','rr',
               'volatility','height','gap','hour','four','kind']],columns=['kind']).to_numpy(dtype=float)
    y=np.array([r.get('bp',np.nan) for r in labels])
    times=np.array([p['t'] for p in ordered])
    ends=np.array([p['horizon'] for p in ordered])
    scores={}
    simple={}
    folds=[]
    clusters={}
    for start,end in zip(years,years[1:]):
        train=ends<start
        test=np.flatnonzero((times>=start)&(ends<end))
        filled=train&np.isfinite(y)
        assert ends[train].max()<times[test].min()
        opts=dict(max_iter=60,max_leaf_nodes=7,min_samples_leaf=50,early_stopping=False,random_state=7)
        def fit(z):
            chance=HistGradientBoostingClassifier(**opts).fit(z[train],np.isfinite(y[train]))
            net=HistGradientBoostingRegressor(**opts).fit(z[filled],y[filled])
            return dict(zip(map(int,test),zip(chance.predict_proba(z[test])[:,1],net.predict(z[test]))))
        vanilla=fit(x)
        simple.update(vanilla)
        if learned:
            shape=np.stack([p['shape'] for p in ordered])
            km=MiniBatchKMeans(n_clusters=32,n_init=3,random_state=7,batch_size=512).fit(shape[train])
            ids=km.predict(shape)
            clusters.update({int(i):int(ids[i]) for i in test})
            fold=fit(np.column_stack([x,np.eye(32)[ids]]))
        else:
            fold=vanilla
        folds.append(dict(train=int(train.sum()),filled=int(filled.sum()),test=len(test),
                          positive=sum(int(ret>0) for prob,ret in fold.values())))
        scores.update(fold)
    result=dict(folds=folds,counts=dict(Counter(ordered[i]['kind'] for i in scores)))
    for name,s,ml in [('all',scores,False),('ml',scores,True)]+([('no_cluster',simple,True)] if learned else []):
        for cost in (1,2):
            result[name+str(cost)]=account(ordered,bars,s,ml,cost)
    result['decisions']=[]
    for i,(prob,net) in scores.items():
        p=ordered[i]
        a=p['asset']
        result['decisions'].append(dict(index=i,minute=p['t'],side=p['side'],bar=p['bar'],
            kind=p['kind'],symbol=SYMBOLS[a],cluster=clusters.get(i),hold=p['bar']*p['distance'],
            entry=round(p['entry']*TICKS[a],2),stop=round(p['stop']*TICKS[a],2),
            target=round(p['target']*TICKS[a],2),probability=prob,forecast_bp=net,
            rr=p['rr'],outcome=labels[i]['reason'],net_bp=labels[i].get('bp')))
    return result


def run(grid,bars,out):
    plans=[p for a,v in enumerate(bars) for w in [5,15] for d in [1,-1]
           for p in scan(v,a,w,d) if p['horizon']<len(grid)]
    years=[grid.get_loc(pd.Timestamp(str(year),tz='UTC')) for year in [2024,2025]]+[len(grid)]
    result={}
    for learned in (False,True):
        part=[p for p in plans if (p['kind']=='learned')==learned]
        result['shapes' if learned else 'classic']=evaluate(part,bars,years,learned)
    out.write_bytes(gzip.compress(json.dumps(result,allow_nan=False).encode(),mtime=0))


if __name__=='__main__':
    grid,bars,hashes=load(Path(sys.argv[1]))
    with gzip.open(Path(__file__).with_name('v2_shock_full.json.gz')) as archive:
        if hashes!=json.load(archive)['hashes']:
            raise ValueError('archive mismatch')
    run(grid,bars,Path(sys.argv[2]))
