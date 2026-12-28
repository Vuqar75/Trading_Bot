"""Conditional two-sided entries on saved high-volatility scores."""
import gzip
import json
import sys
from pathlib import Path

import numpy as np

from research.move_gate import account, trade, load


def triggers(v, t):
    anchor = int(round(v[t,3]*100))
    delta = (anchor*30+9999)//10000
    upper, lower = anchor+delta, anchor-delta
    for k in range(t+1,t+16):
        o,h,l = [int(round(q*100)) for q in v[k,:3]]
        if o >= upper:
            return [(1,k,o)]
        if o <= lower:
            return [(-1,k,o)]
        orders = []
        if h >= upper:
            orders.append((1,k,upper))
        if l <= lower:
            orders.append((-1,k,lower))
        if orders:
            return orders
    return []


def execute(v, t, unused, equity, cost):
    orders = triggers(v,t)
    choices = [trade(v,t,d,equity,cost,(k,p)) for d,k,p in orders]
    if not orders or any(r is None for r in choices):
        return None
    return dict(min(choices,key=lambda r:r['net']),ambiguous=len(orders)>1)


def run(grid, eth, out):
    src = Path(__file__).with_name('move_gate.json.gz')
    saved = json.load(gzip.open(src))
    active = np.array([grid.get_loc(stamp) for stamp,*_ in saved['signals']])
    slots = np.arange(grid.get_loc('2025-01-01 00:00:00+00:00'),len(grid)-60,60)
    assert len(active)==1108 and np.isin(active,slots).all()
    result = {}
    for name,ids in [('screened',active),('all',slots)]:
        for m in (1,2):
            a = account(grid,eth,ids,np.ones(len(ids)),m,execute)
            entries = [execute(eth,t,0,1000,m) for t in ids]
            trades = [r for r in entries if r]
            a['diagnostic'] = dict(n=len(trades),ambiguous=sum(r['ambiguous'] for r in trades),
              **{key:np.mean([10000*r[key]/(r['qty']*r['entry']) for r in trades])
                 for key in ('gross','net')})
            result[name+str(m)] = a
    out.write_bytes(gzip.compress(json.dumps(result,allow_nan=False).encode(),mtime=0))


if __name__ == '__main__':
    grid,bars,hashes = load(Path(sys.argv[1]))
    with gzip.open(Path(__file__).with_name('v2_shock_full.json.gz')) as archive:
        assert hashes == json.load(archive)['hashes']
    run(grid,bars[1],Path(sys.argv[2]))
