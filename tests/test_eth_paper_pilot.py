import tempfile
import unittest
from decimal import Decimal as D
from pathlib import Path
from unittest.mock import patch

from research.ai_limit_book import Book
from research.ai_limit_runtime import activate_initial
from research.eth_paper_pilot import CAPTURE_AFTER, DELAY, DISK_RESERVE, EthBook, Pilot
from research.sweep_reversal_15m import BAR, FOUR_HOURS


class EthPaperTest(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name) / 'pilot'
        self.slot = 2000*BAR
        self.now = self.slot + DELAY
        self.book = EthBook(self.root, 'model', clock=lambda: self.now)
        activate_initial(self.book, True)
        self.seed()
        self.addCleanup(lambda: self.book.close())
        self.addCleanup(self.temp.cleanup)

    def seed(self, **kwargs):
        default = {'id': str(self.now), 'symbol': 'ETHUSDT', 'event_ms': self.now,
                   'received_ms': self.now, 'bid': '1999.99', 'ask': '2000.01',
                   'mark': '2000', 'bid_qty': '10', 'ask_qty': '10'}
        default.update(kwargs)
        with self.book.transaction():
            self.book.set('quote:ETHUSDT', default)
            self.book.set('filters:ETHUSDT', {'as_of_ms': self.now, 'tick_size': '0.01',
                                             'step_size': '0.001', 'min_qty': '0.001',
                                             'min_notional': '20'})
            self.book.set('trade_confirmed_ms:ETHUSDT', self.now)
            self.book.set('next_due:ETHUSDT', self.now + FOUR_HOURS*2)
            self.book.set('funding_through', self.now)

    def action(self, side='LONG', stop=None):
        return {'signal_ms': self.slot, 'decision': side, 'symbol': 'ETHUSDT',
                'stop': stop or ('1960.00' if side == 'LONG' else '2040.00')}

    def test_open_is_atomic_and_time_exit_survives_restart(self):
        self.assertEqual(self.book.handle(self.slot, self.action(), disk_free=DISK_RESERVE), 'OPEN')
        plan, opened = self.book.active()
        self.assertLessEqual(D(plan['quantity'])*D(plan['entry']), D(100))
        self.assertLessEqual(D(plan['risk_usdt']), D(5))
        self.assertEqual(self.book.handle(self.slot, self.action(), disk_free=DISK_RESERVE), 'duplicate')
        self.book.close()
        self.book = EthBook(self.root, 'model', clock=lambda: self.now)
        self.now += FOUR_HOURS + 10000
        self.book.pulse()
        self.assertEqual(self.book.active()[1]['status'], 'EXIT_PENDING')
        self.seed()
        self.book.pulse()
        self.assertIsNone(self.book.active())
        self.assertEqual(self.book.plans()[0][1]['close_reason'], 'TIME')
        self.assertTrue(self.book.verify()['balanced'])
        self.assertEqual(self.book.review()['closed'], 1)

    def test_unconfirmed_or_too_little_liquidity_does_not_reserve(self):
        self.seed(ask_qty='0.001')
        self.assertEqual(self.book.handle(self.slot, self.action(), disk_free=DISK_RESERVE), 'BLOCKED')
        self.assertEqual(self.book.get('eth_last_decision')['reason'], 'entry_liquidity_insufficient')
        self.assertEqual(self.book.balance('reserved'), 0)

    def test_target_requires_trade_through_and_correct_aggressor(self):
        self.assertEqual(self.book.handle(self.slot, self.action('SHORT'), disk_free=DISK_RESERVE), 'OPEN')
        plan, state = self.book.active()
        self.now += 200
        self.seed()
        event = {'id': 'trade', 'symbol': 'ETHUSDT', 'event_ms': self.now, 'received_ms': self.now,
                 'price': str(D(plan['target'])-D('.01')), 'qty': '1', 'buyer_maker': False}
        self.book.apply_trade(event, (plan, state))
        self.assertIsNotNone(self.book.active())
        self.book.apply_trade(dict(event, buyer_maker=True), (plan, state))
        self.assertIsNone(self.book.active())
        self.assertTrue(self.book.verify()['balanced'])

    def test_no_live_risk_when_disk_or_freshness_is_unconfirmed(self):
        self.assertEqual(self.book.handle(self.slot, self.action(), disk_free=DISK_RESERVE-1), 'BLOCKED')
        self.assertEqual(self.book.get('eth_last_decision')['reason'], 'disk_headroom')
        self.slot += BAR
        self.now = self.slot + DELAY
        self.assertEqual(self.book.handle(self.slot, self.action(), disk_free=DISK_RESERVE), 'BLOCKED')
        self.assertEqual(self.book.get('eth_last_decision')['reason'], 'trades_unconfirmed')

    def test_existing_legacy_book_rejected(self):
        legacy = self.root.parent / 'legacy'
        Book(legacy).close()
        with self.assertRaisesRegex(ValueError, 'wrong_eth'):
            EthBook(legacy, 'model')

    def test_failed_fill_rolls_back_slot_and_reserve(self):
        with patch.object(self.book, 'fill', side_effect=RuntimeError('stop')):
            with self.assertRaises(RuntimeError):
                self.book.handle(self.slot, self.action(), disk_free=DISK_RESERVE)
        self.assertIsNone(self.book.get('eth_last_slot'))
        self.assertIsNone(self.book.active())
        self.assertEqual(self.book.balance('reserved'), 0)
        self.assertTrue(self.book.verify()['balanced'])

    def test_closed_klines_are_aligned_from_non_four_hour_boundary(self):
        self.slot += BAR
        self.now = self.slot + CAPTURE_AFTER
        candles = [[t, '1', '2', '1', '2'] for t in range(self.slot - 960*BAR, self.slot, BAR)]
        class Feed:
            def capture(self, symbol):
                return {'candles': candles}
        pilot = Pilot(self.book, {}, feed=Feed())
        try:
            with patch('research.eth_paper_pilot.infer', return_value={'decision': 'WAIT'}) as fake:
                self.assertEqual(pilot.evaluate(self.slot)['decision'], 'WAIT')
                aligned = fake.call_args.args[0]
                self.assertEqual(aligned[0][0] % FOUR_HOURS, 0)
                self.assertEqual(aligned[-1][0] + BAR, self.slot)
        finally:
            pilot.close()
