"""Compare two predeclared retest geometries with separate fill and net regressions."""
import gzip
import json
from pathlib import Path
import sys

import numpy as np
import pandas as pd

from research.pivot_plans import scan, load, predict, account, simulate, SYMBOLS, TICKS


def change(p, mode):
    d=p['side']
    h=abs(p['target']-p['entry'])
    q=dict(p,mode=mode)
    if mode=='deep':
        q['entry']-=d*((h+2)//3)
    elif mode=='near':
        q['stop']=q['entry']-d*int(np.ceil(round(h/p['height'],8)))
    else:
        raise ValueError(mode)
    assert d*(q['target']-q['entry'])>0 and d*(q['entry']-q['stop'])>0
    q['risk_bp']=abs(q['entry']-q['stop'])*10000/q['entry']
    q['reward_bp']=abs(q['entry']-q['target'])*10000/q['entry']
    return q


def run(grid,bars,out):
    shapes=sorted([p for a,v in enumerate(bars) for w in (5,15) for d in (1,-1)
                   for p in scan(v,a,w,d) if p['horizon']<len(grid)],key=lambda p:p['t'])
    result={}
    plans=[]
    scores={}
    for mode in ('deep','near'):
        options=[change(p,mode) for p in shapes]
        labels=[simulate(p,bars[p['asset']],2) for p in options]
        for year in (2024,2025):
            start=grid.get_loc(pd.Timestamp(str(year),tz='UTC'))
            end=grid.get_loc(pd.Timestamp('2025',tz='UTC')) if year==2024 else len(grid)
            fold,info=predict(options,labels,start,end)
            scores.update({len(plans)+i:val for i,val in fold.items()})
        plans.extend(options)
        for m in (1,2):
            result[mode+str(m)]=account(plans,bars,{i:s for i,s in scores.items()
                                                   if plans[i]['mode']==mode},False,m)
    # Post-hoc attribution: re-run the deep-only account including freed slots.
    deep={i:s for i,s in scores.items() if plans[i]['mode']=='deep'}
    for m in (1,2):
        result['deep_only_ml'+str(m)]=account(plans,bars,deep,True,m)
    result['allowed_times']=len(set(plans[i]['t'] for i,s in scores.items() if s[1]>0))
    for cost in (1,2):
        result['ml'+str(cost)]=account(plans,bars,scores,True,cost)
        for r in result['ml'+str(cost)]['ledger']:
            p=plans[r['index']]
            prob,ret=scores[r['index']]
            tick=TICKS[p['asset']]
            r.update(utc=grid[p['t']].isoformat(),mode=p['mode'],bar=p['bar'],
                     symbol=SYMBOLS[p['asset']],entry=p['entry']*tick,
                     stop=p['stop']*tick,target=p['target']*tick,prob=prob,stress_bp=ret)
    out.write_bytes(gzip.compress(json.dumps(result,allow_nan=False).encode(),mtime=0))


if __name__=='__main__':
    grid,bars,hashes=load(Path(sys.argv[1]))
    with gzip.open(Path(__file__).with_name('v2_shock_full.json.gz')) as archive:
        assert hashes==json.load(archive)['hashes']
    run(grid,bars,Path(sys.argv[2]))
