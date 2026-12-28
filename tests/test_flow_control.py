import json
import unittest
from pathlib import Path

import numpy as np
import pandas as pd

from research.flow_control import features


class FlowControl(unittest.TestCase):
    def setUp(self):
        self.frame = pd.DataFrame(dict(close=np.arange(1.,101.), volume=10., taker_buy_volume=3.))

    def test_future(self):
        f = self.frame
        t = np.array([70])
        before = features([f, f], t)
        f.loc[70:] = 999
        for a, b in zip(before, features([f, f], t)):
            np.testing.assert_array_equal(a, b)

    def test_windows(self):
        f = self.frame
        f.loc[69, ['volume','taker_buy_volume']] = [20, 20]
        x, y = features([f, f], np.array([70]))
        self.assertEqual(x.shape, (1,6))
        self.assertEqual(y.shape, (1,18))
        for i, w in enumerate([5,15,60]):
            r = 70/(70-w)-1
            share = (3*(w-1)+20)/(10*(w-1)+20)
            self.assertAlmostEqual(x[0,i], r)
            np.testing.assert_allclose(y[0,6+2*i:8+2*i], [share,(share-.5)*r])

    def test_accounts(self):
        data = json.loads((Path(__file__).parents[1]/'research/flow_control.json').read_text())
        for key in ('flow','returns'):
            model = data[key]
            self.assertEqual(sum(model['signals'].values()), data['test'])
            for cost in ('base','stress'):
                a = model[cost]
                self.assertEqual(a['n'], a['long_n']+a['short_n'])
                self.assertAlmostEqual(a['net'], a['gross']-a['fees']-a['impact']+a['funding'])
                self.assertAlmostEqual(a['net'], a['long']+a['short'])
