"""Offline five-minute decisions on contiguous USD-M minutes."""
import argparse
import hashlib
import json
from pathlib import Path

import numpy as np
import pandas as pd
from sklearn.ensemble import HistGradientBoostingClassifier, HistGradientBoostingRegressor

MINUTE = 60000
SPLIT = pd.Timestamp('2026-10-01', tz='UTC').value // 1000000


def load(folder, asset, hashes, *, taker=False):
    columns = [0, 1, 2, 3, 4, 5, 9] if taker else list(range(6))
    frames = []
    for path in sorted(folder.glob(f'{asset}USDT-1m-*.zip')):
        hashes[path.name] = hashlib.sha256(path.read_bytes()).hexdigest()
        frames.append(pd.read_csv(path).iloc[:, columns].to_numpy(float))
    tail = folder / f'{asset}.json'
    if tail.exists():
        hashes[tail.name] = hashlib.sha256(tail.read_bytes()).hexdigest()
        frames.append(np.array(json.loads(tail.read_text())[:-1], dtype=float)[:, columns])
    rows = np.concatenate(frames)
    stamp, op, high, low, close, volume = rows[:, :6].T
    if (not np.isfinite(rows).all() or np.any(np.diff(stamp) != MINUTE)
            or stamp[0] % (5*MINUTE) or np.any(low <= 0) or np.any(volume < 0)
            or np.any(low > np.minimum(op, close)) or np.any(high < np.maximum(op, close))):
        raise ValueError('invalid minute history')
    return rows


