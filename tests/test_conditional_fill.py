import unittest
from unittest.mock import patch
import numpy as np
import pandas as pd

from research.conditional_fill import combine, outcome, samples


class ConditionalFill(unittest.TestCase):
    def test_zero_net_is_fill(self):
        with patch('research.conditional_fill.rv.fill',
                   side_effect=[{'net':1.},{'net':0.},{'net':1.},None]):
            self.assertEqual(outcome(None,'ETHUSDT',0,1),(1.,0.,True))
            self.assertEqual(outcome(None,'ETHUSDT',0,1),(1.,0.,False))

    def test_probability_edges(self):
        p = np.array([0.,.25,1.])
        x = np.ones(3)
        c = np.column_stack((x,2*x))
        pred = combine(p,-2*x,4*x,-4*x,c)
        np.testing.assert_array_equal(pred['split_both'],[[-4,0],[-2,-.5],[4,-2]])
        np.testing.assert_array_equal(pred['split_limit'][:,0],c[:,0])
        np.testing.assert_array_equal(pred['control'][:,1],2*x)

    def test_boundary(self):
        dates = pd.date_range('2023-12-31 23:00',periods=9,freq='15min')
        v = np.full((9,4),2000.)
        args = dates,2024,{'ETHUSDT':v},{'ETHUSDT':(np.array([0,1]),np.ones((2,16)))}
        x,y = samples(*args)
        self.assertEqual(len(x),2)
        v[4:] = 3000.
        np.testing.assert_array_equal(samples(*args)[1],y)
