"""Export numeric trees without pickle. Check every classic walk-forward score."""
import gzip
import json
import sys
from pathlib import Path

from research.shape_library import simulate, HistGradientBoostingClassifier, HistGradientBoostingRegressor, load
from research.shape_scan import ROOT, score, vector, scan, pd, np, inspect


def pack(est):
    trees=[]
    for tree, in est._predictors:
        trees.append([[float(n['value'])] if n['is_leaf'] else
                      [int(n['feature_idx']),float(n['num_threshold']),int(n['left']),int(n['right'])]
                      for n in tree.nodes])
    return dict(bias=float(est._baseline_prediction[0,0]),trees=trees)


def export(grid,bars):
    plans=sorted([p for a,v in enumerate(bars) for w in [5,15] for d in [1,-1]
                  for p in scan(v,a,w,d) if p['kind']!='learned' and p['horizon']<len(grid)],
                 key=lambda p:p['t'])
    y=np.array([simulate(p,bars[p['asset']],2).get('bp',np.nan) for p in plans])
    x=np.array([vector(p) for p in plans])
    opts=dict(max_iter=60,max_leaf_nodes=7,min_samples_leaf=50,early_stopping=False,random_state=7)
    bundles={}
    for year in [2023,2024,2025]:
        last=len(grid) if year==2025 else grid.get_loc(pd.Timestamp(str(year+1),tz='UTC'))
        train=np.array([p['horizon']<last for p in plans])
        filled=train&np.isfinite(y)
        bundles[str(year)]=dict(fill=pack(HistGradientBoostingClassifier(**opts).fit(x[train],np.isfinite(y[train]))),
                                net=pack(HistGradientBoostingRegressor(**opts).fit(x[filled],y[filled])))
    with gzip.open(ROOT/'shape_library.json.gz') as f:
        history=json.load(f)['classic']
    for saved in history['decisions']:
        p=plans[saved['index']]
        when=grid[p['t']]
        assert saved['minute']==p['t']
        actual=score(bundles[str(when.year-1)],p)
        np.testing.assert_allclose(actual,[saved['probability'],saved['forecast_bp']],rtol=0,atol=1e-10)
    for trade in history['ml1']['ledger']:
        p=plans[trade['index']]
        t=p['t']
        cutoff=grid[t]
        start=grid.get_loc(cutoff.floor('4h')-pd.Timedelta(days=2))
        local=inspect(bars[p['asset']][start:t],p['asset'],cutoff,bundles)
        assert local['status']=='CANDIDATE'
        assert any(r['pattern']==p['kind'] and r['bar_min']==p['bar'] for r in local['plans'])
    print('confirmed plans and cutoff replays',len(history['decisions']),len(history['ml1']['ledger']))
    (ROOT/'shape_models.json').write_text(json.dumps(bundles,allow_nan=False))


if __name__=='__main__':
    grid,bars,hashes=load(Path(sys.argv[1]))
    with gzip.open(ROOT/'v2_shock_full.json.gz') as f:
        assert hashes==json.load(f)['hashes']
    export(grid,bars)
