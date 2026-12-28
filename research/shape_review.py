"""Check the classic ML trades against raw minutes and render the historical review."""
import csv
import gzip
import json
import sys
from pathlib import Path

import numpy as np
import pandas as pd

from research.pivot_plans import load, TICKS

ROOT=Path(__file__).parent


def check(v,p,r,m,*,tick=None):
    side=p['side']
    tick=TICKS[r['asset']] if tick is None else tick
    origin=p['minute']+1
    assert side*(v[origin,0]-p['entry'])>0
    bad,good=(2,1) if side==1 else (1,2)
    touch=np.flatnonzero(side*(v[origin:origin+3*p['bar'],bad]-p['entry'])<0)
    k=origin+int(touch[0])
    assert k==r['fill']
    deadline=k+p['hold']
    for j in range(k,deadline+1):
        bar=v[j]
        if side*(bar[0]-p['stop'])<=0:
            why,exit_price='SL',bar[0]
        elif j>k and side*(bar[0]-p['target'])>=0:
            why,exit_price='TP',p['target']
        elif j==deadline:
            why,exit_price='TIME',bar[0]
        elif side*(bar[bad]-p['stop'])<=0:
            why,exit_price='SL',p['stop']
        elif j>k and side*(bar[good]-p['target'])>=0:
            why,exit_price='TP',p['target']
        else:
            continue
        break
    assert r['reason']==why and j+1==r['end']
    price=side*np.floor(side*exit_price*(1-side*.0002*m)/tick+1e-8)*tick
    assert abs(price-r['exit'])<1e-7
    net=r['qty']*(side*(price-p['entry']-v[k+1:j+1,4].sum())-.0005*m*(price+p['entry']))
    assert abs(net-r['net'])<1e-8


def build(grid,bars,folder):
    r=json.load(gzip.open(ROOT/'shape_library.json.gz'))['classic']
    plans={p['index']:p for p in r['decisions']}
    stress={t['index']:t for t in r['ml2']['ledger']}
    rows=[]
    for t in r['ml1']['ledger']:
        i=t['index']
        p=plans[i]
        w=p['bar']
        s=p['minute']
        v=bars[t['asset']]
        check(v,p,t,1)
        check(v,p,stress[i],2)
        start=s-max(p['hold']+18*w,30*w)
        history=[]
        for j in range(start,t['end'],w):
            part=v[j:min(j+w,t['end'])]
            history.append([part[0,0],part[:,1].max(),part[:,2].min(),part[-1,3]])
        rows.append({**p,**t,'stress':stress[i]['net'],'stress_bp':p['forecast_bp'],
                     'utc':grid[s].isoformat(),'bars':history,
                     'markers':[(s-start)//w-1,(t['fill']-start)//w]})
    page=(ROOT/'shape_view.template.html').read_text()
    (folder/'Shape-review.html').write_text(page.replace('/*DATA*/',json.dumps(rows,separators=(',',':'))),encoding='utf8')
    fields='utc symbol kind side bar entry stop target hold qty reason exit fees impact funding net stress probability stress_bp'.split()
    with (folder/'Shape-trades.csv').open('w',newline='',encoding='utf-8-sig') as f:
        writer=csv.DictWriter(f,fieldnames=fields,extrasaction='ignore',lineterminator='\n')
        writer.writeheader()
        writer.writerows([{**x,'side':'LONG' if x['side']==1 else 'SHORT'} for x in rows])
    p=rows[0]
    t=p['minute']
    sample=pd.DataFrame(bars[p['asset']][t-3120:t,:4],columns=['open','high','low','close'])
    sample.insert(0,'open_time',grid[t-3120:t].as_unit('ms').asi8)
    sample.to_csv(folder/'sample.csv',index=False)
    print(p['symbol'],p['utc'],len(rows))


if __name__=='__main__':
    grid,bars,hashes=load(Path(sys.argv[1]))
    with gzip.open(ROOT/'v2_shock_full.json.gz') as f:
        assert hashes==json.load(f)['hashes']
    build(grid,bars,Path(sys.argv[2]))
