"""Two-minute ETH execution replay on paired public trades and received BBO."""
import argparse
import hashlib
import json
from collections import Counter
from datetime import datetime, timezone
from dataclasses import dataclass
from pathlib import Path

import numpy as np
import pandas as pd

SEC = 1_000_000
HOLD = 120 * SEC
DAYS = ('2026-10-01', '2026-11-01', '2026-12-01')


def load(folder, day):
    q = pd.read_csv(folder / (day + '.csv.gz'), dtype={'exchange': 'category', 'symbol': 'category'})
    if set(q['symbol'].unique()) != {'ETHUSDT'} or set(q['exchange'].unique()) != {'binance-futures'}:
        raise ValueError('quote_identity')
    ts = q['local_timestamp'].to_numpy()
    source = q['timestamp'].to_numpy()
    valid = ((0 <= ts - source) & (ts - source <= SEC) & (q.ask_price >= q.bid_price)
             & (q.bid_price > 0) & (q.bid_amount > 0) & (q.ask_amount > 0))
    if np.any(np.diff(ts) < 0):
        raise ValueError('quote_receipt_order')
    q = q.loc[valid, ['local_timestamp', 'bid_price', 'ask_price', 'bid_amount', 'ask_amount']]
    t = pd.read_csv(folder/(day+'.zip'), usecols=['agg_trade_id', 'transact_time', 'price', 'quantity', 'is_buyer_maker'])
    if np.any(np.diff(t.agg_trade_id.to_numpy()) != 1) or np.any(np.diff(t.transact_time.to_numpy()) < 0):
        raise ValueError('public_trade_continuity')
    stats = {'raw_quotes': len(ts), 'validated_quotes': len(q), 'aggregate_trades': len(t)}
    return (tuple(q[c].to_numpy() for c in q.columns),
            (t.transact_time.to_numpy()*1000, t.price.to_numpy()*t.quantity.to_numpy(), t.is_buyer_maker.to_numpy()),
            stats)


def opportunities(day_start, quotes, trades, lag):
    receipt, bid, ask, *_ = quotes
    t, notional, buyer_maker = trades
    signed = np.concatenate(([0], np.cumsum(np.where(buyer_maker, -notional, notional))))
    total = np.concatenate(([0], np.cumsum(notional)))
    previous = -30*SEC
    for stamp in range(day_start+16*SEC, day_start+(86400-125)*SEC, 5*SEC):
        if stamp < previous+30*SEC:
            continue
        end = np.searchsorted(t, stamp-lag, side='right')
        begin = np.searchsorted(t, stamp-lag-15*SEC, side='right')
        if end-begin < 20:
            continue
        balance = (signed[end]-signed[begin])/(total[end]-total[begin])
        if abs(balance) < .8:
            continue
        side = 1 if balance > 0 else -1
        new, old = np.searchsorted(receipt, [stamp, stamp-15*SEC], side='right') - 1
        if old < 0 or stamp-receipt[new] > SEC or stamp-15*SEC-receipt[old] > SEC:
            continue
        swing = side*((bid[new]+ask[new])/(bid[old]+ask[old])-1)*10000
        if 0 <= swing <= 5:
            previous = stamp
            yield int(stamp), side


@dataclass(frozen=True)
class Execution:
    tick: float = .01
    step: float = .001
    minimum: float = 20
    hold: int = HOLD
    collateral: float | None = None
    leverage: int = 1
    stop_pct: float = .002
    target_pct: float = .003

    @property
    def max_notional(self):
        if self.collateral is None:
            return 100
        return min(100, self.collateral / (1/self.leverage + .0026))


def tick_adjust(price, side, cost, tick=.01):
    scale = round(1/tick)
    units = price * (1+side*cost) * scale
    return (np.ceil(units-1e-8) if side == 1 else np.floor(units+1e-8))/scale


def next_quote(receipt, stamp):
    idx = int(np.searchsorted(receipt, stamp))
    if idx == len(receipt) or receipt[idx]-stamp>SEC:
        return None
    return idx


