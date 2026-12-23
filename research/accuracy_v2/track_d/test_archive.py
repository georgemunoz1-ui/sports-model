"""Historical readback checks. No fitting, forward qualification or holdout I/O."""
import unittest
from statistics import fmean

from .archive import cbb_history, nfl_history


class ArchiveTests(unittest.TestCase):
    def test_nfl_decisive_cohort(self):
        games = nfl_history()
        self.assertEqual(len(games), 815)
        rows = [r for r in games if r['in_cohort']]
        self.assertEqual(len(rows), 368)
        self.assertEqual(sum(abs(r['gap_pp']) >= 9 for r in rows), 104)
        self.assertAlmostEqual(fmean(x['model_brier'] for x in rows), .21903097492287207, 13)
        self.assertAlmostEqual(fmean(x['market_brier'] for x in rows), .2094939056567458, 13)
        self.assertTrue(all(x['outcome'] == (x['home_margin'] < 0)
                            and not x['qualification_credit'] for x in games))

    def test_cbb_reference(self):
        rows = cbb_history()
        self.assertEqual(len(rows), 33)
        self.assertEqual(sum(x['method'] == 'Historical pool' for x in rows), 2)
        self.assertEqual(sum(int(x['push_draws']) for x in rows), 2306)
        self.assertTrue(all(not x['qualification_credit'] and not x['original_consumption_verified']
                            and x['home_n'] == x['away_n'] == 5 for x in rows))

    def test_reference_cannot_be_upgraded(self):
        rows = cbb_history()
        for x in rows:
            for k in ('conditional_p','call','home_n','away_n',
                      'original_consumption_verified','qualification_credit'):
                del x[k]
        self.assertEqual(cbb_history(reversed(rows)), cbb_history())
        self.assertRaises(ValueError, cbb_history, rows[:-1])
        self.assertRaises(ValueError, cbb_history, rows + rows[:1])
        for patch in (dict(binding='AUTHENTICATED'), dict(forecast=rows[0]['start']),
                      dict(pregame_pace='NaN'), dict(feature_asof_utc=rows[0]['forecast']),
                      dict(away_history='1|2|3|4|4'), dict(win_draws='-1'),
                      dict(draw_hash='bad'), dict(draw_hash='a'*64), dict(action_authority=True)):
            self.assertRaises(ValueError, cbb_history, [rows[0] | patch] + rows[1:])
