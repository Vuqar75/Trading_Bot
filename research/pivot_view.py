"""Generate a self-contained HTML replay from the frozen ML trade list."""
import gzip
import json
import sys
from pathlib import Path

import pandas as pd

from research.pivot_plans import scan, candles, load


def build(bars, out):
    here=Path(__file__).parent
    r=json.loads(gzip.decompress((here/'pivot_plans.json.gz').read_bytes()))
    plans={p['index']:p for p in r['plans']}
    alt=json.loads(gzip.decompress((here/'pivot_choice.json.gz').read_bytes()))
    selected=r['ml1']['ledger']+alt['ml1']['ledger']
    stress={t['index']:t['net'] for t in r['ml2']['ledger']}
    alt_stress={t['index']:t['net'] for t in alt['ml2']['ledger']}
    shapes={}
    frames={}
    for a,v in enumerate(bars):
        for w in (5,15):
            frames[a,w]=candles(v,w)
            for d in (1,-1):
                for p in scan(v,a,w,d):
                    shapes[a,w,d,p['t']]=p
    rows=[]
    for t in selected:
        i=t['index']
        p=t if 'mode' in t else plans[i]
        w=p['bar']
        s=int((pd.Timestamp(p['utc'])-pd.Timestamp('2023-01-01',tz='UTC')).total_seconds()/60)
        pat=shapes[t['asset'],w,t['side'],s]
        start=pat['first']//w-6
        end=t['end']//w
        history=frames[t['asset'],w][start:end].tolist()
        if t['end']%w:
            tail=bars[t['asset']][end*w:t['end']]
            history.append([tail[0,0],tail[:,1].max(),tail[:,2].min(),tail[-1,3]])
        rows.append({**p,**t,'mode':t.get('mode','original'),'stress':(alt_stress if 'mode' in t else stress)[i],'bars':history,
              'markers':[pat['first']//w-start,pat['second']//w-start,s//w-start-1,t['fill']//w-start]})
    page=(here/'pivot_view.template.html').read_text()
    out.write_text(page.replace('/*DATA*/',json.dumps(rows,separators=(',',':'))),encoding='utf-8')


if __name__=='__main__':
    grid,bars,hashes=load(Path(sys.argv[1]))
    assert hashes==json.load(gzip.open(Path(__file__).with_name('v2_shock_full.json.gz')))['hashes']
    build(bars,Path(sys.argv[2]))
