"""Single-writer ETHUSDT paper pilot with frozen 15m inference and public market data."""
import argparse
from concurrent.futures import ThreadPoolExecutor
import fcntl
import hashlib
import json
import os
import shutil
import signal
import sqlite3
import sys
import time
from contextlib import closing
from decimal import Decimal as D, ROUND_FLOOR
from pathlib import Path

from .ai_limit_backup_job import BackupJob, prepare_journal
from .ai_limit_book import Book
from .ai_limit_feed import Feed
from .ai_limit_plan import VERSION, dec, digest, filters, quote, text
from .ai_limit_runtime import Poller, activate_initial, atomic
from .eth_direction_candidate import infer
from .sweep_reversal_15m import BAR, FEE, FOUR_HOURS, MINUTE, adverse

SYMBOL = 'ETHUSDT'
DELAY = 3 * MINUTE
CAPTURE_AFTER = MINUTE + 5000
ENTRY_GRACE = 5000
IMPACT = D('.0005')
STOP_IMPACT = D('.0015')
FUNDING_RESERVE = D('.0021')
TRADE_LIMIT = 20
DISK_RESERVE = 1_631_543_136 + 64 * 1024 * 1024
PILOT_POLICY = 'eth-15m-direction-frozen-v1'
MODEL_SHA256 = 'a71a8e25494ebe658fffd2bdd14ba343e114e58e8ca854a1f4d295b6b300132a'


class Blocked(ValueError):
    pass


