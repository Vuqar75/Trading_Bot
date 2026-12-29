import unittest
import numpy as np
from research.last_bar import augmented,candle,rv


class LastBar(unittest.TestCase):
    def test_window(self):
        btc = np.ones((6,7))
        market = btc.copy()
        f = np.arange(16.)
        market[2] = [100,110,90,105,10,100,80]
        a = augmented(f,-1,btc,market,2)
        np.testing.assert_array_equal(a[:19],rv.vector(f,-1))
        np.testing.assert_allclose(a[-6:],[.05,.2,.75,.8,np.log1p(10),-.05])
        btc[3:] = 778
        market[3:] = 224
        np.testing.assert_array_equal(a,augmented(f,-1,btc,market,2))

    def test_empty(self):
        np.testing.assert_array_equal(candle(np.array([[4.,4,4,4,0,0,0]]),0,1),
                                      [0,0,.5,.5,0,0])
