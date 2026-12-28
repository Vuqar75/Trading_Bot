"""Run with one local session cache root. No network."""
import os
os.environ['OMP_NUM_THREADS']='2'
import hashlib, sys, json
from pathlib import Path
import numpy as np
import pandas as pd
from sklearn.ensemble import HistGradientBoostingRegressor

def prepare(root):
    global o,h,l,c,vol,buy,time,fund
    months=pd.period_range('2024-12','2025-12',freq='M')
    digest=hashlib.sha256()
    def load(folder,kind):
        frames=[]
        for month in months:
            path=root/folder/f'ETHUSDT-{kind}-{month}.zip'
            digest.update(hashlib.sha256(path.read_bytes()).digest())
            frames.append(pd.read_csv(path))
        return pd.concat(frames,ignore_index=True)

    bars=load('minute/klines','1m').set_index('open_time')
    marks=load('minute/markPriceKlines','1m').set_index('open_time')
    rates=load('fundingRate','fundingRate')
    rates.index=rates.calc_time//60000*60000
    assert rates.index.is_unique and len(rates)==396*3
    assert bars.index.is_unique and len(bars)==396*1440 and (np.diff(bars.index)==60000).all()
    assert marks.index.is_unique and marks.open.reindex(rates.index).notna().all()
    fund=(rates.last_funding_rate*marks.open.reindex(rates.index)).reindex(bars.index,fill_value=0).to_numpy()
    time=bars.index.to_numpy()
    split=pd.Timestamp('2025-07-01',tz='UTC').value//1000000
    o,h,l,c=np.rint(bars[['open','high','low','close']].to_numpy().T*100).astype('int64')
    vol=bars.volume.to_numpy()
    buy=bars.taker_buy_volume.to_numpy()

    assert digest.hexdigest() == '9c02ab079e26bb5f373aa5c69c346d698b5b5d1e40c8317cebb83b21a82a9c4c'
    ids=np.flatnonzero((bars.high>bars.high.shift().rolling(60).max())|(bars.low<bars.low.shift().rolling(60).min()))
    return {int(i):x for i in ids if (x:=features(i))}, split


