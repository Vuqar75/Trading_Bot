"""Evaluate spots leading their perps with observed quote arrival times."""
import argparse
import hashlib
import json
from dataclasses import replace
from datetime import datetime, timezone
from pathlib import Path

import numpy as np
import pandas as pd

from .ai_reversal_admission import make_model
from .eth_micro_scalp import Execution, SEC, simulate

TRAIN = ('2026-09-01', '2026-10-01')
TEST = ('2026-11-01', '2026-12-01')
MARKETS = {
    'BTCUSDT': Execution(tick=.1, step=.001, minimum=50, hold=60*SEC, collateral=60),
    'ETHUSDT': Execution(tick=.01, step=.001, minimum=20, hold=60*SEC, collateral=60),
    'SOLUSDT': Execution(tick=.01, step=.01, minimum=5, hold=60*SEC, collateral=60),
}
MODES = (('base', 500_000, .00005), ('stress', 1_500_000, .0002))


def read_quotes(folder, day, symbol, venue, *, filename=None):
    q = pd.read_csv(folder / (filename or f'{day}-{symbol}-{venue}.csv.gz'),
                    dtype={'exchange': 'category', 'symbol': 'category'})
    if set(q['symbol'].unique()) != {symbol} or set(q['exchange'].unique()) != {venue}:
        raise ValueError('quote_market_mismatch')
    local, exchange = q.local_timestamp.to_numpy(), q.timestamp.to_numpy()
    if np.any(np.diff(local) < 0):
        raise ValueError('quote_arrival_order')
    good = ((0 <= local-exchange) & (local-exchange <= SEC)
            & (q.ask_price >= q.bid_price) & (q.bid_price > 0)
            & (q.bid_amount > 0) & (q.ask_amount > 0))
    filtered = q.loc[good, ['local_timestamp', 'bid_price', 'ask_price', 'bid_amount', 'ask_amount']]
    return tuple(filtered[c].to_numpy() for c in filtered), {
        'raw': len(q), 'retained': int(good.sum())}


def features_for_grid(spot, perp, grid):
    lags = np.array([0, 5, 15, 60]) * SEC
    times = grid[:, None] - lags
    keep = np.ones(len(grid), dtype=bool)
    features = []
    for receipt, bid, ask, bid_size, ask_size in (spot, perp):
        ids = np.searchsorted(receipt, times, side='right')-1
        keep &= np.all((ids >= 0) & (times-receipt[ids] <= SEC), axis=1)
        mids = (bid[ids] + ask[ids]) / 2
        last = ids[:, 0]
        moves = (mids[:, :1] / mids[:, 1:] - 1) * 10000
        spread = (ask[last] - bid[last]) / mids[:, 0] * 10000
        imbalance = (bid_size[last]-ask_size[last]) / (bid_size[last]+ask_size[last])
        features.append((moves, spread, imbalance, mids[:, 0]))
    return keep, features


def signals(spot, perp, day, asset_index):
    midnight = int(datetime.fromisoformat(day).replace(tzinfo=timezone.utc).timestamp()) * SEC
    grid = np.arange(midnight+61*SEC, midnight + (86400-66)*SEC, SEC, dtype=np.int64)
    keep, paired = features_for_grid(spot, perp, grid)
    s_move, s_spread, s_imb, s_mid = paired[0]
    p_move, p_spread, p_imb, p_mid = paired[1]
    signed = np.sign(s_move[:, 0])
    keep &= (np.abs(s_move[:, 0]) >= 5) & (signed*(s_move[:, 0]-p_move[:, 0]) >= 2)
    basis = (p_mid/s_mid-1)*10000
    prior = -10*SEC
    events = []
    for i in np.flatnonzero(keep):
        stamp = int(grid[i])
        if stamp-prior < 10*SEC:
            continue
        x = [*s_move[i].tolist(), *p_move[i].tolist(), float(basis[i]), float(s_spread[i]), float(p_spread[i]),
             float(s_imb[i]), float(p_imb[i]), *[int(j==asset_index) for j in range(3)]]
        events.append((stamp, int(signed[i]), x))
        prior = stamp
    return events


