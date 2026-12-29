"""Usage: python -m research.fomc_post FED_DIR MINUTE_DIR"""
import json
import hashlib
import sys
import re
from datetime import datetime, timezone
from decimal import Decimal as D
from pathlib import Path
from zoneinfo import ZoneInfo
from research.hedged_funding import rows, fill, Q


def event_time(date, html):
    if 'Federal Reserve issues FOMC statement</title>' not in html:
        return None
    time = datetime.strptime(date, '%Y%m%d').replace(hour=14, tzinfo=ZoneInfo('America/New_York'))
    assert 'For release at 2:00 p.m. '+time.tzname() in html
    return time.astimezone(timezone.utc)


def simulate(bars, side, multiple):
    if not side:
        return dict(reason='WAIT', net=D(0))
    cost = D('.0005')*multiple
    entry = fill(bars[6][0], side == 1, cost)
    assert 20 <= Q*entry <= 100
    stop = entry*(1-side*D('.006'))
    reason, price, offset = 'TIME', bars[29][0], 29
    for i in range(6, 29):
        op, hi, lo, _ = bars[i]
        if (lo <= stop if side == 1 else hi >= stop):
            price = min(stop,op) if side == 1 else max(stop,op)
            reason, offset = 'SL', i
            break
    exit_price = fill(price, side == -1, cost)
    fee = Q*(entry+exit_price)*cost
    return dict(reason=reason, minute=offset, entry=entry, exit=exit_price,
                fee=fee, net=Q*side*(exit_price-entry)-fee)


def run(fed, minute):
    hashes, results = {}, []
    for page in sorted(fed.glob('202[2345]????.html')):
        dt = event_time(page.stem, page.read_text())
        if dt is None:
            continue
        hashes[page.name] = hashlib.sha256(page.read_bytes()).hexdigest()
        t = int(dt.timestamp()*1000)
        bars, moves = {}, []
        for symbol in ('BTCUSDT','ETHUSDT'):
            path = minute/f'{symbol}-1m-{dt:%Y-%m}.zip'
            bars = {}
            for ts, row in rows(path, hashes):
                if t <= ts <= t+29*60000:
                    assert (ts-t)%60000 == 0 and D(row[5]) > 0 and (ts-t)//60000 not in bars
                    bars[(ts-t)//60000] = tuple(map(D,row[1:5]))
            assert len(bars)==30
            moves.append(bars[4][3]-bars[0][0])
        side = (1 if moves[0]>0 else -1) if moves[0]*moves[1]>0 else 0
        results.append(dict(utc=dt.isoformat(), moves=moves, side=side,
                            follow=[simulate(bars,side,m) for m in (1,2)],
                            reverse=[simulate(bars,-side,m) for m in (1,2)]))
    assert len(results)==32
    return dict(events=results, sha256=hashes)


if __name__ == '__main__':
    print(json.dumps(run(*map(Path,sys.argv[1:])), default=str, indent=2))
