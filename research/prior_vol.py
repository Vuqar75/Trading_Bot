"""Strict trailing 24h volatility diagnostic, never selects a new trade."""
import json
from pathlib import Path
import sys

import numpy as np
import pandas as pd
from research.episode_audit import core, oriented, predict, design


def trailing(close,t):
    if min(t)<97 or max(t)>close.shape[1]:
        raise ValueError('96 complete returns required')
    series = []
    for market in close:
        ret = np.diff(np.log(market))
        rolling = pd.Series(ret**2).rolling(96).sum()
        series.append(np.sqrt(rolling.to_numpy()[t-2]))
    return np.median(series,axis=0)


def statistics(flag,truth):
    positives = int(flag.sum())
    hits = int(sum(flag & truth))
    return dict(n=len(flag),flagged=positives,extreme=int(truth.sum()),hits=hits,
                precision=hits/positives if positives else None,
                recall=hits/int(truth.sum()) if truth.any() else None)


def net(t,returns):
    if not len(t):
        return dict(n=0,net=0.,without_best_day=0.)
    day = np.bincount(t//96,weights=returns)
    return dict(n=len(t),net=float(returns.sum()),without_best_day=float(returns.sum()-day.max()))


def run(data,prepared=None):
    grid = pd.date_range('2023-01-01',periods=len(data[0]),freq='15min',tz='UTC')
    assert grid[-1].year==2025
    times = np.arange(100,len(grid),4)
    measure = trailing(data[2:,:,3],times)
    old = json.loads((core.ROOT/'episode_audit.json').read_text())
    direct = json.loads((core.ROOT/'winner_net.json').read_text())
    result = {}
    for yr in (2024,2025):
        year = str(yr)
        days = set(old[year]['days'])
        train = grid[times].year==yr-1
        test = grid[times].year==yr
        assert times[train].max()<times[test].min()
        threshold = float(np.quantile(measure[train],.95))
        flag = measure[test]>=threshold
        truth = np.array([str(d.date()) in days for d in grid[times[test]]])
        a = dict(threshold=threshold,hours=statistics(flag,truth))
        if prepared is None:
            t = times[test]
            x = core.inputs(data,t)
            ok = np.isfinite(x).all(axis=(1,2))
            spec = json.loads(core.gzip.decompress((core.ROOT/f'early_model_{year}.json.gz').read_bytes()))
            p = core.infer(spec,x[ok].reshape(-1,x.shape[-1])).reshape(sum(ok),13,3)
            j,d,ev,w,_ = oriented(p,spec['values'])
            obs = dict(t=t[ok],j=j,d=d,ev=ev,p=w)
        else:
            obs,t,x = prepared[yr]
        reg = predict(direct[year]['model'],design(obs,t,x))
        for method,score in [('original',obs['ev']),('direct',reg)]:
            selected = score>0
            k = obs['t'][selected]
            idx = np.searchsorted(times[test],k)
            assert np.array_equal(times[test][idx],k)
            active = flag[idx]
            r = statistics(active,truth[idx])
            assert r['extreme']==old[year][method]['extreme']['n']
            for label,cost in [('base',1),('stress',2)]:
                pnl = np.array([core.fill(data[2+j],core.SYMBOLS[j],int(slot),int(side),cost,1000)['net']
                                for slot,j,side in zip(k,obs['j'][selected],obs['d'][selected])])
                assert abs(pnl.sum()-old[year][method]['all'][label]['net'])<1e-7
                r[label] = dict(high=net(k[active],pnl[active]),other=net(k[~active],pnl[~active]))
            a[method]=r
        result[year]=a
    return result


if __name__=='__main__':
    print(json.dumps(run(core.archives(Path(sys.argv[1]))),indent=2,allow_nan=False))
