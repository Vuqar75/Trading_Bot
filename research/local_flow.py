"""Run from checkout with python -B -m research.local_flow CACHE_ROOT."""
import gzip, hashlib, json, sys
from pathlib import Path
import numpy as np
import pandas as pd
from sklearn.linear_model import LogisticRegression
from sklearn.preprocessing import StandardScaler
from sklearn.pipeline import make_pipeline
from sklearn.metrics import roc_auc_score, brier_score_loss
from research.move_gate import account

root=Path(sys.argv[1])
digest=hashlib.sha256()
grid=pd.date_range('2024-12-01',periods=396*1440,freq='min',tz='UTC')
ms=grid.as_unit('ms').asi8
def read(folder,symbol,kind,index):
    chunks=[]
    for month in pd.period_range('2024-12','2025-12',freq='M'):
        p=root/folder/f'{symbol}USDT-{kind}-{month}.zip'
        digest.update(hashlib.sha256(p.read_bytes()).digest())
        chunks.append(pd.read_csv(p))
    df=pd.concat(chunks).set_index(index)
    assert df.index.is_unique and df.index.is_monotonic_increasing
    return df

def features(df,slots):
    x=[]
    for n in [5,15,60]:
        def past(col):
            return df[col].rolling(n).sum().shift().iloc[slots].to_numpy()
        r=df.close.pct_change(n,fill_method=None).shift().iloc[slots].to_numpy()
        share=past('taker_buy_volume')/past('volume')
        x.extend([r,share,(share-.5)*abs(r)])
    return np.column_stack(x)

slots=np.arange(31*1440,len(grid)-60,60)
blocks=[]
for symbol in ['BTC','ETH']:
    df=read('minute/klines',symbol,'1m','open_time')
    assert np.array_equal(df.index,ms) and (df.close_time.to_numpy()==ms+59999).all()
    x=features(df,slots)
    for k,t in enumerate(slots[::97]):
        for j,n in enumerate([5,15,60]):
            w=df.iloc[t-n:t]
            ret=w.close.iloc[-1]/df.close.iloc[t-n-1]-1
            s=w.taker_buy_volume.sum()/w.volume.sum()
            np.testing.assert_allclose(x[k*97,j*3:j*3+3],[ret,s,(s-.5)*abs(ret)],atol=1e-12)
    blocks.append(x)
eth=df
mark=read('minute/markPriceKlines','ETH','1m','open_time')
f=read('fundingRate','ETH','fundingRate','calc_time')
f.index=f.index//60000*60000
assert np.array_equal(f.index,ms[::480]) and mark.open.reindex(f.index).notna().all()
eth['fund']=(f.last_funding_rate*mark.open.reindex(f.index)).reindex(ms,fill_value=0)
v=eth[['open','high','low','close','fund']].to_numpy()
stamp=pd.to_datetime([row[0] for row in json.load(gzip.open('research/move_gate.json.gz'))['signals']],utc=True)
assert len(stamp)==1108 and stamp.is_unique and stamp.is_monotonic_increasing
ids=grid.get_indexer(stamp)
assert np.isin(ids,slots).all()
moves=v[slots+60,0]/v[slots+1,0]-1
vol=np.sqrt(np.log(eth.close).diff().pow(2).rolling(60).sum().shift().iloc[slots].to_numpy())
top=np.argsort(-vol,kind='stable')[:1108]
chosen=np.isin(slots,ids)
large=np.abs(moves)>=.006
cut=pd.Timestamp('2025-07-01',tz='UTC')
train=grid[slots+60]<cut
test=chosen & (grid[slots]>=cut)
assert grid[slots[train][-1]+60]<cut<=grid[slots[test][0]]
X=np.column_stack(blocks)
assert np.isfinite(X).all()
y=(moves>0).astype(int)
out=dict(digest=digest.hexdigest(),train=int(train.sum()),test=int(test.sum()),flat=int((moves[test]==0).sum()),
         gate_hits=int(large[chosen].sum()),vol_hits=int(large[top].sum()),group_size=len(top))
for name,data in [('returns',X[:,::3]),('flow',X)]:
    pipe=make_pipeline(StandardScaler(),LogisticRegression(C=1,penalty='l2',class_weight=None,max_iter=1000))
    pipe.fit(data[train],y[train])
    np.testing.assert_allclose(pipe[0].mean_,data[train].mean(0),atol=1e-12)
    p=pipe.predict_proba(data[test])[:,1]
    d=np.where(p>=.6,1,np.where(p<=.4,-1,0))
    take=d!=0
    a=account(grid,v,slots[test][take],d[take],1)
    ledger=a.pop('ledger')
    assert abs(a['long']+a['short']-a['net'])<1e-8
    assert abs(a['gross']-a['fees']-a['impact']+a['funding']-a['net'])<1e-8
    out[name]=dict(auc=roc_auc_score(y[test],p),brier=brier_score_loss(y[test],p),signals=[int((d==s).sum()) for s in (1,-1,0)],fills=[sum(r['side']==s for r in ledger) for s in (1,-1)],account=a)
print(json.dumps(out,indent=2,allow_nan=False))
