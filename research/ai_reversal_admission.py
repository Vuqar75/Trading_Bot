"""Train and evaluate a frozen expected net return model on 15m reversal signals."""
import argparse
import json
from collections import Counter
from decimal import Decimal as D
from pathlib import Path

from .sweep_reversal_15m import BAR, MINUTE, WINDOWS, display, ms, play, read_inputs, regroup, signals
from .sweep_reversal_retest import OCTOBER

START = '2026-01-08T00:00'
CUTOFF = '2026-10-01T00:00'
FEATURE_NAMES = (
    'return_1h_directional', 'return_4h_directional', 'return_24h_directional',
    'atr_16_relative', 'stop_distance_relative', 'breakout_in_atr', 'bars_since_reclaim', 'side',
)


def features(bar_rows, stamp, setup):
    i = (stamp - bar_rows[0][0]) // BAR - 1
    if i < 96 or bar_rows[i][0] + BAR != stamp:
        raise ValueError('signal_without_closed_feature_window')
    close = bar_rows[i][4]
    ranges = []
    for j in range(i - 15, i + 1):
        high, low, prev = bar_rows[j][2], bar_rows[j][3], bar_rows[j-1][4]
        ranges.append(max(high - low, abs(high - prev), abs(low - prev)))
    atr = sum(ranges) / 16
    if atr <= 0:
        raise ValueError('zero_atr')
    side = setup.side
    values = [side * (close / bar_rows[i - lag][4] - 1) for lag in (4, 16, 96)]
    values.extend([atr / close, side * (close - setup.stop) / close,
                   side * (close - setup.trigger) / atr, (stamp - setup.stamp) // BAR, side])
    return [float(x) for x in values]


def training_examples(minutes, funding, all_signals, features_by_time):
    start, cutoff = ms(START), ms(CUTOFF)
    inputs, labels, sides = [], [], Counter()
    for stamp, setup in all_signals:
        if not start <= stamp < cutoff:
            continue
        result = play(minutes, funding, [(stamp, setup)], start, cutoff, True)
        if not result['journal']:
            continue
        trade, = result['journal']
        if ms(trade['exit_at']) >= cutoff:
            raise ValueError('training_crossed_cutoff')
        net_bps = trade['net'] / (trade['qty'] * trade['entry']) * 10000
        inputs.append(features(features_by_time, stamp, setup))
        labels.append(float(max(D(-500), min(D(500), net_bps))))
        sides[trade['side']] += 1
    return inputs, labels, dict(sides)


def make_model():
    from sklearn.ensemble import HistGradientBoostingRegressor

    return HistGradientBoostingRegressor(
        loss='squared_error', max_iter=80, learning_rate=.05, max_leaf_nodes=5,
        min_samples_leaf=30, l2_regularization=10, early_stopping=False, random_state=0,
    )

def compare(minutes, funding):
    from sklearn import __version__ as sklearn_version

    all_signals = list(signals(minutes))
    closed = list(regroup(minutes, 15))
    train, labels, sides = training_examples(minutes, funding, all_signals, closed)
    model = make_model().fit(train, labels)
    outputs = []
    for a, b in (OCTOBER, *WINDOWS):
        start, end = ms(a), ms(b)
        period_signals = [(stamp, setup) for stamp, setup in all_signals if start <= stamp < end]
        rows = [features(closed, stamp, setup) for stamp, setup in period_signals]
        scores = model.predict(rows).tolist() if rows else []
        selected = [(stamp, setup) for (stamp, setup), score in zip(period_signals, scores, strict=True)
                    if score > 0]
        predictions = [{'signal': display(stamp), 'side': 'LONG' if setup.side == 1 else 'SHORT',
                        'expected_net_bps': score, 'admitted': score > 0}
                       for (stamp, setup), score in zip(period_signals, scores, strict=True)]
        result = {'from_baku': a, 'to_baku': b, 'predictions': predictions}
        for name, stress in (('base', False), ('stress', True)):
            result[name] = {
                'original': play(minutes, funding, period_signals, start, end, stress),
                'ai': play(minutes, funding, selected, start, end, stress),
            }
        outputs.append(result)
    return {'model': 'HistGradientBoostingRegressor', 'sklearn': sklearn_version,
            'feature_names': FEATURE_NAMES, 'train_size': len(labels), 'training_sides': sides,
            'train_from': START, 'train_cutoff': CUTOFF, 'windows': outputs}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('training', type=Path)
    parser.add_argument('october', type=Path)
    parser.add_argument('recent', type=Path)
    parser.add_argument('output', type=Path)
    args = parser.parse_args()
    out = compare(*read_inputs(args.recent, args.october, args.training))
    args.output.write_text(json.dumps(out, default=str, indent=2) + '\n')


if __name__ == '__main__':
    main()
