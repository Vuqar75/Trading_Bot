import sqlite3
import unittest
from datetime import datetime, timedelta, timezone
from unittest.mock import patch

import pandas as pd

from research.eth_premium import expiry, first_entry, replay
from research import eth_premium_watch as watch


class TestPremium(unittest.TestCase):
    def test_requires_all_five_closed_bars(self):
        idx = pd.date_range('2025-01-01 00:55', periods=6, freq='min', tz='UTC')
        spot = pd.DataFrame({'close':100., 'volume':3.}, index=idx)
        future = spot.assign(close=102.)
        due = expiry(2025,3)
        self.assertEqual(first_entry(spot,future,due)['qty'], .441)
        future.loc[idx[2],'volume'] = 0
        self.assertIsNone(first_entry(spot,future,due))

    def test_short_profit_cancels_spot_loss_except_premium_and_costs(self):
        due = expiry(2025,3)
        idx = pd.date_range(due-timedelta(days=9), due, freq='min')
        cash = pd.DataFrame({'open':80.,'low':80.,'high':80.,'volume':100.}, index=idx)
        future = cash.copy()
        cash.iloc[1,0], future.iloc[1,0] = 100,102
        order = {'signal':str(idx[0]),'qty':.4}
        result = replay(cash,future,due,order,False)
        self.assertAlmostEqual(result['net'],.4*(80*.9998*.999-100*1.0002*1.001+
                                                102*.9998*.9995-80*1.0002*1.0005))

    def test_restart_and_single_close(self):
        db = sqlite3.connect(':memory:')
        db.execute('CREATE TABLE pairs(symbol TEXT PRIMARY KEY,due,opened,qty,spot,future,closed,sell,cover,net)')
        now = datetime(2026,1,1,1,2,tzinfo=timezone.utc)
        symbol,due = watch.contract(now)
        book = {'bidPrice':99.99,'askPrice':100.,'bidQty':10,'askQty':10}
        with patch.object(watch,'confirmed',return_value=True), patch.object(watch,'quotes',
                return_value=(book,dict(book,bidPrice=102.,askPrice=102.01))), patch.object(watch,'datetime',wraps=datetime) as clock:
            clock.now.return_value = now
            self.assertEqual(watch.tick(db,now)['status'],'SIMULATED_OPEN')
            self.assertEqual(watch.tick(db,now)['status'],'OBSERVING')
            now = due-timedelta(minutes=13)
            clock.now.return_value = now
            self.assertEqual(watch.tick(db,now)['status'],'SIMULATED_CLOSE')
            self.assertEqual(watch.tick(db,now)['status'],'DONE')
        self.assertEqual(db.execute('SELECT count(net) FROM pairs').fetchone()[0],1)
