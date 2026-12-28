"""Audit fills on downloaded minutes and produce the offline review."""
import csv
import sys
import gzip
import json
from pathlib import Path

import numpy as np
import pandas as pd

from research.shape_transfer import ROOT, SYMS, RULES, minutes, stamp
from research.shape_review import check


def build(folder,daily,dest):
    result=json.load(gzip.open(ROOT/'shape_transfer.json.gz'))
    stress={r['index']:r for r in result['2']['ledger']}
    rows=[]
    hashes={}
    for r in result['1']['ledger']:
        i=r['index']
        p=result['signals'][i]
        s=p['symbol']
        tick=RULES[s][0]
        t=p['t']
        v=minutes(p,folder,daily,hashes)
        rounded=v.copy()
        rounded[:,:4]=np.round(np.rint(v[:,:4]/tick)*tick,8)
        for m,q in enumerate([r,stress[i]],1):
            local=dict(q,fill=q['fill']-t,end=q['end']-t)
            check(rounded,dict(q,minute=0,bar=15,hold=15*p['distance']),local,m,tick=tick)
        count=max(30,18+p['distance'])
        pre=pd.date_range(stamp(t-15*count),periods=count,freq='15min')
        dfs=[pd.read_csv(folder/f'{s}-15m-{month}.zip') for month in sorted(set(pre.strftime('%Y-%m')))]
        before=pd.concat(dfs).set_index('open_time')
        bars=before.loc[pre.as_unit('ms').asi8,['open','high','low','close']].values.tolist()
        for k in range(0,r['end']-t,15):
            a=v[k:min(k+15,r['end']-t)]
            bars.append([a[0,0],a[:,1].max(),a[:,2].min(),a[-1,3]])
        rows.append(dict(r,kind=r['pattern'],stress=stress[i]['net'],bar=15,
                         stress_bp=p['forecast'],bars=bars,digits=int(round(-np.log10(tick))),
                         markers=[count-1,count+(r['fill']-t)//15]))
    assert all(result['hashes'][k]==v for k,v in hashes.items())
    html=(ROOT/'shape_view.template.html').read_text()
    html=html.replace('BTC и ETH','13 рынков').replace('Флаги, треугольники и плечи','Перенос модели · 13 рынков')
    html=html.replace('<option>BTCUSDT</option><option>ETHUSDT</option>',
                      ''.join(f'<option>{s}</option>' for s in sorted(SYMS)))
    html=html.replace('fmt(p),c','fmt(p,r.digits),c').replace('fmt(r.exit)','fmt(r.exit,r.digits)')
    (dest/'Transfer-review.html').write_text(html.replace('/*DATA*/',json.dumps(rows,allow_nan=False)),encoding='utf8')
    with (dest/'Transfer-trades.csv').open('w',newline='',encoding='utf-8-sig') as f:
        keys='utc symbol pattern side fill_utc exit_utc entry stop target exit qty reason gross fees impact funding net stress forecast'.split()
        w=csv.DictWriter(f,keys,extrasaction='ignore',lineterminator='\n')
        w.writeheader()
        for r in rows:
            w.writerow(dict(r,side='LONG' if r['side']==1 else 'SHORT'))


if __name__=='__main__':
    build(*(Path(p) for p in sys.argv[1:]))
