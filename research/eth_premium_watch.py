"""Read-only Binance market data, isolated hypothetical ETH pair ledger."""
import argparse
import calendar
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
import json
import math
import sqlite3
import time
from urllib.request import urlopen

UTC = timezone.utc
SPOT = 'ETHUSDT'
FUTURES = 'https://fapi.binance.com/fapi/v1/'
CASH = 'https://api.binance.com/api/v3/'


def contract(now):
    month = 3*((now.month-1)//3+1)
    friday = max(day for day in calendar.Calendar().itermonthdates(now.year, month)
                 if day.month == month and day.weekday()==4)
    due = datetime.combine(friday, datetime.min.time(), tzinfo=UTC)+timedelta(hours=8)
    return SPOT+'_'+due.strftime('%y%m%d'), due


def get(url):
    with urlopen(url, timeout=8) as response:
        return json.load(response)


def quotes(symbol):
    start = time.monotonic()
    with ThreadPoolExecutor(2) as pool:
        spot, future = pool.map(get, [CASH+'ticker/bookTicker?symbol='+SPOT,
                                     FUTURES+'ticker/bookTicker?symbol='+symbol])
    if time.monotonic()-start>3 or abs(time.time()*1000-future['time'])>5000:
        raise ValueError('stale_quotes')
    for book, name in ((spot, SPOT),(future, symbol)):
        values = [float(book[k]) for k in ('bidPrice','askPrice','bidQty','askQty')]
        if (book['symbol'] != name or not all(math.isfinite(x) and x>0 for x in values)
                or values[0]>=values[1]):
            raise ValueError('invalid_book')
    return spot, future


def confirmed(symbol, hour):
    end = int(hour.timestamp()*1000)
    suffix = f'&interval=1m&limit=5&endTime={end-1}'
    legs = []
    for url, name in ((CASH,SPOT),(FUTURES,symbol)):
        rows = get(url+'klines?symbol='+name+suffix)
        if [r[0] for r in rows]!=list(range(end-300000,end,60000)):
            raise ValueError('missing_candles')
        if not all(float(r[5])>=1 and float(r[4])>0 for r in rows):
            return False
        legs.append([float(r[4]) for r in rows])
    return all(f >= s*1.015 for s,f in zip(*legs))


def tick(db, now):
    symbol, due = contract(now)
    active = db.execute('SELECT symbol, due, qty, spot, future FROM pairs WHERE net IS NULL').fetchone()
    if active:
        symbol, expiry, qty, entry_spot, entry_future = active
        due = datetime.fromisoformat(expiry)
        if now >= due:
            return {'status':'REVIEW_EXPIRED', 'symbol':symbol}
    elif db.execute('SELECT 1 FROM pairs WHERE symbol=?',(symbol,)).fetchone():
        return {'status':'DONE', 'symbol':symbol}
    elif now >= due-timedelta(days=7):
        return {'status':'WAIT', 'reason':'entry_window_closed', 'symbol':symbol}
    else:
        hour = now.replace(minute=0,second=0,microsecond=0)
        if now.minute!=2 or not confirmed(symbol,hour):
            return {'status':'WAIT', 'reason':'no_hourly_confirmation', 'symbol':symbol}
    spot, future = quotes(symbol)
    received = datetime.now(UTC)
    if received >= due or (received-now).total_seconds()>25 or received<now:
        raise ValueError('clock_or_latency')
    if active:
        sell = float(spot['bidPrice'])*.9995
        cover = float(future['askPrice'])*1.0005
        net = qty*(sell*.999-entry_spot*1.001+entry_future*.9995-cover*1.0005)
        if received < due-timedelta(minutes=13):
            return {'status':'OBSERVING', 'estimated_net':net,'risk_alert':net<=-5}
        if min(float(spot['bidQty']),float(future['askQty'])) < qty:
            return {'status':'REVIEW_EXIT_DEPTH'}
        with db:
            db.execute('UPDATE pairs SET closed=?, sell=?, cover=?, net=? WHERE symbol=? AND net IS NULL',
                       (received.isoformat(),sell,cover,net,symbol))
        return {'status':'SIMULATED_CLOSE','net':net}
    ask, bid = float(spot['askPrice']), float(future['bidPrice'])
    qty = math.floor(45000/max(ask*1.0005,bid))/1000
    if (received.minute!=2 or received >= due-timedelta(days=7) or bid/ask<1.015
            or min(float(spot['askQty']),float(future['bidQty']))<qty or qty*ask<10):
        return {'status':'WAIT','reason':'live_price_or_size'}
    with db:
        db.execute('INSERT INTO pairs(symbol,due,opened,qty,spot,future) VALUES(?,?,?,?,?,?)',
                   (symbol,due.isoformat(),received.isoformat(),qty,ask*1.0005,bid*.9995))
    return {'status':'SIMULATED_OPEN','symbol':symbol,'qty':qty}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--watch', action='store_true')
    parser.add_argument('--db', default='eth-observations.sqlite')
    args = parser.parse_args()
    db = sqlite3.connect(args.db)
    db.execute('CREATE TABLE IF NOT EXISTS pairs(symbol TEXT PRIMARY KEY, due TEXT, opened TEXT, '
               'qty REAL, spot REAL, future REAL, closed TEXT, sell REAL, cover REAL, net REAL)')
    while True:
        now = datetime.now(UTC)
        try:
            result = tick(db, now)
        except (OSError, ValueError, KeyError, TypeError, sqlite3.Error) as exc:
            result = {'status':'UNCONFIRMED','error':type(exc).__name__}
        print(json.dumps({'utc':now.isoformat(),'simulation':True,**result}), flush=True)
        if not args.watch:
            break
        time.sleep(max(1,60-time.time()%60))


if __name__ == '__main__':
    main()
