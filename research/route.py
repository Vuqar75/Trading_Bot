"""Prior-only route classification. Direction and hour are fixed upstream."""
import json
import sys
from pathlib import Path
import numpy as np
from sklearn.metrics import roc_auc_score
from research.opportunity import model
from research.outside_eth import panel,archives,fill,ledger


def vector(x,d):
    return np.r_[x,d,d*x[8],d*(x[12]-.5)]


def label(v,s,k,d):
    a = fill(v,s,k,d,2,1000)
    b = fill(v,s,k,d,2,1000,passive=True)
    return a['net'] > (b['net'] if b else 0.)


def run(data):
    out = {}
    def compare(year,grid,others,signals,t,x,eth,designs):
        train = np.stack([vector(f,d) for f in x for d in (1,-1)])
        y = np.array([label(eth,'ETHUSDT',k,d) for k in t.tolist() for d in (1,-1)])
        assert grid[max(t)+3].year<year
        keys = sorted(signals)
        test = []
        for k in keys:
            _,s,d = signals[k]
            times,features = designs[s]
            i = np.searchsorted(times,k)
            assert times[i]==k
            test.append(vector(features[i],d))
        p = model().fit(train,y).predict_proba(np.stack(test))[:,1]
        limits = {k for k,q in zip(keys,p) if q<=.5}
        actual = np.array([label(others[s],s,k,d) for k in keys for _,s,d in [signals[k]]])
        out[year] = dict(train=len(y),events=len(keys),limit=len(limits),
                         auc=float(roc_auc_score(actual,p)),brier=float(np.mean((p-actual)**2)),
                         prior=float(np.mean((y.mean()-actual)**2)),
                         base=ledger(grid,others,signals,1,False,limits),
                         stress=ledger(grid,others,signals,2,False,limits))
    r = panel(data,True,compare)
    for name in ('delay','limit','15m'):
        check = r if name=='15m' else {y:v.pop(name) for y,v in r.items()}
        assert json.loads(json.dumps(check))==json.loads(Path(__file__).with_name(f'outside_{name}.json').read_text())
    return out


if __name__=='__main__':
    print(json.dumps(run(archives(Path(sys.argv[1]))),indent=2,allow_nan=False))
