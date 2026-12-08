"""Deterministic USD-M 15-minute sweep reversal research replay."""
import argparse
import csv
import hashlib
import io
import json
import zipfile
from collections import Counter
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from decimal import Decimal as D, ROUND_CEILING, ROUND_FLOOR
from itertools import chain
from pathlib import Path

MINUTE = 60000
BAR = 15 * MINUTE
FOUR_HOURS = 16 * BAR
BAKU = timezone(timedelta(hours=4))
TICK = D('.1')
STEP = D('.001')
FEE = D('.0005')
WINDOWS = [('2026-11-08T00:00', '2026-12-01T00:00'),
           ('2026-12-01T00:00', '2026-12-08T08:00')]


def ms(stamp):
    return int(datetime.fromisoformat(stamp).replace(tzinfo=BAKU).timestamp() * 1000)


def display(stamp):
    return datetime.fromtimestamp(stamp / 1000, BAKU).isoformat(timespec='minutes')


def verify_sources(folder):
    sources = json.loads((folder / 'sources.json').read_text())
    for name, source in sources.items():
        if hashlib.sha256((folder / name).read_bytes()).hexdigest() != source['sha256']:
            raise ValueError(name)


def archived_minutes(path):
    with zipfile.ZipFile(path) as archive:
        if len(archive.namelist()) != 1:
            raise ValueError('archive_members')
        with io.TextIOWrapper(archive.open(archive.namelist()[0])) as stream:
            yield from (r for r in csv.reader(stream) if r[0].isdigit())


def read_inputs(folder, earlier=None, training=None):
    verify_sources(folder)
    rows = chain(archived_minutes(folder / 'nov.zip'),
                 chain.from_iterable(json.loads(path.read_text()) for path in sorted(folder.glob('[0-9]*.json'))))
    events = json.loads((folder / 'funding.json').read_text())
    if earlier is not None:
        verify_sources(earlier)
        rows = chain(archived_minutes(earlier / 'oct.zip'), rows)
        events = json.loads((earlier / 'oct-funding.json').read_text()) + events
    if training is not None:
        verify_sources(training)
        history = chain.from_iterable(archived_minutes(path) for path in sorted(training.glob('*.zip')))
        rows = chain(history, rows)
        events = json.loads((training / 'training-funding.json').read_text()) + events
    bars = []
    for row in rows:
        t = int(row[0])
        if int(row[6]) != t + MINUTE - 1:
            raise ValueError('minute_duration')
        o, h, l, c = map(D, row[1:5])
        if not 0 < l <= min(o, c) <= max(o, c) <= h:
            raise ValueError('minute_geometry')
        bars.append((t, o, h, l, c))
    if (len(bars) != (ms(WINDOWS[-1][1]) - bars[0][0]) // MINUTE
            or any(b[0] - a[0] != MINUTE for a, b in zip(bars, bars[1:]))):
        raise ValueError('minute_coverage')
    funding = [(item['fundingTime'], D(item['fundingRate']), D(item['markPrice'])) for item in events]
    expected = list(range(bars[0][0], bars[-1][0] + MINUTE, 8 * 60 * MINUTE))
    if len(funding) != len(expected) or any(not 0 <= row[0] - due <= 1000
                                               for row, due in zip(funding, expected)):
        raise ValueError('funding_coverage')
    return bars, funding


def regroup(bars, size):
    for i in range(0, len(bars) - size + 1, size):
        chunk = bars[i:i + size]
        yield (chunk[0][0], chunk[0][1], max(b[2] for b in chunk),
               min(b[3] for b in chunk), chunk[-1][4])


@dataclass(frozen=True)
class Setup:
    side: int
    stamp: int
    trigger: D
    stop: D
    reward_risk: D = D(2)


def signals(minutes, *, tick=TICK):
    yield from signals_on_bars(list(regroup(minutes, 15)), tick=tick)


def signals_on_bars(bars, *, tick=TICK):
    slow = {row[0] + FOUR_HOURS: row[4] for row in regroup(bars, 16)}
    pending = {}
    for i in range(96, len(bars)):
        t, _, high, low, close = bars[i]
        stamp = t + BAR
        boundary = stamp // FOUR_HOURS * FOUR_HOURS
        if boundary - 39 * FOUR_HOURS not in slow:
            continue
        confirmed = []
        for side, setup in tuple(pending.items()):
            if stamp - setup.stamp > FOUR_HOURS or (low <= setup.stop if side == 1 else high >= setup.stop):
                del pending[side]
            elif side * (close - setup.trigger) > 0:
                confirmed.append(setup)
                del pending[side]
        if len(confirmed) == 1:
            yield stamp, confirmed[0]
        closes = [slow[boundary - j * FOUR_HOURS] for j in range(40)]
        a, b, c = closes[0], sum(closes[:20]) / 20, sum(closes) / 40
        previous = bars[i-96:i]
        prior_low, prior_high = min(x[3] for x in previous), max(x[2] for x in previous)
        if low < prior_low and high > prior_high:
            continue
        if low < prior_low < close and a < b < c:
            pending[1] = Setup(1, stamp, high, low - tick)
        if high > prior_high > close and a > b > c:
            pending[-1] = Setup(-1, stamp, low, high + tick)


