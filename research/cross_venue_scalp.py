"""Measure paired cross-exchange fills on strictly aligned observed quotes."""
import argparse
import json
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path

import numpy as np
import pandas as pd

from .eth_micro_scalp import SEC, tick_adjust
from .scalp_spot_lead import check_sources

DAYS = ('2026-04-01','2026-06-01','2026-09-01','2026-11-01','2026-12-01')
LOTS = {'BTCUSDT':(.1,.001,50), 'ETHUSDT':(.01,.01,20), 'SOLUSDT':(.01,.1,5)}
FEES = {'binance-futures':.0005,'bybit':.00055}
QUARTER = 250_000
HOLD = 120*SEC
EDGE = 35


def book_on_grid(directory, day, asset, venue, grid):
    path = directory/f'{day}-{asset}-{venue}.csv.gz'
    raw = pd.read_csv(path,dtype={'exchange':'category','symbol':'category'})
    instrument = asset if venue!='okex-swap' else asset[:-4]+'-USDT-SWAP'
    if set(raw['exchange'].unique())!={venue} or set(raw['symbol'].unique())!={instrument}:
        raise ValueError('wrong_instrument')
    local, exch = raw.local_timestamp.to_numpy(),raw.timestamp.to_numpy()
    good = ((local>=exch)&(local-exch<=SEC)&(raw.bid_price>0)&(raw.ask_price>=raw.bid_price)
            &(raw.bid_amount>0)&(raw.ask_amount>0))
    local = local[good]
    if not len(local) or np.any(np.diff(local)<0):
        raise ValueError('invalid_receipt_sequence')
    ix = np.searchsorted(local,grid,side='right')-1
    valid = (ix>=0)&(grid-local[ix]<=SEC//2)
    val = {name:raw[name].to_numpy()[good][ix] for name in ('bid_price','ask_price','bid_amount','ask_amount')}
    return {**val,'timestamp':local[ix],'valid':valid,'raw':len(raw),'retained':len(local)}


def paired_edges(first, second):
    paired = first['valid'] & second['valid'] & (np.abs(first['timestamp']-second['timestamp'])<=QUARTER)
    buy_first = (second['bid_price']/first['ask_price']-1)*10000
    buy_second = (first['bid_price']/second['ask_price']-1)*10000
    return paired, np.where(paired, buy_first, np.nan), np.where(paired, buy_second, np.nan)


def consecutive(values):
    good = values>=EDGE
    return np.flatnonzero(good & np.r_[False,good[:-1]])


def scan(first, second):
    synced, xs, ys = paired_edges(first,second)
    x, y = consecutive(xs), consecutive(ys)
    meta = {'paired_grid_points':int(synced.sum()), 'max_entry_edge_bps':float(np.max(np.maximum(xs,ys)[synced])) if synced.any() else None,
            'points_above_bps':{str(b):int(((xs>=b)|(ys>=b)).sum()) for b in (15,25,35)},
            'persistent_points':len(x)+len(y)}
    return meta,(synced,xs,ys,x,y)


def closes_for_qty(long_exit, short_exit, qty, long_in, short_in, fee_l, fee_s):
    gross = qty*(long_exit-long_in+short_in-short_exit)
    fees = qty*(fee_l*(long_in+long_exit)+fee_s*(short_in+short_exit))
    return gross,fees


def replay(grid, first, second, pairing, tick, step, minimum, leverage, delay, impact):
    synced,xs,ys,ix,iy = pairing
    valid = np.flatnonzero(synced)
    times = grid[valid]

    def paired_after(stamp):
        j = np.searchsorted(times,stamp)
        if j==len(valid) or grid[valid[j]]-stamp>SEC:
            return None
        return int(valid[j])
    selections = sorted([(int(j),True) for j in ix]+[(int(j),False) for j in iy])
    notional_cap = min(100, 60/(1/leverage+.0026))
    scale = round(1/step)
    free = 0
    skips = Counter()
    fills = []
    for j,long_first in selections:
        signal = int(grid[j])
        if signal<free:
            skips['busy_or_pending']+=1
            continue
        if (signal-2*SEC)//(3600*SEC)!=(signal+HOLD+6*SEC)//(3600*SEC):
            skips['funding_window']+=1
            continue
        arm = paired_after(signal+delay)
        free = signal+delay+SEC if arm is None else int(grid[arm])+1
        if arm is None:
            skips['quotes_unconfirmed']+=1
            continue
        if (xs if long_first else ys)[arm]<EDGE:
            skips['edge_disappeared_before_execution']+=1
            continue
        l,s = (first,second) if long_first else (second,first)
        fl,fs = (FEES['binance-futures'],FEES['bybit']) if long_first else (FEES['bybit'],FEES['binance-futures'])
        buy = tick_adjust(l['ask_price'][arm],1,impact,tick)
        sell = tick_adjust(s['bid_price'][arm],-1,impact,tick)
        qty = np.floor(notional_cap/max(buy,sell)*scale+1e-8)/scale
        binance_in = buy if long_first else sell
        bybit_in = sell if long_first else buy
        if qty*binance_in<minimum or qty*bybit_in<5:
            skips['size_minimum']+=1
            continue
        if qty>min(l['ask_amount'][arm],s['bid_amount'][arm]):
            skips['entry_liquidity']+=1
            continue
        opened = int(grid[arm])
        deadline = opened+HOLD
        notional = qty*(buy+sell)/2
        left,right = np.searchsorted(times,[opened,deadline])
        path = valid[left:right]
        l_out = tick_adjust(l['bid_price'][path],-1,impact,tick)
        s_out = tick_adjust(s['ask_price'][path],1,impact,tick)
        gross,fees = closes_for_qty(l_out,s_out,qty,buy,sell,fl,fs)
        values = (gross-fees)/notional*10000
        stop_bps = values[0]-25
        if -stop_bps*notional/10000>5:
            skips['risk_cap']+=1
            continue
        found = np.flatnonzero((values>=5)|(values<=stop_bps))
        if len(found):
            at = int(found[0])
            trigger = int(grid[path[at]])
            reason = 'TP' if values[at]>=5 else 'SL'
        else:
            trigger,reason=deadline,'TIME'
        out = paired_after(trigger+delay)
        if out is None or np.any(np.diff(times[left:np.searchsorted(times,grid[out],side='right')])>2*SEC) or qty>min(l['bid_amount'][out],s['ask_amount'][out]):
            fills.append({'signal_us':signal,'entry_us':opened,'status':'unknown_exit'})
            free=deadline+delay+SEC
            continue
        a = tick_adjust(l['bid_price'][out],-1,impact,tick)
        b = tick_adjust(s['ask_price'][out],1,impact,tick)
        g,f = closes_for_qty(a,b,qty,buy,sell,fl,fs)
        free = int(grid[out])
        fills.append({'signal_us':signal,'entry_us':opened,'exit_us':free,'status':'closed','reason':reason,
                      'long_venue':'binance-futures' if long_first else 'bybit','qty':float(qty),
                      'long_in':float(buy),'short_in':float(sell),'long_exit':float(a),'short_exit':float(b),
                      'gross':float(g),'fee':float(f),'net':float(g-f)})
    return {'skips':dict(skips),'fills':fills}


def run(folder):
    check_sources(folder,('sources.json',))
    result = {}
    for asset,(tick,step,mini) in LOTS.items():
        result[asset]={}
        for day in DAYS:
            midnight = int(datetime.fromisoformat(day).replace(tzinfo=timezone.utc).timestamp())*SEC
            grid=np.arange(midnight, midnight+86400*SEC, QUARTER,dtype=np.int64)
            bn,bb,ok=(book_on_grid(folder,day,asset,venue,grid) for venue in ('binance-futures','bybit','okex-swap'))
            diagnostic, bt=scan(bn,bb)
            row={'sources':{v:{k:x[k] for k in ('raw','retained')} for v,x in
                            (('binance',bn),('bybit',bb),('okx',ok))},
                 'binance_bybit':diagnostic,
                 'binance_okx':scan(bn,ok)[0],
                 'bybit_okx':scan(bb,ok)[0]}
            for mode,delay,impact in (('base',500000,.00005),('stress',1500000,.0002)):
                row[mode]={str(lev):replay(grid,bn,bb,bt,tick,step,mini,lev,delay,impact) for lev in (1,2)}
            result[asset][day]=row
    return result


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('archive',type=Path)
    parser.add_argument('output',type=Path)
    args=parser.parse_args()
    args.output.write_text(json.dumps(run(args.archive), indent=2)+'\n')


if __name__=='__main__':
    main()
