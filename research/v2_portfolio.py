"""Offline USD-M cross-market screen. No credentials or order transport."""
import argparse
import gzip
import hashlib
import json
from pathlib import Path

import numpy as np
import pandas as pd
from sklearn.ensemble import HistGradientBoostingRegressor

RULES = json.loads(Path(__file__).with_name('v2_rules.json').read_text())
BAR = pd.Timedelta(minutes=15)
SPLIT = pd.Timestamp('2024-01-01', tz='UTC')


def read_symbol(folder, symbol, months, hashes):
    frames = []
    for month in months:
        path = folder/f'{symbol}-15m-{month}.zip'
        hashes[path.name] = hashlib.sha256(path.read_bytes()).hexdigest()
        df = pd.read_csv(path, usecols=['open_time','open','high','low','close','volume','taker_buy_volume'])
        df.index = pd.to_datetime(df.pop('open_time'), unit='ms', utc=True)
        if not (df.index.strftime('%Y-%m')==month).all():
            raise ValueError(path.name)
        frames.append(df)
    bars = pd.concat(frames)
    if (not bars.index.is_monotonic_increasing or bars.index.has_duplicates
            or not bars.index.floor('15min').equals(bars.index)
            or not np.isfinite(bars.values).all() or (bars.low<=0).any()
            or (bars.high<bars[['open','close']].max(axis=1)).any()
            or (bars.low>bars[['open','close']].min(axis=1)).any()
            or (bars.volume<0).any() or (bars.taker_buy_volume<0).any()
            or (bars.taker_buy_volume>bars.volume).any()):
        raise ValueError('invalid market archive '+symbol)
    start = pd.Timestamp(months[0], tz='UTC')
    end = pd.Timestamp(months[-1], tz='UTC')+pd.offsets.MonthBegin()
    return bars.reindex(pd.date_range(start, end, freq=BAR, inclusive='left'))


def features(bars):
    close = bars.close
    path = close.diff().abs().rolling(16).sum()
    upper = bars.high.rolling(16).max()
    lower = bars.low.rolling(16).min()
    volume = bars.volume.rolling(16).sum()
    frame = pd.DataFrame({
        'hour': close/close.shift(4)-1, 'four': close/close.shift(16)-1,
        'day': close/close.shift(96)-1, 'efficiency': close.diff(16)/path,
        'location': (close-lower)/(upper-lower)-.5,
        'amplitude': (bars.high-bars.low).rolling(16).mean()/close,
        'flow': 2*bars.taker_buy_volume.rolling(16).sum()/volume-1,
        'volume': 6*volume/bars.volume.rolling(96).sum()})
    frame['trend'] = (frame.efficiency.abs()>.35).astype(float)
    frame.loc[close.rolling(97).count()!=97,:] = np.nan
    frame.index = frame.index+BAR
    return frame.iloc[15::16].replace([np.inf,-np.inf], np.nan)


def fills(bars, symbol, decisions, amplitude, side, stress):
    tick, step, minimum, notional = RULES[symbol]
    factor = 2 if stress else 1
    fee, impact = .0005*factor, .0002*factor
    # At decision time the previous bar has just closed. Wait one whole bar.
    start = bars.index.get_indexer(decisions+BAR)
    if np.any(start<0) or np.any(start+14>=len(bars)):
        raise ValueError('incomplete horizon')
    prices = bars.open.to_numpy()
    entry = side*np.ceil(side*prices[start]*(1+side*impact)/tick)*tick
    distance = entry*np.maximum(.005,1.5*amplitude)
    stop = side*np.floor(side*(entry-side*distance)/tick)*tick
    target = side*np.ceil(side*(entry+side*distance*2)/tick)*tick
    protective = side*np.floor(side*stop*(1-side*impact)/tick)*tick
    risk = np.abs(entry-protective)+(entry+protective)*fee
    size = np.floor(np.minimum(100/entry,2.5/risk)/step)*step
    valid = (size>=minimum)&(size*entry>=notional)
    end = start+14
    raw = prices[end].copy()
    reason = np.full(len(entry),'TIME')
    high, low = bars.high.to_numpy(), bars.low.to_numpy()
    for offset in range(14):
        pos = start+offset
        hit_sl = (low[pos]<=stop if side==1 else high[pos]>=stop) & (pos<end)
        hit_tp = (high[pos]>=target if side==1 else low[pos]<=target) & (pos<end) & ~hit_sl
        raw[hit_sl] = side*np.minimum(side*stop[hit_sl],side*prices[pos[hit_sl]])
        raw[hit_tp] = target[hit_tp]
        reason[hit_sl], reason[hit_tp] = 'SL','TP'
        end[hit_sl|hit_tp] = pos[hit_sl|hit_tp]
    exit_price = side*np.floor(side*raw*(1-side*impact)/tick)*tick
    unit_net = side*(exit_price-entry)-fee*(exit_price+entry)
    return pd.DataFrame(dict(time=decisions, symbol=symbol, side=side, entry=entry,
                             stop=stop, target=target, qty=size, unit_risk=risk, valid=valid,
                             exit=exit_price, reason=reason, net=size*unit_net,
                             fees=size*fee*(entry+exit_price), bps=unit_net/entry*10000))


