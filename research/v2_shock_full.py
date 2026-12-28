"""Offline BTC/ETH synchronous shocks. Timestamps in UTC, bar opens."""
import json
import sys
import hashlib
from math import floor, ceil
from pathlib import Path

import numpy as np
import pandas as pd


def load(root):
    hashes = {}
    def read(folder, symbol, period, cols):
        tables = []
        for month in pd.period_range('2023-01', '2025-12', freq='M'):
            p = root / folder / f'{symbol}-{period}-{month}.zip'
            hashes[str(p.relative_to(root))] = hashlib.sha256(p.read_bytes()).hexdigest()
            tables.append(pd.read_csv(p, usecols=cols).set_index(cols[0]))
        frame = pd.concat(tables)
        if frame.index.has_duplicates or not frame.index.is_monotonic_increasing or not np.isfinite(frame.values).all():
            raise ValueError('invalid archive')
        return frame
    bars = []
    grid = pd.date_range('2023-01-01', '2026-01-01', inclusive='left', freq='min', tz='UTC')
    ms = grid.as_unit('ms').asi8
    for symbol in ['BTCUSDT', 'ETHUSDT']:
        p = read('minute/klines', symbol, '1m', ['open_time','open','high','low','close'])
        if (not np.array_equal(p.index, ms) or (p.low <= 0).any()
                or (p.high < p[['open','close']].max(axis=1)).any()
                or (p.low > p[['open','close']].min(axis=1)).any()):
            raise ValueError('invalid minute bars: '+symbol)
        f = read('fundingRate', symbol, 'fundingRate', ['calc_time','last_funding_rate'])
        f.index = f.index // 60000 * 60000
        if not np.array_equal(f.index, ms[::480]):
            raise ValueError('verify settlement coverage: '+symbol)
        mark = read('minute/markPriceKlines', symbol, '1m', ['open_time','open'])
        missing = f.index.difference(mark.index)
        if len(missing):
            daily = root/'daily'/f'{symbol}-1m-2023-02-24.zip'
            hashes[str(daily.relative_to(root))] = hashlib.sha256(daily.read_bytes()).hexdigest()
            supplement = pd.read_csv(daily, usecols=['open_time','open']).set_index('open_time')
            if not supplement.index.is_unique:
                raise ValueError('duplicate mark')
            mark = pd.concat([mark, supplement.loc[missing]])
        prices = mark.open.loc[f.index]
        if not np.isfinite(prices).all() or (prices <= 0).any():
            raise ValueError('invalid mark')
        p['fund'] = (prices * f.last_funding_rate).reindex(ms, fill_value=0)
        bars.append(p[['open','high','low','close','fund']].to_numpy())
    return grid, bars, hashes


def events(bars):
    x,y = [v[15:,3]/v[:-15,3]-1 for v in bars]
    hits = np.flatnonzero(((x >= .02) & (y >= .02)) | ((x <= -.02) & (y <= -.02)))
    ready = 15
    for h in hits:
        i = h + 15
        if i < ready:
            continue
        ready = i + 60
        asset = int(abs(y[h]) > abs(x[h]))
        d = 1 if x[h] < 0 else -1
        yield i, asset, d


def plan(v, i, d, tick):
    origin, signal = v[i-15,3], v[i,3]
    for j in range(i+1, min(i+6,len(v))):
        if d*(v[j,3]-signal) < abs(signal-origin)/4:
            continue
        if d*(v[j,3]-origin) >= 0:
            return None
        edge = v[i-14:j+1]
        stop = (floor(edge[:,2].min()*.999/tick) if d == 1
                else ceil(edge[:,1].max()*1.001/tick))*tick
        return j+2, stop
    return None


def levels(raw, risk, side):
    return raw - side*risk, raw + side*2*risk


def fill(price, side, tick, cost):
    value = price*(1+side*.0002*cost)/tick
    return (ceil(value) if side == 1 else floor(value))*tick