class EthBook(Book):
    def __init__(self, directory, model_hash, **kwargs):
        path = Path(directory) / 'paper.sqlite'
        if path.is_symlink():
            raise ValueError('private_database_required')
        if path.exists():
            with closing(sqlite3.connect(path.resolve().as_uri() + '?mode=ro', uri=True)) as check:
                row = check.execute("SELECT value FROM bracket_meta WHERE key='eth_pilot_identity'").fetchone()
                if row is None or json.loads(row[0]) != [PILOT_POLICY, model_hash]:
                    raise ValueError('wrong_eth_pilot_identity')
        super().__init__(directory, **kwargs)
        try:
            if self.get('eth_pilot_identity') is None:
                with self.transaction():
                    self.set('eth_pilot_identity', [PILOT_POLICY, model_hash])
        except BaseException:
            self.close()
            raise
        self.model_hash = model_hash

    def exit_slippage(self, plan, reason):
        return STOP_IMPACT if reason == 'SL' else IMPACT

    def retain_market_input(self, kind):
        # The current quote and the protection/exit receipts are kept even
        # when idle ticks are excluded from the immutable input history.
        return kind == 'trade'

    def apply_trade(self, event, active):
        if active is None:
            return
        plan, _ = active
        side = 1 if plan['direction'] == 'LONG' else -1
        if side * (dec(event['price']) - dec(plan['target'])) > 0 and event['buyer_maker'] == (side == -1):
            self.market('trade', event)

    def closed_count(self):
        return self.db.execute(
            "SELECT count(*) FROM bracket_plans WHERE json_extract(state, '$.status')='CLOSED'"
        ).fetchone()[0]

    def review(self):
        equity = peak = D(1000)
        drawdown = D(0)
        totals = {'LONG': 0, 'SHORT': 0}
        net = []
        for plan, state in self.plans():
            if state['status'] != 'CLOSED':
                continue
            single = dec(state['gross']) - dec(state['fees']) + dec(state['funding'])
            net.append(single)
            totals[plan['direction']] += 1
            equity += single
            peak = max(peak, equity)
            drawdown = max(drawdown, (peak - equity) / peak)
        return {'closed': len(net), 'direction_counts': totals, 'net_usdt': text(equity-D(1000)),
                'net_without_best_usdt': text(sum(net)-max(net)) if len(net)>1 else None,
                'closed_equity_max_drawdown_pct': text(drawdown*100),
                'review_due': len(net) >= TRADE_LIMIT}

    def make_plan(self, decision, now, disk_free):
        slot = decision['signal_ms']
        direction = decision['decision']
        side = 1 if direction == 'LONG' else -1
        if direction not in ('LONG', 'SHORT') or decision['symbol'] != SYMBOL:
            raise Blocked('unexpected_signal')
        if not slot + DELAY <= now <= slot + DELAY + ENTRY_GRACE or slot % BAR:
            raise Blocked('entry_window_passed')
        if self.closed_count() >= TRADE_LIMIT:
            raise Blocked('paper_review_limit_reached')
        if disk_free < DISK_RESERVE:
            raise Blocked('disk_headroom')
        if self.get('paused') or self.get('blocked') or self.active():
            raise Blocked('paper_paused_blocked_or_busy')
        if self.get('market_error:' + SYMBOL) or self.get('quote_execution_unconfirmed:' + SYMBOL):
            raise Blocked('market_unconfirmed')
        trade_time = self.get('trade_confirmed_ms:' + SYMBOL)
        if type(trade_time) is not int or not 0 <= now - trade_time <= ENTRY_GRACE:
            raise Blocked('trades_unconfirmed')
        funding_due = self.get('next_due:' + SYMBOL)
        through = self.get('funding_through')
        if (self.get('funding_error') or type(funding_due) is not int
                or not 0 <= now - through <= 120000 or funding_due <= now):
            raise Blocked('funding_unconfirmed')
        current = self.get('quote:' + SYMBOL)
        market_filters = self.get('filters:' + SYMBOL)
        try:
            quote(current, SYMBOL, now, entry=True)
            filters(market_filters, now)
            if now - market_filters['as_of_ms'] >= 60000:
                raise ValueError('filters_too_old')
        except (ValueError, TypeError, KeyError) as error:
            raise Blocked('quote_or_filters_unconfirmed') from error

        tick = dec(market_filters['tick_size'])
        step = dec(market_filters['step_size'])
        key = 'ask' if side == 1 else 'bid'
        entry = adverse(dec(current[key]), side, IMPACT, tick=tick)
        stop = dec(decision['stop'])
        if (stop <= 0 or stop % tick or side * (entry - stop) <= 0
                or side * (dec(current['mark']) - stop) <= 0
                or side * (dec(current['bid' if side == 1 else 'ask']) - stop) <= 0):
            raise Blocked('invalid_or_already_crossed_stop')
        target = adverse(entry + 2 * (entry - stop), side, D(0), tick=tick)
        if target <= 0:
            raise Blocked('invalid_target')
        stop_fill = adverse(stop, -side, STOP_IMPACT, tick=tick)
        loss = side * (entry - stop_fill) + (entry + stop_fill) * FEE + entry * FUNDING_RESERVE
        qty = (min(D(100) / entry, D(5) / loss) / step).to_integral_value(rounding=ROUND_FLOOR) * step
        if qty < dec(market_filters['min_qty']) or qty * entry < dec(market_filters['min_notional']):
            raise Blocked('minimum_size_vs_caps')
        if qty > dec(current[key + '_qty']):
            raise Blocked('entry_liquidity_insufficient')
        reserve = qty * entry * (1 + FEE + FUNDING_RESERVE)
        if reserve > self.balance('free'):
            raise Blocked('insufficient_paper_cash')
        plan_id = digest([PILOT_POLICY, self.model_hash, slot])
        plan = {'plan_id': plan_id, 'direction': direction, 'symbol': SYMBOL, 'version': VERSION,
                'paper_only': True, 'modeled_leverage': 1, 'decision': {**decision, 'thesis': PILOT_POLICY},
                'provenance': {'kind': 'frozen_local_ml', 'model': self.model_hash, 'response_id': str(slot)},
                'entry': text(entry), 'stop': text(stop), 'target': text(target), 'quantity': text(qty),
                'risk_usdt': text(qty * loss), 'reserve': text(reserve), 'fee': text(FEE),
                'funding_buffer_rate': text(FUNDING_RESERVE), 'stop_slippage': text(STOP_IMPACT),
                'expires_ms': slot + DELAY + ENTRY_GRACE, 'hold_ms': FOUR_HOURS,
                'snapshot': {'filters': market_filters, 'quote': current}}
        return plan, current

    def handle(self, slot, decision, *, disk_free):
        with self.transaction():
            if slot <= self.get('eth_last_slot', -1):
                return 'duplicate'
            now = self.clock()
            reason = decision.get('reason')
            plan = None
            if decision['decision'] in ('LONG', 'SHORT'):
                try:
                    if slot != decision['signal_ms']:
                        raise Blocked('signal_slot_mismatch')
                    plan, current = self.make_plan(decision, now, disk_free)
                except Blocked as error:
                    reason = str(error)
            if plan is not None:
                state = self._reserve_plan(plan, now, current)
                self.fill(plan, state, 'ENTRY', dec(plan['quantity']), dec(plan['entry']), now,
                          plan['plan_id'] + ':entry', 'PAPER_IOC_BOOK')
                self.save(plan, state)
            record = {'slot_ms': slot, 'as_of_ms': now, 'decision': decision,
                      'status': 'OPEN' if plan else 'WAIT' if decision['decision'] == 'WAIT' else 'BLOCKED',
                      'reason': reason, 'plan_id': plan['plan_id'] if plan else None}
            self.set('eth_last_slot', slot)
            self.set('eth_last_decision', record)
            self.message('eth-slot:' + str(slot), record)
            return record['status']