def training_rows(perp, events, spec):
    x, y = [], []
    for time, _, vector in events:
        pair = [simulate(perp, [(time, side)], 1, 1_500_000, .0002, rules=spec)['fills'] for side in (1,-1)]
        if not all(len(rows)==1 and rows[0]['status']=='closed' for rows in pair):
            continue
        for side, (row,) in zip((1,-1), pair, strict=True):
            label = row['net'] / (row['entry']*row['qty']) * 10000
            x.append([*vector, side])
            y.append(max(-500, min(500, label)))
    return x, y


def predict_actions(model, events):
    if not events:
        return []
    raw = model.predict([[*x, side] for _, _, x in events for side in (1,-1)]).reshape((-1,2))
    return [{'time_us': e[0], 'expected_long_bps': float(long), 'expected_short_bps': float(short),
             'direction': 0 if max(long, short)<=0 or long==short else 1 if long>short else -1}
            for e, (long, short) in zip(events, raw, strict=True)]


def case(folder, day, symbol, idx):
    spot, sq = read_quotes(folder, day, symbol, 'binance')
    perp, pq = read_quotes(folder, day, symbol, 'binance-futures')
    return perp, signals(spot, perp, day, idx), {'spot': sq, 'perp': pq}


def check_sources(folder, files):
    for file in files:
        for name, item in json.loads((folder/file).read_text()).items():
            with (folder/name).open('rb') as f:
                if hashlib.file_digest(f,'sha256').hexdigest()!=item['sha256']:
                    raise ValueError('source_hash_mismatch')

def evaluate(folder, markets, training, testing, read_case, *, minimum_training_rows=1):
    features, labels = [], []
    counts = {}
    for idx, (symbol, spec) in enumerate(markets.items()):
        for day in training:
            perp, events, _ = read_case(folder, day, symbol, idx)
            x, y = training_rows(perp, events, replace(spec, leverage=2))
            features.extend(x)
            labels.extend(y)
            counts[symbol+':'+day] = {'events': len(events), 'label_rows': len(y)}
            del perp
    model = make_model().fit(features, labels) if len(labels) >= minimum_training_rows else None
    output = {}
    for idx, (symbol, spec) in enumerate(markets.items()):
        output[symbol] = {}
        for day in testing:
            perp, events, stats = read_case(folder, day, symbol, idx)
            predictions = (predict_actions(model, events) if model is not None else
                           [{'time_us': t, 'expected_long_bps': None, 'expected_short_bps': None,
                             'direction': 0} for t, _, _ in events])
            rules = {'follow': [(t,s) for t,s,_ in events],
                     'fade': [(t,-s) for t,s,_ in events],
                     'AI': [(p['time_us'],p['direction']) for p in predictions if p['direction']],
                     'WAIT': []}
            case_result = {'sources': stats, 'events': len(events), 'predictions': predictions}
            for mode, delay, slip in MODES:
                case_result[mode] = {}
                for lev in (1,2):
                    case_result[mode][str(lev)] = {
                        name: simulate(perp, chosen, 1, delay, slip, rules=replace(spec, leverage=lev))
                        for name, chosen in rules.items()}
            output[symbol][day] = case_result
            del perp
    return {'training':counts, 'model_trained':model is not None, 'results':output}


def run(folder):
    check_sources(folder, ('sources.json', 'funding_sources.json'))
    return evaluate(folder, MARKETS, TRAIN, TEST, case)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('archive', type=Path)
    parser.add_argument('output', type=Path)
    args = parser.parse_args()
    args.output.write_text(json.dumps(run(args.archive), indent=2)+'\n')


if __name__ == '__main__':
    main()
