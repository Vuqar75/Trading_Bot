"""Offline inference for the frozen ETH research candidate from closed Binance 15m klines."""
import argparse
import json
import math
from decimal import Decimal as D
from pathlib import Path

from .ai_reversal_admission import features
from .btc_eth_direction import SIDES, classify
from .btc_eth_direction_protected import plan_for_direction
from .sweep_reversal_15m import BAR, FOUR_HOURS, MINUTE, signals_on_bars


def dump_model(model, path):
    trees = []
    for predictors in model._predictors:
        predictor, = predictors
        tree = []
        for node in predictor.nodes:
            if node['is_categorical']:
                raise ValueError('categorical_tree_unexpected')
            tree.append(float(node['value']) if node['is_leaf'] else [
                int(node['feature_idx']), float(node['num_threshold']), int(node['left']), int(node['right'])])
        trees.append(tree)
    serial = {'feature_count': model.n_features_in_, 'baseline': float(model._baseline_prediction[0, 0]), 'trees': trees}
    path.write_text(json.dumps(serial, separators=(',', ':')) + '\n')


def predict(model, inputs):
    if len(inputs) != model['feature_count'] or not all(map(math.isfinite, inputs)):
        raise ValueError('invalid_features')
    value = model['baseline']
    for tree in model['trees']:
        node = tree[0]
        while isinstance(node, list):
            feature, threshold, left, right = node
            node = tree[left if inputs[feature] <= threshold else right]
        value += node
    return value


def infer(raw, as_of_ms, model, *, entry_delay_ms=MINUTE):
    rows = [(int(r[0]), *map(D, r[1:5])) for r in raw if int(r[0]) + BAR <= as_of_ms]
    if (len(rows) < 641 or rows[0][0] % FOUR_HOURS
            or any(b[0] - a[0] != BAR for a, b in zip(rows, rows[1:]))
            or any(not 0 < row[3] <= min(row[1], row[4]) <= max(row[1], row[4]) <= row[2]
                   for row in rows)):
        raise ValueError('insufficient_or_invalid_closed_klines')
    close_ms = rows[-1][0] + BAR
    if not 0 <= as_of_ms - close_ms < entry_delay_ms:
        return {'decision': 'WAIT', 'reason': 'entry_window_passed'}
    setup = next((s for t, s in signals_on_bars(rows, tick=D('.01')) if t == close_ms), None)
    if setup is None:
        return {'decision': 'WAIT', 'reason': 'no_15m_confirmation'}
    score = predict(model, features(rows, close_ms, setup) + [1])
    direction = classify(score, setup.side)
    result = {'decision': SIDES[direction], 'signal_ms': close_ms, 'score_bps': score, 'symbol': 'ETHUSDT'}
    if direction:
        planned = plan_for_direction(setup, direction, rows[-1][4])
        result.update(stop=str(planned.stop), target_r='2', hold_ms=FOUR_HOURS,
                      entry_not_before_ms=close_ms + entry_delay_ms, max_notional='100', max_risk='5')
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('klines', type=Path)
    parser.add_argument('model', type=Path)
    parser.add_argument('--as-of-ms', type=int, required=True)
    args = parser.parse_args()
    result = infer(json.loads(args.klines.read_text()), args.as_of_ms, json.loads(args.model.read_text()))
    print(json.dumps(result, ensure_ascii=False))


if __name__ == '__main__':
    main()