def features(i):
    if i<61 or vol[i]<=0:return
    prev=slice(i-60,i)
    top=h[prev].max()
    bot=l[prev].min()
    if h[i]>top and l[i]<bot:return
    width=(h[prev]-l[prev]).mean()
    med=np.median(vol[prev])
    if width<=0 or med<=0:return
    if h[i]>top>c[i]:
        return [-1,buy[i]/vol[i],vol[i]/med,(h[i]-top)/width,(top-c[i])/width,c[i-1]/c[i-61]-1,time[i]//3600000%24]
    if l[i]<bot<c[i]:
        return [1,1-buy[i]/vol[i],vol[i]/med,(bot-l[i])/width,(c[i]-bot)/width,c[i-1]/c[i-61]-1,time[i]//3600000%24]

def fill(p,d,m):
    return (int(p)*(10000+d*2*m)+ (9999 if d>0 else 0))//10000


def path(i,d,m,passive):
    k=i+2
    raw=int(o[k])
    stop=int(l[i])*999//1000 if d==1 else (int(h[i])*1001+999)//1000
    if passive:
        price=int(l[i-60:i].min() if d==1 else h[i-60:i].max())
        if d*(raw-price)<=0:
            return None
        raw=price
    risk=d*(raw-stop)
    target=raw+2*d*risk
    if risk<=0 or target<=0:
        return None
    entry=raw if passive else fill(raw,d,m)
    if d*(target-entry)<=0:
        return None
    fee=.0005*m
    cap=d*(entry-fill(stop,-d,m))+fee*(entry+fill(stop,-d,m))
    if passive:
        hit=next((u for u in range(k,k+3) if (l[u]<raw if d==1 else h[u]>raw)),None)
        if hit is None:
            return dict(entry=entry,cap=cap,end=k+2,reason='expired')
        k=hit
    total=0
    worst=0
    for j in range(k,k+16):
        if j>k:
            total+=fund[j]*100*d
        a,b=(l[j],h[j]) if d==1 else (h[j],l[j])
        allow_tp=not passive or j>k
        if d*(o[j]-stop)<=0:
            p,why=o[j],'SL'
        elif allow_tp and d*(o[j]-target)>=0:
            p,why=target,'TP'
        elif j==k+15:
            p,why=o[j],'TIME'
        elif d*(a-stop)<=0:
            p,why=stop,'SL'
        elif allow_tp and d*(b-target)>=0:
            p,why=target,'TP'
        else:
            p=None
        adverse=o[j] if j==k+15 or d*(o[j]-stop)<=0 or (allow_tp and d*(o[j]-target)>=0) else (max(stop,a) if d==1 else min(stop,a))
        worst=min(worst,d*(adverse-entry)-fee*entry-total)
        if p is None:
            continue
        out=fill(p,-d,m)
        gross=d*(p-raw)
        fees=fee*(entry+out)
        slip=d*(entry-raw+p-out)
        net=gross-fees-slip-total
        assert abs(net-(d*(out-entry)-fees-total))<1e-7
        return dict(end=j,start=k,entry=entry,exit=out,cap=cap,gross=gross,fees=fees,
                    slip=slip,funding=-total,net=net,low=worst,reason=why)


def replay(signals,test,pred,paths,policy):
    cash=peak=1000.
    dd=0.
    last=-1
    day=None
    ledger=[]
    expired=0
    for i in test:
        d,share=signals[i][:2]
        if i<last or (policy=='share65' and share<.65) or (policy=='ml' and pred[i]<=0):
            continue
        if day!=(time[i]+60000)//86400000:
            day=(time[i]+60000)//86400000
            opening=cash
        if cash<=opening*.99 or dd>=5:
            continue
        r=paths.get(i)
        if not r:
            continue
        q=min(int(min(100,cash)*100000/r['entry']),int(cash*.0025*100000/r['cap']))
        if q*r['entry']<2000000:
            continue
        assert i+2>last and q*r['entry']<=10000000 and q*r['cap']<=cash*.0025*100000+1e-7
        last=r['end']
        if r['reason']=='expired':
            expired+=1
            continue
        amounts={key:q*r[key]/100000 for key in ('gross','fees','slip','funding','net')}
        dd=max(dd,100*(peak-cash-min(r['low']*q/100000,amounts['net']))/peak)
        cash+=amounts['net']
        peak=max(peak,cash)
        ledger.append(dict(signal_ms=int(time[i])+60000,side=d,qty=q/1000,reason=r['reason'],
                           entry=r['entry']/100,exit=r['exit']/100,**amounts))
    z=np.array([r['net'] for r in ledger])
    losses=-z[z<0].sum()
    return dict(n=len(z),expired=expired,long=sum(r['side']==1 for r in ledger),net=z.sum(),
                dd=dd,pf=z[z>0].sum()/losses if losses else None,
                without5=z.sum()-np.sort(z[z>0])[-5:].sum(),
                **{k:sum(r[k] for r in ledger) for k in ('gross','fees','slip','funding')},ledger=ledger)


def run(root):
    signals,split=prepare(root)
    test=[i for i in signals if time[i]+60000>=split]
    results={}
    for passive in (False,True):
        horizon=19 if passive else 17
        paths={m:{i:path(i,x[0],m,passive) for i,x in signals.items() if i+horizon<len(time)} for m in (1,2)}
        train=[i for i,r in paths[2].items() if time[i+horizon]<split and r and 'net' in r and time[r['end']+1]<split]
        assert max(i+horizon for i in train)<min(test)
        model=HistGradientBoostingRegressor(max_iter=60,max_leaf_nodes=7,min_samples_leaf=100,early_stopping=False,random_state=7)
        model.fit([signals[i] for i in train],[paths[2][i]['net']/paths[2][i]['entry'] for i in train])
        pred=dict(zip(test,model.predict([signals[i] for i in test])))
        trades=[i for i in test if paths[2].get(i) and 'net' in paths[2][i]]
        stats=pd.DataFrame([dict(i=i,side=signals[i][0],pred=pred[i]*10000,
                                 **{k+str(m):paths[m][i][k]*10000/paths[m][i]['entry']
                                    for m in (1,2) for k in ('gross','net','slip','fees','funding')}) for i in trades]).set_index('i')
        if not passive:
            market=stats
        summary=dict(train=len(train),test=len(test),filled=len(stats),positive=sum(int(y>0) for y in pred.values()),
                     max=max(pred.values())*10000,mean=stats.mean().to_dict(),
                     by_side=stats.groupby('side').mean().to_dict('index'),
                     deciles=stats.groupby(pd.qcut(stats.pred,10,duplicates='drop',labels=False)).mean().to_dict('index'),
                     matched_market=market.loc[stats.index.intersection(market.index)].mean().to_dict(),
                     matched_n=len(stats.index.intersection(market.index)))
        for m in (1,2):
            for policy in (('all','ml') if passive else ('all','share65','ml')):
                summary[policy+str(m)]=replay(signals,test,pred,paths[m],policy)
        results['passive' if passive else 'market']=summary
    return results


if __name__=='__main__':
    import gzip
    result=run(Path(sys.argv[1]))
    Path(sys.argv[2]).write_bytes(gzip.compress(json.dumps(result,allow_nan=False).encode(),mtime=0))
