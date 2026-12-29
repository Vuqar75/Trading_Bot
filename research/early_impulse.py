"""Causal 13-contract forecast with a separate offline label and execution path."""
import gzip
import json
from pathlib import Path
import sys

import numpy as np
import pandas as pd
from scipy.special import softmax
from sklearn.ensemble import HistGradientBoostingClassifier
from sklearn.metrics import roc_auc_score

from research.outside_eth import SYMS, archives, panel, panel_features, fill, ledger

ROOT = Path(__file__).parent
SYMBOLS = SYMS[2:]
SIDES = (1,-1)


def inputs(data,t):
    """Rows are ordered first by time, then by symbol. t is the unobserved bar."""
    if min(t)<97:
        raise ValueError('need 97 closed bars')
    i = t-1
    context = np.column_stack([panel_features(v)[i] for v in data[:2]])
    targets = data[2:]
    hourly = np.stack([v[i,3]/v[i-4,3]-1 for v in targets])
    median = np.median(hourly,axis=0)
    breadth = (hourly>0).mean(axis=0)
    spread = hourly.std(axis=0)
    clock = 2*np.pi*(t%96)/96
    features = []
    for j,v in enumerate(targets):
        c = v[:,3]
        ret = pd.Series(np.log(c)).diff()**2
        def vol(n):
            return np.sqrt(ret.rolling(n).sum().to_numpy()[i])
        def width(n):
            return (pd.Series(v[:,1]).rolling(n).max()-pd.Series(v[:,2]).rolling(n).min()).to_numpy()[i]
        squeeze = width(4)/np.maximum(width(24),1e-12)
        features.append(np.column_stack((panel_features(v)[i],context,c[i]/c[i-16]-1,
            c[i]/c[i-96]-1,vol(4),vol(24),squeeze,hourly[j]-median,breadth,spread,
            np.sin(clock),np.cos(clock))))
    return np.stack(features,axis=1)


def labels(v,t):
    prior = v[t-1,3]
    quiet = ((np.abs(prior/v[t-3,3]-1)<.01-1e-12)&
             (v[t,1]<prior*1.01)&(v[t,2]>prior*.99))
    move = v[t+3,0]/v[t+1,0]-1
    return np.where(quiet & (move>=.01-1e-12),1,
                    np.where(quiet & (move<=-.01+1e-12),2,0))


def training_net(data,t):
    out = np.empty((len(t),len(SYMBOLS),2))
    for j,(s,v) in enumerate(zip(SYMBOLS,data[2:],strict=True)):
        for i,k in enumerate(t.tolist()):
            for col,d in enumerate(SIDES):
                r = fill(v,s,k,d,2,1000)
                out[i,j,col] = r['net'] if r else 0.
    return out


def prepare(data):
    assert data.shape==(15,1096*96,7)
    grid = pd.date_range('2023-01-01',periods=len(data[0]),freq='15min',tz='UTC')
    t = np.arange(100,len(grid)-3,4)
    x = inputs(data,t)
    y = np.column_stack([labels(v,t) for v in data[2:]])
    train = grid[t+3].year<2025
    net = training_net(data,t[train])
    return t,x,y,net


def export(model,values,year):
    """Portable numeric trees without executable pickle payloads."""
    trees = []
    for iteration in model._predictors:
        for tree in iteration:
            nodes = [[int(n['feature_idx']),float(n['num_threshold']),int(n['left']),
                      int(n['right']),float(n['value'])] if not n['is_leaf'] else
                     [-1,0.,0,0,float(n['value'])] for n in tree.nodes]
            trees.append(nodes)
    return dict(schema=1,test_year=year,symbols=SYMBOLS,classes=['background','up','down'],
                features=int(model.n_features_in_),offset=model._baseline_prediction[0].tolist(),
                values=values.tolist(),trees=trees)


def infer(spec,x):
    if x.ndim!=2 or x.shape[1]!=spec['features'] or not np.isfinite(x).all():
        raise ValueError('invalid closed-bar features')
    scores = np.tile(spec['offset'],(len(x),1))
    for j,nodes in enumerate(spec['trees']):
        a = np.asarray(nodes)
        pos = np.zeros(len(x),dtype=int)
        while True:
            r = np.flatnonzero(a[pos,0]>=0)
            if not r.size:
                break
            f,threshold,left,right,_ = a[pos[r]].T
            pos[r] = np.where(x[r,f.astype(int)]<=threshold,left,right).astype(int)
        scores[:,j%3] += a[pos,4]
    return softmax(scores,axis=1)


def split(grid,t,year):
    return grid[t+3].year<year,(grid[t].year==year)&(grid[t+3].year==year)


def train(grid,t,x,y,net,year):
    tr,te = split(grid,t,year)
    return train_window(t,x,y,net,year,tr,te)


def train_window(t,x,y,net,year,tr,te):
    assert np.array_equal(np.flatnonzero(tr),np.arange(tr.sum()))
    assert t[tr].max()+3<t[te].min() and len(net)>=tr.sum()
    valid = np.isfinite(x[tr]).all(axis=2)
    a,b = x[tr][valid],y[tr][valid]
    pnl = net[:tr.sum()][valid]
    values = np.stack([pnl[b==i].mean(axis=0) for i in range(3)])
    model = HistGradientBoostingClassifier(max_iter=60,max_leaf_nodes=7,min_samples_leaf=150,
                                          early_stopping=False,random_state=7)
    model.fit(a,b)
    assert list(model.classes_)==[0,1,2]
    spec = export(model,values,year)
    spec['train_counts'] = np.bincount(b).tolist()
    valid_test = np.isfinite(x[te]).all(axis=2)
    test = x[te][valid_test]
    pred = model.predict_proba(test)
    return spec,pred


