import unittest
from unittest.mock import patch
import numpy as np
import pandas as pd

from research.hour_peers import episodes, summary, evaluate


class MatchedHours(unittest.TestCase):
    def test_episodes(self):
        rows = [dict(k=k,year=y) for k,y in [(0,2024),(96,2024),(193,2024),(197,2025)]]
        self.assertEqual(list(episodes(rows)),[0,0,1,2])

    def test_missing_peers_do_not_split(self):
        sample = [dict(k=k,year=2024,base=dict(chosen=1.,active_peers=b))
                  for k,b in [(0,0.),(60,None),(120,2.)]]
        r = summary(sample,'active_peers','base')
        self.assertEqual((r['n'],r['episodes'],r['wins']),(2,1,1))
        self.assertEqual(r['interval'],[0.,0.])
        self.assertEqual(summary(sample[1:2],'active_peers','base'),{'n':0})

    def test_symbol_and_side(self):
        grid = pd.date_range('2024-01-01',periods=8,freq='15min',tz='UTC')
        markets = {str(i):i for i in range(13)}
        designs = {s:(np.array([4] if v<3 else [],int),None) for s,v in markets.items()}
        def payoff(v,s,k,d,cost,equity):
            self.assertEqual((k,d),(4,-1))
            return {'net':float(v)} if v!=2 else None
        with patch('research.hour_peers.fill',side_effect=payoff):
            r = evaluate(grid,markets,{4:(1.,'0',-1)},designs)[0]
        self.assertEqual(r['also_active'],2)
        self.assertEqual(r['base']['active_peers'],.5)
        self.assertEqual(r['stress']['skipped'],['2'])
        self.assertAlmostEqual(r['base']['all_peers'],76/12)
