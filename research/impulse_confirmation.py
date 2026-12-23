"""Delayed confirmation and execution-sensitive paired direction choice."""
import argparse
import gzip
import json
from pathlib import Path

import numpy as np
import pandas as pd

from .regime5 import MINUTE, account, load, replay
from .shock_direction import events, forecast


def confirmed(rows, asset):
    if np.any((rows[:, 6] < 0) | (rows[:, 6] > rows[:, 5])):
        raise ValueError('invalid taker volume')
    minute, stamp, side, hold, features = events(rows[:, :6], asset)
    valid = (minute+37 < len(rows)) & (stamp//MINUTE % 480 < 443)
    m, t, s, h, x = (a[valid] for a in (minute, stamp, side, hold, features))
    first = rows[m[:, None]+np.arange(-5, 0)]
    second = rows[m[:, None]+np.arange(5)]

    def pressure(window):
        total = window[:, :, 5].sum(axis=1)
        buy = window[:, :, 6].sum(axis=1)
        return s*np.divide(2*buy-total, total, out=np.zeros_like(total), where=total>0)

    start = rows[m-6, 4]
    peak = np.where(s>0, first[:, :, 2].max(axis=1), first[:, :, 3].min(axis=1))
    change = first[:, -1, 4]-start
    retained = (second[:, -1, 4]-start)/change
    past_peak = (second[:, -1, 4]-peak)/change
    flow = pressure(second)
    direction = np.select([(past_peak>0) & (flow>0), (retained<.5) & (flow<0)], [1,-1], 0)
    expanded = np.column_stack([x, retained, past_peak, pressure(first), flow,
                                flow-pressure(first), second[:, :, 5].sum(axis=1) /
                                (first[:, :, 5].sum(axis=1)+1e-9)])
    return (m+5, t+5*MINUTE, s, h, expanded), direction


def collect(rows, asset):
    signal, rule = confirmed(rows, asset)
    m, t, s, h, x = signal
    cases = {mode:[replay(rows, asset, (m,t,s*sign,h,x), mode=='stress', True)
                   for sign in (1,-1)] for mode in ('base','stress')}
    return signal, cases, rule


def evaluate(asset, signal, cases, rule, scores, split):
    minute, stamp = signal[:2]
    test = stamp >= split
    if not np.isfinite(scores[:, test]).all():
        raise ValueError('missing out-of-sample score')
    worst = scores.min(axis=0)
    best = worst.max(axis=1)
    direction = np.where(worst[:, 0]>worst[:, 1], 1, -1)
    policies = {'breakout':(rule==1).astype(int), 'reversal':-(rule==-1).astype(int),
                'paired':np.where(best>0, direction, 0), 'reserve':np.where(best>10, direction, 0)}
    # Independent accounts prevent a discarded side from blocking a later entry.
    policies['short_only'] = np.where(policies['reserve']*signal[2] < 0, policies['reserve'], 0)
    policies['long_only'] = np.where(policies['reserve']*signal[2] > 0, policies['reserve'], 0)
    result = {'events':int(test.sum())}
    for mode, sides in cases.items():
        result[mode] = {}
        for name, action in policies.items():
            frame = pd.concat([frame.loc[test & (action==sign)] for frame, sign in
                               zip(sides, (1,-1), strict=True)]).sort_index()
            frame['stamp_index'] = minute[frame.index]
            frame['score'] = best[frame.index] if name not in ('breakout','reversal') else None
            frame['prob'] = None
            result[mode][name] = {str(gear): account(frame, asset, 'simple', leverage=gear, split=split)
                                  for gear in (1,2)}
    return result


def run(folder, first_month=10, year=2026):
    hashes = {}
    data = {asset:collect(load(folder, asset, hashes, taker=True), asset) for asset in ('BTC','ETH')}
    samples = {asset:(sig, cases) for asset,(sig,cases,_) in data.items()}
    predictions = [forecast(samples, first_month=first_month, scenario=mode, year=year) for mode in ('base','stress')]
    split = pd.Timestamp(year, first_month, 1, tz='UTC').value//1000000
    return {'hashes':hashes, **{asset:evaluate(asset, *data[asset], np.stack([p[i] for p in predictions]), split)
                               for i,asset in enumerate(data)}}


if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('folder', type=Path)
    parser.add_argument('output', type=Path)
    parser.add_argument('--first-month', choices=(4,10), type=int, default=10)
    parser.add_argument('--year', type=int, default=2026)
    args = parser.parse_args()
    raw = json.dumps(run(args.folder, args.first_month, args.year), allow_nan=False).encode()
    args.output.write_bytes(gzip.compress(raw, mtime=0))
