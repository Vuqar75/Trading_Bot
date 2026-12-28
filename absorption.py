"""Run with one local session cache root. No network."""
import os
os.environ['OMP_NUM_THREADS']='2'
import hashlib, sys, tempfile, sqlite3
from pathlib import Path
import numpy as np
import pandas as pd
from sklearn.ensemble import HistGradientBoostingRegressor

root=Path(sys.argv[1])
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
def features(i):
    if i<60 or vol[i]<=0:return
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

def path(i,d,m):
    k=i+2
    raw=int(o[k])
    stop=int(l[i])*999//1000 if d==1 else (int(h[i])*1001+999)//1000
    risk=d*(raw-stop)
    target=raw+2*d*risk
    if risk<=0 or target<=0:return
    entry=fill(raw,d,m)
    if d*(target-entry)<=0:return
    fee=.0005*m
    cap=d*(entry-fill(stop,-d,m))+fee*(entry+fill(stop,-d,m))
    total=0
    worst=0
    for j in range(k,k+16):
        if j>k:total+=fund[j]*100*d
        a,b=(l[j],h[j]) if d==1 else (h[j],l[j])
        if d*(o[j]-stop)<=0:p=o[j]
        elif d*(o[j]-target)>=0:p=target
        elif j==k+15:p=o[j]
        elif d*(a-stop)<=0:p=stop
        elif d*(b-target)>=0:p=target
        else:p=None
        adverse=o[j] if p is not None and (j==k+15 or d*(o[j]-stop)<=0 or d*(o[j]-target)>=0) else (max(stop,a) if d==1 else min(stop,a))
        worst=min(worst,d*(adverse-entry)-fee*entry-total)
        if p is None:continue
        out=fill(p,-d,m)
        gross=d*(p-raw)
        cost=d*(entry-raw+p-out)+fee*(entry+out)+total
        return j,entry,cap,gross,cost,worst

ids=np.flatnonzero((bars.high>bars.high.shift().rolling(60).max())|(bars.low<bars.low.shift().rolling(60).min()))
signals={i:x for i in ids if i>=61 and (x:=features(i))}
assert len(signals)==len(set(signals))
train=[]
test=[]
for i,x in signals.items():
    if time[i]+60000>=split:
        test.append(i)
    elif i+17<len(time) and time[i+17]<split:
        r=path(i,x[0],2)
        if r and r[0]+1<len(time) and time[r[0]+1]<split:
            train.append((int(i),(r[3]-r[4])/r[1]))
assert max(i+17 for i,_ in train)<min(test)
with tempfile.TemporaryDirectory() as temp:
    with sqlite3.connect(str(Path(temp)/'labels.db')) as db:
        db.execute('create table labels(i integer primary key,y real)')
        db.executemany('insert into labels values(?,?)',train)
        train=db.execute('select i,y from labels order by i').fetchall()
    db.close()
model=HistGradientBoostingRegressor(max_iter=60,max_leaf_nodes=7,min_samples_leaf=100,early_stopping=False,random_state=7)
model.fit([signals[i] for i,_ in train],[y for _,y in train])
pred=model.predict([signals[i] for i in test])
for i in test[::501]:
    old=signals[i]
    assert old[2]==vol[i]/np.median(vol[i-60:i])
    assert old[5]==c[i-1]/c[i-61]-1
    assert old[3]>0 and old[4]>0
    assert fill(10000,1,1)-10000==10000-fill(10000,-1,1)
    assert old[1]==(buy[i]/vol[i] if old[0]<0 else 1-buy[i]/vol[i])
print('positive forecasts',int((pred>0).sum()),'max',float(pred.max()))
print('archives',digest.hexdigest(),'train',len(train),'test',len(test))
print('policy,multiplier,long,short,net,costs,pf,dd_pct,without5')
for mode in ['all','share65','ml']:
 for m in [1,2]:
    cash=peak=1000
    dd=0
    last=-1
    day=None
    results=[]
    for i,y in zip(test,pred):
        d,share=signals[i][:2]
        if i+17>=len(time) or i<last:continue
        if mode=='share65' and share<.65 or mode=='ml' and y<=0:continue
        if day!=(time[i]+60000)//86400000:
            day=(time[i]+60000)//86400000
            opening=cash
        if cash<=opening*.99 or dd>=5:continue
        r=path(i,d,m)
        if not r:continue
        end,entry,cap,g,cost,low=r
        q=int(min(100,cash)*100000/entry)
        q=min(q,int(cash*.0025*100000/cap))
        if q*entry<2000000:continue
        assert i+2>last and q*entry<=10000000 and q*cap<=cash*.0025*100000+1e-7
        last=end
        net=q*(g-cost)/100000
        dd=max(dd,100*(peak-cash-min(low*q/100000,net))/peak)
        cash+=net
        peak=max(peak,cash)
        results.append((d,net,cost*q/100000))
    z=np.array([r[1] for r in results])
    n=sum(int(r[0]==1) for r in results)
    print(mode,m,n,len(z)-n,*[round(float(x),7) for x in (z.sum(),sum(r[2] for r in results),z[z>0].sum()/-z[z<0].sum() if (z<0).any() else np.nan,dd,z.sum()-sum(sorted(z)[-5:]))],sep=',')