def simulate(quotes, events, orientation, latency, slip, *, rules=Execution()):
    receipt, bid, ask, bid_size, ask_size = quotes
    fills = []
    skips = Counter()
    free = 0
    for stamp, flow in events:
        if stamp < free:
            skips['occupied'] += 1
            continue
        # The scheduled funding time is exact to within an operational margin.
        if (stamp-2*SEC)//(8*3600*SEC) != (stamp+rules.hold+6*SEC)//(8*3600*SEC):
            skips['funding_window'] += 1
            continue
        start = next_quote(receipt, stamp+latency)
        if start is None:
            skips['entry_quote_unavailable'] += 1
            continue
        side = flow*orientation
        entry = tick_adjust((ask if side == 1 else bid)[start], side, slip, rules.tick)
        scale = round(1/rules.step)
        qty = np.floor(rules.max_notional/entry*scale+1e-8)/scale
        adverse_exit = tick_adjust(entry*(1-side*rules.stop_pct), -side, slip, rules.tick)
        if qty*entry < rules.minimum or qty*(abs(entry-adverse_exit)+(entry+adverse_exit)*.0005) > 5:
            skips['risk_or_minimum'] += 1
            continue
        if qty > (ask_size if side == 1 else bid_size)[start]:
            skips['entry_liquidity'] += 1
            continue

        opened = int(receipt[start])
        deadline = opened+rules.hold
        ending = int(np.searchsorted(receipt, deadline))
        close_side = bid if side == 1 else ask
        current = close_side[start:ending]
        stops = side*(current-entry) <= -entry*rules.stop_pct
        targets = side*(current-entry) >= entry*rules.target_pct
        hits = np.flatnonzero(stops | targets)
        if len(hits):
            offset = int(hits[0])
            trigger = int(receipt[start+offset])
            reason = 'SL' if stops[offset] else 'TP'
        else:
            trigger, reason = deadline, 'TIME'
        finish = next_quote(receipt, trigger+latency)
        partial = (finish is None or np.any(np.diff(receipt[start:finish+1])>2*SEC)
                   or qty > (bid_size if side == 1 else ask_size)[finish])
        if partial:
            fills.append({'signal_us': stamp, 'side': side, 'entry_us': opened, 'status': 'unknown_exit'})
            free = deadline + latency + SEC
            continue
        exit_ = tick_adjust(close_side[finish], -side, slip, rules.tick)
        raw = side*qty*((bid[finish]+ask[finish]-bid[start]-ask[start])/2)
        gross = side*qty*(exit_-entry)
        fee = qty*(entry+exit_)*.0005
        free = int(receipt[finish])
        fills.append({'signal_us': stamp, 'side': side, 'entry_us': opened, 'exit_us': free,
                      'status': 'closed', 'reason': reason, 'qty': float(qty),
                      'entry': float(entry), 'exit': float(exit_), 'mid_gross': float(raw),
                      'spread_and_impact': float(raw-gross), 'fee': float(fee), 'net': float(gross-fee)})
    return {'skips': dict(skips), 'fills': fills}


def run(folder):
    manifest = json.loads((folder/'sources.json').read_text())
    for name, row in manifest.items():
        if hashlib.sha256((folder/name).read_bytes()).hexdigest() != row['sha256']:
            raise ValueError('input_hash_mismatch')
    out = {}
    for day in DAYS:
        quotes, trades, stats = load(folder, day)
        midnight = int(datetime.fromisoformat(day).replace(tzinfo=timezone.utc).timestamp())*SEC
        out[day] = {'sources': stats}
        for mode, exposure, latency, slip in (('base', 250_000, 500_000, .00005),
                                             ('stress', 1_000_000, 1_500_000, .0002)):
            events = list(opportunities(midnight, quotes, trades, exposure))
            out[day][mode] = {'events': len(events),
                              'fade': simulate(quotes, events, -1, latency, slip),
                              'follow': simulate(quotes, events, 1, latency, slip)}
    return out


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('archive', type=Path)
    parser.add_argument('output', type=Path)
    args = parser.parse_args()
    args.output.write_text(json.dumps(run(args.archive), indent=2) + '\n')


if __name__ == '__main__':
    main()
