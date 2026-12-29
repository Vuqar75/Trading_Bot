import csv
import json
from pathlib import Path
import sys

import pandas as pd

from research.failed_break import Q,net,load,exit_price


def decompose(root,events):
    hashes = {}
    prices = load(root,'ETH',hashes)
    expected = json.loads(events.with_name('break_summary.json').read_text())['hashes']
    assert hashes.items() <= expected.items()
    result = {}
    for r in csv.DictReader(events.open()):
        if r['reason']=='CROSSED':
            continue
        offset = int((pd.Timestamp(r['utc'])-pd.Timestamp('2023-01-01',tz='UTC')).total_seconds()/60)
        p,s,op = float(r['entry']),int(r['side']),float(r['open1'])
        assert prices[offset+1,0]==op
        end = prices[offset+12,0]
        filled = int(r['minute'])>0
        bucket = result.setdefault('filled' if filled else 'expired',
                                   dict(n=0,raw=0,bp=0,base=0,stress=0,improvement=0,exit_effect=0))
        bucket['n'] += 1
        bucket['raw'] += Q*s*(end-op)
        bucket['bp'] += 10000*s*(end-op)/op
        for m,name in enumerate(['base','stress'],1):
            # Adverse execution on both sides using the same rounding function.
            px = exit_price(-s,op,m)
            bucket[name] += net(s,px,end,m)
        if filled:
            bucket['improvement'] += Q*s*(op-p)
            bucket['exit_effect'] += Q*s*(float(r['exit_ref'])-end)
    for v in result.values():
        v['bp'] /= v['n']
    return result


if __name__ == '__main__':
    print(json.dumps(decompose(*map(Path,sys.argv[1:])),indent=2))
