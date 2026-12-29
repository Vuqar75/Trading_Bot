from decimal import Decimal as D
import json
from pathlib import Path
import unittest

from research.hedged_funding import fill, simulate, H
from research.fomc_post import event_time, simulate as news


class TestCarry(unittest.TestCase):
    def test_round(self):
        self.assertEqual(fill(D('123.01'), True, 0, D('.1')), D('123.1'))
        self.assertEqual(fill(D('123.09'), False, 0, D('.1')), D('123'))

    def test_sign_and_missing(self):
        data = dict(spot={H:D(2000),3*H:D(2010)},klines={H:D(2000),3*H:D(2010)},
                    fundingRate={2*H:D('-.001')},
                    markPriceKlines={i*H:(D(2000),D(2100)) for i in (1,2,3)})
        r = simulate([H,2*H,3*H],data,1)
        self.assertEqual(r['funding'], D('-.04'))
        self.assertEqual(r['raw_basis'],0)
        self.assertEqual(len(r['missing']),1)
        self.assertLess(r['net'], r['funding'])
        data['klines'][3*H]=D(2400)
        self.assertTrue(simulate([H,2*H,3*H],data,1)['stop'])

    def test_dates(self):
        for d,zone,h in [('20230105','EST',19),('20230705','EDT',18)]:
            self.assertEqual(event_time(d,'Federal Reserve issues FOMC statement</title> For release at 2:00 p.m. '+zone).hour,h)

    def test_stop_gap(self):
        bars = {i:[D(2000)]*4 for i in range(30)}
        bars[7] = [D(1900)]*4
        self.assertEqual(news(bars,1,1)['exit'],D('1899.05'))
        self.assertEqual(news(bars,-1,1)['reason'],'TIME')
        self.assertEqual(news(bars,0,1)['net'],0)

    def test_archive_totals(self):
        for path in (Path(__file__).parents[1]/'research').glob('hedged_*.json'):
            for annual in json.loads(path.read_text())['years'].values():
                for r in annual.values():
                    if 'reason' in r:
                        self.assertEqual(D(r['net']),0)
                        continue
                    income=sum(map(D,r['by_month']))
                    self.assertEqual(income,D(r['funding']))
                    self.assertEqual(D(r['net']),income+D(r['raw_basis'])-D(r['impact'])-D(r['fees']))
                    self.assertIn(r['settlement_count'],[1094,1097])
