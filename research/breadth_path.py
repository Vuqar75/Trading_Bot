"""Descriptive event returns, no simulated fills or threshold choice."""
import json
from pathlib import Path
import sys
import numpy as np
from research.breadth import inputs,signals


def profile(p,v):
    slots,side,_ = signals(p)
    t = slots
    t = t[(t>=731*1440)&(t+60<len(v))]
    out = {}
    for group, k in [('all',t),('after_quiet_hour',t[np.diff(t,prepend=-1000)>60])]:
        # Sign of the event, opposite to the reversal side.
        direction = -side[np.searchsorted(slots,k)]
        out[group] = {'n':len(k)}
        for start,end in [(0,1),(1,15),(15,60),(1,60)]:
            bp = direction*(v[k+end,0]/v[k+start,0]-1)*10000
            out[group][f'{start}-{end}'] = dict(mean=float(bp.mean()),median=float(np.median(bp)))
    return out


if __name__=='__main__':
    p,v,_ = inputs(Path(sys.argv[1]),Path(sys.argv[2]))
    print(json.dumps(profile(p,v),indent=2))
