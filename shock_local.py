"""Local USD-M monthly archives. Pass session cache root as first argument."""
import sys
from pathlib import Path
import pandas as pd
import numpy as np
from math import floor,ceil
root=Path(sys.argv[1])
def read(folder,pattern):
    return pd.concat([pd.read_csv(p) for p in sorted((root/folder).glob(pattern+'202[345]-??.zip'))])
bars=[]
for symbol in ['BTCUSDT','ETHUSDT']:
    p=read('minute/klines',symbol+'-1m-').set_index('open_time')
    m=read('minute/markPriceKlines',symbol+'-1m-').set_index('open_time')
    f=read('fundingRate',symbol+'-fundingRate-')
    f.index=f.calc_time//60000*60000
    assert p.index.is_unique and f.index.is_unique
    p['fund']=f.last_funding_rate*m.open.reindex(f.index)
    assert p.fund.count()==len(f)
    bars.append(p[['open','high','low','close','fund']].fillna({'fund':0}))
idx=bars[0].index.intersection(bars[1].index).sort_values()
assert len(idx)==396*1440 and (np.diff(idx)==60000).all()
a,b=[x.loc[idx].to_numpy() for x in bars]
x,y=[v[:,3]/np.roll(v[:,3],15)-1 for v in (a,b)]
signals=np.flatnonzero(((x>=.02)&(y>=.02))|((x<=-.02)&(y<=-.02)))
events=[]
next_ok=15
for i in signals:
    if i<next_ok:continue
    next_ok=i+60
    btc=abs(x[i])>=abs(y[i])
    v,tick,step=(a,.1,.001) if btc else (b,.01,.001)
    d=-1 if x[i]>0 else 1
    start,signal=v[i-15,3],v[i,3]
    j=next((j for j in range(i+1,min(i+6,len(idx))) if d*(v[j,3]-signal)>=abs(signal-start)/4),None)
    k=None if j is None or d*(v[j,3]-start)>=0 or j+32>=len(idx) else j+2
    events.append((i,d,v,tick,step,j,k,btc))
def trade(e,control,cost,equity):
    i,d,v,t,step,j,k,btc=e
    if k is None:return
    raw=v[k,0]
    stop=floor(v[i-14:j+1,2].min()*.999/t)*t if d==1 else ceil(v[i-14:j+1,1].max()*1.001/t)*t
    risk=d*(raw-stop)
    if risk<=0 or raw-risk<=0:return
    side=-d if control else d
    fee,slip=.0005*cost,.0002*cost
    def fill(price,s):
        return (ceil if s>0 else floor)(price*(1+s*slip)/t)*t
    entry=fill(raw,side)
    sl=raw-side*risk
    tp=raw+2*side*risk
    if side*(tp-entry)<=0:return
    worst=max(abs(fill(raw+risk,-1)-raw),abs(fill(raw-risk,1)-raw))+abs(entry-raw)+fee*(entry+raw+risk+t)
    qty=floor(min(100/max(fill(raw,1),raw),equity*.0025/worst)/step)*step
    if qty*raw<(100 if btc else 20):return
    fund=0
    low=0
    for u in range(k,k+31):
        o,h,l,_,f=v[u]
        if u>k:fund+=side*f
        adverse,favorable=(l,h) if side==1 else (h,l)
        low=min(low,qty*(side*((max(adverse,sl) if side==1 else min(adverse,sl))-entry)-fund-fee*entry))
        if side*(o-sl)<=0:price=o
        elif side*(o-tp)>=0:price=tp
        elif u==k+30:price=o
        elif side*(adverse-sl)<=0:price=sl
        elif side*(favorable-tp)>=0:price=tp
        else:continue
        gross=qty*side*(price-raw)
        costs=qty*(side*(entry-raw+price-fill(price,-side))+fee*(entry+fill(price,-side))+fund)
        return gross,costs,low
print('year,mode,cost,side,events,entries,skips,gross,costs,net,pf,dd_pct,without5')
for control in [False,True]:
 for cost in [1,2]:
    cash=peak=1000
    day=None
    halted=False
    rows=[]
    for e in events:
        i,d,v,t,step,j,k,btc=e
        date=pd.Timestamp(idx[i]+60000,unit='ms')
        if date.date()!=day:day=date.date();opening=cash
        r=None if halted or cash<=opening*.99 else trade(e,control,cost,cash)
        gross,c,low=r or (0,0,0)
        net=gross-c
        dd=100*(peak-cash-min(low,net))/peak
        cash+=net
        peak=max(peak,cash)
        halted|=dd>=5
        rows.append([date.year,d*(-1 if control else 1),int(r is not None),gross,c,net,dd])
    df=pd.DataFrame(rows,columns='year side n g c net dd'.split())
    for year in [2024,2025,0]:
     for sign in [1,-1,0]:
        q=df[((df.year==year) | (year==0)) & ((df.side==sign) | (sign==0))]
        z=q.net
        print(year or 'all','trend' if control else 'reverse',cost,{1:'LONG',-1:'SHORT',0:'both'}[sign],len(q),q.n.sum(),len(q)-q.n.sum(),*['%.6f'%n for n in [q.g.sum(),q.c.sum(),z.sum(),z[z>0].sum()/-z[z<0].sum() if (z<0).any() else float('nan'),q.dd.max(),z.sum()-q[q.n==1].net.nlargest(5).sum()]],sep=',')
