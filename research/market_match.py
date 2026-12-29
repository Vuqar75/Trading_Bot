"""Post-selection random comparison. No inference on unseen data."""
import json
from pathlib import Path
import sys

import numpy as np
from research import last_bar


def sample(groups,keep,values):
    rng = np.random.default_rng(7)
    totals = np.zeros((10000,2))
    for g in np.unique(groups):
        pool = groups==g
        n = int(sum(pool&keep))
        if n:
            rank = rng.random((len(totals),int(pool.sum())))
            idx = np.argpartition(rank,n-1,axis=1)[:,:n]
            totals += values[pool][idx].sum(axis=1)
    return totals


def run(data):
    out = dict(trades=[],matched={},concentration={})
    def collect(year,grid,others,signals,keys,pred):
        groups,values = [],[]
        for k,q in zip(keys,pred):
            _,sym,d = signals[k]
            groups.append(grid[k].month*d)
            pay = [last_bar.rv.fill(others[sym],sym,k,d,c,1000)['net'] for c in (1,2)]
            values.append(pay)
            if q>0:
                out['trades'].append(dict(signal=grid[k].isoformat(),symbol=sym,side=d,
                                          forecast=float(q),base=pay[0],stress=pay[1]))
        values = np.array(values)
        totals = sample(np.array(groups),pred>0,values)
        out['matched'][year] = {}
        for i,scenario in enumerate(['base','stress']):
            actual = float(values[pred>0,i].sum())
            out['matched'][year][scenario] = dict(actual=actual,median=float(np.median(totals[:,i])),
                fraction_ge=float(np.mean(totals[:,i]>=actual)))
    result = last_bar.run(data,callback=collect)
    assert json.loads(json.dumps(result))==json.loads(Path(__file__).with_name('last_bar.json').read_text())
    for name in ['base','stress']:
        for y in result:
            assert abs(result[y]['original'][name]['net']-out['matched'][y][name]['actual'])<1e-8
        rows = out['trades']
        z = sorted([r[name] for r in rows],reverse=True)
        drop = {s:sum(r[name] for r in rows if r['symbol']!=s) for s in sorted({r['symbol'] for r in rows})}
        out['concentration'][name] = dict(net=sum(z),without1=sum(z[1:]),without2=sum(z[2:]),drop=drop)
    return out


if __name__=='__main__':
    print(json.dumps(run(last_bar.rv.archives(Path(sys.argv[1]))),indent=2,allow_nan=False))
