"""Matched same-hour alternatives. Descriptive sums, not portfolio returns."""
import json
from pathlib import Path
import sys

import numpy as np

from research.outside_eth import archives, fill, panel

ROOT = Path(__file__).parent
EXCLUDE = {'2024-10-15T14:00:00+00:00','2025-12-17T15:00:00+00:00'}


def episodes(rows):
    group = -1
    previous = None
    for row in rows:
        if previous is None or row['year'] != previous['year'] or row['k']-previous['k']>96:
            group += 1
        yield group
        previous = row


def summary(rows,peer,scenario):
    indices = np.array(list(episodes(rows)),dtype=int)
    valid = np.array([r[scenario][peer] is not None for r in rows],dtype=bool)
    if not valid.any():
        return {'n':0}
    values = np.array([[r[scenario]['chosen'],r[scenario][peer]] for r in rows
                       if r[scenario][peer] is not None])
    delta = values[:,0]-values[:,1]
    _,group = np.unique(indices[valid],return_inverse=True)
    counts = np.bincount(group)
    sums = np.bincount(group,weights=delta)
    rng = np.random.default_rng(7)
    draw = rng.integers(len(counts),size=(10000,len(counts)))
    boot = sums[draw].sum(axis=1)/counts[draw].sum(axis=1)
    return dict(n=len(delta),episodes=len(counts),chosen=float(values[:,0].sum()),
                peer=float(values[:,1].sum()),difference=float(delta.sum()),
                mean=float(delta.mean()),wins=int((delta>0).sum()),
                interval=np.quantile(boot,[.025,.975]).tolist())


def evaluate(grid,markets,signals,designs):
    eligible = {s:set(t.tolist()) for s,(t,_) in designs.items()}
    rows = []
    for k,(_,s,d) in sorted(signals.items()):
        assert k in eligible[s]
        others = [symbol for symbol in markets if symbol!=s]
        assert len(others)==12
        same = [symbol for symbol in others if k in eligible[symbol]]
        row = dict(signal=grid[k].isoformat(),k=int(k),year=int(grid[k].year),
                   symbol=s,side=int(d),also_active=len(same))
        for name,cost in [('base',1),('stress',2)]:
            pay = {}
            skipped = []
            for sym,v in markets.items():
                trade = fill(v,sym,k,d,cost,1000)
                if trade is None:
                    skipped.append(sym)
                pay[sym] = trade['net'] if trade else 0.
            row[name] = dict(chosen=pay[s],all_peers=sum(pay[a] for a in others)/len(others),
                             active_peers=sum(pay[a] for a in same)/len(same) if same else None,
                             skipped=skipped)
        rows.append(row)
    return rows


def run(data):
    saved = json.loads((ROOT/'market_match.json').read_text())['trades']
    control = json.loads((ROOT/'outside_limit.json').read_text())
    rows = []
    def audit(year,grid,others,signals,t,x,eth,designs):
        current = evaluate(grid,others,signals,designs)
        for name in ['base','stress']:
            expected = control[str(year)][name]['market']
            assert abs(sum(r[name]['chosen'] for r in current)-expected)<1e-7
        rows.extend(current)
    panel(data,callback=audit)
    by_time = {r['signal']:r for r in rows}
    assert len(rows)==len(by_time)==758
    selected = []
    for original in saved:
        r = by_time[original['signal']]
        assert (r['symbol'],r['side'])==(original['symbol'],original['side'])
        assert all(abs(r[c]['chosen']-original[c])<1e-9 for c in ['base','stress'])
        selected.append(r)
    selected.sort(key=lambda r:r['k'])
    filtered = [r for r in selected if r['signal'] not in EXCLUDE]
    assert len(selected)==12 and len(filtered)==10
    out = dict(trades=selected,skips={c:sum(len(r[c]['skipped']) for r in rows)
                                     for c in ['base','stress']})
    for name,subset in [('all',rows),('selected',selected),('without_two',filtered)]:
        out[name] = {}
        for year in [2024,2025,None]:
            sample = [r for r in subset if year is None or r['year']==year]
            out[name][str(year or 'both')] = {
                peer:{cost:summary(sample,peer,cost) for cost in ['base','stress']}
                for peer in ['all_peers','active_peers']}
    return out


if __name__=='__main__':
    print(json.dumps(run(archives(Path(sys.argv[1]))),indent=2,allow_nan=False))
