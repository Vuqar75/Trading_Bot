"""Offline ETH divergence at a four-hour range boundary."""
import hashlib
import json
from pathlib import Path
import sys

import numpy as np
from sklearn.ensemble import HistGradientBoostingRegressor

from research.move_gate import account
from research.v2_shock_full import load


def signals(bars, t):
    def ranges(v):
        blocks = v[:len(v)//15*15].reshape(-1, 15, 5)
        i = t//15-1
        hist = i[:,None]-np.arange(1,17)
        h = blocks[:,:,1].max(axis=1)
        l = blocks[:,:,2].min(axis=1)
        return h[hist].max(axis=1), l[hist].min(axis=1), h[i], l[i], v[t-1,3]

    btc, eth = bars
    bh, bl, btop, bbot, bc = ranges(btc)
    h, l, top, bot, c = ranges(eth)
    up = (bot < l) & (top <= h) & (bbot > bl)
    down = (top > h) & (bot >= l) & (btop < bh)
    keep = (up | down) & (c > l) & (c < h)
    d = np.where(up, 1, -1)
    stop = np.where(up, np.floor(bot*99.9), np.ceil(top*100.1)).astype(int)
    target = np.rint((h+l)*50).astype(int)
    x = [d, d*(c-stop/100)/c, d*(target/100-c)/c, (top-bot)/c,
         (h-l)/c, (bh-bl)/bc, np.where(up,(bbot-bl)/bc,(bh-btop)/bc)]
    for v in bars:
        for w in (15,60,240):
            x.append(d*(v[t-1,3]/v[t-1-w,3]-1))
    return t[keep], d[keep], stop[keep], target[keep], np.column_stack(x)[keep]


def trade(v, t, d, equity, cost, stop, target):
    def fill(raw, side):
        return (int(raw)*(10000+side*2*cost)+(9999 if side>0 else 0))//10000
    raw = round(v[t+1,0]*100)
    entry = fill(raw, d)
    if not (0 < d*(entry-stop) <= .02*entry and d*(target-entry)>0):
        return None
    fee = cost*.0005
    risk = d*(entry-fill(stop,-d))+fee*(entry+fill(stop,-d))
    lots = int(min(100*100000/entry, min(equity,1000)*.0025*100000/risk))
    if lots*entry < 2000000:
        return None
    scale = lots/100000
    low = funding = 0.
    for j in range(t+1,t+61):
        if j>t+1:
            funding -= d*v[j,4]*100*scale
        o,h,l = (round(a*100) for a in v[j,:3])
        if d*(o-stop)<=0:
            price, reason = o, 'SL'
            break
        if d*(o-target)>=0:
            price, reason = target, 'TP'
            break
        if j==t+60:
            price, reason = o, 'TIME'
            break
        bad, good = (l,h) if d==1 else (h,l)
        if d*(bad-stop)<=0:
            price, reason = stop, 'SL'
            break
        low = min(low,(d*(bad-entry)-fee*entry)*scale+funding)
        if d*(good-target)>=0:
            price, reason = target, 'TP'
            break
    out = fill(price,-d)
    gross = d*(price-raw)*scale
    fees = (entry+out)*fee*scale
    impact = d*(entry-raw+price-out)*scale
    net = gross-fees-impact+funding
    assert abs(net-(d*(out-entry)*scale-fees+funding))<1e-9
    return dict(net=net, gross=gross, fees=fees, impact=impact, funding=funding,
                low=min(low,net), side=int(d), reason=reason, end=int(j),
                bp=net/(entry*scale)*10000)


def simulate(grid,v,t,d,levels,cost):
    free = 0
    def execute(v,k,side,equity,factor):
        nonlocal free
        if k<free:
            return None
        r = trade(v,k,side,equity,factor,*levels[k])
        if r:
            free = r['end']
        return r
    a = account(grid,v,t,d,cost,execute)
    rows = a.pop('ledger')
    a['long_n'] = sum(r['side']==1 for r in rows)
    a['short_n'] = len(rows)-a['long_n']
    a['exits'] = {k:sum(r['reason']==k for r in rows) for k in ('SL','TP','TIME')}
    return a


def run(root):
    grid, bars, hashes = load(root)
    v = bars[1]
    t,d,sl,tp,x = signals(bars,np.arange(255,len(grid)-60,15))
    levels = dict(zip(t,zip(sl.tolist(),tp.tolist())))
    split = grid.get_loc('2025-01-01 00:00:00')
    train = np.flatnonzero(t+60<split)
    test = t>=split
    data = []
    for i in train:
        r = trade(v,int(t[i]),int(d[i]),1000,2,*levels[t[i]])
        if r:
            data.append((i,r['bp']))
    idx,y = zip(*data)
    model = HistGradientBoostingRegressor(max_iter=60,max_leaf_nodes=7,
        min_samples_leaf=40,early_stopping=False,random_state=7)
    model.fit(x[list(idx)],y)
    pred = model.predict(x[test])
    result = dict(train=len(y), candidates=int(test.sum()), selected=int(sum(pred>0)),
                  archives=hashlib.sha256(json.dumps(hashes,sort_keys=True).encode()).hexdigest())
    for name,mask in [('all',np.ones(len(pred),bool)),('ml',pred>0)]:
        result[name] = [simulate(grid,v,t[test][mask],d[test][mask],levels,c) for c in (1,2)]
    return result


if __name__=='__main__':
    print(json.dumps(run(Path(sys.argv[1])),indent=2,allow_nan=False))
