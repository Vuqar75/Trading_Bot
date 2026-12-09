"""Test short trades after a large, partially retraced futures-only move."""
import argparse
import json
from dataclasses import replace
from datetime import datetime, timezone
from pathlib import Path

import numpy as np

from .eth_micro_scalp import SEC
from .scalp_spot_lead import MARKETS, check_sources, evaluate, read_quotes

TRAIN = ('2026-07-01', '2026-08-01')
TEST = ('2026-09-01', '2026-10-01', '2026-11-01', '2026-12-01')


def signals(quotes, day, asset_index):
    receipt, bid, ask, bid_qty, ask_qty = quotes
    start = int(datetime.fromisoformat(day).replace(tzinfo=timezone.utc).timestamp()) * SEC
    grid = np.arange(start+61*SEC, start+(86400-126)*SEC, SEC, dtype=np.int64)
    times = grid[:, None] - np.array([0, 5, 20, 60]) * SEC
    ix = np.searchsorted(receipt, times, side='right')-1
    valid = np.all((ix>=0)&(times-receipt[ix]<=SEC),axis=1)
    latest, swing, origin, earlier = ((bid[ix]+ask[ix])/2).T
    impulse = (swing/origin-1)*10000
    pullback = (latest/swing-1)*10000
    retained = (latest/origin-1)*10000
    side = np.sign(impulse)
    valid &= (np.abs(impulse)>=25)&(side*pullback<=-5)&(side*retained>=10)
    early = (origin/earlier-1)*10000
    prev = -15*SEC
    events = []
    for i in np.flatnonzero(valid):
        stamp = int(grid[i])
        if stamp-prev < 15*SEC:
            continue
        j = ix[i,0]
        spread = (ask[j]-bid[j])/latest[i]*10000
        imbalance = (bid_qty[j]-ask_qty[j])/(bid_qty[j]+ask_qty[j])
        vector = [float(x) for x in (impulse[i], pullback[i], retained[i], early[i], spread, imbalance)]
        events.append((stamp,int(side[i]),vector+[int(j==asset_index) for j in range(3)]))
        prev = stamp
    return events


def case(folder, day, symbol, idx):
    quotes, stats = read_quotes(folder, day, symbol, 'binance-futures')
    return quotes, signals(quotes, day, idx), {'perp': stats}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('archive', type=Path)
    parser.add_argument('output', type=Path)
    args = parser.parse_args()
    check_sources(args.archive, ('sources.json', 'funding_sources.json', 'impulse_sources.json'))
    markets = {s:replace(r, hold=120*SEC, stop_pct=.0025, target_pct=.0035) for s,r in MARKETS.items()}
    out = evaluate(args.archive, markets, TRAIN, TEST, case)
    args.output.write_text(json.dumps(out,indent=2)+'\n')


if __name__ == '__main__':
    main()