class Pilot:
    def __init__(self, book, model, *, feed=None):
        self.book, self.model = book, model
        self.feed = feed or Feed(clock=book.clock)
        self.worker = ThreadPoolExecutor(max_workers=1, thread_name_prefix='eth-closed-klines')
        self.pending = None

    def evaluate(self, slot):
        capture = self.feed.capture(SYMBOL)
        # Preserve the source receipt without inserting every idle market tick.
        candles = capture['candles']
        start = next(i for i, row in enumerate(candles) if row[0] % FOUR_HOURS == 0)
        result = infer(candles[start:], self.book.clock(), self.model, entry_delay_ms=DELAY)
        if result.get('signal_ms', slot) != slot or capture['candles'][-1][0] + BAR != slot:
            raise ValueError('closed_slot_unconfirmed')
        return {**result, 'candle_sha256': digest(capture['candles'])}

    def tick(self):
        now = self.book.clock()
        slot = now // BAR * BAR
        if self.pending and self.pending[0] != slot and self.pending[1].done():
            self.pending = None
        if slot <= self.book.get('eth_last_slot', -1) or now - slot < CAPTURE_AFTER:
            return
        if self.book.closed_count() >= TRADE_LIMIT:
            return
        end = slot + DELAY + ENTRY_GRACE
        if now > end:
            self.book.handle(slot, {'decision': 'WAIT', 'reason': 'entry_window_passed'}, disk_free=0)
            return
        if self.pending is None:
            self.pending = slot, self.worker.submit(self.evaluate, slot)
            return
        pending_slot, future = self.pending
        if slot != pending_slot or not future.done():
            return
        try:
            decision = future.result()
        except (OSError, ValueError, TypeError, KeyError, IndexError, StopIteration):
            decision = {'decision': 'WAIT', 'reason': 'closed_market_data_unconfirmed'}
        if decision['decision'] != 'WAIT' and now < slot + DELAY:
            return
        self.book.handle(slot, decision, disk_free=shutil.disk_usage(self.book.root).free)
        self.pending = None

    def close(self):
        self.worker.shutdown(wait=True, cancel_futures=True)


def load_model(path):
    raw = path.read_bytes()
    model_hash = hashlib.sha256(raw).hexdigest()
    if model_hash != MODEL_SHA256:
        raise ValueError('frozen_pilot_model_mismatch')
    return json.loads(raw), model_hash


def run(state, model_path, arm):
    state.mkdir(mode=0o700, parents=True, exist_ok=True)
    if state.is_symlink() or state.stat().st_uid != os.geteuid() or state.stat().st_mode & 0o077:
        raise ValueError('private_state_directory_required')
    model, model_hash = load_model(model_path)
    fd = os.open(state / 'writer.lock', os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW, 0o600)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        book = EthBook(state, model_hash)
        try:
            prepare_journal(book)
            activate_initial(book, arm)
            serve_state(book, model)
        finally:
            book.close()
    finally:
        os.close(fd)


def serve_state(book, model):
    sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'vendor'))
    from .ai_limit_stream import StreamFeed

    running = [True]

    def stop(*_):
        running[0] = False

    signal.signal(signal.SIGINT, stop)
    signal.signal(signal.SIGTERM, stop)
    pilot = Pilot(book, model)
    poller = Poller(book, StreamFeed(symbols=(SYMBOL,), quotes=True).start(), symbols=(SYMBOL,))
    backup = BackupJob(book.root)
    next_backup = next_publication = 0
    try:
        while running[0]:
            status = poller.cycle()
            pilot.tick()
            now = book.clock()
            if now >= next_backup:
                backup.submit(now)
                next_backup = now + 24 * 60 * MINUTE
            if now >= next_publication:
                status.update(book.snapshot())
                status.update(pilot=PILOT_POLICY, model_hash=book.model_hash, leverage=1,
                              eth_last_decision=book.get('eth_last_decision'), eth_closed=book.closed_count(),
                              eth_review_limit=TRADE_LIMIT, review=book.review(), backup=backup.status)
                try:
                    atomic(book.root / 'status.json', status, mode=0o600)
                except OSError:
                    # Loss of publication should not stop in-process protection.
                    pass
                next_publication = now + 2000
            time.sleep(max(.1, poller.sleep_after_cycle()))
    finally:
        backup.close()
        pilot.close()
        poller.close()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--state', type=Path, required=True)
    parser.add_argument('--model', type=Path, required=True)
    parser.add_argument('--enable-paper', action='store_true')
    args = parser.parse_args()
    os.umask(0o077)
    run(args.state, args.model, args.enable_paper)


if __name__ == '__main__':
    main()
