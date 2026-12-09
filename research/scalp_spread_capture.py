"""Replay paired passive quotes, with inventory stops and strict trade-through proxy."""
import argparse
import json
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path

import numpy as np
import pandas as pd

from .eth_micro_scalp import SEC, next_quote, tick_adjust
from .scalp_spot_lead import check_sources, read_quotes

DAYS = ('2026-10-01','2026-11-01','2026-12-01')
MARKETS = {'WIFUSDT':(.0001,.1), '1000PEPEUSDT':(.0000001,1),
           'ORDIUSDT':(.001,.1),'SOLUSDT':(.01,.01)}
HOLD = 90*SEC
SPREAD_BPS = 8


def spread(bid,ask):
    return (ask-bid)/(ask+bid)*20000


def candidate_times(quotes, day):
    receipt,bid,ask,*_=quotes
    t=int(datetime.fromisoformat(day).replace(tzinfo=timezone.utc).timestamp())*SEC
    grid=np.arange(t,t+86400*SEC-110*SEC,250000,dtype=np.int64)
    i=np.searchsorted(receipt,grid,side='right')-1
    valid=(i>=0)&(grid-receipt[i]<=500000)
    enough=valid&(spread(bid[i],ask[i])>=SPREAD_BPS)
    condition=enough & np.r_[False,enough[:-1]]
    return grid[condition],{'valid_grid':int(valid.sum()),'wide_grid':int(enough.sum()),
                            'maximum_spread_bps':float(np.max(spread(bid[i[valid]],ask[i[valid]]))) if valid.any() else None,
                            'persistent_wide_grid':int(condition.sum())}


def next_cross(tape, after, before, side, price, *, include_start=False):
    stamp, quoted, qty, buyer_maker=tape
    a=np.searchsorted(stamp,after,side='left' if include_start else 'right')
    b=np.searchsorted(stamp,before,side='right')
    matches=np.flatnonzero((side*(quoted[a:b]-price)<0)&(buyer_maker[a:b]==(side==1)))
    if not len(matches):
        return None
    i=a+matches[0]
    return int(stamp[i]),float(qty[i])


def replay(quotes,tape,events,tick,step,leverage,delay,report_lag,impact):
    t,bid,ask,bid_qty,ask_qty=quotes
    outcome=[]; skips=Counter(); free=0
    max_notional=min(100,60/(1/leverage+.0026))
    scale=round(1/step)
    for raw in events:
        signal=int(raw)
        if signal<free:
            skips['busy']+=1
            continue
        if (signal-2*SEC)//(3600*SEC)!=(signal+HOLD+19*SEC)//(3600*SEC):
            skips['funding_window']+=1
            continue
        q=next_quote(t,signal+delay)
        if q is None or spread(bid[q],ask[q])<SPREAD_BPS:
            skips['spread_disappeared']+=1
            free=signal+delay
            continue
        placed=int(t[q])
        buy,sell=bid[q],ask[q]
        qty=np.floor(max_notional/sell*scale+1e-8)/scale
        if qty*buy<5 or qty*sell*(.002+.0002+.0005+impact)>5:
            skips['size_or_risk']+=1
            free=placed+1
            continue
        expiry=placed+10*SEC
        initial=[(i,next_cross(tape,placed,expiry,i, buy if i==1 else sell)) for i in (1,-1)]
        actual=sorted((hit[0],side,hit[1]) for side,hit in initial if hit is not None)
        if not actual:
            skips['no_first_fill']+=1
            free=expiry+report_lag
            continue
        opened,side,visible_size=actual[0]
        deadline=opened+HOLD
        free=deadline+delay+2*SEC
        base={'signal_us':signal,'entry_us':opened,'side':side,'quantity':float(qty)}
        if visible_size<qty or (len(actual)>1 and actual[1][0]==opened):
            outcome.append({**base,'status':'unknown','reason':'uncertain_first_passive_fill'})
            continue
        entry, target=(buy,sell) if side==1 else (sell,buy)
        awareness=opened+report_lag
        opposite=next_cross(tape,opened,deadline,-side,target)
        a,b=np.searchsorted(t,[opened,deadline])
        executable=bid if side==1 else ask
        crosses=np.flatnonzero(side*(executable[a:b]-entry)<=-entry*.002)
        trigger=max(int(t[a+crosses[0]]),awareness) if len(crosses) else deadline
        reason='SL' if len(crosses) else 'TIME'
        if opposite and opposite[0]+report_lag<trigger:
            if opposite[1]<qty:
                outcome.append({**base,'status':'unknown','reason':'uncertain_second_passive_fill'})
                continue
            q2=next_quote(t,opposite[0]+report_lag)
            exit_,target_fee,reason=target,.0002,'MAKER_PAIR'
        else:
            q2=next_quote(t,trigger+delay)
            if opposite and (q2 is None or opposite[0]<=t[q2]):
                outcome.append({**base,'status':'unknown','reason':'passive_protection_race'})
                continue
            if q2 is None or qty>(bid_qty if side==1 else ask_qty)[q2]:
                outcome.append({**base,'status':'unknown','reason':'taker_exit_unconfirmed'})
                continue
            exit_,target_fee=tick_adjust(executable[q2],-side,impact,tick),.0005
        if q2 is None or a>=len(t) or t[a]-opened>2*SEC or np.any(np.diff(t[a:q2+1])>2*SEC):
            outcome.append({**base,'status':'unknown','reason':'quote_gap'})
            continue
        free=int(t[q2])
        gross=side*qty*(exit_-entry)
        fee=qty*(entry*.0002+exit_*target_fee)
        outcome.append({**base,'status':'closed','reason':reason,'entry':float(entry),'exit':float(exit_),
                        'exit_us':free,'gross':float(gross),'fee':float(fee),'net':float(gross-fee)})
    return {'skips':dict(skips),'fills':outcome}


def run(folder):
    check_sources(folder,('sources.json',))
    results={}
    for asset,(tick,step) in MARKETS.items():
        results[asset]={}
        for day in DAYS:
            prefix=f'{day}-{asset}'
            quotes,qstats=read_quotes(folder,day,asset,'binance-futures',filename=prefix+'.csv.gz')
            raw=pd.read_csv(folder/(prefix+'.zip'),usecols=['agg_trade_id','transact_time','price','quantity','is_buyer_maker'])
            if np.any(np.diff(raw.agg_trade_id)!=1) or np.any(np.diff(raw.transact_time)<0):
                raise ValueError('trade_archive_continuity')
            funding=json.loads((folder/(prefix+'-funding.json')).read_text())
            if not funding or any(not 0<=x['fundingTime']%3600000<=1000 for x in funding):
                raise ValueError('funding_coverage_unconfirmed')
            src=(raw.transact_time.to_numpy()*1000,raw.price.to_numpy(),raw.quantity.to_numpy(),raw.is_buyer_maker.to_numpy())
            candidates,evidence=candidate_times(quotes,day)
            s={'evidence':evidence,'sources':qstats|{'trades':len(raw),'funding_events':len(funding)}}
            for mode,delay,lag,impact in (('base',500000,250000,.00005),('stress',1500000,1000000,.0002)):
                s[mode]={str(lev):replay(quotes,src,candidates,tick,step,lev,delay,lag,impact) for lev in (1,2)}
            results[asset][day]=s
    return results


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('archive',type=Path)
    parser.add_argument('output',type=Path)
    args=parser.parse_args()
    args.output.write_text(json.dumps(run(args.archive),indent=2)+'\n')


if __name__=='__main__':
    main()
