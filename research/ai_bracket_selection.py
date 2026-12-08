"""Select a bracket at closed 15m signals and measure collateral at equal notional."""
import argparse
import json
from collections import Counter, defaultdict
from dataclasses import dataclass, replace
from decimal import Decimal as D
from pathlib import Path

from .ai_reversal_admission import CUTOFF, FEATURE_NAMES, START, features, make_model
from .sweep_reversal_15m import FEE, WINDOWS, Setup, display, ms, play, read_inputs, regroup, signals
from .sweep_reversal_retest import OCTOBER, retests

FUNDING_RESERVE = D('.0021')


@dataclass(frozen=True)
class Candidate:
    stamp: int
    source: int
    setup: Setup
    retest: bool

    @property
    def event(self):
        return self.source, self.setup.side

    def inputs(self, bars):
        return features(bars, self.stamp, self.setup) + [int(self.retest), float(self.setup.reward_risk)]


def brackets(minutes, bars):
    originals = list(signals(minutes))
    revisits = list(retests(bars, originals))
    choices = []
    for later, source in ((False, originals), (True, revisits)):
        for stamp, setup in source:
            for target in (D('1.5'), D(2)):
                choices.append(Candidate(stamp, setup.stamp if later else stamp,
                                         replace(setup, reward_risk=target), later))
    return sorted(choices, key=lambda x: (x.stamp, x.retest)), originals


def select(candidates, scores):
    by_candle = defaultdict(list)
    for plan, score in zip(candidates, scores, strict=True):
        by_candle[plan.stamp].append((plan, score))
    seen = set()
    picked = []
    for pairs in by_candle.values():
        eligible = [(x, y) for x, y in pairs if x.event not in seen and y > 0]
        if not eligible:
            continue
        plan, score = max(eligible, key=lambda x: (x[1], -x[0].setup.reward_risk))
        seen.add(plan.event)
        picked.append((plan, score))
    return picked


def required_margin(notional, leverage):
    return notional / leverage + notional * (FEE + FUNDING_RESERVE)


def choose_leverage(notional, free):
    return next((leverage for leverage in (1, 2, 3) if required_margin(notional, leverage) <= free), None)


def compare(minutes, funding):
    # Materialize closed bars once for features and qualified retests.
    bars = list(regroup(minutes, 15))
    options, original = brackets(minutes, bars)
    first, cutoff = ms(START), ms(CUTOFF)
    inputs, labels = [], []
    for p in options:
        if not first <= p.stamp < cutoff:
            continue
        row = play(minutes, funding, [(p.stamp, p.setup)], first, cutoff, True)['journal']
        if row:
            trade, = row
            label = trade['net'] * 10000 / (trade['entry'] * trade['qty'])
            inputs.append(p.inputs(bars))
            labels.append(float(max(D(-500), min(D(500), label))))
    model = make_model().fit(inputs, labels)
    windows = []
    for a, b in (OCTOBER, *WINDOWS):
        start, end = ms(a), ms(b)
        candidates = [p for p in options if start <= p.stamp < end]
        scores = model.predict([p.inputs(bars) for p in candidates]).tolist() if candidates else []
        accepted = select(candidates, scores)
        chosen = {display(p.stamp): (p, score) for p, score in accepted}
        result = {'from_baku': a, 'to_baku': b, 'evaluated_brackets': len(candidates),
                  'predictions': [{'signal': display(p.stamp), 'source': display(p.source),
                                   'direction': 'LONG' if p.setup.side == 1 else 'SHORT',
                                   'entry_rule': 'retest' if p.retest else 'first_confirmation',
                                   'stop': p.setup.stop, 'tp_r': p.setup.reward_risk,
                                   'expected_net_bps': score, 'selected': chosen.get(display(p.stamp)) == (p, score)}
                                  for p, score in zip(candidates, scores, strict=True)]}
        planned = [(p.stamp, p.setup) for p, _ in accepted]
        for mode, stress in (('base', False), ('stress', True)):
            baseline = play(minutes, funding, original, start, end, stress)
            ai = play(minutes, funding, planned, start, end, stress)
            counts = {'1000': Counter(), '50': Counter()}
            for trade in ai['journal']:
                plan, score = chosen[trade['signal']]
                notional = trade['entry'] * trade['qty']
                trade['entry_rule'] = 'retest' if plan.retest else 'first_confirmation'
                trade['predicted_net_bps'] = score
                trade['margin_estimate'] = {str(level): required_margin(notional, level) for level in (1, 2, 3)}
                for free, counter in counts.items():
                    level = choose_leverage(notional, D(free))
                    counter[str(level)] += 1
            result[mode] = {'original': baseline, 'ai': ai, 'minimum_leverage_counts': counts}
        windows.append(result)
    return {'feature_names': (*FEATURE_NAMES, 'retest', 'target_r'), 'train_rows': len(labels), 'windows': windows}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('training', type=Path)
    parser.add_argument('october', type=Path)
    parser.add_argument('recent', type=Path)
    parser.add_argument('output', type=Path)
    args = parser.parse_args()
    result = compare(*read_inputs(args.recent, args.october, args.training))
    args.output.write_text(json.dumps(result, default=str, indent=2) + '\n')


if __name__ == '__main__':
    main()
