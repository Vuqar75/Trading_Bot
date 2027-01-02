"""Offline ETH_TOUCH_PROTOCOL.md. Input directory contains eight Binance Vision ZIPs."""
import hashlib
import json
import sys
from pathlib import Path

import numpy as np
import pandas as pd
from sklearn.linear_model import Ridge
from sklearn.pipeline import make_pipeline
from sklearn.preprocessing import StandardScaler

DATES = ('2023-07-01', '2023-09-01', '2023-10-01', '2024-01-01')
BASE = ['momentum', 'spread', 'flow', 'volume']
FULL = BASE + ['imb', 'delta', 'attack']
SIZE = .02


def second_quotes(chunks, start):
    frames = []
    for x in chunks:
        x.columns = ['id', 'bid', 'bq', 'ask', 'aq', 'transaction', 'event']
        x['ms'] = np.maximum(x.transaction, x.event) - start
        x['sec'] = x.ms // 1000
        frames.append(x.sort_values(['ms', 'id']).drop_duplicates('sec', keep='last'))
    q = pd.concat(frames).sort_values(['ms', 'id']).drop_duplicates('sec', keep='last')
    q = q.set_index('sec')
    return q[(q.ask > q.bid) & (q.bid > 0) & (q.bq > 0) & (q.aq > 0)]


def flow_seconds(x, start):
    x = x.sort_values('agg_trade_id')
    sec = ((x.transact_time - start) // 1000).to_numpy()
    assert np.all(np.diff(sec) >= 0) and sec.min() >= 0 and sec.max() < 86400
    assert x.is_buyer_maker.dtype == bool and (x.quantity > 0).all()
    total = np.bincount(sec, x.quantity, minlength=86400)
    signed = np.bincount(sec, x.quantity * np.where(x.is_buyer_maker, -1, 1), minlength=86400)
    bad = np.zeros(86400)
    gaps = np.flatnonzero(np.diff(x.agg_trade_id) != 1)
    for i in gaps:
        bad[sec[i]:sec[i+1]+1] = 1
    return pd.DataFrame(dict(total=total, signed=signed, bad=bad)).rolling(5).sum(), len(gaps)


def make_day(q, flows):
    t = np.arange(30, 86400, 30)

    def snapshot(offset):
        return q.reindex(t + offset - 1).set_axis(t)

    now, old = snapshot(0), snapshot(-5)
    f = flows.reindex(t - 1).set_axis(t)
    flow = (f.signed / f.total).where(f.total > 0, 0)
    imb = (now.bq - now.aq) / (now.bq + now.aq)
    ratio = (now.aq / old.aq).where(flow > 0, now.bq / old.bq)
    d = pd.DataFrame(dict(
        momentum=1e4*((now.ask+now.bid)/(old.ask+old.bid)-1),
        spread=2e4*(now.ask-now.bid)/(now.ask+now.bid),
        flow=flow, volume=np.log1p(f.total), imb=imb,
        delta=imb-(old.bq-old.aq)/(old.bq+old.aq),
        attack=-np.sign(flow)*np.log(ratio)))
    d = d[f.bad == 0].dropna()
    for name, offset in [('entry', 1), ('exit', 11)]:
        b = snapshot(offset)
        d = d.join(b[['ask', 'bid', 'aq', 'bq', 'ms']].add_prefix(name+'_'))
    d['target'] = 1e4*((d.exit_ask+d.exit_bid)/(d.entry_ask+d.entry_bid)-1)
    return d


def pnl(d, side, stress):
    buy = side > 0
    entry = d.entry_ask.where(buy, d.entry_bid)
    end = d.exit_bid.where(buy, d.exit_ask)
    filled = (side != 0) & (d.entry_aq.where(buy, d.entry_bq) >= SIZE)
    closed = filled & (d.exit_bq.where(buy, d.exit_aq) >= SIZE)
    a = entry + side*stress*(.01 + .0001*entry)
    b = end - side*stress*(.01 + .0001*end)
    net = SIZE*(side*(b-a) - .0005*stress*(a+b))
    return net.where(closed), filled


def forecast(train, test, cols):
    fit = train.dropna(subset=['target'])
    model = make_pipeline(StandardScaler(), Ridge(alpha=10))
    model.fit(fit[cols], fit.target)
    return model.predict(test[cols])


def evaluate(d):
    out = dict(rows=len(d), priced=int(d.target.count()))
    signals = {'flow': np.sign(d.flow).where(d.flow.abs() > .6, 0)}
    for name in ['base', 'full']:
        pred = d[name]
        out[name+'_mae'] = float((pred-d.target).abs().mean())
        signals[name] = np.sign(pred).where(pred.abs() > 24+d.spread, 0)
    for stress in [1, 2]:
        best = pd.concat([pnl(d, pd.Series(s, index=d.index), stress)[0]
                          for s in [-1, 1]], axis=1).max(axis=1).dropna()
        out['oracle'+str(stress)] = dict(positive=int((best > 0).sum()),
                                        priced=len(best), top40=float(best.nlargest(40).sum()))
        for name, side in signals.items():
            net, filled = pnl(d, side, stress)
            equity = np.r_[0, net.fillna(0).cumsum()]
            out[name+str(stress)] = dict(signals=int((side != 0).sum()),
                filled=int(filled.sum()), unknown=int(filled.sum()-net.count()),
                long=int((filled & (side > 0)).sum()), short=int((filled & (side < 0)).sum()),
                net=float(net.sum()), without_best=float(net.sum()-net.max()) if net.count() else 0,
                dd_pct=float((np.maximum.accumulate(equity)-equity).max()/10))
    return out


def run(folder):
    info, days = {}, []
    for date in DATES:
        start = pd.Timestamp(date, tz='UTC').value // 10**6
        book, tape = [folder/f'ETHUSDT-{kind}-{date}.zip' for kind in ('bookTicker','aggTrades')]
        hashes = {p.name: hashlib.sha256(p.read_bytes()).hexdigest() for p in (book, tape)}
        for path in (book, tape):
            if hashes[path.name] != Path(str(path)+'.sum').read_text().split()[0]:
                raise ValueError(f'Checksum mismatch {path.name}')
        q = second_quotes(pd.read_csv(book, chunksize=250000), start)
        f, gaps = flow_seconds(pd.read_csv(tape), start)
        d = make_day(q, f)
        d['date'] = date
        days.append(d)
        info[date] = dict(features=len(d), targets=int(d.target.count()), gaps=gaps,
                          sha256=hashes)
    train, test = pd.concat(days[:2]), pd.concat(days[2:])
    for name, cols in [('base', BASE), ('full', FULL)]:
        test[name] = forecast(train, test, cols)
    results = {date:evaluate(rows) for date, rows in test.groupby('date')}
    results['combined'] = evaluate(test)
    path = Path(__file__).parent
    (path/'eth_touch.json').write_text(json.dumps(dict(data=info, results=results),
                                                   indent=2, allow_nan=False)+'\n')
    test.to_csv(path/'eth_touch.csv.gz', index_label='t', float_format='%.10g',
                compression={'method':'gzip','mtime':0})


if __name__ == '__main__':
    run(Path(sys.argv[1]))
