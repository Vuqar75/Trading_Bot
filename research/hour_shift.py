"""Retrospective time-placebo study; earlier hours cannot be traded on the signal."""
import json
import sys
from pathlib import Path

from research.hour_peers import EXCLUDE, ROOT, archives, fill, panel, summary


def triples(grid,markets,signals):
    rows = []
    for k,(_,sym,d) in sorted(signals.items()):
        if k<4 or k+7>=len(grid) or grid[k-4].year!=grid[k+7].year:
            continue
        row = dict(k=int(k),signal=grid[k].isoformat(),year=int(grid[k].year),symbol=sym,side=int(d))
        for name,cost in [('base',1),('stress',2)]:
            values = []
            for offset in (-4,0,4):
                r = fill(markets[sym],sym,k+offset,d,cost,1000)
                values.append(r['net'] if r else 0.)
            before,chosen,after = values
            row[name] = dict(chosen=chosen,before=before,after=after,adjacent=(before+after)/2)
        rows.append(row)
    return rows


def run(data):
    source = json.loads((ROOT/'hour_peers.json').read_text())
    targets = {r['signal']:r for r in source['trades']}
    rows = []
    def audit(year,grid,others,signals,*unused):
        rows.extend(triples(grid,others,signals))
    panel(data,callback=audit)
    selected = [r for r in rows if r['signal'] in targets]
    for r in selected:
        original = targets[r['signal']]
        assert (r['symbol'],r['side'])==(original['symbol'],original['side'])
        for c in ('base','stress'):
            assert abs(r[c]['chosen']-original[c]['chosen'])<1e-8
    out = dict(excluded=758-len(rows),trades=selected)
    for key,subset in [('all',rows),('selected',selected),
                       ('without_two',[r for r in selected if r['signal'] not in EXCLUDE])]:
        out[key] = {}
        for year in [2024,2025,None]:
            sample = [r for r in subset if not year or r['year']==year]
            out[key][str(year or 'both')] = {c:dict(
                **summary(sample,'adjacent',c),
                before=sum(r[c]['before'] for r in sample),
                after=sum(r[c]['after'] for r in sample)) for c in ['base','stress']}
    return out


if __name__=='__main__':
    print(json.dumps(run(archives(Path(sys.argv[1]))),indent=2,allow_nan=False))
