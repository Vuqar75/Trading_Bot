"""Check two-minute direction decisions after a received liquidation wave."""
import argparse
import json
from dataclasses import replace
from datetime import datetime, timezone
from pathlib import Path

import numpy as np
import pandas as pd

from .eth_micro_scalp import SEC
from .scalp_basis import aligned_top
from .scalp_impulse import TEST, TRAIN
from .scalp_spot_lead import MARKETS as BASE_MARKETS, check_sources, evaluate, read_quotes

MARKETS = {name:replace(spec, hold=120*SEC, stop_pct=.0025, target_pct=.004)
           for name,spec in BASE_MARKETS.items()}


def raw_liquidations(folder, day, symbol):
    rows = pd.read_csv(folder/f'{day}-{symbol}-liq.csv.gz',dtype={'exchange':'category','symbol':'category'})
    if rows.empty:
        return (np.array([],dtype=np.int64),np.array([]),np.array([])),{'raw':0,'valid_unique':0}
    if (set(rows['exchange'].unique())!={'binance-futures'} or set(rows['symbol'].unique())!={symbol}
            or not set(rows.side.unique()).issubset({'buy','sell'})):
        raise ValueError('liquidation_identity')
    src = rows.loc[(rows.local_timestamp>=rows.timestamp)&(rows.price>0)&(rows.amount>0)]
    src = src.drop_duplicates(['timestamp','side','price','amount']).sort_values('local_timestamp',kind='stable')
    volume = src.price.to_numpy()*src.amount.to_numpy()
    side = np.where(src.side.to_numpy()=='buy',1,-1)
    return (src.local_timestamp.to_numpy(dtype=np.int64),volume,side),{'raw':len(rows),'valid_unique':len(src)}


def grid_for(day):
    start=int(datetime.fromisoformat(day).replace(tzinfo=timezone.utc).timestamp())*SEC
    return np.arange(start+61*SEC,start+(86400-126)*SEC,SEC,dtype=np.int64)


def windows(tape, grid):
    stamps, values, signs = tape
    volume = np.concatenate(([0.],np.cumsum(values)))
    signed = np.concatenate(([0.],np.cumsum(values*signs)))
    latest, five, fifteen = np.searchsorted(stamps,grid[:,None]-np.array([0,5,15])*SEC,side='right').T
    total = volume[latest]-volume[fifteen]
    late = volume[latest]-volume[five]
    pressure = signed[latest]-signed[fifteen]
    count = latest-fifteen
    return total,late,pressure,count


def prior_thresholds(folder):
    bounds = {}
    for symbol in MARKETS:
        nonzero=[]
        for day in TRAIN:
            tape,_=raw_liquidations(folder,day,symbol)
            volume,*_=windows(tape,grid_for(day))
            nonzero.extend(volume[volume>0])
        bounds[symbol]=float(np.quantile(nonzero,.90)) if nonzero else None
    return bounds


def trigger(total, late, pressure, count, move, level):
    side=np.sign(pressure)
    mask=((count>=2)&(total>=level)&(np.abs(pressure)>=.80*total)
          &(late<=(total-late)/2)&(side*move>=10))
    return mask,side


def signals(quotes, tape, day, asset_index, level):
    grid=grid_for(day)
    total,late,pressure,count=windows(tape,grid)
    valid,(_,bid,ask,bqty,aqty)=aligned_top(quotes,grid[:,None]-np.array([0,5,15,60])*SEC)
    mids=(bid+ask)/2
    moves=(mids[:,:1]/mids[:,1:]-1)*10000
    offered,side=trigger(total,late,pressure,count,moves[:,1],level if level is not None else np.inf)
    events=[];prev=-30*SEC
    for i in np.flatnonzero(np.all(valid,axis=1)&offered):
        stamp=int(grid[i])
        if stamp-prev<30*SEC:
            continue
        x=[total[i]/level,pressure[i]/total[i],late[i]/total[i],count[i],*moves[i],
           (ask[i,0]-bid[i,0])/mids[i,0]*10000, (bqty[i,0]-aqty[i,0])/(bqty[i,0]+aqty[i,0])]
        events.append((stamp,int(side[i]),[float(v) for v in x]+[int(j==asset_index) for j in range(len(MARKETS))]))
        prev=stamp
    return events, {'windows_with_liquidations':int((total>0).sum()),'max_window_notional':float(total.max())}


def run(folder):
    check_sources(folder,('sources.json','impulse_sources.json','funding_sources.json','liquidation_sources.json'))
    bounds=prior_thresholds(folder)

    def case(folder,day,symbol,idx):
        quotes,q=read_quotes(folder,day,symbol,'binance-futures')
        tape,l=raw_liquidations(folder,day,symbol)
        events,e=signals(quotes,tape,day,idx,bounds[symbol])
        return quotes,events,{'book':q,'liquidations':l,'windows':e}

    return {'calibrated_notional':bounds,**evaluate(folder,MARKETS,TRAIN,TEST,case,minimum_training_rows=60)}


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('archive',type=Path)
    parser.add_argument('output',type=Path)
    args=parser.parse_args()
    args.output.write_text(json.dumps(run(args.archive),indent=2)+'\n')


if __name__=='__main__':
    main()
