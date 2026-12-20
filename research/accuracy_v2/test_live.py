"""Synthetic checks only. No forecast issuance or live quote collection."""
import unittest

from .diagnostics import audit_nfl, compare, joint_settlement, residual_audit
from .live_margin import compute_live_margin_rw as live, ingest, reconcile, settlement


class LiveControls(unittest.TestCase):
    def test_guard_rejects_inconsistent_fair_side_or_invalid_line(self):
        self.assertEqual(compare(.6, .61, .41, .66, 3), 'CONFLICT_UNRESOLVED')
        self.assertEqual(compare(.61, .61, .66, .41, -3), 'OK')
        for bad in (True, float('nan'), -3.25, None):
            self.assertEqual(ingest(.61, .42, bad), 'CONFLICT_UNRESOLVED')
            if bad is not None:
                self.assertRaises(ValueError, live, 'NFL', 1, -3, 55, bad)
        self.assertRaises(ValueError, joint_settlement, [(1, 1)], -1, -2)

    def test_tail_mass_and_terminal_score(self):
        tails = settlement(-9.5, 1, 0)
        self.assertGreater(tails['wpl'][0], 0)
        self.assertGreater(tails['wpl'][1], 0)
        self.assertAlmostEqual(sum(tails['wpl']), 1)
        self.assertRaises(ValueError, settlement, .5, 0, .5)
        self.assertRaises(ValueError, live, 'NFL', .5, 0, 0)
        self.assertRaises(ValueError, live, 'MLB', 0, 0, outs_remaining=55, full_game_sd=3)
        soccer = live('MLS', 0, 0, 0, full_game_sd=1.5)
        self.assertEqual(soccer['regulation_away_draw_home'], (0., 1., 0.))
        self.assertRaises(ValueError, reconcile, soccer, 0, .5)

    def test_implied_margin_uses_raw_mean(self):
        result = live('NFL', 6, 4.5, 32)
        check = reconcile(result, -6.5, .743)
        self.assertAlmostEqual(check['implied_pregame_margin_away'], .9375)
        self.assertFalse(check['action'])
        self.assertRaises(ValueError, reconcile, result, 6.5, .743)
        self.assertRaises(ValueError, reconcile, live('NFL', 0, 0, 62), 0, .5)
        self.assertFalse(reconcile(live('NBA', 0, 0, 20), -.5, .52)['investigate'])
        self.assertIsNone(reconcile(live('NFL', 0, 0, 0), 0, .5)['implied_minus_file_margin'])

    def test_linkage_is_distinct_from_coverage(self):
        event = dict(event_id='event', away_team='A', home_team='B')
        q = {'A': {'id': 'qa'}, 'B': {'id': 'qb'}}
        state = dict(quarterbacks=q, report_status='NOT_ACQUIRED', final_inactives='PENDING')
        person = dict(state=state, numeric_adjustment=None)
        recovered = dict(context_admission=dict(personnel=person))
        features = dict(qb_unknown_count=0, epa_matchup_edge=.1, qb_quality_diff=-.2)
        d = dict(event=event, audit=dict(recovered_model=recovered),
                 contribution_trace=dict(home_win={}))
        row = dict(**event, diagnostics=d, model_input_snapshot=features,
                   base_home_probability=.52, qb_home_probability=.49)
        self.assertTrue(audit_nfl(row)['teams_linked'])
        self.assertEqual(audit_nfl(row)['injury_report'], 'NOT_ACQUIRED')
        for record in ({'id': 'qa'}, {'id': ' '}, {'id': 'qb', 'team_id': 'A'}):
            q['B'] = record
            self.assertFalse(audit_nfl(row)['teams_linked'])
        row['qb_home_probability'] = float('nan')
        self.assertRaises(ValueError, audit_nfl, row)

    def test_alias_cannot_duplicate_residual(self):
        r = dict(league='CFB-FBS', event_id='e', pregame=True, period='REG',
                 actual_margin=1, native_margin=.2)
        self.assertRaises(ValueError, residual_audit, [r, dict(r, league='cfb_fbs')])
        self.assertRaises(ValueError, residual_audit, [dict(r, event_id='')])
