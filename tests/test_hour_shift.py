import unittest
from unittest.mock import patch
import pandas as pd
from research.hour_shift import triples


class Shift(unittest.TestCase):
    def test_boundary_and_symmetry(self):
        grid = pd.date_range('2024-12-31 22:00',periods=24,freq='15min',tz='UTC')
        signals = {t:(1.,'A',1) for t in (0,4,8,12,16,20)}
        with patch('research.hour_shift.fill',side_effect=lambda v,s,t,d,c,e:{'net':t*t}):
            rows = triples(grid,{'A':None},signals)
        self.assertEqual([r['k'] for r in rows],[12,16])
        self.assertEqual(rows[0]['stress'],dict(before=64,chosen=144,after=256,adjacent=160))
