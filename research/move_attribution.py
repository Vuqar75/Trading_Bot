"""Offline path decomposition. Does not place orders or change risk settings."""
from pathlib import Path
import gzip
import json
import sys

import numpy as np
import pandas as pd

from research.move_break import execute, triggers
from research.move_gate import load

ROOT = Path(__file__).parent


def split_path(v,t,cost):
    actual = execute(v,t,0,1000,cost)
    if actual is None:
        return None
    side = actual['side']
    candidates = triggers(v,t)
    _,k,raw = next(x for x in candidates if x[0]==side)
    end = t+60
    entry = actual['entry']
    price = raw/100
    anchor = v[t,3]
    final = v[end,0]
    paid = (int(round(final*100))*(10000-side*cost*2)+(9999 if side<0 else 0))//10000/100
    time_net = (side*(paid-entry-v[k+1:end+1,4].sum())-.0005*cost*(entry+paid))*10000/entry
    actual_net = actual['net']*10000/(actual['qty']*entry)
    if actual['reason']=='TIME':
        np.testing.assert_allclose(time_net,actual_net,atol=1e-8)
    early_stop = (actual['duration']==0 and actual['reason']=='SL'
                  and side*(v[k,0]-price)<0)
    return dict(side=side,ambiguous=actual['ambiguous'],early_stop=early_stop,
                sl=actual['reason']=='SL',before_bp=side*(price-anchor)*10000/anchor,
                after_bp=side*(final-price)*10000/anchor,
                raw_time_bp=side*(final-price)*10000/entry,
                actual_gross_bp=actual['gross']*10000/(actual['qty']*entry),
                time_net_bp=time_net,actual_net_bp=actual_net,sl_effect_bp=actual_net-time_net)


def run(grid,v,out):
    slots = [grid.get_loc(x[0]) for x in json.load(gzip.open(ROOT/'move_gate.json.gz'))['signals']]
    control = json.load(gzip.open(ROOT/'volatility_control.json.gz'))['forecasts']['ml']
    result = {}
    for cost in [1,2]:
        df=pd.DataFrame([row for t in slots if (row:=split_path(v,t,cost)) is not None])
        assert len(df)==control[str(cost)]['n']
        np.testing.assert_allclose(df.actual_net_bp.mean(),control[str(cost)]['net'])
        clean=df[~df.ambiguous & ~df.early_stop]
        groups=dict(all_entries=df,long=df[df.side==1],short=df[df.side==-1],
                    unambiguous=clean,stopped=df[df.sl])
        result[str(cost)]={k:dict(n=len(a),stops=int(a.sl.sum()),doubles=int(a.ambiguous.sum()),
                early=int(a.early_stop.sum()),**a.filter(regex='_bp$').mean().to_dict())
                for k,a in groups.items()}
    out.write_text(json.dumps(result,indent=2,allow_nan=False)+'\n')


if __name__=='__main__':
    grid,bars,hashes=load(Path(sys.argv[1]))
    with gzip.open(ROOT/'v2_shock_full.json.gz') as archive:
        if hashes!=json.load(archive)['hashes']:
            raise ValueError('archive mismatch')
    run(grid,bars[1],Path(sys.argv[2]))