def save(path,obj):
    path.write_bytes(gzip.compress(json.dumps(obj,separators=(',',':'),allow_nan=False).encode(),mtime=0))


def fit_files(t,x,y,net,folder):
    grid = pd.date_range('2023-01-01',periods=1096*96,freq='15min',tz='UTC')
    for year in (2024,2025):
        spec,p = train(grid,t,x,y,net,year)
        path = folder/f'early_model_{year}.json.gz'
        save(path,spec)
        _,te = split(grid,t,year)
        q = infer(json.loads(gzip.decompress(path.read_bytes())),x[te][np.isfinite(x[te]).all(axis=2)])
        np.testing.assert_allclose(p,q,rtol=1e-12,atol=1e-12)
        print(year,spec['train_counts'],spec['values'],float(np.max(np.abs(p-q))),file=sys.stderr)


def choose(p,values):
    """Return candidate indices even on WAIT to allow an audit of the cutoff."""
    expected = p@np.asarray(values)
    winners = expected.reshape(len(p),-1).argmax(axis=1)
    j,d = winners//2,winners%2
    return j,1-2*d,expected[np.arange(len(p)),j,d]


def measures(actual,prob):
    return dict(auc=float(roc_auc_score(actual,prob)),brier=float(np.mean((actual-prob)**2)),
                mean_p=float(prob.mean()))


def assess(grid,markets,t,x,y,spec,old):
    from sklearn.linear_model import LogisticRegression
    from sklearn.preprocessing import StandardScaler
    from sklearn.pipeline import make_pipeline
    year = spec['test_year']
    tr,te = split(grid,t,year)
    all_t = t[te]
    ok = np.isfinite(x[te]).all(axis=(1,2))
    times = all_t[ok]
    xx = x[te][ok]
    target = y[te][ok]
    prob = infer(spec,xx.reshape(-1,xx.shape[-1])).reshape(len(times),len(SYMBOLS),3)
    big = target>0
    score = prob[:,:,1:].sum(axis=2)
    valid = np.isfinite(x[tr]).all(axis=2)
    train_target = y[tr][valid]>0
    # Feature 26 is trailing one-hour realized volatility.
    baseline = make_pipeline(StandardScaler(),LogisticRegression(C=1,max_iter=1000))
    baseline.fit(x[tr][valid][:,[26]],train_target)
    vol_p = baseline.predict_proba(xx[:,:,26].reshape(-1,1))[:,1].reshape(big.shape)
    result = dict(hours=len(all_t),incomplete=int(sum(~ok)),market_hours=big.size,
                  impulses=int(big.sum()),rate=float(big.mean()),
                  prior=measures(big.ravel(),np.full(big.size,train_target.mean())),
                  model=measures(big.ravel(),score.ravel()),
                  volatility=measures(big.ravel(),vol_p.ravel()),
                  conditional_direction=float(np.mean((prob[:,:,1:].argmax(axis=2)+1)[big]==target[big])))
    i = np.arange(len(times))
    # Diagnostic only: largest probability of any one directed impulse.
    pick = prob[:,:,1:].reshape(len(times),-1).argmax(axis=1)
    j,d = pick//2,pick%2
    hit = target[i,j]==d+1
    result['top'] = dict(correct=int(hit.sum()),wrong=int((big[i,j]&~hit).sum()),
                         no_impulse=int((~big[i,j]).sum()),mean_p=float(prob[i,j,d+1].mean()))
    candidate,side,ev = choose(prob,spec['values'])
    signals = {}
    rows = []
    for a,k in enumerate(times.tolist()):
        sym = SYMBOLS[candidate[a]]
        action = int(side[a]) if ev[a]>0 else 0
        if action:
            signals[k] = (float(ev[a]),sym,action)
        rows.append([grid[k].isoformat(),sym,action,float(ev[a]),SYMBOLS[j[a]],
                     int(1-2*d[a]),float(prob[a,j[a],d[a]+1])])
    rows.extend([[grid[k].isoformat(),None,0,None,None,0,None] for k in all_t[~ok]])
    rows.sort()
    assert len(rows)==len(set(r[0] for r in rows))==len(all_t)
    result.update(signals=len(signals),wait=len(all_t)-len(signals),
                  old_hours=len(old),new_hours=len(signals.keys()-old.keys()))
    for label,cost in [('base',1),('stress',2)]:
        a = ledger(grid,markets,signals,cost,False)
        a['predicted_usdt'] = a.pop('predicted_bp')
        result[label] = a
        result['old_'+label] = ledger(grid,markets,old,cost,False)
        assert abs(a['net']-(a['gross']-a['fees']-a['impact']+a['funding']))<1e-7
    return result,rows


def evaluate(data,t,x,y,folder):
    results = {}
    log = dict(columns=['decision_utc','candidate','order_side_or_zero','expected_stress_usdt',
                        'top_impulse_symbol','top_impulse_side','top_impulse_probability'])
    def audit(year,grid,others,signals,*unused):
        spec = json.loads(gzip.decompress((folder/f'early_model_{year}.json.gz').read_bytes()))
        assert spec['test_year']==year and spec['symbols']==SYMBOLS
        results[year],log[year] = assess(grid,others,t,x,y,spec,signals)
    previous = panel(data,callback=audit)
    assert json.loads(json.dumps(previous))==json.loads((ROOT/'outside_15m.json').read_text())
    save(folder/'early_hours.json.gz',log)
    (folder/'early_results.json').write_text(json.dumps(results,indent=2,allow_nan=False)+'\n')


if __name__=='__main__':
    data = archives(Path(sys.argv[1]))
    t,x,y,net = prepare(data)
    fit_files(t,x,y,net,ROOT)
    evaluate(data,t,x,y,ROOT)
