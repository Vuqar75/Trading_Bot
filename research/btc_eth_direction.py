"""Compare mirrored directions, abstention and a learned direction on matched signals."""
import argparse
import json
from collections import Counter
from dataclasses import dataclass
from decimal import Decimal as D, ROUND_FLOOR
from pathlib import Path

from .ai_reversal_admission import CUTOFF, FEATURE_NAMES, START, features, make_model
from .sweep_reversal_15m import (
    FEE, FOUR_HOURS, MINUTE, adverse, display, funding_payment, ms, read_inputs, regroup, signals,
)

WINDOWS = (
    ('2026-10-01T00:00', '2026-11-01T00:00'),
    ('2026-11-01T00:00', '2026-12-01T00:00'),
    ('2026-12-01T00:00', '2026-12-08T08:00'),
)
SIDES = {1: 'LONG', -1: 'SHORT', 0: 'WAIT'}
STEP = D('.001')


@dataclass(frozen=True)
class Market:
    symbol: str
    tick: D
    minimum: D


def pair(minutes, funding, stamp, end, market, stress):
    delay = (3 if stress else 1) * MINUTE
    opened, closed = stamp + delay, stamp + delay + FOUR_HOURS
    if closed >= end:
        return None
    initial = minutes[0][0]
    entry = minutes[(opened - initial) // MINUTE][1]
    exit_ = minutes[(closed - initial) // MINUTE][1]
    impact = D('.0005') if stress else D('.0002')
    buy = adverse(entry, 1, impact, tick=market.tick)
    sell = adverse(entry, -1, impact, tick=market.tick)
    qty = ((D(100) / buy) / STEP).to_integral_value(rounding=ROUND_FLOOR) * STEP
    if qty * sell < market.minimum:
        return None
    result = {}
    for side, opening in ((1, buy), (-1, sell)):
        closing = adverse(exit_, -side, impact, tick=market.tick)
        raw = side * qty * (exit_ - entry)
        model_gross = side * qty * (closing - opening)
        fees = qty * (opening + closing) * FEE
        payments = funding_payment(funding, side, qty, opened, closed)
        result[SIDES[side]] = {
            'opened_ms': opened, 'closed_ms': closed, 'entry': opening, 'exit': closing,
            'quantity': qty, 'raw_gross': raw, 'raw_bps': side * (exit_ - entry) * 10000 / entry,
            'impact': raw - model_gross, 'fees': fees, 'funding': payments,
            'net': model_gross - fees + payments,
        }
    return result


def prepare(market, data):
    minutes, funding = read_inputs(*data)
    bars = list(regroup(minutes, 15))
    found = list(signals(minutes, tick=market.tick))
    start, cutoff = ms(START), ms(CUTOFF)
    x, y = [], []
    for stamp, setup in found:
        if not start <= stamp < cutoff:
            continue
        choices = pair(minutes, funding, stamp, cutoff, market, True)
        if choices is not None:
            x.append(features(bars, stamp, setup) + [int(market.symbol == 'ETHUSDT')])
            gross_bps = choices[SIDES[setup.side]]['raw_bps']
            y.append(float(max(D(-500), min(D(500), gross_bps))))
    events = []
    for a, b in WINDOWS:
        from_ms, to_ms = ms(a), ms(b)
        window = []
        for stamp, setup in found:
            if not from_ms <= stamp < to_ms:
                continue
            execution = {mode: pair(minutes, funding, stamp, to_ms, market, stress)
                         for mode, stress in (('base', False), ('stress', True))}
            if all(execution.values()):
                window.append({'time': display(stamp), 'side': setup.side,
                               'features': features(bars, stamp, setup) + [int(market.symbol == 'ETHUSDT')],
                               **execution})
        events.append({'from_baku': a, 'to_baku': b, 'events': window})
    return x, y, events


def policy_results(events, mode, actions):
    opportunity = []
    executed = []
    free_at = 0
    for event, side in zip(events, actions, strict=True):
        if side == 0:
            continue
        fill = event[mode][SIDES[side]]
        record = {'signal': event['time'], 'side': SIDES[side], **fill}
        opportunity.append(record)
        if fill['opened_ms'] >= free_at:
            executed.append(record)
            free_at = fill['closed_ms']
    sums = {key: sum(t[key] for t in executed) for key in ('raw_gross', 'impact', 'fees', 'funding', 'net')}
    return {'paired_raw_bps_mean': sum(t['raw_bps'] for t in opportunity) / len(opportunity) if opportunity else None,
            'paired_count': len(opportunity), 'closed': len(executed), 'direction_counts': dict(Counter(t['side'] for t in executed)),
            **sums, 'journal': executed}


def classify(score, event_side):
    if abs(score) <= 20:
        return 0
    return event_side if score > 0 else -event_side


def run(asset_paths, model_path=None):
    from sklearn import __version__ as sklearn_version

    grouped = {}
    x, y = [], []
    for market, folders in asset_paths:
        local_x, local_y, windows = prepare(market, folders)
        grouped[market.symbol] = {'training_count': len(local_y), 'windows': windows}
        x.extend(local_x)
        y.extend(local_y)
    model = make_model().fit(x, y)
    if model_path is not None:
        from .eth_direction_candidate import dump_model
        dump_model(model, model_path)
    for asset in grouped.values():
        for w in asset['windows']:
            events = w['events']
            scores = model.predict([e['features'] for e in events]).tolist() if events else []
            sides = [e['side'] for e in events]
            predictions = [classify(score, side) for score, side in zip(scores, sides, strict=True)]
            actions = {'LONG': [1] * len(events), 'SHORT': [-1] * len(events),
                       'reversal': sides, 'continuation': [-s for s in sides],
                       'WAIT': [0] * len(events), 'AI': predictions}
            for row, score, side in zip(events, scores, predictions, strict=True):
                row['expected_reversal_gross_bps'] = score
                row['ai_action'] = SIDES[side]
            w['comparison'] = {mode: {k: policy_results(events, mode, p) for k, p in actions.items()}
                               for mode in ('base', 'stress')}
    return {'sklearn': sklearn_version, 'training_count': len(y), 'feature_names': (*FEATURE_NAMES, 'is_eth'),
            'assets': grouped}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('btc_data', type=Path, nargs=3, metavar='RECENT_OCT_TRAIN')
    parser.add_argument('eth_data', type=Path, nargs=3, metavar='RECENT_OCT_TRAIN')
    parser.add_argument('output', type=Path)
    parser.add_argument('--model-output', type=Path)
    args = parser.parse_args()
    assets = ((Market('BTCUSDT', D('.10'), D(50)), args.btc_data),
              (Market('ETHUSDT', D('.01'), D(20)), args.eth_data))
    args.output.write_text(json.dumps(run(assets, args.model_output), default=str, indent=2) + '\n')


if __name__ == '__main__':
    main()
