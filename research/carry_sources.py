"""Fetch only the public inputs named by a saved run. Never overwrite changed files."""
import hashlib
import json
from pathlib import Path
import sys
from urllib.request import urlopen


def source(name):
    if name.endswith('.html'):
        return 'https://www.federalreserve.gov/newsevents/pressreleases/monetary'+name[:-5]+'a.htm'
    kind, _, fn = name.rpartition('/')
    sym, interval = fn.split('-')[:2]
    if kind == 'spot':
        route = f'spot/monthly/klines/{sym}/1h'
    elif kind == 'fundingRate':
        route = 'futures/um/monthly/fundingRate/'+sym
    elif not kind:
        route = f'futures/um/daily/markPriceKlines/{sym}/1h'
    else:
        route = f'futures/um/monthly/{kind}/{sym}/{interval}'
    return 'https://data.binance.vision/data/'+route+'/'+fn


def collect(manifest, root):
    for name, sha in json.loads(manifest.read_text())['sha256'].items():
        path = root/name
        if not path.resolve().is_relative_to(root.resolve()):
            raise ValueError(name)
        if path.exists():
            content = path.read_bytes()
        else:
            with urlopen(source(name), timeout=45) as response:
                content = response.read()
        if hashlib.sha256(content).hexdigest() != sha:
            raise ValueError('Source changed: '+name)
        if not path.exists():
            path.parent.mkdir(parents=True, exist_ok=True)
            with path.open('xb') as out:
                out.write(content)


if __name__ == '__main__':
    collect(*map(Path,sys.argv[1:]))
