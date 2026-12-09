"""Strict observed trade-through proxy for ETH maker entries and targets."""
import argparse
import json
from collections import Counter
from dataclasses import replace
from pathlib import Path

import numpy as np
import pandas as pd

from .eth_micro_scalp import Execution, HOLD, SEC, next_quote, tick_adjust
from .scalp_impulse import TEST, signals
from .scalp_spot_lead import check_sources, read_quotes
from .scalp_spread_capture import next_cross


def crossed(tape, after, before, side, limit, size):
    stamps, costs, amounts, buyer_maker = tape
    start, end = np.searchsorted(stamps, [after, before], side='right')
    prices = costs[start:end]
    found = np.flatnonzero(
        (side*(prices-limit)<0) & (amounts[start:end]>=size) & (buyer_maker[start:end]==(side==1))
    )
    return None if not len(found) else int(stamps[start+found[0]])


def simulate_maker(quotes, tape, events, orientation, delay, receipt_lag, slip, rules,
                   *, strict_first=False, target_pct=.0035):
    times, bid, ask, bid_size, ask_size = quotes
    fills, skips = [], Counter()
    free = 0
    for stamp, flow in events:
        if stamp < free:
            skips['occupied'] += 1
            continue
        if (stamp-2*SEC)//(8*3600*SEC)!=(stamp+HOLD+20*SEC)//(8*3600*SEC):
            skips['funding_window'] += 1
            continue
        q = next_quote(times, stamp+delay)
        if q is None or (strict_first and ask[q]<=bid[q]):
            skips['post_quote_unavailable'] += 1
            continue
        side = flow*orientation
        entry = (bid if side==1 else ask)[q]
        qty = np.floor(rules.max_notional/entry*1000+1e-8)/1000
        stop = tick_adjust(entry*(1-side*.0025), -side, 0.)
        target = tick_adjust(entry*(1+side*target_pct), side, 0.)
        protective = tick_adjust(stop, -side, slip)
        if qty*entry < 20 or qty*(abs(entry-protective)+entry*.0002+protective*.0005)>5:
            skips['risk_or_minimum'] += 1
            continue

        resting_at = int(times[q])
        expiry = resting_at+10*SEC
        if strict_first:
            first = next_cross(tape, resting_at, expiry, side, entry)
            opened = first[0] if first is not None else None
            if first is not None and first[1]<qty:
                fills.append({'signal_us':stamp, 'side':side, 'entry_us':opened,
                              'status':'unknown_entry', 'detail':'possible_partial_entry'})
                free = opened+HOLD+delay+2*SEC
                continue
        else:
            opened = crossed(tape, resting_at, expiry, side, entry, qty)
        if opened is None:
            skips['no_trade_through_before_expiry'] += 1
            free = expiry+receipt_lag
            continue
        deadline = opened+HOLD
        notified = opened+receipt_lag
        exit_side = bid if side==1 else ask
        begin, end = np.searchsorted(times, [opened,deadline])
        interval = exit_side[begin:end]
        hits = np.flatnonzero(side*(interval-stop)<=0)
        trigger = int(times[begin+hits[0]]) if len(hits) else deadline
        reason = 'SL' if len(hits) else 'TIME'
        tp_quote = next_quote(times, notified+delay)
        target_fill = None
        uncertain = None
        if (tp_quote is not None and times[tp_quote]<trigger
                and side*(target-exit_side[tp_quote])>0
                and (not strict_first or ask[tp_quote]>bid[tp_quote])):
            posted = int(times[tp_quote])
            if strict_first:
                protective_at = max(trigger, notified)+delay
                close_quote = next_quote(times, protective_at)
                cancel_until = protective_at if close_quote is None else int(times[close_quote])
                first = next_cross(tape, posted, cancel_until, -side, target)
                if first is not None:
                    if first[0]+receipt_lag>=trigger:
                        uncertain = 'target_cancel_race'
                    elif first[1]<qty:
                        uncertain = 'possible_partial_target'
                    else:
                        target_fill = first[0]
            else:
                target_fill = crossed(tape, posted, trigger-receipt_lag-1, -side, target, qty)
        if target_fill is not None:
            observed = target_fill+receipt_lag
            finish = next_quote(times, observed)
            reason, exit_, exit_fee = 'TP', target, .0002
        else:
            finish = next_quote(times, max(trigger,notified)+delay)
            exit_ = 0 if finish is None else tick_adjust(exit_side[finish], -side, slip)
            exit_fee = .0005

        gap = (finish is None or begin>=len(times) or times[begin]-opened>2*SEC
               or np.any(np.diff(times[begin:finish+1])>2*SEC))
        size = bid_size if side==1 else ask_size
        if uncertain or gap or (reason!='TP' and qty>size[finish]):
            event = {'signal_us':stamp, 'side':side, 'entry_us':opened, 'status':'unknown_exit'}
            if uncertain:
                event['detail'] = uncertain
            fills.append(event)
            free = deadline+delay+2*SEC
            continue
        free = int(times[finish])
        gross = side*qty*(exit_-entry)
        fee = qty*(entry*.0002+exit_*exit_fee)
        fills.append({'signal_us':stamp, 'side':side, 'entry_us':opened, 'exit_us':free,
                      'status':'closed','reason':reason,'qty':float(qty),'entry':float(entry),
                      'exit':float(exit_),'gross':float(gross),'fee':float(fee),'net':float(gross-fee)})
    return {'skips':dict(skips), 'fills':fills}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('archive', type=Path)
    parser.add_argument('output', type=Path)
    args = parser.parse_args()
    check_sources(args.archive, ('sources.json','funding_sources.json','maker_sources.json'))
    out = {}
    for day in TEST:
        quotes, stats = read_quotes(args.archive, day, 'ETHUSDT', 'binance-futures')
        raw = pd.read_csv(args.archive/(day+'.zip'),
                          usecols=['agg_trade_id','transact_time','price','quantity','is_buyer_maker'])
        if np.any(np.diff(raw.agg_trade_id)!=1) or np.any(np.diff(raw.transact_time)<0):
            raise ValueError('trade_archive_continuity')
        tape = (raw.transact_time.to_numpy()*1000, raw.price.to_numpy(),
                raw.quantity.to_numpy(), raw.is_buyer_maker.to_numpy())
        events = [(t,s) for t,s,_ in signals(quotes, day, 1)]
        case = {'events':len(events),'agg_trades':len(raw),'quotes':stats}
        for mode, delay, receipt, slip in (('base',500000,250000,.00005),('stress',1500000,1000000,.0002)):
            case[mode] = {}
            for lev in (1,2):
                rules = replace(Execution(), leverage=lev, collateral=60)
                case[mode][str(lev)] = {name:simulate_maker(quotes,tape,events,side,delay,receipt,slip,rules)
                                        for name,side in (('follow',1),('fade',-1))}
        out[day] = case
    args.output.write_text(json.dumps(out,indent=2)+'\n')


if __name__ == '__main__':
    main()
