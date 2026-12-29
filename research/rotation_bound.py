"""Frictionless upper bound, not a strategy. Uses previously verified series."""
import json
import sys
from pathlib import Path

from research.carry_rotation import H, D, SIZES, start, panel


def bound(data, year):
    times = [start(year,m)+offset*H for m in range(1,13) for offset in (1,2)]
    times.append(start(year,13)-H)
    best, trace = D(0), []
    for left, right in zip(times,times[1:]):
        choices = {'WAIT':D(0)}
        for s,d in data.items():
            q = SIZES[s][0]
            income = sum(d['markPriceKlines'][t][0]*r for t,r in
                         d['fundingRate'].items() if left<t<=right)
            spot, perp = d['spot'], d['klines']
            choices[s] = q*(spot[right]-spot[left]+perp[left]-perp[right]+income)
        best += max(choices.values())
        trace.append([left,right,choices])
    return dict(ceiling=best,trace=trace)


if __name__ == '__main__':
    print(json.dumps({y:bound({s:panel(Path(root),y,{},s+'USDT')[1]
                               for s,root in zip(('ETH','BTC'),sys.argv[1:],strict=True)},y)
                      for y in (2023,2024,2025)},default=str,indent=2))
