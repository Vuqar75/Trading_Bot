"""Offline transfer. Single position. No 2026 data."""
import gzip
import json
import hashlib
import sys
from pathlib import Path
from math import ceil, floor

import numpy as np
import pandas as pd

from research.intensity import features, select, trade, inputs
from research.opportunity import model, volatility, classes
from research.v2_portfolio import RULES

SYMS = list(RULES)
COLS = ['open','high','low','close','count','quote_volume','taker_buy_quote_volume']


def archives(root):
    with gzip.open(Path(__file__).with_name('v2_development.json.gz')) as f:
        hashes = json.load(f)['hashes']
    grid = pd.date_range('2023-01-01',periods=1096*96,freq='15min',tz='UTC')
    data = []
    for sym in SYMS:
        frames = []
        for month in pd.period_range('2023-01','2025-12',freq='M'):
            path = root/f'{sym}-15m-{month}.zip'
            assert hashlib.sha256(path.read_bytes()).hexdigest()==hashes[path.name]
            frames.append(pd.read_csv(path,usecols=['open_time']+COLS))
        df = pd.concat(frames,ignore_index=True)
        assert np.array_equal(df.open_time,grid.as_unit('ms').asi8)
        assert df.taker_buy_quote_volume.between(0,df.quote_volume).all()
        assert df.open.between(df.low,df.high).all() and df.close.between(df.low,df.high).all()
        assert np.isfinite(df[COLS].values).all() and (df.low>0).all()
        data.append(df[COLS].to_numpy(float))
    return np.stack(data)


def limit(v,symbol,t,side):
    tick = RULES[symbol][0]
    opening = round(v[t+1,0]/tick)
    return (opening*(1000-side)+(999 if side<0 else 0))//1000


def crossed(v,symbol,t,side):
    extreme = round(v[t+1,2 if side==1 else 1]/RULES[symbol][0])
    return side*(extreme-limit(v,symbol,t,side))<0


def fill(v, symbol, t, side, cost, equity, minute=False, passive=False, delayed=False):
    tick,step,minimum,notional = RULES[symbol]
    k,end = t+1,t+(60 if minute else 3)
    if delayed:
        assert not minute and not passive
        k += 1
    raw = round(v[k,0]/tick)
    if passive:
        assert not minute
        raw = limit(v,symbol,t,side)
        if not crossed(v,symbol,t,side):
            return None
    stop = raw-side*ceil(raw*6/1000)
    def adverse(price,d):
        return (price*(10000+d*2*cost)+(9999 if d>0 else 0))//10000
    entry = raw if passive else adverse(raw,side)
    protected = adverse(stop,-side)
    fee = .0005*cost
    risk = tick*(abs(entry-protected)+fee*(entry+protected))
    size = step*floor(min(100/(entry*tick),min(equity,1000)*.0025/risk)/step)
    if size<minimum or size*entry*tick<notional:
        return None
    assert size*entry*tick<=100+1e-8 and size*risk<=equity*.0025+1e-8
    funding = low = 0.
    reason = 'TIME'
    for j in range(k,end+1):
        if minute and j>k:
            funding -= side*size*v[j,4]
        price = round(v[j,0]/tick)
        if side*(price-stop)<=0:
            reason = 'SL'
            break
        if j==end:
            break
        bad = round(v[j,2 if side==1 else 1]/tick)
        if side*(bad-stop)<=0:
            price,reason = stop,'SL'
            break
        low = min(low,(side*(bad-entry)-fee*entry)*tick*size+funding)
    out = adverse(price,-side)
    gross = size*side*(price-raw)*tick
    impact = size*side*(entry-raw+price-out)*tick
    fees = fee*(entry+out)*tick*size
    net = size*side*(out-entry)*tick-fees+funding
    assert abs(net-(gross-impact-fees+funding))<1e-8
    return dict(net=net,gross=gross,fees=fees,impact=impact,funding=funding,
                low=min(low,net),bp=net*10000/(size*entry*tick),reason=reason)


