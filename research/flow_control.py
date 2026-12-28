"""Offline V2-006. Monthly USD-M archives only, through December 2025."""
import gzip
import hashlib
import json
import sys
from pathlib import Path

import numpy as np
import pandas as pd
import sklearn
from sklearn.linear_model import LogisticRegression
from sklearn.metrics import brier_score_loss, roc_auc_score
from sklearn.pipeline import make_pipeline
from sklearn.preprocessing import StandardScaler

from research.move_gate import account


def read(root, asset, grid):
    digest = hashlib.sha256()

    def series(folder, kind, cols):
        parts = []
        for m in pd.period_range('2024-12', '2025-12', freq='M'):
            path = root / folder / f'{asset}USDT-{kind}-{m}.zip'
            digest.update(hashlib.sha256(path.read_bytes()).digest())
            parts.append(pd.read_csv(path, usecols=cols))
        frame = pd.concat(parts, ignore_index=True)
        if not np.isfinite(frame.values).all():
            raise ValueError('missing data')
        if kind == '1m':
            assert pd.DatetimeIndex(pd.to_datetime(frame.open_time, unit='ms', utc=True)).equals(grid)
        return frame

    bars = series('minute/klines', '1m', ['open_time','open','high','low','close','volume','taker_buy_volume'])
    assert bars.taker_buy_volume.between(0, bars.volume).all()
    assert (bars.low > 0).all() and all(bars[k].between(bars.low, bars.high).all() for k in ('open','close'))
    if asset == 'ETH':
        marks = series('minute/markPriceKlines', '1m', ['open_time','open'])
        rates = series('fundingRate','fundingRate',['calc_time','last_funding_rate'])
        idx = rates.calc_time.to_numpy() // 60000
        assert np.array_equal(idx, bars.open_time.to_numpy()[::480] // 60000)
        bars['funding'] = 0.
        bars.loc[::480,'funding'] = rates.last_funding_rate.to_numpy() * marks.open.to_numpy()[::480]
    return bars, digest.hexdigest()


def features(frames, t):
    assert t.min() >= 61
    returns, flow = [], []
    for frame in frames:
        c = frame.close.to_numpy()
        for w in (5, 15, 60):
            r = c[t-1] / c[t-1-w] - 1
            sums = frame[['volume','taker_buy_volume']].rolling(w).sum().to_numpy()[t-1]
            assert (sums[:,0] > 0).all()
            share = sums[:,1] / sums[:,0]
            returns.append(r)
            flow.extend([share, (share-.5)*abs(r)])
    return np.column_stack(returns), np.column_stack(returns+flow)


def evaluate(x, y, train, test, grid, v, slots):
    fit = make_pipeline(StandardScaler(), LogisticRegression(C=1., max_iter=1000))
    fit.fit(x[train], y[train])
    p = fit.predict_proba(x[test])[:,1]
    d = np.where(p >= .60, 1, np.where(p <= .40, -1, 0))
    out = dict(auc=roc_auc_score(y[test], p), brier=brier_score_loss(y[test], p),
               signals={name:int(sum(d == s)) for name,s in [('long',1),('short',-1),('wait',0)]})
    for name, cost in [('base',1), ('stress',2)]:
        result = account(grid, v, slots[test][d != 0], d[d != 0], cost)
        rows = result.pop('ledger')
        for row in rows:
            pnl = row['side'] * row['qty'] * (row['exit']-row['entry'])
            fee = row['qty'] * (row['entry']+row['exit']) * .0005 * cost
            assert abs(pnl-fee+row['funding']-row['net']) < 1e-9
        assert abs(result['long']+result['short']-result['net']) < 1e-9
        result['long_n'] = sum(r['side']==1 for r in rows)
        result['short_n'] = len(rows)-result['long_n']
        out[name] = result
    return out


def run(root):
    grid = pd.date_range('2024-12-01', periods=396*1440, freq='min', tz='UTC')
    btc, bh = read(root,'BTC',grid)
    eth, eh = read(root,'ETH',grid)
    gate = Path(__file__).with_name('move_gate.json.gz')
    with gzip.open(gate) as f:
        times = pd.DatetimeIndex([row[0] for row in json.load(f)['signals']])
    slots = np.arange(31*1440, len(grid)-60, 60)
    assert times.is_monotonic_increasing and times.is_unique and len(times)==1108
    assert times.isin(grid[slots]).all()
    split = grid.get_loc(pd.Timestamp('2025-07-01',tz='UTC'))
    train = slots+60 < split
    test = (slots >= split) & grid[slots].isin(times)
    assert slots[train].max()+60 < slots[test].min() and train.sum()==4343
    v = eth[['open','high','low','close','funding']].to_numpy()
    change = v[slots+60,0] - v[slots+1,0]
    out = dict(btc_sha256=bh, eth_sha256=eh, gate_sha256=hashlib.sha256(gate.read_bytes()).hexdigest(),
               sklearn=sklearn.__version__, train=int(train.sum()), test=int(test.sum()),
               ties=int(sum(change[test]==0)), up=int(sum(change[test]>0)))
    for key, x in zip(('returns','flow'), features([btc,eth], slots)):
        out[key] = evaluate(x, change>0, train, test, grid, v, slots)
    return out


if __name__ == '__main__':
    Path(sys.argv[2]).write_text(json.dumps(run(Path(sys.argv[1])), indent=2, allow_nan=False)+'\n')
