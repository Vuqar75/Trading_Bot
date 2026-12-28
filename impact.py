"""Run with one local session cache root. No network."""
import os
import hashlib, sys
from pathlib import Path
import numpy as np
import pandas as pd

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

def signals(eth,btc):
    def group(frame):
        return frame.groupby(frame.index//300000).agg(high=('high','max'),low=('low','min'),close=('close','last'),q=('quote_volume','sum'))
    a,b=group(eth),group(btc)
    assert a.index.equals(b.index)
    prev=lambda v:v.shift(1).rolling(24)
    up=a.close>prev(a.high).max()
    down=a.close<prev(a.low).min()
    trigger=(up & ~up.shift(fill_value=False) & (b.close.diff()>0)).astype(int)-(down & ~down.shift(fill_value=False) & (b.close.diff()<0)).astype(int)
    ok=(a.q>=2*prev(a.q).median()) & (b.q>=2*prev(b.q).median())
    return pd.DataFrame(dict(side=trigger.where(ok,0),risk=prev(a.high-a.low).mean()))
btc=pd.concat([pd.read_csv(root/'minute/klines'/f'BTCUSDT-1m-{month}.zip') for month in months],ignore_index=True).set_index('open_time')
assert btc.index.equals(bars.index) and time[0]%300000==0
sig=signals(bars,btc)
cut=len(bars)//2//5*5
pd.testing.assert_frame_equal(sig.iloc[:cut//5],signals(bars.iloc[:cut],btc.iloc[:cut]))
def reflect(df):
    return df.assign(high=100000-df.low,low=100000-df.high,close=100000-df.close)
mirror=signals(reflect(bars),reflect(btc))
assert (sig.side==-mirror.side).all() and np.allclose(sig.risk,mirror.risk,equal_nan=True)
def fill(p,d,m):
    return (int(p)*(10000+d*2*m)+ (9999 if d>0 else 0))//10000


def outcome(i,d,risk,m):
    k=i+2
    raw=int(o[k])
    stop=raw-d*risk
    target=raw+2*d*risk
    entry=fill(raw,d,m)
    fee=.0005*m
    cap=d*(entry-fill(stop,-d,m))+fee*(entry+fill(stop,-d,m))
    total=0
    worst=0
    for j in range(k,k+61):
        if j>k:total+=fund[j]*100*d
        a,b=(l[j],h[j]) if d==1 else (h[j],l[j])
        if d*(o[j]-stop)<=0:p=o[j]
        elif d*(o[j]-target)>=0:p=target
        elif j==k+60:p=o[j]
        elif d*(a-stop)<=0:p=stop
        elif d*(b-target)>=0:p=target
        else:p=None
        adverse=o[j] if p is not None and (j==k+60 or d*(o[j]-stop)<=0 or d*(o[j]-target)>=0) else (max(stop,a) if d==1 else min(stop,a))
        worst=min(worst,d*(adverse-entry)-fee*entry-total)
        if p is None:continue
        out=fill(p,-d,m)
        gross=d*(p-raw)
        cost=d*(entry-raw+p-out)+fee*(entry+out)+total
        assert abs(gross-cost-(d*(out-entry)-fee*(entry+out)-total))<1e-7
        return j,entry,cap,gross,cost,worst

print('ETH digest',digest.hexdigest())
print('BTC digest',hashlib.sha256(b''.join(hashlib.sha256((root/'minute/klines'/f'BTCUSDT-1m-{month}.zip').read_bytes()).digest() for month in months)).hexdigest())
print('cost,period,side,signals,entries,mean_gross_bp,mean_net_bp,gross,costs,net,pf,account_dd_pct,without5')
for m in [1,2]:
    cash=peak=1000
    last=-1
    day=None
    dd=0
    rows=[]
    diag=[]
    for n in np.flatnonzero(sig.side):
        i=int(n)*5+4
        if i+62>=len(time):continue
        d=int(sig.side.iloc[n])
        risk=int(np.ceil(round(sig.risk.iloc[n]*100,8)))
        assert risk>0 and risk==int(np.ceil(round(np.mean(h[i-124:i-4].reshape(24,5).max(1)-l[i-124:i-4].reshape(24,5).min(1)),8)))
        end,entry,cap,g,cost,low=outcome(i,d,risk,m)
        period=int(time[i]+60000>=split)
        diag.append((period,d,g*10000/o[i+2],(g-cost)*10000/o[i+2]))
        if i<last or dd>=5:continue
        if day!=(time[i]+60000)//86400000:
            day=(time[i]+60000)//86400000
            opening=cash
        if cash<=opening*.99:continue
        q=min(int(min(100,cash)*100000/entry),int(cash*.0025*100000/cap))
        if q*entry<2000000:continue
        assert i+2>last and q*entry<=10000000 and q*cap<=cash*.0025*100000+1e-7
        last=end
        net=q*(g-cost)/100000
        dd=max(dd,100*(peak-cash-min(low*q/100000,net))/peak)
        cash+=net
        peak=max(peak,cash)
        rows.append((period,d,g*q/100000,cost*q/100000,net,dd))
    assert abs(cash-1000-sum(r[4] for r in rows))<1e-8
    for part in [0,1,2]:
        for side in [1,-1,0]:
            a1=[r for r in diag if (part==2 or r[0]==part) and (not side or side==r[1])]
            r1=[r for r in rows if (part==2 or r[0]==part) and (not side or side==r[1])]
            z=np.array([r[4] for r in r1])
            vals=[np.mean([r[2] for r in a1]),np.mean([r[3] for r in a1]),sum(r[2] for r in r1),sum(r[3] for r in r1),z.sum(),z[z>0].sum()/-z[z<0].sum() if (z<0).any() else np.nan,max((r[5] for r in r1),default=np.nan),z.sum()-sum(sorted(z)[-5:])]
            print(m,part,side,len(a1),len(r1),*[round(float(x),6) for x in vals],sep=',')