def candidates(rows, asset):
    bars = rows[:len(rows)//5*5].reshape(-1, 5, 6)
    close = pd.Series(bars[:, -1, 4])
    high = pd.Series(bars[:, :, 2].max(axis=1))
    low = pd.Series(bars[:, :, 3].min(axis=1))
    upper = high.rolling(12).max()
    lower = low.rolling(12).min()
    location = ((close-lower)/(upper-lower)).fillna(.5)
    efficiency = (close.diff(12)/close.diff().abs().rolling(12).sum()).fillna(0)
    trend = efficiency.abs() >= .35
    side = np.where(trend, np.sign(efficiency), np.where(location <= .25, 1, np.where(location >= .75, -1, 0)))
    hold = np.where(trend, 45, 10)
    minute = (np.arange(len(close))+1)*5
    stamp = rows[0, 0].astype(int)+minute*MINUTE
    amplitude = (high-low).rolling(12).mean()/close
    volume = pd.Series(bars[:, :, 5].sum(axis=1))
    features = np.column_stack([close.pct_change(n) for n in (1,3,12,48)] +
                               [efficiency, location, amplitude, side, trend, volume/(volume.rolling(12).mean()+1e-9),
                                np.full(len(close), asset == 'ETH')])
    valid = ((minute >= 245) & (minute+hold+2 < len(rows)) & (side != 0)
             & ((stamp//MINUTE % 480)+hold+2 < 480))
    return (minute[valid], stamp[valid], side[valid], hold[valid], features[valid])


def replay(rows, asset, signals, stress, wide):
    minute, stamp, side, hold, features = signals
    tick = .1 if asset == 'BTC' else .01
    impact = .0005 if stress else .0002
    start = minute + (2 if stress else 1)
    entry = side*np.ceil(side*rows[start, 1]*(1+side*impact)/tick)*tick
    distance = np.maximum(.0025, features[:, 6]*(2 if wide else 1.25))*entry
    stop = side*np.floor(side*(entry-side*distance)/tick)*tick
    target = side*np.ceil(side*(entry+side*distance*(2 if wide else 1.5))/tick)*tick
    end = start+hold
    raw = rows[end, 1].copy()
    reason = np.full(len(end), 'TIME')
    for offset in range(int(hold.max(initial=0))):
        pos = start+offset
        active = np.flatnonzero(pos < end)
        bar = rows[pos[active]]
        direction = side[active]
        hit_stop = np.where(direction > 0, bar[:, 3] <= stop[active], bar[:, 2] >= stop[active])
        hit_tp = np.where(direction > 0, bar[:, 2] >= target[active], bar[:, 3] <= target[active])
        sl = active[hit_stop]
        tp = active[hit_tp & ~hit_stop]
        raw[sl] = side[sl]*np.minimum(side[sl]*stop[sl], side[sl]*rows[pos[sl], 1])
        raw[tp] = target[tp]
        reason[sl] = 'SL'
        reason[tp] = 'TP'
        matched = active[hit_tp | hit_stop]
        end[matched] = pos[matched]+1
    price = side*np.floor(side*raw*(1-side*impact)/tick)*tick
    net = side*(price-entry)-.0005*(price+entry)
    return pd.DataFrame(dict(stamp=stamp, start=start, end=end, side=side, hold=hold,
                             entry=entry, stop=stop, target=target, exit=price, reason=reason,
                             unit_net=net, bps=net/entry*10000))


def account(frame, asset, policy, *, leverage=1, split=SPLIT):
    free = 0
    trades = []
    for r in frame.itertuples():
        if r.stamp < split or r.stamp < free:
            continue
        if policy != 'simple' and r.score <= 0:
            continue
        lev = 2 if policy == 'adaptive' and r.prob >= .6 and r.score >= 10 else leverage
        cap = min(100, 60/(1/lev+.0026))
        qty = np.floor(min(cap/r.entry, 5/(abs(r.entry-r.stop)+.002*r.entry))*1000)/1000
        if qty*r.entry < (50 if asset == 'BTC' else 20):
            continue
        free = r.stamp+(r.end-r.stamp_index)*MINUTE
        trades.append(dict(time=pd.Timestamp(r.stamp, unit='ms', tz='UTC').isoformat(),
                           side=int(r.side), hold=r.hold, entry=r.entry, stop=r.stop, target=r.target,
                           exit=r.exit, reason=r.reason, qty=qty, leverage=lev, net=qty*r.unit_net,
                           score=r.score, prob=r.prob, end_ms=free))
    pnl = np.array([t['net'] for t in trades])
    equity = 1000+np.r_[0, pnl.cumsum()]
    peaks = np.maximum.accumulate(equity)
    first_month = pd.Timestamp(split, unit='ms', tz='UTC')
    months = pd.date_range(first_month, periods=3, freq='MS').strftime('%Y-%m')
    return dict(count=len(trades), net=pnl.sum(), without_best=pnl.sum()-pnl.max(initial=0),
                closed_dd_pct=float(((peaks-equity)/peaks).max()*100),
                monthly=[sum(t['net'] for t in trades if t['time'][:7] == m) for m in months],
                trades=trades)


def model_inputs(sig, wide, symmetric):
    inputs = sig[4].copy()
    if symmetric:
        direction = sig[2]
        inputs[:, :5] *= direction[:, None]
        inputs[:, 5] = (inputs[:, 5]-.5)*direction
        inputs = np.delete(inputs, 7, axis=1)
    return np.column_stack([inputs, np.full(len(inputs), wide)])


def run(folder, symmetric=False):
    hashes = {}
    samples = {}
    train_x, train_y = [], []
    for asset in ('BTC','ETH'):
        rows = load(folder, asset, hashes)
        sig = candidates(rows, asset)
        samples[asset] = rows, sig
        train = sig[1]+(sig[3]+2)*MINUTE < SPLIT
        for wide in (False, True):
            train_x.append(model_inputs(sig, wide, symmetric)[train])
            train_y.append(replay(rows, asset, sig, True, wide).bps.to_numpy()[train])
    x, y = np.vstack(train_x), np.concatenate(train_y)
    params = dict(max_iter=70, max_leaf_nodes=9, min_samples_leaf=150, random_state=23, early_stopping=False)
    value = HistGradientBoostingRegressor(**params).fit(x, y)
    win = HistGradientBoostingClassifier(**params).fit(x, y>0)
    out = dict(hashes=hashes, labels=len(y))
    for asset, (rows, sig) in samples.items():
        features = [model_inputs(sig, wide, symmetric) for wide in (False,True)]
        scores = np.array([value.predict(f) for f in features])
        probs = np.array([win.predict_proba(f)[:,1] for f in features])
        best = scores.argmax(axis=0)
        out[asset] = dict(last_minute=int(rows[-1,0]), candidates=int((sig[1]>=SPLIT).sum()))
        for mode in ('base','stress'):
            variants = [replay(rows, asset, sig, mode=='stress', wide) for wide in (False,True)]
            result = {}
            for policy in ('simple','fixed','adaptive'):
                choice = np.zeros_like(best) if policy=='simple' else best
                frame = pd.concat([v.loc[choice==i] for i,v in enumerate(variants)]).sort_index()
                frame['score'] = scores[choice,np.arange(len(choice))]
                frame['prob'] = probs[choice,np.arange(len(choice))]
                frame['stamp_index'] = sig[0]
                result[policy] = account(frame, asset, policy)
            out[asset][mode] = result
    return out


if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('folder', type=Path)
    parser.add_argument('output', type=Path)
    parser.add_argument('--symmetric', action='store_true')
    args = parser.parse_args()
    args.output.write_text(json.dumps(run(args.folder, args.symmetric), allow_nan=False))
