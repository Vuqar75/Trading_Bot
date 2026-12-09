"""Three-minute spot/perpetual basis normalization replay on five contracts."""
import argparse
import json
from dataclasses import replace
from datetime import datetime, timezone
from pathlib import Path

import numpy as np
import pandas as pd

from .eth_micro_scalp import Execution, SEC
from .scalp_spot_lead import MARKETS as BASE_MARKETS, TEST, TRAIN, check_sources, evaluate, read_quotes

MARKETS = {symbol: replace(rule, hold=180*SEC, target_pct=.004, stop_pct=.0025)
           for symbol, rule in BASE_MARKETS.items()}
MARKETS['XRPUSDT'] = Execution(tick=.0001, step=.1, minimum=5, hold=180*SEC, collateral=60,
                              stop_pct=.0025, target_pct=.004)
MARKETS['DOGEUSDT'] = Execution(tick=.00001, step=1, minimum=5, hold=180*SEC, collateral=60,
                               stop_pct=.0025, target_pct=.004)


def aligned_top(quotes, grid):
    receipt, bid, ask, bid_vol, ask_vol = quotes
    if not len(receipt):
        raise ValueError('no_usable_book_rows')
    by_time = np.searchsorted(receipt, grid, side='right')-1
    valid = (by_time >= 0) & (grid-receipt[by_time] <= SEC//2)
    rows = tuple(x[by_time] for x in (receipt, bid, ask, bid_vol, ask_vol))
    return valid, rows


def deviations(basis):
    # Every median ends on the second immediately preceding the decision.
    baseline = pd.Series(basis).shift(1).rolling(300, min_periods=120).median().to_numpy()
    return baseline, basis-baseline


def entry_mask(dev):
    signal_side = np.sign(dev)
    matched = (np.abs(dev)>=20) & (np.abs(np.roll(dev,1))>=20) & (signal_side==np.roll(signal_side,1))
    matched[0] = False
    return matched, signal_side


def signals(spot, perp, day, asset_index):
    midnight = int(datetime.fromisoformat(day).replace(tzinfo=timezone.utc).timestamp())*SEC
    grid = np.arange(midnight, midnight+(86400-186)*SEC, SEC, dtype=np.int64)
    ok_s,(ts, sb, sa, sbv, sav) = aligned_top(spot, grid)
    ok_p,(tp, pb, pa, pbv, pav) = aligned_top(perp, grid)
    sm = (sa+sb)/2
    pm = (pa+pb)/2
    paired = ok_s & ok_p & (np.abs(ts-tp)<=SEC//4)
    basis = np.where(paired, (pm/sm-1)*10000, np.nan)
    centre, dev = deviations(basis)
    offered, sign = entry_mask(dev)
    prev = -30*SEC
    events = []
    for i in np.flatnonzero(offered):
        stamp = int(grid[i])
        if stamp-prev < 30*SEC:
            continue
        vals = [basis[i], dev[i], centre[i], (sa[i]-sb[i])/sm[i]*10000, (pa[i]-pb[i])/pm[i]*10000,
                (sbv[i]-sav[i])/(sbv[i]+sav[i]), (pbv[i]-pav[i])/(pbv[i]+pav[i]), dev[i-1]]
        x = [float(v) for v in vals] + [int(j==asset_index) for j in range(len(MARKETS))]
        events.append((stamp,-int(sign[i]),x))
        prev = stamp
    available = np.abs(dev[np.isfinite(dev)])
    evidence = {'synchronized_seconds': int(paired.sum()), 'median_ready_seconds': len(available),
                'max_abs_dev_bps': float(np.max(available)) if len(available) else None,
                'threshold_seconds': int((available>=20).sum())}
    return events, evidence


def case(folder, day, symbol, idx):
    spot, a = read_quotes(folder, day, symbol, 'binance')
    futures, b = read_quotes(folder, day, symbol, 'binance-futures')
    events, evidence = signals(spot, futures, day, idx)
    return futures, events, {'spot':a, 'perp':b, 'basis':evidence}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('archive', type=Path)
    parser.add_argument('output', type=Path)
    args = parser.parse_args()
    check_sources(args.archive, ('sources.json', 'funding_sources.json', 'basis_extra_sources.json'))
    results = evaluate(args.archive, MARKETS, TRAIN, TEST, case, minimum_training_rows=60)
    args.output.write_text(json.dumps(results,indent=2)+'\n')


if __name__ == '__main__':
    main()
