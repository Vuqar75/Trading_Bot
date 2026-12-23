import unittest

import numpy as np

from research.impulse_confirmation import confirmed
from research.regime5 import MINUTE


class ConfirmationTest(unittest.TestCase):
    def test_decision_uses_only_the_five_minutes_after_impulse(self):
        rows = np.tile([0.,100.,100.01,99.99,100.,1.,.5], (400,1))
        rows[:,0] = np.arange(400)*MINUTE
        rows[299,2:5] = [101.01,99.99,101.]
        rows[300:305,1:] = [101.,102.01,100.99,102.,1.,.9]
        sig, rule = confirmed(rows, 'ETH')
        idx = list(sig[0]).index(305)
        self.assertEqual(rule[idx], 1)
        rows[305:,1:5] *= .7
        changed, action = confirmed(rows, 'ETH')
        np.testing.assert_equal(changed[4][idx], sig[4][idx])
        self.assertEqual(action[idx], 1)
        rows[300:305,6] = .05
        self.assertEqual(confirmed(rows, 'ETH')[1][idx], 0)

    def test_actual_direction_includes_sign_of_impulse(self):
        from research.impulse_confirmation import evaluate, collect
        from research.regime5 import SPLIT

        rows = np.tile([0.,100.,100.01,99.99,100.,1.,.5], (400,1))
        rows[:,0] = SPLIT + np.arange(400)*MINUTE
        rows[299,2:5] = [100.01,98.99,99.]
        signal, cases, rule = collect(rows, 'ETH')
        scores = np.zeros((2,len(rule),2))
        scores[:,signal[0]==305,0] = 20
        outcome = evaluate('ETH',signal,cases,rule,scores,SPLIT)['stress']
        self.assertEqual(outcome['long_only']['2']['count'], 0)
        self.assertEqual(outcome['short_only']['2']['trades'][0]['side'], -1)
