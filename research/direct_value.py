"""One-stage net-value selection, with same pre-entry data as the routed control."""
import json
from pathlib import Path
import sys

import numpy as np

from research import route_value as rv


def best(candidates,pred):
    orders,limits = {},set()
    for (k,s,d),values in zip(candidates,pred,strict=True):
        score = float(max(values))
        if score<=0 or (k in orders and orders[k][0]>=score):
            continue
        orders[k] = (score,s,d)
        if values[1]>=values[0]:
            limits.add(k)
        else:
            limits.discard(k)
    return orders,limits


def compare(others,old,old_limits,orders,limits,cost):
    groups = {name:dict(n=0,delta=0.) for name in ('new','same','changed')}
    assert old.keys()<=orders.keys()
    for k,(_,s,d) in orders.items():
        net = rv.pair(others[s],s,k,d,cost)[int(k in limits)]
        if k in old:
            _,sym,direction = old[k]
            name = 'same' if (s,d,k in limits)==(sym,direction,k in old_limits) else 'changed'
            net -= rv.pair(others[sym],sym,k,direction,cost)[int(k in old_limits)]
        else:
            name = 'new'
        groups[name]['n'] += 1
        groups[name]['delta'] += net
    return groups


def run(data):
    out = {}
    def callback(year,grid,others,designs,estimator,old,old_limits):
        candidates,features = [],[]
        for sym,(times,x) in designs.items():
            for i in np.flatnonzero(grid[times].year==year):
                for d in (1,-1):
                    candidates.append((int(times[i]),sym,d))
                    features.append(rv.vector(x[i],d))
        orders,limits = best(candidates,estimator.predict(features))
        r = dict(hours=len(set(k for k,_,_ in candidates)),orders=len(orders),limit=len(limits),
                 forecast_sum=sum(v[0] for v in orders.values()))
        for label,cost in [('base',1),('stress',2)]:
            account = rv.ledger(grid,others,orders,cost,False,limits)
            del account['predicted_bp']
            groups = compare(others,old,old_limits,orders,limits,cost)
            r[label] = dict(account=account,groups=groups)
        out[year] = r
    original = rv.run(data,callback)
    expected = json.loads(Path(__file__).with_name('route_value.json').read_text())
    assert json.loads(json.dumps(original))==expected
    for year,r in out.items():
        for label in ['base','stress']:
            a = r[label]['account']
            if a['dd']<5 and not a['daily_skip']:
                diff = a['net']-original[year]['pooled'][label]['paired']['net']
                assert abs(diff-sum(g['delta'] for g in r[label]['groups'].values()))<1e-7
    return out


if __name__=='__main__':
    print(json.dumps(run(rv.archives(Path(sys.argv[1]))),indent=2,allow_nan=False))
