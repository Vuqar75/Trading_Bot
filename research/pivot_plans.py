"""Offline-only double-pivot scanner, plan builder and walk-forward replay."""
import gzip
import json
import sys
from pathlib import Path

import numpy as np
import pandas as pd
from sklearn.ensemble import HistGradientBoostingClassifier, HistGradientBoostingRegressor

from research.v2_shock_full import load

SYMBOLS = ('BTCUSDT','ETHUSDT')
TICKS = (0.1,0.01)
MINIMUM = (50,20)
FEATURES = ['asset','bar','side','distance','difference','height','excess',
            'delay','volatility','hour','four','risk_bp','reward_bp']


def candles(v, width):
    x = v[:len(v)//width*width,:4].reshape(-1,width,4)
    return np.column_stack((x[:,0,0],x[:,:,1].max(1),x[:,:,2].min(1),x[:,-1,3]))


def pivots(series):
    x = np.lib.stride_tricks.sliding_window_view(series,5)
    return np.flatnonzero(x[:,2] < np.minimum(x[:,:2].min(1),x[:,3:].min(1)))+2


def scan(v, asset, width, d):
    # Use signed coordinates so the same geometry describes tops and bottoms.
    tick = TICKS[asset]
    b = np.rint(candles(v,width)/tick).astype(np.int64)
    lo,hi = (b[:,2],b[:,1]) if d==1 else (-b[:,1],-b[:,2])
    close = b[:,3]*d
    prev = np.r_[close[0],close[:-1]]
    atr = pd.Series(np.maximum(hi,prev)-np.minimum(lo,prev)).rolling(14).mean().values
    points = pivots(lo)
    for n in range(1,len(points)):
        first,second = map(int,points[n-1:n+1])
        distance = second-first
        if not 4 <= distance <= 36:
            continue
        confirmed = second+2
        a = atr[confirmed]
        diff = abs(lo[first]-lo[second])
        if not np.isfinite(a) or a<=0 or diff>.75*a:
            continue
        neck = int(hi[first+1:second].max())
        height = int(neck-max(lo[first],lo[second]))
        if height<1.5*a:
            continue
        stop = int(np.floor(min(lo[first],lo[second])-.25*a))
        # A later pivot can invalidate only after its two confirmation bars.
        end = min(len(close),second+13)
        if n+1<len(points):
            end = min(end,int(points[n+1])+2)
        for j in range(second+1,end):
            if lo[j]<=stop:
                break
            if close[j]<=neck:
                continue
            if j<confirmed:
                break
            t = (j+1)*width
            if t < 480:
                break
            def context(size):
                k = (t//size)*size
                return d*(v[k-1,3]/v[k-size-1,3]-1)
            if t<720:
                break
            if min(d*stop,d*(neck+height))<=0:
                break
            yield dict(t=t,asset=asset,bar=width,side=d,first=first*width,
                       second=second*width,distance=distance,difference=diff/a,
                       height=height/a,delay=j-second,excess=(close[j]-neck)/a,
                       volatility=a/abs(neck),hour=context(60),four=context(240),
                       entry=d*neck,stop=d*stop,target=d*(neck+height),
                       risk_bp=10000*(neck-stop)/abs(neck),
                       reward_bp=10000*height/abs(neck),
                       horizon=t+1+(3+distance)*width)
            break


def simulate(p, v, cost, equity=1000., *, rules=None):
    d,limit,stop,tp = p['side'],p['entry'],p['stop'],p['target']
    start = p['t']+1
    expiry = start+3*p['bar']
    tick,step,min_qty,minimum = rules if rules is not None else (TICKS[p['asset']],.001,.001,MINIMUM[p['asset']])
    fee = .0005*cost
    def exit_fill(price):
        return (int(price)*(10000-d*2*cost)+(9999 if d<0 else 0))//10000
    protected = exit_fill(stop)
    unit = tick*(d*(limit-protected)+fee*(limit+protected))
    lots = int(min(100/(limit*tick),min(equity,1000)*.0025/unit)/step)
    qty = lots*step
    if qty<min_qty or qty*limit*tick < minimum:
        return dict(reason='size',end=start)
    assert qty*unit<=min(equity,1000)*.0025+1e-8 and qty*limit*tick<=100+1e-8
    if d*(round(v[start,0]/tick)-limit)<=0:
        return dict(reason='not_passive',end=start)
    bad_idx,good_idx = (2,1) if d==1 else (1,2)
    for k in range(start,expiry):
        if d*(round(v[k,bad_idx]/tick)-limit)<0:
            break
    else:
        return dict(reason='expired',end=expiry)
    deadline = k+p['distance']*p['bar']
    funding = trough = 0.
    for j in range(k,deadline+1):
        o = round(v[j,0]/tick)
        if j>k:
            funding -= d*qty*v[j,4]
        if d*(o-stop)<=0:
            price,why = o,'SL'
        elif j>k and d*(o-tp)>=0:
            price,why = tp,'TP'
        elif j==deadline:
            price,why = o,'TIME'
        elif d*(round(v[j,bad_idx]/tick)-stop)<=0:
            price,why = stop,'SL'
        else:
            trough = min(trough,qty*tick*(d*(round(v[j,bad_idx]/tick)-limit)-fee*limit)+funding)
            if j>k and d*(round(v[j,good_idx]/tick)-tp)>=0:
                price,why = tp,'TP'
            else:
                continue
        out = exit_fill(price)
        gross = d*qty*tick*(price-limit)
        fees = qty*tick*fee*(limit+out)
        impact = qty*tick*d*(price-out)
        net = gross-impact-fees+funding
        assert abs(net-(qty*tick*d*(out-limit)-fees+funding))<1e-8
        return dict(reason=why,end=j+1,fill=k,qty=qty,exit=out*tick,net=net,
                    gross=gross,fees=fees,impact=impact,funding=funding,
                    bp=10000*net/(qty*tick*limit),low=min(trough,net))


def predict(plans, labels, boundary, next_boundary):
    train = [i for i,p in enumerate(plans) if p['horizon']<boundary]
    test = [i for i,p in enumerate(plans) if p['t']>=boundary and p['horizon']<next_boundary]
    x = pd.DataFrame(plans)[FEATURES]
    filled = [i for i in train if 'net' in labels[i]]
    opts = dict(max_iter=60,max_leaf_nodes=7,min_samples_leaf=50,
                early_stopping=False,random_state=7)
    chance = HistGradientBoostingClassifier(**opts).fit(x.iloc[train],
              ['net' in labels[i] for i in train]).predict_proba(x.iloc[test])[:,1]
    returns = HistGradientBoostingRegressor(**opts).fit(x.iloc[filled],
               [labels[i]['bp'] for i in filled]).predict(x.iloc[test])
    return dict(zip(test,zip(chance,returns))),dict(training=len(train),filled=len(filled))


def account(plans,bars,scores,ml,cost, *, runner=None):
    equity=peak=1000.
    day=busy=-1
    dd=0.
    ledger=[]
    skips={}
    def priority(i):
        p=plans[i]
        prob,ret=scores[i]
        return p['t'], -prob*ret if ml else 0,p['asset'],p['bar']
    for i in sorted(scores,key=priority):
        p=plans[i]
        t=p['t']
        if dd>=5:
            break
        if t<busy or (ml and scores[i][1]<=0):
            continue
        if t//1440!=day:
            day,opening=t//1440,equity
        if equity<=.99*opening:
            continue
        outcome=simulate(p,bars[p['asset']],cost,equity) if runner is None else runner(p,cost,equity)
        busy=outcome['end']
        if 'net' not in outcome:
            why=outcome['reason']
            skips[why]=skips.get(why,0)+1
            continue
        dd=max(dd,100*(peak-equity-outcome['low'])/peak)
        equity+=outcome['net']
        peak=max(peak,equity)
        ledger.append(dict(index=i,side=p['side'],asset=p['asset'],**outcome))
    net=np.array([r['net'] for r in ledger])
    assert abs(equity-1000-net.sum())<1e-7
    losses=-net[net<0].sum()
    return dict(n=len(net),long=sum(r['side']==1 for r in ledger),
                pf=net[net>0].sum()/losses if losses else None,dd=dd,skips=skips,
                without5=net.sum()-np.sort(net[net>0])[-5:].sum(),
                **{k:sum(r[k] for r in ledger) for k in ['gross','fees','impact','funding','net']},
                ledger=ledger)


def run(grid,bars,out):
    plans=sorted([p for a,v in enumerate(bars) for w in (5,15) for d in (1,-1)
                  for p in scan(v,a,w,d) if p['horizon']<len(grid)],key=lambda p:p['t'])
    labels=[simulate(p,bars[p['asset']],2) for p in plans]
    results={}
    scores={}
    for year in (2024,2025):
        start=grid.get_loc(pd.Timestamp(str(year),tz='UTC'))
        end=grid.get_loc(pd.Timestamp('2025',tz='UTC')) if year==2024 else len(grid)
        fold,info=predict(plans,labels,start,end)
        scores.update(fold)
        results[str(year)]={**info,'tested':len(fold),'positive':sum(int(b>0) for a,b in fold.values()),
                            'best_bp':max(b for a,b in fold.values())}
    for ml in (False,True):
        for cost in (1,2):
            results[('ml' if ml else 'all')+str(cost)]=account(plans,bars,scores,ml,cost)
    results['plans']=[]
    for i,(chance,ret) in scores.items():
        p=plans[i]
        a=p['asset']
        results['plans'].append(dict(index=i,utc=grid[p['t']].isoformat(),
            symbol=SYMBOLS[a],pattern='bottom' if p['side']==1 else 'top',
            bar=p['bar'],hold=p['bar']*p['distance'],entry=round(p['entry']*TICKS[a],2),
            stop=round(p['stop']*TICKS[a],2),target=round(p['target']*TICKS[a],2),
            probability=chance,stress_bp=ret,reason=labels[i]['reason'],
            realized_bp=labels[i].get('bp')))
    out.write_bytes(gzip.compress(json.dumps(results,allow_nan=False).encode(),mtime=0))


if __name__=='__main__':
    grid,bars,hashes=load(Path(sys.argv[1]))
    with gzip.open(Path(__file__).with_name('v2_shock_full.json.gz')) as archive:
        if hashes!=json.load(archive)['hashes']:
            raise ValueError('archive mismatch')
    run(grid,bars,Path(sys.argv[2]))
