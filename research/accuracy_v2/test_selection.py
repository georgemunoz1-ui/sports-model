"""Synthetic regressions. No historical forecast generation."""
from unittest import TestCase

from .oos_audit import run_oos_lambda_audit, audit_retained
from .select_pick import LambdaBucket, select_pick_lambda, evaluate_sides


def sample(day=1, market='ML'):
    date = f'2026-12-{day:02d}'
    return dict(event_id=str(day), league='NFL', model_id='m', model_version='v1', settlement_id='full',
                side='over' if market == 'TOTAL' else 'away', market_type=market,
                line={'ML': None, 'TOTAL': 47, 'ATS': -3}[market],
                snapshot_hash=str(day), captured_at=date+'T15:59:00Z',
                issued_at=date+'T16:00:00Z', expires_at=date+'T16:05:00Z',
                start_time_utc=date+'T22:00:00Z', resolved_at=date+'T23:59:00Z',
                date=date, resolved_on=date, outcome=1, model_prob=.7, fair_prob=.6)


def side(market='ML'):
    r = sample(market=market)
    q = {k:r[k] for k in ('event_id', 'league', 'market_type', 'side', 'model_id', 'model_version',
                          'settlement_id', 'line', 'fair_prob')}
    q.update(net_offered_prob=.61, best_offered_prob=.6)
    quote = dict(r, **q, away_p=.7, dk_novig=.6, away_implied=.63, home_implied=.42,
                 spread=-3, source='DraftKings')
    return dict(q, status='FRESH', quote=quote, push=0., preferred=True, model_prob=.7,
                bucket=LambdaBucket('NFL',market,200,100,.5,.1,-.001,True,-.02,
                                    model_id='m',model_version='v1',settlement_id='full'))


class SelectionTests(TestCase):
    def test_direct_call_is_guarded(self):
        row = side()
        self.assertEqual(select_pick_lambda(**row).disposition, 'SELECT')
        self.assertEqual(select_pick_lambda(**dict(row,quote=None)).reason,'CONFLICT_UNRESOLVED')
        for field,value in [('model_id','other'),('side','home'),('event_id','wrong'),
                            ('away_p',.55), ('issued_at','2026-12-01T16:06:00Z'),
                            ('captured_at','2026-12-01T16:01:00Z')]:
            bad = dict(row,quote=dict(row['quote'],**{field:value}))
            self.assertEqual(select_pick_lambda(**bad).reason,'CONFLICT_UNRESOLVED')

    def test_no_market_reversal(self):
        row = side()
        del row['preferred']
        self.assertEqual(select_pick_lambda(**row).reason, 'not_model_preferred')
        row.update(preferred=True,push=None)
        self.assertEqual(select_pick_lambda(**row).reason, 'push_rate_unknown')

    def test_fixture_quarantine_and_live_retention(self):
        ats, total, ml = side('ATS'), side('TOTAL'), side()
        total['model_prob'] = .85
        self.assertEqual(select_pick_lambda(**total).disposition,'SELECT')
        ml['model_prob'] = ml['quote']['away_p'] = .72
        out, issued = evaluate_sides([ats, total, ml, dict(ml,status='LIVE')])
        self.assertEqual(len(issued), 4)
        self.assertEqual([d.reason for d in out[:3]], ['FIT_QUARANTINE']*3)
        self.assertEqual(out[-1].disposition,'LIVE_HOLD')
        self.assertTrue(all(not x.action and x.official_units == 0 for x in out))

    def test_revisions_dont_inflate_gates_or_training(self):
        r = sample(2)
        revision = dict(r,snapshot_hash='other',issued_at='2026-12-02T16:01:00Z')
        stats,pred = run_oos_lambda_audit([revision, sample(3), r, sample()],
                                          first_test_date='2026-12-02', n_boot=99)
        self.assertEqual(stats[0]['n_picks'],2)
        self.assertEqual(stats[0]['revisions'],1)
        self.assertEqual(pred[0]['snapshot_hash'],'2')
        self.assertEqual(pred[1]['train_rows'],2)
        self.assertFalse(stats[0]['bh_pass'])

    def test_missing_receipts_and_poststart_issues_hold(self):
        date = '2026-12-01'
        for rows in ([], [{}], [dict(sample(),outcome=True)], [dict(sample(),date='2026-12-02')],
                     [dict(sample(),issued_at=date+'T22:00Z',expires_at=date+'T23:00Z')]):
            report = audit_retained(rows,first_test_date=date)
            self.assertEqual(report['status'],'HOLD')
            self.assertFalse(report['action'])
            self.assertFalse(report['buckets'])

    def test_models_remain_separate_and_no_fit_dates_retained(self):
        rows = [sample(), dict(sample(2),model_id='other'), sample(3)]
        stats, p = run_oos_lambda_audit(rows,first_test_date='2026-12-02',n_boot=99)
        self.assertEqual(len(stats),2)
        self.assertEqual([r['train_rows'] for r in p],[1,0])
        self.assertEqual(p[-1]['brier_delta'],0)
        self.assertEqual(stats[-1]['unavailable_dates'],['2026-12-02'])
        self.assertFalse(any(s['approved'] for s in stats))
