"""Research-only ETH spot / dated future observer and minute replay."""
import argparse
import calendar
import hashlib
import json
from pathlib import Path
from zipfile import ZipFile

import numpy as np
import pandas as pd

SPOT = 'ETHUSDT'
MINUTE = pd.Timedelta(minutes=1)


def expiry(year, month):
    day = max(d for d in calendar.Calendar().itermonthdates(year, month)
              if d.month == month and d.weekday() == 4)
    return pd.Timestamp(day, tz='UTC') + pd.Timedelta(hours=8)


def read_month(folder, symbol, month, hashes):
    path = folder / f'{symbol}-1m-{month}.zip'
    hashes[path.name] = hashlib.sha256(path.read_bytes()).hexdigest()
    with ZipFile(path) as archive:
        with archive.open(archive.namelist()[0]) as source:
            skip = int(source.readline().startswith(b'open_time'))
    df = pd.read_csv(path, header=None, skiprows=skip, usecols=range(6),
                     names=['time','open','high','low','close','volume'])
    stamp = df.pop('time')
    df.index = pd.to_datetime(stamp, unit='us' if stamp.iloc[0]>=10**15 else 'ms', utc=True)
    if (df.index.has_duplicates or not df.index.is_monotonic_increasing or
            not df.index.equals(df.index.floor('min')) or not np.isfinite(df.values).all()
            or (df.low<=0).any() or (df.volume<0).any()
            or (df.high<df[['open','close']].max(axis=1)).any()
            or (df.low>df[['open','close']].min(axis=1)).any()):
        raise ValueError(path.name)
    return df


def first_entry(spot, future, due, notional=45):
    eligible = (spot.volume>=1) & (future.volume>=1)
    premium = (future.close/spot.close-1).where(eligible)
    floor = premium.rolling(5, min_periods=5).min()
    found = floor[(floor.index.minute==59) & (floor>=.015)
                  & (floor.index+MINUTE<=due-pd.Timedelta(days=7))]
    if found.empty:
        return None
    last = found.index[0]
    qty = np.floor(notional*1000 / max(spot.close[last], future.close[last]))/1000
    return dict(signal=str(last+MINUTE), qty=float(qty), min_premium=float(found.iloc[0]))


def replay(spot, future, due, order, stress):
    delay = 2 if stress else 1
    start = pd.Timestamp(order['signal'])+delay*MINUTE
    finish = due-(15-delay)*MINUTE
    qty = order['qty']
    slip = .0005 if stress else .0002
    buy, sell = ('high','low') if stress else ('open','open')
    s0 = spot.at[start,buy]*(1+slip)
    f0 = future.at[start,sell]*(1-slip)
    s1 = spot.at[finish,sell]*(1-slip)
    f1 = future.at[finish,buy]*(1+slip)
    data = dict(start=str(start), finish=str(finish), spot_in=s0, future_in=f0,
                spot_out=s1, future_out=f1)
    volume = min(frame.at[t,'volume'] for frame in (spot, future) for t in (start,finish))
    if (not np.isfinite([s0,f0,s1,f1]).all() or volume<10*qty
            or max(s0,f0)*qty>100 or qty<=0):
        return dict(status='unconfirmed', min_volume=float(volume) if np.isfinite(volume) else None)
    fees = qty*((s0+s1)*.001+(f0+f1)*.0005)
    gross = qty*((s1-s0)+(f0-f1))
    lows = spot.low.loc[start:finish]*(1-slip)
    highs = future.high.loc[start:finish]*(1+slip)
    worst = qty*(lows*.999-s0*1.001+f0*.9995-highs*1.0005)
    return dict(data, status='modeled', gross=gross, fees=fees, net=gross-fees,
                worst_net=float(worst.min()), max_short_loss=float(qty*(highs.max()-f0)),
                missing=int(worst.isna().sum()), zero_volume=int(((spot.volume.loc[start:finish]==0)
                     | (future.volume.loc[start:finish]==0)).sum()))


def quarter(folder, year, month, hashes, notional):
    due = expiry(year, month)
    symbol = SPOT+'_'+due.strftime('%y%m%d')
    months = [f'{year}-{i:02}' for i in range(month-2,month+1)]
    grid = pd.date_range(pd.Timestamp(months[0]+'-01', tz='UTC'), due, freq='min', inclusive='left')
    def history(name):
        return pd.concat([read_month(folder,name,m,hashes) for m in months]).reindex(grid)
    spot, future = history(SPOT), history(symbol)
    order = first_entry(spot, future, due, notional)
    case = {'symbol':symbol, 'order':order,
            'missing_minutes':int((spot.close.isna() | future.close.isna()).sum())}
    if order:
        for mode in ('base','stress'):
            case[mode] = replay(spot, future, due, order, mode=='stress')
    return case


def run(folder, notional=45):
    hashes, cases = {}, []
    for year in range(2022,2027):
        for month in (3,6,9,12):
            if year==2026 and month==12:
                continue
            try:
                cases.append(quarter(folder,year,month,hashes,notional))
            except FileNotFoundError as err:
                cases.append({'unavailable':Path(err.filename).name})
    return {'hashes':hashes,'cases':cases}


if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('folder',type=Path)
    parser.add_argument('output',type=Path)
    parser.add_argument("--notional", type=int, choices=(45,95), default=45)
    args = parser.parse_args()
    args.output.write_text(json.dumps(run(args.folder, args.notional), indent=2, allow_nan=False)+'\n')