def panel(folder, last_month):
    months = pd.period_range('2023-01',last_month,freq='M').astype(str).tolist()
    hashes = {}
    markets = {s:read_symbol(folder,s,months,hashes) for s in RULES}
    indicators = {s:features(b) for s,b in markets.items()}
    grid = indicators['BTCUSDT'].index[:-1]
    for frame in indicators.values():
        grid = grid.intersection(frame.dropna().index)
    # Missing future observations invalidate an evaluation, never select a different winner.
    for bars in markets.values():
        if bars.close.reindex(grid+15*BAR).isna().any() or bars.close.rolling(15).count().reindex(grid+15*BAR).ne(15).any():
            raise ValueError('market gap inside evaluation horizon')
    returns = pd.DataFrame({s:f.loc[grid,'four'] for s,f in indicators.items()})
    data, base, stress = [], [], []
    for symbol,bars in markets.items():
        f = indicators[symbol].loc[grid].astype(float).copy()
        f['relative'] = f.four-returns.median(axis=1)
        f['btc'] = returns.BTCUSDT
        f['rank'] = returns.rank(axis=1,pct=True)[symbol]-.5
        for side in (1,-1):
            signed = f.copy()
            for col in ['hour','four','day','efficiency','location','flow','relative','btc','rank']:
                signed[col] *= side
            signed['side'] = side
            data.append(signed)
            for dest, expensive in ((base,False),(stress,True)):
                dest.append(fills(bars,symbol,grid,f.amplitude.to_numpy(),side,expensive))
    return tuple(pd.concat(x,ignore_index=True) for x in (data,base,stress)),hashes


def bounded_account(selected):
    """Stop new entries on a 5% drawdown or a 1% loss since UTC midnight."""
    selected = selected.copy()
    equity = peak = day_open = 1000.
    day = None
    accepted = []
    for i, trade in selected.iterrows():
        if equity <= .95*peak:
            break
        if day != trade.time.date():
            day = trade.time.date()
            day_open = equity
        if equity <= .99*day_open:
            continue
        _, step, minimum, min_value = RULES[trade.symbol]
        # Scale the precomputed 2.50 USDT maximum risk down with equity.
        limit = min(trade.qty, equity*.0025/trade.unit_risk)
        qty = np.floor(limit/step+1e-10)*step
        if qty < minimum or qty*trade.entry < min_value:
            continue
        ratio = qty/trade.qty
        selected.loc[i,'qty'] = qty
        selected.loc[i,'net'] *= ratio
        selected.loc[i,'fees'] *= ratio
        equity += trade.net*ratio
        peak = max(peak, equity)
        accepted.append(i)
    return selected.loc[accepted]


def summarize(selected):
    net = selected.net.to_numpy()
    equity = 1000+np.r_[0,net.cumsum()]
    peaks = np.maximum.accumulate(equity)
    losses = -net[net<0].sum()
    return dict(count=len(net),long=int((selected.side==1).sum()),net=net.sum(),
                fees=selected.fees.sum(),pf=net[net>0].sum()/losses if losses else None,
                dd_pct=((peaks-equity)/peaks).max()*100,
                without_five=net.sum()-np.sort(net)[-5:].sum(),
                by_year=selected.groupby(selected.time.dt.year).net.sum().to_dict(),
                trades=json.loads(selected.to_json(orient='records',date_format='iso',double_precision=14)))


def run(folder, holdout=False):
    (x,base,stress), hashes = panel(folder,'2026-11' if holdout else '2025-12')
    train = stress.time<SPLIT
    test = stress.time>=(pd.Timestamp('2026-01-01',tz='UTC') if holdout else SPLIT)
    model = HistGradientBoostingRegressor(max_iter=90,max_leaf_nodes=15,min_samples_leaf=250,
                                          early_stopping=False,random_state=7)
    model.fit(x[train],stress.loc[train,'bps'])
    score = model.predict(x[test])
    path = x.loc[test,'efficiency']
    rule = np.where(x.loc[test,'trend']>0,path,-2*x.loc[test,'location'])
    out = {'training_rows':int(train.sum()),'slots':stress.loc[test,'time'].nunique(),
           'hashes':hashes, 'monthly_vm_usd':8, 'months':11 if holdout else 24}
    for policy,values in [('model',score),('rule',rule)]:
        scored = stress.loc[test,['time']].assign(score=values)
        winners = scored.loc[scored.groupby('time').score.idxmax()]
        chosen = winners.loc[winners.score>0]
        out[policy] = {'wait':len(winners)-len(chosen)}
        for label,frame in [('base',base),('stress',stress)]:
            trades = frame.loc[chosen.index].copy()
            trades['score'] = chosen.score
            valid = trades.loc[trades.valid].copy()
            # The uncapped series is a per-signal diagnostic only.
            out[policy][label+'_diagnostic'] = dict(count=len(valid), net=valid.net.sum(),
                                                    fees=valid.fees.sum())
            out[policy][label] = summarize(bounded_account(valid))
    return out


if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('folder',type=Path)
    parser.add_argument('output',type=Path)
    parser.add_argument('--holdout',action='store_true')
    args = parser.parse_args()
    args.output.write_bytes(gzip.compress(json.dumps(run(args.folder,args.holdout),allow_nan=False).encode(),mtime=0))
