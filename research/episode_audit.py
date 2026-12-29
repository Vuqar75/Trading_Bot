"""Retrospective attribution. Day ranks never enter orders."""
import json
from pathlib import Path
import sys

import numpy as np
import pandas as pd

from research import early_impulse as core
from research.impulse_calibration import oriented
from research.winner_net import design, predict


def extreme_days(close,start,stop):
    if start < 1 or (stop-start)%96:
        raise ValueError("complete days and previous close needed")
    ret = np.diff(np.log(close[:,start-1:stop]),axis=1)
    vol = np.sqrt((ret**2).reshape(len(close),-1,96).sum(axis=2))
    market = np.median(vol,axis=0)
    return np.argsort(-market,kind='stable')[:int(np.ceil(len(market)*.05))]+start//96


def interval(t,net,gap):
    if not len(t):
        return None
    groups = np.r_[0,np.cumsum(np.diff(t)>96)]
    counts = np.bincount(groups)
    sample = np.random.default_rng(7).integers(len(counts),size=(10000,len(counts)))
    n = counts[sample].sum(axis=1)
    def ci(x):
        means = np.bincount(groups,weights=x)[sample].sum(axis=1)/n
        return np.quantile(means,[.025,.975]).tolist()
    return dict(episodes=len(counts),net=ci(net),gap=ci(gap))


def totals(t,pred,a,b):
    if len(t)==0:
        return dict(n=0)
    gap = pred-b[:,0]
    out = dict(n=len(t),days=len(np.unique(t//96)),pred=float(pred.sum()),gap=float(gap.sum()),
               interval=interval(t,b[:,0],gap))
    for name,arr in [('base',a),('stress',b)]:
        net,gross,cost = arr.sum(axis=0)
        assert abs(net-gross+cost)<1e-7
        days = np.bincount(t//96,weights=arr[:,0],minlength=int(t.max()//96)+6)
        daily = np.sort(days)
        out[name] = dict(net=net,gross=gross,cost=cost,drop_worst=net-daily[0],
                         drop_worst5=net-daily[:5].sum(),drop_best5=net-daily[-5:].sum())
    return out


def replay(data,t,j,d,ev,extreme,expected):
    keep = ev>0
    k = t[keep]
    def trades(cost):
        rows = []
        for idx in np.flatnonzero(keep):
            sym = core.SYMBOLS[j[idx]]
            r = core.fill(data[2+j[idx]],sym,int(t[idx]),int(d[idx]),cost,1000)
            rows.append([r['net'],r['gross'],r['fees']+r['impact']])
        return np.array(rows)
    a,b = trades(1),trades(2)
    mask = np.isin(k//96,extreme)
    out = {label:totals(k[m],ev[keep][m],a[m],b[m]) for label,m in
           [('all',np.ones(len(k),bool)),('extreme',mask),('other',~mask)]}
    for cost in ['base','stress']:
        assert len(k)==expected[cost]['n']
        assert abs(out['all'][cost]['net']-expected[cost]['net'])<1e-7
    return out


def run(data):
    grid = pd.date_range('2023-01-01',periods=len(data[0]),freq='15min',tz='UTC')
    assert grid[-1].year==2025
    early = json.loads((core.ROOT/'early_results.json').read_text())
    direct = json.loads((core.ROOT/'winner_net.json').read_text())
    results = {}
    for year in ('2024','2025'):
        t = np.flatnonzero((grid.year==int(year))&(grid.minute==0))
        x = core.inputs(data,t)
        ok = np.isfinite(x).all(axis=(1,2))
        closes = data[2:,:,3]
        days = extreme_days(closes,t[0],t[-1]+4)
        spec = json.loads(core.gzip.decompress((core.ROOT/f'early_model_{year}.json.gz').read_bytes()))
        prob = core.infer(spec,x[ok].reshape(-1,x.shape[-1])).reshape(sum(ok),13,3)
        j,d,ev,p,_ = oriented(prob,spec['values'])
        features = design(dict(t=t[ok],j=j,d=d,ev=ev,p=p),t,x)
        reg = predict(direct[year]['model'],features)
        results[year] = dict(days=[str(grid[n*96].date()) for n in days],
            original=replay(data,t[ok],j,d,ev,days,early[year]),
            direct=replay(data,t[ok],j,d,reg,days,direct[year]['direct']))
    return results


if __name__=='__main__':
    print(json.dumps(run(core.archives(Path(sys.argv[1]))),indent=2,allow_nan=False))
