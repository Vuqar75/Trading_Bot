import unittest
from threading import Event
from unittest.mock import patch

import numpy as np

from research.ai_limit_runtime import Publisher
from research.regime5 import MINUTE, candidates, replay


class PublisherTests(unittest.TestCase):
    def test_slow_write_cannot_block_next_poll_or_queue_old_data(self):
        started, release = Event(), Event()
        values = []

        def write(path, result):
            started.set()
            if not release.wait(3):
                raise TimeoutError()
            values.append(result['data'][0])

        pub = Publisher(background=True)
        with patch('research.ai_limit_runtime.atomic', write):
            try:
                result = {'data': [1]}
                self.assertTrue(pub.publish('orders', result))
                self.assertTrue(started.wait(1))
                result['data'][0] = 2
                pub.next_ns = 0
                self.assertFalse(pub.publish('orders', result))
                self.assertFalse(release.is_set())
                release.set()
                pub.publish('orders', result, force=True)
            finally:
                release.set()
                pub.close()
        self.assertEqual(values, [1, 2])

    def test_io_failure_is_reported_and_next_write_recovers(self):
        pub = Publisher(background=True)
        with patch('research.ai_limit_runtime.atomic', side_effect=[OSError(28, 'full'), None]):
            pub.publish('orders', {})
            with self.assertLogs(level='ERROR'):
                self.assertTrue(pub.publish('orders', {}, force=True))
            pub.close()


class RegimeTests(unittest.TestCase):
    def test_future_change_does_not_change_earlier_features(self):
        prices = np.linspace(100, 110, 500)
        rows = np.column_stack([np.arange(500)*MINUTE, prices, prices+1, prices-1, prices, prices])
        a = candidates(rows, 'BTC')
        rows[300:, 1:] *= .8
        b = candidates(rows, 'BTC')
        self.assertTrue(np.any(a[0]<=300))
        np.testing.assert_equal(a[4][a[0]<=300], b[4][b[0]<=300])

    def test_stop_wins_dual_touch_for_both_sides(self):
        rows = np.full((100,6), 100.)
        rows[12, 2:4] = [110, 90]
        signals = (np.array([10,10]), np.zeros(2), np.array([1,-1]),
                   np.array([10,10]), np.zeros((2,11)))
        result = replay(rows, 'ETH', signals, True, False)
        self.assertEqual(result.reason.tolist(), ['SL','SL'])
        self.assertTrue((result.unit_net < 0).all())
