import unittest
from statistics import NormalDist
from .market_research import fit_ladder, ridge_residual, near_select, cusum, markouts


def clock(day, hour, minute=0):
    return f'2026-01-{day:02d}T{hour:02d}:{minute:02d}:00Z'


def row(day):
    return dict(event_id=f'e{day}', league='NFL', market_type='ATS', side='away',
                settlement_id='full', source='test', devig_method='power',
                snapshot_hash=f'snapshot-{day}', quote_role='DECISION', line=-.5,
                captured_at=clock(day, 9), issued_at=clock(day, 10), expires_at=clock(day, 11),
                start_time_utc=clock(day, 12), frozen_at=clock(day, 8), model_id='test-v1',
                fair_prob=.5, model_prob=.6)


def grades():
    return [dict(row(i), outcome=1, resolved_at=clock(i, 16), actual=4, native_mean=1,
                 native_sd=1, disposition='NO_LEAN', reason='offered_threshold',
                 blended_prob=.53, net_offered_prob=.52, min_edge_pp=1.5) for i in (1, 2)]


class MarketTests(unittest.TestCase):
    def test_ladder(self):
        ladder = [dict(row(1), line=-x, fair_prob=NormalDist().cdf((4-x)/10))
                  for x in (-1.5, .5, 4.5, 7.5)]
        result = fit_ladder(ladder, as_of=clock(1, 10))
        self.assertAlmostEqual(result['mean'], 4)
        self.assertAlmostEqual(result['sd'], 10)
        self.assertFalse(result['joint_available'])
        for changes in (dict(source='other'), dict(line=-1), dict(fair_prob=.95),
                        dict(quote_role='CLOSE'), dict(snapshot_hash='other')):
            bad = ladder[:-1]+[dict(ladder[-1], **changes)]
            self.assertEqual(fit_ladder(bad, as_of=clock(1, 10))['status'], 'HOLD')

    def test_ridge(self):
        opts = dict(as_of=clock(3, 10), min_games=2, penalty=1.)
        r = ridge_residual(grades(), row(3), **opts)
        self.assertAlmostEqual(r['beta'], .1/1.02)
        self.assertEqual(ridge_residual([dict(v, closing_prob=.9) for v in grades()], row(3), **opts), r)
        for change in (dict(resolved_at=clock(3, 10)), dict(quote_role='CLOSE'),
                       dict(event_id='e3'), dict(model_id='v2'), dict(frozen_at=clock(3, 10))):
            a, b = grades()
            self.assertEqual(ridge_residual([a, dict(b, **change)], row(3), **opts)['status'], 'HOLD')

    def test_near(self):
        a, b = grades()
        r = near_select([a, dict(b, disposition='LIVE_HOLD')], as_of=clock(3, 10), max_shortfall_pp=1)
        self.assertEqual((r['n_near'], r['wins'], r['trained']), (1, 1, False))

    def test_controls(self):
        opts = dict(k=.5, h=2, brier_scale=.01, min_games=2, as_of=clock(3, 10))
        a, b = grades()
        r = cusum([dict(b, actual=-1), a], **opts)
        self.assertEqual(r['first_alarm']['event_id'], 'e1')
        self.assertEqual(r['status'], 'HOLD')
        q = cusum([dict(v, actual=1, model_prob=.3) for v in grades()], **opts)
        self.assertGreater(q['first_alarm']['excess'], 2)
        for data in ([a], [a, a], [a, dict(b, native_sd=0)], [a, dict(b, actual=float('nan'))]):
            self.assertEqual(cusum(data, **opts)['status'], 'HOLD')

    def test_markouts(self):
        ticks = [dict(row(1), captured_at=clock(1, 10, i), issued_at=clock(1, 10, i),
                      fair_prob=.5+i/100, snapshot_hash=f'tick{i}', quote_role='MARKOUT')
                 for i in (2, 8)]
        opts = dict(as_of=clock(1, 11), horizons_seconds=[300, 600])
        result = markouts(row(1), ticks, **opts)
        self.assertAlmostEqual(result['marks'][0]['change_pp'], 2)
        self.assertAlmostEqual(result['marks'][1]['change_pp'], 8)
        self.assertFalse(result['action'])
        for changes in (dict(line=-1.5), dict(expires_at=clock(1, 10, 4)), dict(quote_role='CLOSE')):
            bad = [dict(ticks[0], **changes), ticks[1]]
            self.assertEqual(markouts(row(1), bad, **opts)['status'], 'HOLD')

    def test_close_grade_only(self):
        from .market_research import grade_close
        r = grades()[0]
        close = dict(row(1), quote_role='CLOSE', snapshot_hash='close', fair_prob=.7,
                     captured_at=clock(1, 11), issued_at=clock(1, 11), expires_at=clock(1, 12))
        result = grade_close(r, close, as_of=clock(1, 17))
        self.assertAlmostEqual(result['close_brier'], .09)
        self.assertEqual(grade_close(r, close, as_of=clock(1, 13))['status'], 'HOLD')

    def test_lead_lag(self):
        from .market_research import lead_lag
        samples = []
        for i in (1, 2, 3):
            a = dict(row(i), issued_at=clock(i, 9), snapshot_hash='before')
            b = dict(row(i), captured_at=clock(i, 10), fair_prob=.5+i/100)
            c = dict(row(i), source='follower', captured_at=clock(i, 10))
            tick = dict(c, quote_role='MARKOUT', captured_at=clock(i, 10, 4),
                        issued_at=clock(i, 10, 4), snapshot_hash='tick', fair_prob=.5-i/100)
            samples.append(dict(leader_before=a, leader_now=b, follower_now=c, follower_ticks=[tick]))
        opts = dict(as_of=clock(4, 10), min_games=3, horizons_seconds=[300])
        self.assertAlmostEqual(lead_lag(samples, **opts)['horizons'][0]['correlation'], -1)
        self.assertEqual(lead_lag(samples[:2], **opts)['status'], 'HOLD')
