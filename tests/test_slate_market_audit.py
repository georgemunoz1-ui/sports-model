import json
from pathlib import Path
import tempfile
import unittest
from scripts.council_views import render
from scripts.slate_market_audit import market_readback


class Audit(unittest.TestCase):
    def test_cross_track(self):
        with tempfile.TemporaryDirectory() as folder:
            p = Path(folder)
            tracks = 'CBB NFL NBA NHL WNBA MLB MLS CFB-FBS CFB-FCS'.split()
            games = [dict(id=str(i), league=t, away='A', home='H', quote={},
                          n=100, home_mean=3, away_mean=2, one_score_probability=.25)
                     for i,t in enumerate(tracks)]
            (p/'card.json').write_text(json.dumps(dict(games=games,day='2026-12-21',built='2026-12-21T09:00:00Z')))
            (p/'markets.csv').write_text('event,league,market,side,odds,quoted\n')
            m=render(p)
            self.assertEqual((m['market_panels'],m['panels']), (8,8))
            text=(p/'dashboard.html').read_text()
            self.assertEqual(text.count('<section>'),16)
            self.assertEqual(text.count('25.00%'),9)
            self.assertIn('market-audit.json',m['inputs'])
            for t in tracks:
                self.assertIn(t+' · A @ H',text)
            self.assertIn('Qualification receipt unavailable',text)
            self.assertIn('0.23384',text)

    def test_paired_and_pending(self):
        pair=dict(graded=2,pending=1,pushes=1,frozen=4,scores={
            'arm':dict(brier=.21,log_loss='Infinity'),'market':dict(brier=.24,log_loss=.69)})
        r=dict(day='day',freeze_sha256='pin',results_sha256=None,cells={
            'NFL/ML':dict(comparisons={'arm+market':pair,'arm+other+market':pair})})
        v=market_readback(r)
        self.assertFalse(v['automatic_promotion'])
        self.assertEqual(len(v['rows']),1)
        self.assertAlmostEqual(v['rows'][0]['brier_minus_market'],-.03)
        self.assertIsNone(v['rows'][0]['log_loss_minus_market'])
        pair.update(graded=0,scores={},pending=3)
        self.assertIsNone(market_readback(r)['rows'][0]['brier_minus_market'])
