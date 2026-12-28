"""Offline walk-forward paired direction model and calibration of selected signals."""
import gzip
import json
from pathlib import Path
import sys

import numpy as np
import pandas as pd
from sklearn.ensemble import HistGradientBoostingRegressor as HGB

from research.v2_portfolio import SPLIT, bounded_account, panel, summarize


def calibration(history, scores):
    cuts = history.score.quantile([.2, .4, .6, .8]).values
    lower = np.full(5, -np.inf)
    records = []
    for i in range(5):
        sample = history[np.searchsorted(cuts, history.score) == i]
        y = sample.bps
        weeks = sample.time.dt.strftime('%G-%V')
        sums = (y - y.mean()).groupby(weeks).sum()
        g = len(sums)
        if len(y) >= 100 and g >= 16:
            se = np.sqrt(g/(g-1) * sums.pow(2).sum()) / len(y)
            lower[i] = y.mean() - 2 * se
        records.append(dict(n=len(y), weeks=g, mean=float(y.mean()) if len(y) else None,
                            floor=lower[i] if np.isfinite(lower[i]) else None))
    return lower[np.searchsorted(cuts, scores)] > 0, records


def old_ranks(x, stress):
    train = stress.time < SPLIT
    model = HGB(max_iter=90, max_leaf_nodes=15, min_samples_leaf=250,
                early_stopping=False, random_state=7)
    model.fit(x[train], stress.loc[train, 'bps'])
    test = stress[~train].copy()
    test['prediction'] = model.predict(x[~train])
    rank = test.groupby('time').prediction.rank(method='first', ascending=False)
    return {i: test.loc[rank == i, ['prediction', 'bps']].mean().to_dict()
            for i in (1, 2, 15, 30)}


def winners(x, stress, start, end):
    a, b = [stress.loc[stress.side == s] for s in (1, -1)]
    keys = ['time', 'symbol']
    if not a[keys].reset_index(drop=True).equals(b[keys].reset_index(drop=True)):
        raise ValueError('unpaired outcomes')
    train = (a.time < start).to_numpy()
    test = ((a.time >= start) & (a.time < end)).to_numpy()
    long, short = a.bps.to_numpy(), b.bps.to_numpy()
    common, direction = (long + short)/2, (long - short)/2
    def predict(label):
        model = HGB(max_iter=60, max_leaf_nodes=7, min_samples_leaf=500,
                    early_stopping=False, random_state=7)
        model.fit(x.loc[a.index[train]], label[train])
        return model.predict(x.loc[a.index[test]])
    c, d = predict(common), predict(direction)
    idx = np.where(d >= 0, a.index[test], b.index[test])
    scored = stress.loc[idx, keys + ['side', 'bps']].copy()
    scored['score'] = c + abs(d)
    scored['pred_common'] = c
    scored['pred_direction'] = abs(d)
    scored['common'] = common[test]
    scored['direction'] = np.where(d >= 0, 1, -1) * direction[test]
    return scored.loc[scored.groupby('time').score.idxmax()]


def run(x, base, stress):
    ranks = old_ranks(x, stress)
    past, logs, groups = [], [], {}
    for start in pd.date_range('2023-07-01', '2025-10-01', freq='QS', tz='UTC'):
        chosen = winners(x, stress, start, start + pd.DateOffset(months=3))
        if start >= SPLIT:
            chosen['calibrated'], groups[str(start.date())] = calibration(
                pd.concat(past[-2:]), chosen.score)
            logs.append(chosen)
        past.append(chosen)
    log = pd.concat(logs)
    result = dict(ranks=ranks, groups=groups, mean=log.mean(numeric_only=True).to_dict())
    for name, mask in [('raw', log.score > 0), ('calibrated', log.calibrated)]:
        selected = log[mask]
        report = dict(signals=len(selected), long=int((selected.side == 1).sum()))
        for label, market in [('base', base), ('stress', stress)]:
            trades = market.loc[selected.index]
            report[label] = summarize(bounded_account(trades[trades.valid]))
        result[name] = report
    result['decisions'] = json.loads(log.to_json(orient='records', date_format='iso'))
    return result


def save(data, out):
    result = run(*data)
    Path(out).write_bytes(gzip.compress(json.dumps(result, allow_nan=False).encode(), mtime=0))


if __name__ == '__main__':
    data, hashes = panel(Path(sys.argv[1]), '2025-12')
    with gzip.open(Path(__file__).with_name('v2_development.json.gz')) as archive:
        if hashes != json.load(archive)['hashes']:
            raise ValueError('unexpected data')
    save(data, sys.argv[2])
