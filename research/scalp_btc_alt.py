"""Screen whether fast BTC moves transmit to lagging altcoin perpetuals."""
import argparse
import json
from dataclasses import replace
from datetime import datetime, timezone
from functools import lru_cache
from pathlib import Path

import numpy as np

from .eth_micro_scalp import SEC
from .scalp_basis import MARKETS as BASIS_MARKETS, aligned_top
from .scalp_spot_lead import TEST, TRAIN, check_sources, evaluate, read_quotes

MARKETS = {symbol:replace(rule, hold=120*SEC) for symbol, rule in BASIS_MARKETS.items()
           if symbol != 'BTCUSDT'}
LAGS = np.array([0,5,15,60]) * SEC


def grid_for(day):
    midnight = int(datetime.fromisoformat(day).replace(tzinfo=timezone.utc).timestamp())*SEC
    return np.arange(midnight+61*SEC, midnight+(86400-126)*SEC, SEC, dtype=np.int64)


@lru_cache(maxsize=len(TRAIN)+len(TEST))
def btc_features(folder, day):
    quotes, stats = read_quotes(folder, day, 'BTCUSDT', 'binance-futures')
    return aligned_top(quotes, grid_for(day)[:,None]-LAGS), stats


def trigger(btc_move, alt_move):
    direction = np.sign(btc_move)
    progress = direction*alt_move
    return (np.abs(btc_move)>=12)&(progress>=0)&(progress<=np.abs(btc_move)/2), direction


def signals(grid, btc, alt, asset_index):
    q1, (t1, b1, a1, bv1, av1) = btc
    q2, (t2, b2, a2, bv2, av2) = alt
    # The signal endpoints at 0 and 15 s must be paired. Additional fresh
    # samples at 5 and 60 s supply the features shared by both directions.
    paired = np.all(q1 & q2 & (np.abs(t1-t2)<=SEC//4), axis=1)
    mids1 = (b1+a1)/2
    mids2 = (b2+a2)/2
    moves1 = (mids1[:, :1]/mids1[:, 1:]-1)*10000
    moves2 = (mids2[:, :1]/mids2[:, 1:]-1)*10000
    offered, side = trigger(moves1[:,1], moves2[:,1])
    prev = -30*SEC
    events = []
    for i in np.flatnonzero(paired & offered):
        stamp = int(grid[i])
        if stamp-prev < 30*SEC:
            continue
        x = [*moves1[i].tolist(), *moves2[i].tolist(), moves1[i,1]-moves2[i,1],
             (a1[i,0]-b1[i,0])/mids1[i,0]*10000, (a2[i,0]-b2[i,0])/mids2[i,0]*10000,
             (bv1[i,0]-av1[i,0])/(bv1[i,0]+av1[i,0]), (bv2[i,0]-av2[i,0])/(bv2[i,0]+av2[i,0])]
        vector = [float(q) for q in x] + [int(j==asset_index) for j in range(len(MARKETS))]
        events.append((stamp, int(side[i]), vector))
        prev = stamp
    return events, int(paired.sum())


def case(folder, day, symbol, idx):
    btc, bstats = btc_features(folder,day)
    quotes, astats = read_quotes(folder,day,symbol,'binance-futures')
    grid = grid_for(day)
    alt = aligned_top(quotes,grid[:,None]-LAGS)
    events, count = signals(grid,btc,alt,idx)
    return quotes, events, {'btc':bstats,'alt':astats,'synchronized_seconds':count}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('archive',type=Path)
    parser.add_argument('output',type=Path)
    args = parser.parse_args()
    check_sources(args.archive, ('sources.json','funding_sources.json','basis_extra_sources.json'))
    result = evaluate(args.archive,MARKETS,TRAIN,TEST,case,minimum_training_rows=60)
    args.output.write_text(json.dumps(result,indent=2)+'\n')


if __name__ == '__main__':
    main()
