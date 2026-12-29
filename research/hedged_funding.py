"""Run with python research/hedged_funding.py /tmp/carry_panel ETHUSDT > result.json."""
import csv
import hashlib
import json
import sys
import zipfile
from datetime import datetime, timezone
from decimal import Decimal as D, ROUND_CEILING, ROUND_FLOOR
from pathlib import Path

Q = D('0.020')
H = 3600000


def fill(price, buy, impact, tick=D(".01")):
    return tick * (price / tick * (1 + impact if buy else 1 - impact)).quantize(
        D('1'), rounding=ROUND_CEILING if buy else ROUND_FLOOR)


def rows(path, hashes):
    hashes[str(path.parent.name + '/' + path.name) if path.name.count('-') == 3
           else path.name] = hashlib.sha256(path.read_bytes()).hexdigest()
    with zipfile.ZipFile(path) as z:
        name, = z.namelist()
        for row in csv.reader(z.read(name).decode().splitlines()):
            if row[0].isdigit():
                ts = int(row[0])
                if ts >= 10**14:
                    ts //= 1000
                yield ts, row


def panel(root, year, hashes, symbol="ETHUSDT"):
    start, end = [int(datetime(y, 1, 1, tzinfo=timezone.utc).timestamp())*1000
                  for y in (year, year+1)]
    hours = range(start, end, H)
    data = {}
    for kind in ('spot', 'klines', 'markPriceKlines', 'fundingRate'):
        by_hour = data[kind] = {}
        files = sorted((root/kind).glob(f'{symbol}-*-{year}-??.zip'))
        assert len(files) == 12
        if kind == 'markPriceKlines':
            files += sorted(root.glob(f'{symbol}-1h-{year}-??-??.zip'))
        for path in files:
            for ts, row in rows(path, hashes):
                h = ts - ts % H
                assert h in hours and h not in by_hour
                if kind == 'fundingRate':
                    assert ts-h < 60000 and int(row[1]) == 8
                    by_hour[h] = D(row[2])
                else:
                    assert ts == h and D(row[2]) >= D(row[1]) > 0
                    if kind == 'markPriceKlines':
                        by_hour[h] = D(row[1]), D(row[2])
                    elif D(row[5]) > 0:
                        by_hour[h] = D(row[1])
        if kind == 'fundingRate':
            assert set(by_hour) == set(hours[::8])
        if kind == 'markPriceKlines':
            assert set(by_hour) == set(hours), (year,sorted(set(hours)-set(by_hour))[:5])
    return hours[1:], data


def simulate(hours, data, multiple, Q=Q, tick=D(".01")):
    spot, perp = data['spot'], data['klines']
    impact, fs, fp = [multiple*D(x) for x in ('.0002', '.001', '.0005')]
    first = hours[0]
    s = fill(spot[first], True, impact)
    p = fill(perp[first], False, impact, tick)
    if not (10 <= s*Q <= 100 and 20 <= p*Q <= 100):
        return dict(reason="ENTRY_LIMIT", spot=s*Q, perp=p*Q, net=D(0))
    monthly = [D(0)]*12
    income = peak = drawdown = D(0)
    margin = D(500)
    missing = []
    count = negative = 0
    for h in hours:
        date = datetime.fromtimestamp(h/1000, timezone.utc)
        mark, high = data['markPriceKlines'][h]
        payment = Q*mark*data['fundingRate'].get(h, 0)
        count += h in data['fundingRate']
        negative += payment < 0
        monthly[date.month-1] += payment
        # Conservative even if a negative payment occurs after the high.
        margin = min(margin, 500-Q*p*fp + income + min(0, payment) + Q*(p-high))
        income += payment
        if h not in spot or h not in perp:
            missing.append([date.isoformat(), 'spot' if h not in spot else 'perp'])
            continue
        sx, px = fill(spot[h], False, impact), fill(perp[h], True, impact, tick)
        fees = Q*((s+sx)*fs+(p+px)*fp)
        raw = Q*(spot[h]-spot[first]+perp[first]-perp[h])
        gross = Q*(sx-s+p-px)
        net = gross + income - fees
        peak = max(peak, net)
        drawdown = max(drawdown, (peak-net)/(1000+peak))
        if net <= D('-2.50'):
            break
    assert h in spot and h in perp
    assert sum(monthly) == income and raw >= gross
    assert net == (500-Q*s*(1+fs)+Q*sx*(1-fs)) + (500+Q*(p-px)+income-Q*(p+px)*fp)-1000
    return dict(exit_utc=date.isoformat(), stop=net <= D('-2.50'), missing=missing,
                fills_spot=[s,sx], fills_perp=[p,px], settlement_count=count,
                negative_count=negative, funding=income, by_month=monthly,
                raw_basis=raw, impact=raw-gross, fees=fees, without_funding=gross-fees,
                net=net, excluding_best_funding_month=net-max(monthly),
                hourly_drawdown_pct=round(100*drawdown, 7), min_futures_equity=margin)


if __name__ == '__main__':
    symbol = sys.argv[2]
    assert symbol in ("ETHUSDT", "BTCUSDT")
    params = (D(".001"), D(".10")) if symbol=="BTCUSDT" else (Q,D(".01"))
    hashes, results = {}, {}
    for year in ((2021,) if sys.argv[3:] == ["2021"] else (2023, 2024, 2025, 2022)):
        hours, data = panel(Path(sys.argv[1]), year, hashes, symbol)
        results[year] = {m:simulate(hours, data, m, *params) for m in (1, 2)}
    print(json.dumps(dict(symbol=symbol, years=results, sha256=hashes), default=str, indent=2))
