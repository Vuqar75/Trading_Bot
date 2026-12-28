"""15m-only reference accounts for comparison with shape_transfer."""
import gzip
import json
from pathlib import Path
import sys

import numpy as np

from research.shape_transfer import START, RULES, ROOT, scan, score, stamp, candles, account
from research.v2_shock_full import load


def run(bars):
    models=json.loads((ROOT/'shape_models.json').read_text())
    frozen=json.load(gzip.open(ROOT/'shape_library.json.gz'))['classic']['decisions']
    reference={(p['symbol'],p['minute'],p['kind'],p['side']):p for p in frozen if p['bar']==15}
    plans=[]
    original={}
    average={}
    for asset,symbol in enumerate(('BTCUSDT','ETHUSDT')):
        coarse=candles(bars[asset],15)
        for d in [1,-1]:
            for p in scan(coarse,asset,15,d,tick=RULES[symbol][0],aggregated=True):
                year=stamp(p['t']).year
                if year<2024 or p['kind']=='learned' or stamp(p['horizon']).year!=year:
                    continue
                saved=reference.pop((symbol,p['t'],p['kind'],d))
                values=[score(models[str(year-1)],dict(p,asset=j)) for j in (0,1)]
                np.testing.assert_allclose(values[asset],[saved['probability'],saved['forecast_bp']],rtol=0,atol=1e-10)
                original[len(plans)]=values[asset]
                average[len(plans)]=tuple(np.mean(values,axis=0))
                plans.append(p)
    assert not reference
    result=dict(plans=len(plans))
    for key,values in [('original',original),('average',average)]:
        result[key]={str(m):account(plans,bars,values,True,m) for m in (1,2)}
    return result


if __name__=='__main__':
    grid,bars,hashes=load(Path(sys.argv[1]))
    with gzip.open(ROOT/'v2_shock_full.json.gz') as archive:
        assert hashes==json.load(archive)['hashes']
    Path(sys.argv[2]).write_text(json.dumps(run(bars),indent=2,allow_nan=False))
