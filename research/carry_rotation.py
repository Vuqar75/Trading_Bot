"""python -m research.carry_rotation ETH_DIR BTC_DIR"""
import json
import sys
from datetime import datetime, timezone
from pathlib import Path

import numpy as np

from research.hedged_funding import D, H, fill, panel

SIZES = {'BTC': (D('.001'), D('.10')), 'ETH': (D('.020'), D('.01'))}


def start(y, m):
    return int(datetime(y + (m == 13), 1 if m == 13 else m, 1,
                        tzinfo=timezone.utc).timestamp()) * 1000


def features(data, t, symbol):
    rates = [float(data['fundingRate'][h])*10000 for h in range(t-28*24*H, t, 8*H)]
    try:
        p = [float(data['spot'][h]) for h in range(t-169*H, t, H)]
        basis = float(data['klines'][t-H])/p[-1]-1
    except KeyError:
        return None
    return [sum(rates[-21:]), sum(rates), np.mean(np.array(rates)<0),
            p[-1]/p[0]-1, np.linalg.norm(np.diff(np.log(p))), basis, int(symbol=='ETH')]


def ridge(samples, x):
    X, y = map(np.asarray, zip(*samples))
    scale = X.std(axis=0)
    scale[scale == 0] = 1
    z = (X-X.mean(axis=0))/scale
    beta = np.linalg.solve(z.T@z + 10*np.eye(z.shape[1]), z.T@(y-y.mean()))
    return float(y.mean() + ((x-X.mean(axis=0))/scale)@beta)


def forecasts(data):
    samples, out = [], {}
    for y in range(2021, 2026):
        for m in range(1 + (y == 2021), 13):
            t = start(y, m)
            month, batch = {}, []
            for s, d in data.items():
                x = features(d, t, s)
                if x is None:
                    continue
                target = float(sum(d['fundingRate'][h] for h in
                                   range(t+8*H, start(y,m+1), 8*H))*10000)
                if y >= 2023:
                    month[s] = dict(ml=ridge(samples,x), lag=x[1], actual=target,
                                    train=len(samples))
                batch.append((x,target))
            samples.extend(batch)
            if y >= 2023:
                out[t] = month
    return out


def allowed(s, spot, perp):
    q = SIZES[s][0]
    return 10 <= spot*q <= 100 and 20 <= perp*q <= 100


def choose(data, predictions, t, model, active):
    scores = {}
    for s, record in predictions.items():
        d = data[s]
        if allowed(s,d['spot'][t-H],d['klines'][t-H]):
            scores[s] = record[model] - (0 if active == s else 38)
    return max(scores, key=scores.get) if scores and max(scores.values())>0 else None


def account(data, predictions, y, model, multiple):
    impact, fs, fp = [multiple*D(x) for x in ('.0002', '.001', '.0005')]
    cash = peak = dd = payments = D(0)
    active = None
    ledger, gaps, decisions, monthly = [], [], [], []
    margin = D(500)
    for m in range(1,13):
        t, end = start(y,m), start(y,m+1)
        wanted = choose(data,predictions[t],t,model,active)
        decisions.append(wanted)
        monthly.append(D(0))
        change = wanted != active
        for h in range(t,end,H):
            if h == t+2*H and change and wanted and not active:
                d = data[wanted]
                q, tick = SIZES[wanted]
                a = fill(d['spot'][h],True,impact)
                b = fill(d['klines'][h],False,impact,tick)
                if not allowed(wanted,a,b):
                    decisions[-1] = 'BLOCKED'
                    continue
                entry, active, payments = h, wanted, D(0)
            if active is None:
                continue
            mark, high = d['markPriceKlines'][h]
            credit = q*mark*d['fundingRate'].get(h,0)
            margin = min(margin, 500+cash-q*b*fp+payments+min(credit,0)+q*(b-high))
            payments += credit
            monthly[-1] += credit
            if h not in d['spot'] or h not in d['klines']:
                gaps.append(h)
                assert h != t+H and h != end-H
                continue
            ax = fill(d['spot'][h],False,impact)
            bx = fill(d['klines'][h],True,impact,tick)
            fees = q*((a+ax)*fs+(b+bx)*fp)
            gross = q*(ax-a+b-bx)
            net = gross+payments-fees
            equity = cash+net
            peak = max(peak,equity)
            dd = max(dd,(peak-equity)/(1000+peak))
            stop = net <= D('-2.50')
            if stop or (change and h == t+H) or (m == 12 and h == end-H):
                ledger.append(dict(asset=active,entry=entry,exit=h,net=net,fees=fees,
                                   funding=payments,gross=gross,stop=stop))
                cash = equity
                active = None
                if stop:
                    change = False
    assert active is None and sum(monthly)==sum(r['funding'] for r in ledger)
    return dict(decisions=decisions,net=cash,dd_pct=round(dd*100,6),gaps=gaps,
                min_margin=margin,ex_best=cash-max(monthly),monthly=monthly,ledger=ledger)


def run(eth, btc):
    data = {}
    for s,root in [('BTC',btc),('ETH',eth)]:
        d = data[s] = {}
        for y in range(2021,2026):
            hashes = {}
            _, part = panel(Path(root),y,hashes,s+'USDT')
            name = ('hedged_'+s.lower()+'_2021' if y==2021 else
                    'hedged_btc' if s=='BTC' else 'hedged_funding')
            expected = json.loads(Path(__file__).with_name(name+'.json').read_text())['sha256']
            assert hashes.items() <= expected.items()
            for kind,rows in part.items():
                d.setdefault(kind,{}).update(rows)
    preds = forecasts(data)
    return dict(predictions=preds, results={
        model:{y:[account(data,preds,y,model,m) for m in (1,2)] for y in range(2023,2026)}
        for model in ['ml','lag']})


if __name__ == '__main__':
    print(json.dumps(run(*sys.argv[1:]),indent=2,default=str))
