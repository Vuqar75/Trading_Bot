"""Run with one local session cache root. No network."""
import json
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
    return (int(p)*(10000+d*m)+ (9999 if d>0 else 0))//10000


def outcome(i,d,risk,m,fee):
    k=i+2
    raw=int(o[k])
    stop=raw-d*risk
    target=raw+2*d*risk
    entry=fill(raw,d,m)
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
        return j,entry,cap,gross,cost,worst,fee*(entry+out),total


def account(events, side, record=None):
    cash=peak=1000.
    last=-1
    day=None
    dd=0
    rows=[]
    for i,d,r in events:
        if dd>=5:
            break
        if (side and d!=side) or i<last:
            continue
        end,entry,cap,g,cost,low,fees,funding=r
        if day!=(time[i]+60000)//86400000:
            day=(time[i]+60000)//86400000
            opening=cash
        if cash<=opening*.99:
            continue
        q=min(int(min(100,cash)*100000/entry),int(cash*.0025*100000/cap))
        if q*entry<2000000:
            continue
        assert i+2>last and q*entry<=10000000 and q*cap<=cash*.0025*100000+1e-7
        last=end
        if record is not None:
            record[i]=(d,q,g*q/100000,-funding*q/100000,(g-cost)*q/100000)
        net=q*(g-cost)/100000
        dd=max(dd,100*(peak-cash-min(low*q/100000,net))/peak)
        cash+=net
        peak=max(peak,cash)
        rows.append([time[i]+60000,d,g*q/100000,fees*q/100000,
                     (cost-fees-funding)*q/100000,-funding*q/100000,net])
    df=pd.DataFrame(rows,columns=['ms','side','gross','fees','impact','funding','net'])
    assert np.allclose(df.gross-df.fees-df.impact+df.funding,df.net)
    assert abs(df.net.sum()+1000-cash)<1e-7
    def sums(group):
        return dict(n=len(group),**group.iloc[:,2:].sum().to_dict())
    return dict(total=sums(df),long=sums(df[df.side==1]),short=sums(df[df.side==-1]),
                dd=dd,without5=df.net.sum()-df.net.clip(lower=0).nlargest(5).sum(),
                pf=df.net.clip(lower=0).sum()/-df.net.clip(upper=0).sum(),
                last=str(pd.Timestamp(df.ms.iloc[-1],unit='ms',tz='UTC')))


def weekly(events,side):
    frame=pd.DataFrame([(int((time[i]+60000)//86400000+3)//7,r[3]*10000/o[i+2])
                        for i,d,r in events if side==0 or side==d],columns=['week','bps'])
    by=frame.groupby('week').bps.agg(['sum','count'])
    idx=np.random.default_rng(7).integers(len(by),size=(5000,len(by)))
    means=by['sum'].to_numpy()[idx].sum(axis=1)/by['count'].to_numpy()[idx].sum(axis=1)
    return dict(n=len(frame),weeks=len(by),mean=frame.bps.mean(),
                interval=np.quantile(means,[.025,.975]).tolist())


assert digest.hexdigest()=='9c02ab079e26bb5f373aa5c69c346d698b5b5d1e40c8317cebb83b21a82a9c4c'
assert hashlib.sha256(b''.join(hashlib.sha256((root/'minute/klines'/f'BTCUSDT-1m-{month}.zip').read_bytes()).digest() for month in months)).hexdigest()=='f8323e2b3e317d2531b8022950fd3ef707647b780237dc4ef144296f3cd3194c'
results={}
paths={}
for name,impact,fee in [('base',2,5),('stress',4,10),('half',1,2.5),('fees',0,5),('impact',2,0),('free',0,0)]:
    events=[]
    for n in np.flatnonzero(sig.side):
        i=int(n)*5+4
        if i+62>=len(time):
            continue
        d=int(sig.side.iloc[n])
        risk=int(np.ceil(round(sig.risk.iloc[n]*100,8)))
        events.append((i,d,outcome(i,d,risk,impact,fee/10000)))
    assert len(events)==2547
    results[name]={str(s):account(events,s) for s in [0,1,-1]}
    paths[name]={}
    account(events,0,paths[name])
    if name=='base':
        results['weekly']={str(s):weekly(events,s) for s in [0,1,-1]}
for name,n,net in [('base',316,-50.19176),('stress',175,-50.075479)]:
    t=results[name]['0']['total']
    assert t['n']==n and abs(t['net']-net)<1e-6
def attribution(base, other):
    shared=base.keys() & other.keys()
    unchanged=sum(base[i][2]+base[i][3] for i in base)
    delta=sum(other[i][4]-base[i][4] for i in shared)
    lost=sum(base[i][4] for i in base.keys()-shared)
    added=sum(other[i][4] for i in other.keys()-shared)
    net=lambda rows:sum(row[4] for row in rows.values())
    assert abs(net(other)-net(base)-delta+lost-added)<1e-7
    return dict(shared=len(shared),only_base=len(base)-len(shared),only_other=len(other)-len(shared),
                same_base_fills_without_costs=unchanged,shared_net_change=delta,
                lost_net=lost,added_net=added)

results['paths']={k:attribution(paths['base'],v) for k,v in paths.items()}
Path(sys.argv[2]).write_text(json.dumps(results,allow_nan=False,indent=2)+'\n')
