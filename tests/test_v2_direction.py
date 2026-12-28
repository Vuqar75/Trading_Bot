import unittest
import pandas as pd
import numpy as np
from research.v2_direction import calibration, winners


class TestDirection(unittest.TestCase):
    def test_cluster_gate(self):
        frame = pd.DataFrame(dict(time=pd.date_range('2023-01-01', periods=1000,
            freq='4h', tz='UTC'), score=(np.arange(1000) * 37) % 100))
        frame['bps'] = np.where(frame.score >= 80, 10, -10)
        allowed, records = calibration(frame, [0, 90])
        self.assertEqual(allowed.tolist(), [False, True])
        self.assertEqual(sum(r['n'] for r in records), len(frame))
        frame.time = frame.time.iloc[0]
        self.assertFalse(calibration(frame, [90])[0][0])

    def test_later_labels_do_not_drive_choice(self):
        times = pd.date_range('2023-01-01', periods=1100, freq='4h', tz='UTC')
        s = pd.DataFrame(dict(time=times, symbol='ETH', side=1, bps=30.))
        s = pd.concat([s, s.assign(side=-1, bps=-50.)], ignore_index=True)
        x = pd.DataFrame(dict(feature=np.arange(len(s))))
        first = winners(x, s, times[-10], times[-1])
        s.loc[s.time >= times[-10], 'bps'] *= -10
        later = winners(x, s, times[-10], times[-1])
        pd.testing.assert_frame_equal(first[['symbol','side','score']], later[['symbol','side','score']])
        self.assertTrue((later.direction + later.common == later.bps).all())
        self.assertTrue((later.side == 1).all())
        with self.assertRaises(ValueError):
            winners(x, s.iloc[:-1], times[-10], times[-1])
