"""Retrospective attribution, not an entry algorithm."""
import json
from pathlib import Path
import sys
import numpy as np

from research.outside_eth import archives, panel, fill


def breakdown(market,limit,filled,prior=None):
    routes = ['wait','market','limit']
    pay = np.column_stack((np.zeros(len(market)),market,limit))
    assert np.isfinite(pay).all() and (pay[~filled,2]==0).all()
    a = float(pay.sum(axis=0).max())
    c = float(pay[:,1:].max(axis=1).sum())
    d = float(pay.max(axis=1).sum())
    b = previous = 0.
    groups = {}
    for name,mask in [('hit',filled),('miss',~filled)]:
        sums = pay[mask].sum(axis=0)
        choice = routes[sums.argmax()]
        groups[name] = dict(n=int(mask.sum()),market=float(sums[1]),limit=float(sums[2]),
                            choice=choice)
        b += float(sums.max())
        if prior is not None:
            previous += float(sums[routes.index(prior[name]['choice'])])
    assert a<=b+1e-7 and b<=d+1e-7 and c<=d+1e-7
    return dict(groups=groups,A=a,B=b,C=c,D=d,group_gain=b-a,remaining=d-b,
                wait_gain=d-c,previous=previous if prior is not None else None)


def run(data):
    result = {}
    ref = json.loads(Path(__file__).with_name('outside_limit.json').read_text())
    def observe(year,grid,others,signals,*unused):
        result[year] = {}
        for name,cost in [('base',1),('stress',2)]:
            rows = []
            for k,(_,s,d) in signals.items():
                a = fill(others[s],s,k,d,cost,1000)
                b = fill(others[s],s,k,d,cost,1000,passive=True)
                rows.append((a['net'],0. if b is None else b['net'],b is not None))
            m,l,hit = map(np.array,zip(*rows))
            saved = ref[str(year)][name]
            assert int(sum(hit))==saved['common_n']
            assert abs(m.sum()-saved['market'])<1e-7 and abs(l.sum()-saved['passive'])<1e-7
            prior = result[2024][name]['groups'] if year==2025 else None
            result[year][name] = breakdown(m,l,hit,prior)
    panel(data,callback=observe)
    return result


if __name__=='__main__':
    print(json.dumps(run(archives(Path(sys.argv[1]))),indent=2,allow_nan=False))