def ledger(grid,data,signals,cost,minute,passive=False,delayed=False):
    peak = equity = 1000.
    day = None
    rows = []
    dd = 0.
    rejected = daily = missed = 0
    for t,(score,sym,d) in sorted(signals.items()):
        if dd>=5:
            break
        if day!=grid[t].date():
            day,opening = grid[t].date(),equity
        if equity<=opening*.99:
            daily += 1
            continue
        use_limit = t in passive if isinstance(passive,set) else passive
        if use_limit and not crossed(data[sym],sym,t,d):
            missed += 1
            continue
        r = fill(data[sym],sym,t,d,cost,equity,minute,use_limit,delayed)
        if r is None:
            rejected += 1
            continue
        dd = max(dd,100*(peak-equity-r['low'])/peak)
        equity += r['net']
        peak = max(peak,equity)
        rows.append(dict(**r,symbol=sym,d=d,month=grid[t].month,score=score))
    def total(key='net',cond=lambda r:True):
        return float(sum(r[key] for r in rows if cond(r)))
    assert abs(equity-1000-total())<1e-7
    top = sorted((r['net'] for r in rows if r['net']>0),reverse=True)
    long_n = sum(r['d']==1 for r in rows)
    return dict(n=len(rows),size_skip=rejected,**(dict(missed=missed) if passive else {}),daily_skip=daily,dd=dd,
                long_n=long_n,short_n=len(rows)-long_n,
                long=total(cond=lambda r:r['d']==1),short=total(cond=lambda r:r['d']==-1),
                h1=total(cond=lambda r:r['month']<=6),h2=total(cond=lambda r:r['month']>6),
                stops=sum(r['reason']=='SL' for r in rows),
                without5=total()-sum(top[:5]),without1=total()-sum(top[:1]),
                by_symbol={s:total(cond=lambda r:r['symbol']==s) for s in sorted(data)},
                **{k:total(k) for k in ['net','gross','fees','impact','funding']},
                predicted_bp=total('score')/len(rows) if rows else None,
                actual_bp=total('bp')/len(rows) if rows else None)


def fit(x,y):
    fitted = []
    for z in y.T:
        c = classes(z)
        assert len(np.unique(c))==3
        means = np.array([z[c==j].mean() for j in range(3)])
        fitted.append((model().fit(x,c),means))
    return fitted


def insert(signals,fitted,x,t,sym):
    if len(t)==0:
        return
    p = np.column_stack([m.predict_proba(x)@means for m,means in fitted])
    for k,row in zip(t.tolist(),p):
        score = float(max(row))
        if score>0 and (k not in signals or signals[k][0]<score):
            signals[k] = (score,sym,1 if row[0]>=row[1] else -1)


def report(grid,data,signals,minute=False):
    return dict(signals=len(signals),base=ledger(grid,data,signals,1,minute),
                stress=ledger(grid,data,signals,2,minute))


def minute_features(bars,extra):
    a,b = features(bars,extra)
    x = np.column_stack((a,b))
    i = select(b[:,3],np.isfinite(x).all(axis=1))
    i = i[(i+1)*5+60<len(bars[1])]
    t = (i+1)*5
    return t,x[i],volatility(bars[1],t)[:,None]


def btc(bars,extra):
    grid = pd.date_range('2023-01-01',periods=len(bars[1]),freq='min',tz='UTC')
    assert grid[-1].year==2025
    t,x,vol = minute_features(bars,extra)
    u,z,bvol = minute_features(bars[::-1],extra[::-1])
    def target(k,d):
        r = trade(bars[1],k,d,1000,2)
        return 10000*r['net']/(r['entry']*r['qty'])
    result = {}
    for year in (2024,2025):
        tr = grid[t+60].year<year
        te = (grid[u].year==year)&(grid[u+60].year==year)
        y = np.array([[target(k,d) for d in (1,-1)] for k in t[tr].tolist()])
        fitted = fit(x[tr],y)
        p = model().fit(vol[tr],y.max(axis=1)>0).predict_proba(bvol[te])[:,1]
        raw = {}
        insert(raw,fitted,z[te],u[te],'BTCUSDT')
        gate = {int(k):raw[k] for k,prob in zip(u[te],p) if prob>=.75 and k in raw}
        data = {'BTCUSDT':bars[0]}
        result[year] = dict(train=len(y),events=int(te.sum()),raw=report(grid,data,raw,True),
                            gate=report(grid,data,gate,True))
    return result