def simulate(v, k, stop, d, side, tick, minimum, cost, equity):
    if k+30 >= len(v):
        return dict(reason='end')
    raw = v[k,0]
    risk = d*(raw-stop)
    if risk <= 0 or raw - 2*risk <= 0:
        return dict(reason='geometry')
    fee = cost*.0005
    def entry(s):
        return fill(raw,s,tick,cost)
    def loss(s):
        ex = fill(raw-s*risk,-s,tick,cost)
        return s*(entry(s)-ex)+fee*(entry(s)+ex)
    worst = max(loss(1),loss(-1))
    qty = floor(min(100/entry(1), min(equity,1000)*.0025/worst)*1000)/1000
    if qty*raw < minimum:
        return dict(reason='size')
    sl,tp = levels(raw,risk,side)
    ent = entry(side)
    if side*(tp-ent) <= 0:
        return dict(reason='geometry')
    funding = trough = 0.
    for u in range(k,k+31):
        o,h,l,_,f = v[u]
        if u > k:
            funding -= qty*side*f
        bad,good = (l,h) if side == 1 else (h,l)
        if side*(o-sl) <= 0:
            price,why = o,'SL'
        elif side*(o-tp) >= 0:
            price,why = tp,'TP'
        elif u == k+30:
            price,why = o,'TIME'
        else:
            trough = min(trough, qty*(max(side*(bad-ent),side*(sl-ent))-fee*ent)+funding)
            if side*(bad-sl) <= 0:
                price,why = sl,'SL'
            elif side*(good-tp) >= 0:
                price,why = tp,'TP'
            else:
                continue
        ex = fill(price,-side,tick,cost)
        gross = qty*side*(price-raw)
        fees = fee*qty*(ent+ex)
        execution = qty*side*(ent-raw+price-ex)
        net = gross-fees-execution+funding
        return dict(reason=why,qty=qty,entry=ent,exit=ex,sl=sl,tp=tp,minutes=u-k,
                    gross=gross,fees=fees,execution=execution,funding=funding,
                    net=net,trough=min(trough,net))


def account(grid, bars, control, cost, btc_min):
    cash = peak = 1000.
    day = None
    halted = False
    rows = []
    for i,asset,d in events(bars):
        when = grid[i]+pd.Timedelta(minutes=1)
        if day != when.date():
            day,opening = when.date(),cash
        side = -d if control else d
        tick = [.1,.01][asset]
        v = bars[asset]
        p = plan(v,i,d,tick)
        if halted or cash <= .99*opening:
            r = dict(reason='limit')
        elif not p:
            r = dict(reason='no_entry')
        else:
            r = simulate(v,*p,d,side,tick,[btc_min,20][asset],cost,cash)
        dd = 100*(peak-cash-r.get('trough',0))/peak
        cash += r.get('net',0)
        peak = max(peak,cash)
        halted |= dd >= 5
        rows.append(dict(signal=when.isoformat(),year=when.year,symbol=['BTC','ETH'][asset],
                         side=side,dd=dd,balance=cash,**r))
    return rows


def summary(rows):
    trades = [r for r in rows if 'net' in r]
    net = np.array([r['net'] for r in trades])
    wins = np.sort(net[net>0])
    losses = -net[net<0].sum()
    return dict(events=len(rows),n=len(trades),net=float(net.sum()),without5=float(net.sum()-wins[-5:].sum()),
                pf=float(wins.sum()/losses) if losses else None,
                dd=max((r['dd'] for r in rows),default=None),
                **{k:sum(r[k] for r in trades) for k in ('gross','fees','execution','funding')})


def run(root, out):
    grid,bars,hashes = load(root)
    result = dict(hashes=hashes,minutes=len(grid),runs={})
    for start in ['2024-12-01','2023-01-01']:
        offset = grid.get_loc(pd.Timestamp(start,tz='UTC'))
        for minimum in (100,50):
            for control in (False,True):
                for cost in (1,2):
                    rows = account(grid[offset:],[v[offset:] for v in bars],control,cost,minimum)
                    key = f'{start}/{minimum}/{"trend" if control else "reverse"}/{cost}'
                    result['runs'][key] = dict(rows=rows,total=summary(rows),breakdown={
                        f'{year}/{side}':summary([r for r in rows if r['year']==year and r['side']==side])
                        for year in (2023,2024,2025) for side in (1,-1)})
    out.write_text(json.dumps(result,allow_nan=False),encoding='utf8')


if __name__ == '__main__':
    run(Path(sys.argv[1]),Path(sys.argv[2]))
