import json
from pathlib import Path
import unittest
from research.carry_rotation import features, H, D, choose, ridge


class Rotation(unittest.TestCase):
    def test_features_use_only_past(self):
        d = dict(spot={i*H:D(2000) for i in range(-169,0)},
                 klines={-H:D(2001)},fundingRate={i*H:D('.0001') for i in range(-672,0,8)})
        before = features(d,0,'ETH')
        self.assertEqual(before[:2],[21,84])
        for series in d.values():
            series[0] = D(100)
        self.assertEqual(before,features(d,0,'ETH'))

    def test_cost_and_wait(self):
        d = {'ETH':dict(spot={-H:D(2000)},klines={-H:D(2001)})}
        self.assertIsNone(choose(d,{'ETH':dict(ml=38)},0,'ml',None))
        self.assertEqual(choose(d,{'ETH':dict(ml=1)},0,'ml','ETH'),'ETH')

    def test_constant(self):
        self.assertEqual(ridge([([1],4),([1],6)],[1]),5)

    def test_reconcile(self):
        root = Path(__file__).parents[1]/'research'
        data = json.loads((root/'carry_rotation.json').read_text())
        bound = json.loads((root/'rotation_bound.json').read_text())
        for i,month in enumerate(data['predictions'].values()):
            self.assertEqual(len(month),2)
            self.assertTrue(all(r['train']==46-4+2*i for r in month.values()))
        for results in data['results'].values():
            for year, accounts in results.items():
                for a in accounts:
                    self.assertEqual(D(a['net']),sum(D(t['gross'])+D(t['funding'])-D(t['fees'])
                                                     for t in a['ledger']))
                    self.assertFalse(any(t['stop'] for t in a['ledger']))
                    self.assertLessEqual(D(a['net']),D(bound[year]['ceiling']))
                    for x,y in zip(a['ledger'],a['ledger'][1:]):
                        self.assertLess(x['exit'],y['entry'])
