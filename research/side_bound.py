"""Retrospective upper bound only, never used for decisions."""
import json
from pathlib import Path
import sys

import numpy as np
import pandas as pd

from research.intensity import inputs, features, select, trade


def summarize(net,stopped):
    best,worst = net.max(axis=1),net.min(axis=1)
    gap = (best-worst).mean()
    return dict(n=len(best),none=int(sum(best<=0)),double_stop=int(stopped.all(axis=1).sum()),
                best=float(best.mean()),worst=float(worst.mean()),
                positive=float(np.maximum(best,0).mean()),negative=float(np.minimum(best,0).mean()),
                breakeven_accuracy=float(-worst.mean()/gap) if gap>0 else None)


def run(bars,extra,h):
    v = bars[1]
    grid = pd.date_range('2023-01-01',periods=len(v),freq='min',tz='UTC')
    b,f = features(bars,extra)
    t = 5*(1+select(f[:,3],np.isfinite(np.column_stack((b,f))).all(axis=1)))
    t = t[t+60<len(v)]
    result = dict(source=str(h))
    for y in (2024,2025):
        slots = t[(grid[t].year==y)&(grid[t+60].year==y)]
        result[y] = {}
        for scenario,c in [('base',1),('stress',2)]:
            stats = {}
            for delay in (1,15):
                net = np.zeros((len(slots),2))
                stopped = np.zeros_like(net,dtype=bool)
                for i,k in enumerate(slots.tolist()):
                    when = (k+delay,round(v[k+delay,0]*100))
                    for j,d in enumerate((1,-1)):
                        r = trade(v,k,d,1000,c,trigger=when)
                        net[i,j] = 10000*r['net']/(r['qty']*r['entry'])
                        stopped[i,j] = r['reason']=='SL'
                stats[str(delay)] = summarize(net,stopped)
                possible = net.max(axis=1)>0
                if delay==1:
                    first = possible
                else:
                    stats['lost'] = int(sum(first & ~possible))
                    stats['gained'] = int(sum(~first & possible))
                    assert stats['lost']-stats['gained']==stats['15']['none']-stats['1']['none']
            result[y][scenario] = stats
    return result


if __name__=='__main__':
    print(json.dumps(run(*inputs(Path(sys.argv[1]))),indent=2,allow_nan=False))
