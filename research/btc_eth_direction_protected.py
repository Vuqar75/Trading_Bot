"""Replay frozen direction decisions with the existing protective bracket engine."""
import argparse
import json
from dataclasses import replace
from decimal import Decimal as D
from pathlib import Path

from .btc_eth_direction import Market, SIDES
from .sweep_reversal_15m import BAR, display, ms, play, read_inputs, regroup, signals

ACTIONS = {label: side for side, label in SIDES.items()}


def plan_for_direction(setup, side, close):
    if side == setup.side:
        return setup
    if side != -setup.side:
        raise ValueError('unknown_trade_side')
    return replace(setup, side=side, stop=2 * close - setup.stop)


def replay(market, inputs, frozen_windows):
    minutes, funding = read_inputs(*inputs)
    prices = {row[0] + BAR: row[4] for row in regroup(minutes, 15)}
    setups = {display(t): (t, s) for t, s in signals(minutes, tick=market.tick)}
    output = []
    for w in frozen_windows:
        a, b = w['from_baku'], w['to_baku']
        begin, end = ms(a), ms(b)
        policies = {k: [] for k in ('AI', 'reversal', 'continuation', 'WAIT')}
        for e in w['events']:
            stamp, setup = setups[e['time']]
            if setup.side != e['side']:
                raise ValueError('frozen_signal_side_changed')
            for name, side in (('AI', ACTIONS[e['ai_action']]), ('reversal', setup.side),
                               ('continuation', -setup.side)):
                if side:
                    policies[name].append((stamp, plan_for_direction(setup, side, prices[stamp])))
        output.append({'from_baku': a, 'to_baku': b, **{
            mode: {name: play(minutes, funding, selected, begin, end, stress,
                              tick=market.tick, minimum=market.minimum)
                   for name, selected in policies.items()}
            for mode, stress in (('base', False), ('stress', True))
        }})
    return output


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('frozen', type=Path)
    parser.add_argument('btc_data', type=Path, nargs=3)
    parser.add_argument('eth_data', type=Path, nargs=3)
    parser.add_argument('output', type=Path)
    args = parser.parse_args()
    frozen = json.loads(args.frozen.read_text())
    markets = ((Market('BTCUSDT', D('.10'), D(50)), args.btc_data),
               (Market('ETHUSDT', D('.01'), D(20)), args.eth_data))
    result = {m.symbol: replay(m, folders, frozen['assets'][m.symbol]['windows'])
              for m, folders in markets}
    args.output.write_text(json.dumps(result, default=str, indent=2) + '\n')


if __name__ == '__main__':
    main()
