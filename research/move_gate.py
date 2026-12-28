"""Offline ETH hourly magnitude vs. direction attribution. No order transport."""
import gzip
import json
import sys
from pathlib import Path

import numpy as np
import pandas as pd
from sklearn.ensemble import HistGradientBoostingClassifier
from sklearn.metrics import roc_auc_score

from research.v2_shock_full import load


def features(bars, slots):
    data = {}
    for asset, v in zip(('btc', 'eth'), bars):
        c = v[:, 3]
        for w in (5, 15, 60, 240, 1440):
            data[f'{asset}_r{w}'] = c[slots-1]/c[slots-1-w] - 1
        ret = np.diff(np.log(c), prepend=np.log(c[0]))
        for w in (60, 240, 1440):
            top = pd.Series(v[:, 1]).rolling(w).max().to_numpy()[slots-1]
            low = pd.Series(v[:, 2]).rolling(w).min().to_numpy()[slots-1]
            data[f'{asset}_width{w}'] = top/low - 1
            data[f'{asset}_loc{w}'] = (c[slots-1]-low)/np.maximum(top-low, 1e-9)
            data[f'{asset}_vol{w}'] = np.sqrt(pd.Series(ret**2).rolling(w).sum().to_numpy()[slots-1])
    data['relative'] = data['eth_r60'] - data['btc_r60']
    data['hour'] = (slots//60) % 24
    return pd.DataFrame(data)


def model():
    return HistGradientBoostingClassifier(max_iter=60, max_leaf_nodes=7,
        min_samples_leaf=100, early_stopping=False, random_state=7)


def forecast(x, years, moves):
    # Drop last hour of each year when its label ends in the next year.
    train = (years == 2023) & (np.roll(years, -1) == 2023)
    big = np.abs(moves) >= .006
    magnitude = model().fit(x[train], big[train]).predict_proba(x)[:, 1]
    subset = train & big
    prob = model().fit(x[subset], moves[subset] > 0).predict_proba(x)[:, 1]
    threshold = np.quantile(magnitude[years == 2024], .90)
    side = np.where(prob >= .6, 1, np.where(prob <= .4, -1, 0))
    return magnitude, prob, threshold, side


def trade(v, t, d, equity, factor, trigger=None):
    end = t+60
    k, raw = trigger if trigger else (t+1, int(round(v[t+1, 0]*100)))
    def fill(p, side):
        return (int(p)*(10000+side*2*factor)+(9999 if side > 0 else 0))//10000
    entry = fill(raw, d)
    stop = raw - d*((raw*60+9999)//10000)
    fee = .0005*factor
    risk = d*(entry-fill(stop,-d))+fee*(entry+fill(stop,-d))
    lots = int(min(100*100000/entry, min(1000,equity)*.0025*100000/risk))
    if lots*entry < 2000000:
        return None
    assert lots*entry <= 10000000 and lots*risk/100000 <= equity*.0025+1e-9
    scale = lots/100000
    funding = low = 0.
    for j in range(k, end+1):
        if j > k:
            funding -= d*v[j,4]*100*scale
        opening = int(round(v[j,0]*100))
        if d*(opening-stop) <= 0 or j == end:
            price = opening
            reason = 'SL' if d*(opening-stop) <= 0 else 'TIME'
            break
        adverse = int(round(v[j,2 if d == 1 else 1]*100))
        if d*(adverse-stop) <= 0:
            price, reason = stop, 'SL'
            break
        low = min(low, (d*(adverse-entry)-fee*entry)*scale + funding)
    out = fill(price,-d)
    gross = d*(price-raw)*scale
    fees = (entry+out)*fee*scale
    impact = d*(entry-raw+price-out)*scale
    net = gross - fees - impact + funding
    assert abs(net-(d*(out-entry)*scale-fees+funding)) < 1e-8
    return dict(side=int(d), qty=lots/1000, entry=entry/100, exit=out/100,
        gross=gross, fees=fees, impact=impact, funding=funding, net=net,
        low=min(low,net), reason=reason, duration=int(j-k))


def account(grid, v, slots, sides, cost, execute=trade):
    equity = peak = 1000.
    dd = 0.
    day = None
    ledger = []
    for t, d in zip(slots, sides):
        if dd >= 5:
            break
        if grid[t].date() != day:
            day, opening = grid[t].date(), equity
        if equity <= .99*opening:
            continue
        r = execute(v, int(t), int(d), equity, cost)
        if r is None:
            continue
        dd = max(dd, 100*(peak-equity-r['low'])/peak)
        equity += r['net']
        peak = max(peak, equity)
        ledger.append(dict(signal=grid[t].isoformat(), **r))
    z = np.array([r['net'] for r in ledger])
    losses = -z[z<0].sum()
    assert abs(equity-1000-z.sum()) < 1e-7
    return dict(n=len(z), dd=dd, pf=z[z>0].sum()/losses if losses else None,
        without5=z.sum()-np.sort(z[z>0])[-5:].sum(),
        long=sum(r['net'] for r in ledger if r['side']==1),
        short=sum(r['net'] for r in ledger if r['side']==-1),
        **{key:sum(r[key] for r in ledger) for key in ['gross','fees','impact','funding','net']},
        ledger=ledger)


def run(grid, bars, out):
    slots = np.arange(1500, len(grid)-60, 60)
    x = features(bars,slots)
    eth = bars[1]
    moves = eth[slots+60,0]/eth[slots+1,0]-1
    years = grid[slots].year.to_numpy()
    mag, prob, threshold, side = forecast(x, years, moves)
    test = years == 2025
    big = np.abs(moves) >= .006
    active = test & (mag >= threshold)
    take = active & (side != 0)
    def describe(mask):
        return dict(n=int(mask.sum()),large=int(big[mask].sum()),
                    rate=big[mask].mean() if mask.any() else None,
                    mean_abs_bp=np.abs(moves[mask]).mean()*10000 if mask.any() else None)
    res = dict(threshold=threshold, all=describe(test), active=describe(active), chosen=describe(take),
        long=describe(take & (side==1)), short=describe(take & (side==-1)),
        magnitude_auc=roc_auc_score(big[test],mag[test]),
        sign_auc=roc_auc_score(moves[test & big]>0,prob[test & big]),
        correct_large=int(((side*moves>0)&take&big).sum()))
    for name, direction in [('model',1), ('inverse',-1)]:
        for factor in (1,2):
            res[name+str(factor)] = account(grid, eth, slots[take], direction*side[take],factor)
    res['signals'] = [[grid[t].isoformat(),float(a),float(b),int(d),float(y)]
                      for t,a,b,d,y in zip(slots[active],mag[active],prob[active],side[active],moves[active])]
    out.write_bytes(gzip.compress(json.dumps(res,allow_nan=False).encode(),mtime=0))


if __name__ == '__main__':
    grid,bars,hashes = load(Path(sys.argv[1]))
    with gzip.open(Path(__file__).with_name('v2_shock_full.json.gz')) as archive:
        if hashes != json.load(archive)['hashes']:
            raise ValueError('archive mismatch')
    run(grid,bars,Path(sys.argv[2]))
