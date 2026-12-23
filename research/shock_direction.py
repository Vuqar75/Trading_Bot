"""Compare momentum, reversal and out-of-sample directional decisions."""
import argparse
import gzip
import json
from pathlib import Path

import numpy as np
import pandas as pd
from sklearn.ensemble import HistGradientBoostingRegressor

from .regime5 import MINUTE, account, load, replay


def events(rows, asset):
    bars = rows[:len(rows)//5*5].reshape(-1, 5, 6)
    close = pd.Series(bars[:, -1, 4])
    high = pd.Series(bars[:, :, 2].max(axis=1))
    low = pd.Series(bars[:, :, 3].min(axis=1))
    volume = pd.Series(bars[:, :, 5].sum(axis=1))
    amplitude = (high-low)/close
    prior = amplitude.shift().rolling(12).median()
    impulse = close.pct_change()
    side = np.sign(impulse.to_numpy())
    minute = np.arange(1, len(close)+1)*5
    stamp = int(rows[0, 0])+minute*MINUTE
    position = ((close-low)/(high-low)).fillna(.5)
    features = np.column_stack([
        impulse.abs(), close.pct_change(3)*side, close.pct_change(12)*side,
        close.pct_change(48)*side, (position-.5)*side,
        volume/(volume.shift().rolling(12).mean()+1e-9),
        amplitude.rolling(12).mean(), prior, np.full(len(close), asset=='ETH')])
    selected = ((impulse.abs() >= .0035) & (impulse.abs() >= 2*prior)
                & (minute >= 245) & (minute+32 < len(rows))
                & (stamp//MINUTE % 480 < 448)).to_numpy()
    return (minute[selected], stamp[selected], side[selected],
            np.full(selected.sum(), 30), features[selected])


def outcomes(rows, asset, signal, stress):
    minute, stamp, side, hold, features = signal
    return [replay(rows, asset, (minute, stamp, side*sign, hold, features), stress, False)
            for sign in (1, -1)]


def forecast(samples, *, first_month=10, scenario='stress', year=2026):
    times = np.concatenate([sig[1] for sig, _ in samples.values()])
    x = np.vstack([sig[4] for sig, _ in samples.values()])
    labels = np.vstack([np.column_stack([v.bps for v in cases[scenario]])
                        for _, cases in samples.values()])
    scores = np.full_like(labels, np.nan)
    for month in range(first_month, first_month+3):
        start = pd.Timestamp(year, month, 1, tz='UTC')
        end = start + pd.offsets.MonthBegin()
        train = times+32*MINUTE < start.value//1000000
        test = (times >= start.value//1000000) & (times < end.value//1000000)
        for i in range(2):
            model = HistGradientBoostingRegressor(max_iter=60, max_leaf_nodes=7,
                min_samples_leaf=40, early_stopping=False, random_state=23)
            model.fit(x[train], labels[train, i])
            scores[test, i] = model.predict(x[test])
    return np.split(scores, np.cumsum([len(sig[0]) for sig, _ in samples.values()])[:-1])


def run(folder):
    hashes = {}
    samples = {}
    for asset in ('BTC', 'ETH'):
        rows = load(folder, asset, hashes)
        sig = events(rows, asset)
        samples[asset] = sig, {mode: outcomes(rows, asset, sig, mode=='stress')
                               for mode in ('base', 'stress')}
    result = {'hashes': hashes}
    for asset, scores in zip(samples, forecast(samples), strict=True):
        sig, scenarios = samples[asset]
        test = np.isfinite(scores).all(axis=1)
        result[asset] = {'events': int(test.sum()), 'wait': int((scores.max(axis=1)<=0).sum())}
        for mode, cases in scenarios.items():
            output = {}
            for name, choice in [('follow', np.zeros(len(scores), int)),
                                 ('fade', np.ones(len(scores), int)), ('model', scores.argmax(axis=1))]:
                frame = pd.concat([case.loc[(choice==i) & test] for i, case in enumerate(cases)]).sort_index()
                frame['stamp_index'] = sig[0][test]
                frame['score'] = scores[test].max(axis=1)
                if name == 'model':
                    frame = frame.loc[frame.score>0].copy()
                frame['prob'] = None
                output[name] = {str(lev):account(frame, asset, 'simple', leverage=lev) for lev in (1,2)}
            result[asset][mode] = output
    return result


if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('folder', type=Path)
    parser.add_argument('output', type=Path)
    args = parser.parse_args()
    args.output.write_bytes(gzip.compress(json.dumps(run(args.folder), allow_nan=False).encode(), mtime=0))