def panel_features(v):
    close = pd.Series(v[:,3])
    turnover = pd.Series(v[:,5])
    count = pd.Series(v[:,4])
    def relative(s):
        return s/s.shift().rolling(24).median()
    with np.errstate(invalid='ignore',divide='ignore'):
        return np.column_stack([close.pct_change(n,fill_method=None) for n in (1,2,4)]+[
            (v[:,1]-v[:,2])/close,v[:,6]/turnover,relative(count),
            relative(turnover),relative(turnover/count)])


def comparison(grid,data,signals):
    out = {}
    for label,cost in [('base',1),('stress',2)]:
        market = shared = passive = 0.
        n = 0
        for t,(_,sym,d) in signals.items():
            a = fill(data[sym],sym,t,d,cost,1000)
            b = fill(data[sym],sym,t,d,cost,1000,passive=True)
            assert a is not None
            market += a['net']
            if b:
                n += 1
                shared += a['net']
                passive += b['net']
        delta = passive-market
        assert abs(delta-((passive-shared)+(shared-market)))<1e-8
        out[label] = dict(common_n=n,market=market,passive=passive,
                          common_delta=passive-shared,missed_delta=shared-market,delta=delta,
                          account=ledger(grid,data,signals,cost,False,True))
    return out


def delayed_entry(grid,data,signals):
    selected = {}
    paths = []
    for t,(score,sym,d) in signals.items():
        if crossed(data[sym],sym,t,d):
            continue
        selected[t] = signals[t]
        a,b,c = data[sym][t+1:t+4,0]
        paths.append([d*(b/a-1)*10000,d*(c/b-1)*10000])
    return dict(n=len(paths),mean_bp=np.mean(paths,axis=0).tolist(),
                median_bp=np.median(paths,axis=0).tolist(),
                base=ledger(grid,data,selected,1,False,delayed=True),
                stress=ledger(grid,data,selected,2,False,delayed=True))


def panel(data,compare=False,callback=None):
    grid = pd.date_range('2023-01-01',periods=len(data[0]),freq='15min',tz='UTC')
    assert grid[-1].year==2025
    ctx = panel_features(data[0])
    def design(v):
        x = np.column_stack((ctx,panel_features(v)))
        t = np.arange(4,len(v)-3,4)
        t = t[(x[t-1,13]>=3)&np.isfinite(x[t-1]).all(axis=1)]
        return t,x[t-1]
    eth = data[1]
    t,x = design(eth)
    others = dict(zip(SYMS[2:],data[2:]))
    designs = {s:design(v) for s,v in others.items()}
    result = {}
    for year in (2024,2025):
        train = grid[t+3].year<year
        test = grid[t].year==year
        y = np.array([[fill(eth,'ETHUSDT',k,d,2,1000)['bp'] for d in (1,-1)]
                      for k in t[train].tolist()])
        fitted = fit(x[train],y)
        control,signals = {},{}
        insert(control,fitted,x[test],t[test],'ETHUSDT')
        events = 0
        for sym,(u,z) in designs.items():
            te = grid[u].year==year
            events += int(te.sum())
            insert(signals,fitted,z[te],u[te],sym)
        result[year] = dict(train=len(y),eth_events=int(test.sum()),other_events=events,
                            eth=report(grid,{'ETHUSDT':eth},control),
                            others=report(grid,others,signals))
        if callback:
            callback(year,grid,others,signals,t[train],x[train],eth,designs)
        if compare:
            result[year]['limit'] = comparison(grid,others,signals)
            result[year]['delay'] = delayed_entry(grid,others,signals)
    return result


if __name__=='__main__':
    minute_root,quarter_root,outdir = map(Path,sys.argv[1:])
    bars,extra,_ = inputs(minute_root)
    market = panel(archives(quarter_root),True)
    results = {key:{year:r.pop(key) for year,r in market.items()} for key in ('limit','delay')}
    results.update(btc=btc(bars,extra), **{'15m':market})
    for name,r in results.items():
        (outdir/f'outside_{name}.json').write_text(json.dumps(r,indent=2,allow_nan=False)+'\n')
