"""Descriptive missed-return attribution. No strategy selection."""
import json
import sys
from pathlib import Path

import numpy as np

from research.outside_eth import archives, panel, fill


def summarize(common,missed):
    common,missed = np.asarray(common),np.asarray(missed)
    best = np.sort(missed[missed>0])[-5:].sum()
    delta = common.sum()-missed.sum()
    return dict(common_n=len(common),miss_n=len(missed),miss_wins=int(sum(missed>0)),
                missed_mean=float(missed.mean()),missed_median=float(np.median(missed)),
                saving_mean=float(common.mean()),saving_median=float(np.median(common)),
                top5_sum=float(best),delta=float(delta),delta_ex_top5=float(delta+best))


def run(data):
    out = {}
    def audit(year,grid,others,signals,*unused):
        out[year] = {}
        for label,cost in [('base',1),('stress',2)]:
            common,missed = [],[]
            for k,(_,sym,d) in signals.items():
                a = fill(others[sym],sym,k,d,cost,1000)
                b = fill(others[sym],sym,k,d,cost,1000,passive=True)
                if b:
                    common.append(b['net']-a['net'])
                else:
                    missed.append(a['net'])
            out[year][label] = summarize(common,missed)
    panel(data,callback=audit)
    ref = json.loads(Path(__file__).with_name('outside_limit.json').read_text())
    for year,r in out.items():
        for key,row in r.items():
            prev = ref[str(year)][key]
            assert row['common_n']==prev['common_n']
            assert abs(row['delta']-prev['delta'])<1e-7
    return out


if __name__=='__main__':
    print(json.dumps(run(archives(Path(sys.argv[1]))),indent=2,allow_nan=False))
