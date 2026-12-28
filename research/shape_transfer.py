"""Frozen 15m ETH/BTC detector on other markets. Separate selection and replay."""
import gzip
import hashlib
import json
from pathlib import Path
import sys

import numpy as np
import pandas as pd

from research.shape_scan import ROOT, score, scan
from research.pivot_plans import simulate, account, candles
from research.v2_portfolio import RULES, read_symbol

START = pd.Timestamp('2023-01-01',tz='UTC')
SYMS=list(RULES)[2:]


def stamp(t):
    return START+pd.Timedelta(minutes=int(t))


def select(folder):
    models=json.loads((ROOT/'shape_models.json').read_text())
    original=json.load(gzip.open(ROOT/'v2_development.json.gz'))['hashes']
    months=pd.period_range('2023-01','2025-12',freq='M').astype(str).tolist()
    hashes={}
    plans=[]
    for asset,symbol in enumerate(SYMS):
        df=read_symbol(folder,symbol,months,hashes)
        v=df[['open','high','low','close']].to_numpy()
        if not np.isfinite(v).all():
            raise ValueError('missing '+symbol)
        for d in (1,-1):
            for p in scan(v,asset,15,d,tick=RULES[symbol][0],aggregated=True):
                if p['kind']=='learned':
                    continue
                year=stamp(p['t']).year
                if year<2024 or year>2025 or stamp(p['horizon']).year!=year:
                    continue
                bundle=models[str(year-1)]
                values=[score(bundle,dict(p,asset=i)) for i in (0,1)]
                p.pop('shape')
                p.update(symbol=symbol,prob=sum(a for a,b in values)/2,
                         forecast=sum(b for a,b in values)/2,raw=values)
                plans.append(p)
    if any(original[k]!=v for k,v in hashes.items()):
        raise ValueError('archive mismatch')
    return sorted(plans,key=lambda p:p['t'])


def minutes(plan,folder,daily,hashes):
    s=plan['symbol']
    begin=stamp(plan['t'])
    last=stamp(plan['horizon'])
    days=pd.date_range(begin.floor('D'),last.floor('D'),freq='D')
    def read(root,kind,name):
        fp=root/kind/name
        hashes[kind+'/'+name]=hashlib.sha256(fp.read_bytes()).hexdigest()
        return pd.read_csv(fp)
    def bars(kind):
        a=pd.concat([read(daily,kind,f'{s}-1m-{day:%Y-%m-%d}.zip') for day in days])
        a.index=pd.to_datetime(a.open_time,unit='ms',utc=True)
        if not a.index.is_unique:
            raise ValueError('duplicate minute')
        return a
    price=bars('klines')
    mark=bars('markPriceKlines')
    months=sorted({d.strftime('%Y-%m') for d in days})
    rates=pd.concat([read(daily,'fundingRate',f'{s}-fundingRate-{m}.zip') for m in months])
    rates.index=pd.to_datetime(rates.calc_time,unit='ms',utc=True).dt.floor('min')
    if not rates.index.is_unique or not rates.index.is_monotonic_increasing:
        raise ValueError('duplicate rates')
    expected=pd.date_range(days[0],days[-1]+pd.Timedelta(days=1),freq='8h',inclusive='left')
    if not expected.isin(rates.index).all():
        raise ValueError('check funding schedule '+s+' '+str(begin))
    rates=rates.loc[begin:last]
    price['fund']=(rates.last_funding_rate*mark.loc[rates.index,'open']).reindex(price.index,fill_value=0)
    intervals=pd.date_range(begin,last.ceil('15min'),freq='min',inclusive='left')
    v=price.loc[intervals,['open','high','low','close','fund']].to_numpy(float)
    if not np.isfinite(v).all() or (v[:,:4]<=0).any():
        raise ValueError('bad minute')
    coarse=pd.concat([read(folder, '.', f'{s}-15m-{m}.zip') for m in months])
    coarse.index=pd.to_datetime(coarse.open_time,unit='ms',utc=True)
    ref=coarse.loc[intervals[::15],['open','high','low','close']].to_numpy()
    np.testing.assert_allclose(candles(v,15),ref,atol=1e-9,rtol=0)
    return v


def replay(rows,folder,daily,out):
    hashes={}
    plans=[p for p in rows if p['forecast']>0]
    windows={(p['symbol'],p['t']):minutes(p,folder,daily,hashes) for p in plans}
    def runner(p,cost,equity):
        v=windows[p['symbol'],p['t']]
        r=simulate(dict(p,t=0),v,cost,equity,rules=RULES[p['symbol']])
        for key in ['fill','end']:
            if key in r:
                r[key]+=p['t']
        return r
    result=dict(hashes=hashes,counts={s:sum(p['symbol']==s for p in rows) for s in SYMS},
                decision_count=len(rows),accepted=len(plans),signals=plans)
    scores={i:(p['prob'],p['forecast']) for i,p in enumerate(plans)}
    for cost in (1,2):
        def run(indices):
            a=account(plans,None,indices,True,cost,runner=runner)
            for t in a['ledger']:
                p=plans[t['index']]
                tick=RULES[p['symbol']][0]
                t.update(symbol=p['symbol'],pattern=p['kind'],utc=stamp(p['t']).isoformat(),
                    fill_utc=stamp(t['fill']).isoformat(),exit_utc=stamp(t['end']-1).isoformat(),
                    entry=round(p['entry']*tick,8),target=round(p['target']*tick,8),
                    stop=round(p['stop']*tick,8),forecast=p['forecast'])
            return a
        a=run(scores)
        result[str(cost)]=a
        by_symbol={s:sum(t['net'] for t in a['ledger'] if t['symbol']==s) for s in SYMS}
        best=max((t['symbol'] for t in a['ledger']), key=by_symbol.get)
        a['best_symbol']=best
        a['by_symbol']=by_symbol
        a['without_best_trade']=a['net']-max(t['net'] for t in a['ledger'])
        result['without_asset'+str(cost)]=run({i:x for i,x in scores.items() if plans[i]['symbol']!=best})
        result['agree'+str(cost)]=run({i:x for i,x in scores.items() if min(b for _,b in plans[i]['raw'])>0})
    out.write_bytes(gzip.compress(json.dumps(result,allow_nan=False).encode(),mtime=0))


if __name__=='__main__':
    folder=Path(sys.argv[1])
    rows=select(folder)
    if len(sys.argv)==3:
        Path(sys.argv[2]).write_text(json.dumps(rows,allow_nan=False))
    else:
        replay(rows,folder,Path(sys.argv[2]),Path(sys.argv[3]))