def adverse(price, side, rate, *, tick=TICK):
    units = price * (1 + side * rate) / tick
    return units.to_integral_value(rounding=ROUND_CEILING if side == 1 else ROUND_FLOOR) * tick


def funding_payment(funding, side, qty, entry_ms, exit_ms):
    payments = D(0)
    for when, rate, mark in funding:
        if entry_ms <= when <= exit_ms:
            amount = -side * qty * rate * mark
            payments += min(amount, D(0)) if when in (entry_ms, exit_ms) else amount
    return payments


def play(minutes, funding, confirmations, begin, end, stress, *, tick=TICK, minimum=D(50)):
    balance = D(1000)
    maximum = D(100)
    impact = D('.0005') if stress else D('.0002')
    delay = (3 if stress else 1) * MINUTE
    initial = minutes[0][0]
    stats = Counter()
    journal = []
    free_at = begin
    for stamp, setup in confirmations:
        if not begin <= stamp < end:
            continue
        side, stop = setup.side, setup.stop
        stats['confirmed_LONG' if side == 1 else 'confirmed_SHORT'] += 1
        entry_ms = stamp + delay
        deadline = entry_ms + FOUR_HOURS
        if entry_ms < free_at:
            stats['overlap'] += 1
            continue
        if deadline >= end:
            stats['window_end'] += 1
            continue
        first, last = (entry_ms - initial) // MINUTE, (deadline - initial) // MINUTE
        entry_price = adverse(minutes[first][1], side, impact, tick=tick)
        risk_distance = side * (entry_price - stop)
        if risk_distance <= 0:
            stats['geometry'] += 1
            continue
        target = adverse(entry_price + side * setup.reward_risk * risk_distance, side, D(0), tick=tick)
        if target <= 0:
            stats['geometry'] += 1
            continue
        stop_fill = adverse(stop, -side, impact + D('.001'), tick=tick)
        risk = side * (entry_price - stop_fill) + (entry_price + stop_fill) * FEE + entry_price * D('.0021')
        qty = (min(maximum / entry_price, D(5) / risk) / STEP).to_integral_value(rounding=ROUND_FLOOR) * STEP
        if qty * entry_price < minimum:
            stats['size'] += 1
            continue
        for pos in range(first, last + 1):
            t, o, h, l, _ = minutes[pos]
            if side * (o - stop) <= 0:
                raw, reason, exit_ms = o, 'SL', t
            elif t == deadline:
                raw, reason, exit_ms = o, 'TIME', t
            elif (l <= stop if side == 1 else h >= stop):
                raw, reason, exit_ms = stop, 'SL', t + MINUTE
            elif (h >= target if side == 1 else l <= target):
                raw, reason, exit_ms = target, 'TP', t if side * (o - target) >= 0 else t + MINUTE
            else:
                continue
            break
        exit_price = adverse(raw, -side, impact + (D('.001') if reason == 'SL' else 0), tick=tick)
        charges = qty * (entry_price + exit_price) * FEE
        gross = side * qty * (exit_price - entry_price)
        payments = funding_payment(funding, side, qty, entry_ms, exit_ms)
        net = gross - charges + payments
        balance += net
        free_at = exit_ms
        journal.append({'side': 'LONG' if side == 1 else 'SHORT', 'setup': display(setup.stamp),
                        'signal': display(stamp), 'entry_at': display(entry_ms), 'entry': entry_price,
                        'stop': stop, 'target': target, 'exit_at': display(exit_ms), 'exit': exit_price,
                        'reason': reason, 'qty': qty, 'risk': qty*risk, 'gross': gross,
                        'fees': charges, 'funding': payments, 'net': net})
    assert balance == 1000 + sum(x['net'] for x in journal)
    return {'counts': dict(stats), 'net': balance - 1000, 'journal': journal}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('data', type=Path)
    parser.add_argument('output', type=Path)
    args = parser.parse_args()
    minutes, funding = read_inputs(args.data)
    found = list(signals(minutes))
    results = {name: [play(minutes, funding, found, ms(a), ms(b), stress)
                      for a, b in WINDOWS] for name, stress in [('base', False), ('stress', True)]}
    args.output.write_text(json.dumps(results, default=str, indent=2) + '\n')


if __name__ == '__main__':
    main()
