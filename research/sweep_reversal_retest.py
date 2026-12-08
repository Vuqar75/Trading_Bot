"""Compare immediate confirmation and a subsequent closed 15m retest."""
import argparse
import json
from collections import defaultdict
from pathlib import Path

from .sweep_reversal_15m import BAR, TICK, WINDOWS, Setup, ms, play, read_inputs, regroup, signals

OCTOBER = ('2026-10-08T00:00', '2026-11-01T00:00')


def retests(bars, breakouts):
    by_open = {bar[0]: bar for bar in bars}
    eligible = defaultdict(dict)
    for stamp, setup in breakouts:
        side = setup.side
        for opened in range(stamp, stamp + 4 * BAR, BAR):
            candle = by_open.get(opened)
            if candle is None:
                break
            _, _, high, low, close = candle
            extreme = low if side == 1 else high
            if side * (extreme - setup.stop) <= 0:
                break
            if side * (extreme - setup.trigger) > 0:
                continue
            if side * (close - setup.trigger) > 0:
                stop = extreme - side * TICK
                if side * (stop - setup.stop) < 0:
                    stop = setup.stop
                eligible[opened + BAR][side] = Setup(side, stamp, setup.trigger, stop)
            break
    for stamp, candidates in sorted(eligible.items()):
        if len(candidates) == 1:
            yield stamp, next(iter(candidates.values()))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('recent_data', type=Path)
    parser.add_argument('october_data', type=Path)
    parser.add_argument('output', type=Path)
    args = parser.parse_args()
    minutes, funding = read_inputs(args.recent_data, args.october_data)
    original = list(signals(minutes))
    revised = list(retests(regroup(minutes, 15), original))
    recent_start = ms('2026-11-01T04:00')
    recent_minutes = [row for row in minutes if row[0] >= recent_start]
    recent_signals = list(signals(recent_minutes))
    recent_retests = list(retests(regroup(recent_minutes, 15), recent_signals))
    results = {}
    for name, full, recent in (('original', original, recent_signals), ('retest', revised, recent_retests)):
        results[name] = {mode: [play(minutes, funding, full if i == 0 else recent, ms(a), ms(b), stress)
                               for i, (a, b) in enumerate([OCTOBER, *WINDOWS])]
                         for mode, stress in [('base', False), ('stress', True)]}
    args.output.write_text(json.dumps(results, default=str, indent=2) + '\n')


if __name__ == '__main__':
    main()
