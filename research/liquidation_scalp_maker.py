"""Replay passive ETH execution on the frozen liquidation events."""
import argparse
import gzip
import json
from dataclasses import replace
from pathlib import Path

import numpy as np
import pandas as pd

from .liquidation_scalp import MARKETS, TEST, raw_liquidations, signals
from .scalp_eth_maker import simulate_maker
from .scalp_spot_lead import check_sources, read_quotes

SYMBOL = 'ETHUSDT'


def run(folder, frozen):
    check_sources(folder, ('sources.json', 'impulse_sources.json', 'funding_sources.json',
                           'liquidation_sources.json', 'maker_sources.json'))
    out = {}
    for day in TEST:
        quotes, stats = read_quotes(folder, day, SYMBOL, 'binance-futures')
        liquidations, _ = raw_liquidations(folder, day, SYMBOL)
        events, _ = signals(quotes, liquidations, day, list(MARKETS).index(SYMBOL),
                            frozen['calibrated_notional'][SYMBOL])
        stamps = [p['time_us'] for p in frozen['results'][SYMBOL][day]['predictions']]
        if [t for t, _, _ in events] != stamps:
            raise ValueError('frozen_liquidation_signals_mismatch')
        events = [(t, side) for t, side, _ in events]
        raw = pd.read_csv(folder/f'{day}.zip',
                          usecols=['agg_trade_id','transact_time','price','quantity','is_buyer_maker'])
        if (raw.empty or np.any(np.diff(raw.agg_trade_id)!=1)
                or np.any(np.diff(raw.transact_time)<0)):
            raise ValueError('trade_archive_continuity')
        tape = (raw.transact_time.to_numpy()*1000, raw.price.to_numpy(),
                raw.quantity.to_numpy(), raw.is_buyer_maker.to_numpy())
        case = {'events':len(events), 'agg_trades':len(raw), 'quotes':stats}
        for mode, delay, receipt, slip in (('base',500000,250000,.00005),
                                            ('stress',1500000,1000000,.0002)):
            case[mode] = {
                str(leverage): simulate_maker(
                    quotes, tape, events, -1, delay, receipt, slip,
                    replace(MARKETS[SYMBOL], leverage=leverage),
                    strict_first=True, target_pct=MARKETS[SYMBOL].target_pct)
                for leverage in (1,2)
            }
        out[day] = case
    return out


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('archive', type=Path)
    parser.add_argument('frozen_taker', type=Path)
    parser.add_argument('output', type=Path)
    args = parser.parse_args()
    with gzip.open(args.frozen_taker, 'rt') as source:
        frozen = json.load(source)
    args.output.write_text(json.dumps(run(args.archive, frozen), indent=2)+'\n')


if __name__ == '__main__':
    main()
