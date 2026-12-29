"""python -m research.break_tape research/break_events.csv /tmp/failtape"""
import hashlib
import json
import sys
from pathlib import Path

import pandas as pd

from research.failed_break import Q, net


def resolve(trades, row, t):
    times = trades.transact_time
    if (times.empty or times.iloc[0] >= t+60000 or times.iloc[-1] < t+720000
            or not times.is_monotonic_increasing or not trades.agg_trade_id.diff().iloc[1:].eq(1).all()):
        return dict(result='UNKNOWN')
    s,p = row.side,row.entry
    if (row.open1-p)*s <= 0:
        return dict(result='CROSSED')
    ok = ((times >= t+61000) & (times<t+240000) & ((trades.price-p)*s<0)
          & (trades.quantity>=Q) & (trades.is_buyer_maker==(s==1)))
    if not ok.any():
        return dict(result='EXPIRED')
    entry = trades.loc[ok].iloc[0]
    stop = p*(1-s*.0065)
    later = trades[trades.agg_trade_id>entry.agg_trade_id]
    events = later[(later.transact_time>=t+720000) | ((later.price-stop)*s<=0)
                   | ((later.price-row.tp)*s>=0)]
    if events.empty:
        return dict(result='UNKNOWN')
    event = events.iloc[0]
    if event.transact_time >= t+720000:
        result,px = 'TIME',event.price
    elif (event.price-stop)*s<=0:
        result,px = 'SL',event.price
    else:
        result,px = 'TP',row.tp
    return dict(result=result,entry_id=int(entry.agg_trade_id),exit_id=int(event.agg_trade_id),
                entry_ms=int(entry.transact_time),exit_ms=int(event.transact_time),
                base=net(s,p,px,1),stress=net(s,p,px,2))


def audit(events, directory):
    df = pd.read_csv(events)
    for row in df.groupby(df.utc.str[:7]).head(1).itertuples():
        t = int(pd.Timestamp(row.utc).timestamp()*1000)
        path = directory/f'ETHUSDT-aggTrades-{row.utc[:10]}.zip'
        parts = []
        with pd.read_csv(path,chunksize=150000,usecols=[0,1,2,5,6]) as reader:
            for part in reader:
                parts.append(part[part.transact_time.between(t,t+780000)])
                if part.transact_time.iloc[-1]>t+780000:
                    break
        trades = pd.concat(parts)
        yield dict(utc=row.utc,minute_reason=row.reason,count=len(trades),
                   sha256=hashlib.sha256(path.read_bytes()).hexdigest(),
                   **resolve(trades,row,t))


if __name__ == '__main__':
    print(json.dumps(list(audit(sys.argv[1],Path(sys.argv[2]))),indent=2))
