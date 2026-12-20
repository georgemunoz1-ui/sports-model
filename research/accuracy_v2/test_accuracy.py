import unittest
from dataclasses import replace
from .live_margin import compute_live_margin_rw as live, settlement, ingest, reconcile
from .select_pick import evaluate_sides, LambdaBucket
from .diagnostics import compare, joint_settlement, shrink_epa, residual_audit, pace_ot_audit
from .oos_audit import run_oos_lambda_audit


class Tests(unittest.TestCase):
    def test_clock(self):
        r = live('NFL',6,4.5,32,-3)
        self.assertAlmostEqual(r['away_win_prob'],.64249967266)
        self.assertAlmostEqual(reconcile(r,-6.5,.743)['implied_minus_file_margin'],5.4375)
        self.assertAlmostEqual(r['wpl'][1],.04037264814)
        self.assertEqual(live('NBA',0,0,60)['sd_remaining'],11.5)
        self.assertEqual(live('NHL',0,0,60)['sd_remaining'],1.8)
        for k in ('WNBA','MLS','CFB-FBS','CFB-FCS','MLB','unknown'):
            self.assertRaises(ValueError,live,k,0,0,12)
        self.assertEqual(live('MLB',0,0,outs_remaining=27,full_game_sd=4)['f'],.5)

    def test_lines(self):
        for target in [-19,31,37,3.5]:
            s = settlement(3,10,target)
            self.assertAlmostEqual(sum(s['wpl']),1)
            self.assertEqual(s['wpl'][1]==0,target==3.5)
        self.assertIsNone(live('NFL',3,0,0,-3)['fair_decimal'])
        self.assertEqual(live('NFL',0,0,0)['away_win_prob'],.5)
        self.assertRaises(ValueError,settlement,0,1,2.25)

    def test_guard(self):
        self.assertEqual(ingest(.743,.257,4.5),'CONFLICT_UNRESOLVED')
        self.assertEqual(compare(.52,.4,.42,.62,3),'FIT_QUARANTINE')
        self.assertEqual(compare(.48,.6,.62,.42,-3),'FIT_QUARANTINE')
        self.assertEqual(shrink_epa(.2,100,0,100),.1)

    def test_joint(self):
        s = joint_settlement([(20.51,20.49),(21,21)],-1,41)
        self.assertEqual(s['away_ats'],(0,.5,.5))
        self.assertEqual(s['over'],(.5,.5,0))
        self.assertEqual(s['away_ml'],(.5,.5,0))

    def test_side_cap(self):
        b = LambdaBucket('NBA','ML',200,100,.5,.1,-.001,True,-.02,model_id='m',model_version='v1',settlement_id='full')
        self.assertFalse(replace(b,brier_d_ci_hi=0).approved)
        self.assertFalse(replace(b,lam_fold_ci_lo=0).approved)
        self.assertFalse(replace(b,n_games=99).approved)
        r = dict(event_id='e',league='NBA',market_type='ML',side='away',status='FRESH',
                 model_prob=.8,fair_prob=.5,best_offered_prob=.51,net_offered_prob=.55,bucket=b,
                 preferred=True,push=0.,model_id='m',model_version='v1',settlement_id='full')
        r['quote'] = dict(r, source='DraftKings',snapshot_hash='h',
                          issued_at='2026-12-20T16:00Z',captured_at='2026-12-20T15:59Z',
                          expires_at='2026-12-20T16:02Z',start_time_utc='2026-12-20T20:00Z')
        out,issued = evaluate_sides([r,dict(r,market_type='ATS',bucket=replace(b,market_type='ATS'),
                                           model_prob=.7,line=3,quote=dict(r['quote'],market_type='ATS',line=3)),dict(r,status='LIVE')])
        self.assertEqual(len(issued),3)
        self.assertEqual([x.disposition for x in out],['SELECT','NO_LEAN','LIVE_HOLD'])
        self.assertAlmostEqual(out[0].roi_pct,100*((2/3)/.55-1))
        self.assertFalse(any(x.action or x.official_units for x in out))

    def test_walk(self):
        rows = []
        for i in range(1,6):
            day = f'2026-12-0{i}'
            rows.append(dict(date=day,resolved_on=day,event_id=str(i),side='away',league='NFL',
                             market_type='ML',model_id='m',model_version='v1',settlement_id='full',
                             issued_at=day+'T16:00Z',captured_at=day+'T15:59Z',
                             expires_at=day+'T16:02Z',start_time_utc=day+'T20:00Z',
                             resolved_at=day+'T23:00Z',snapshot_hash=str(i),model_prob=.7,fair_prob=.5,outcome=1))
        rows[0]['resolved_on']='2026-12-05'
        rows[0]['resolved_at']='2026-12-05T23:00Z'
        def run():
            return run_oos_lambda_audit(rows,first_test_date='2026-12-03',n_boot=99)
        stats,p = run()
        self.assertEqual(p[0]['train_rows'],1)
        self.assertEqual(stats[0]['n_picks'],3)
        self.assertFalse(stats[0]['approved'])
        rows[-1]['outcome']=0
        self.assertEqual(stats[0]['lam_by_date'],run()[0][0]['lam_by_date'])
        rows.append(rows[-1])
        self.assertRaises(ValueError,run)

    def test_residuals(self):
        r = dict(league='CBB',event_id='e',pregame=True,period='REG',native_margin=1,actual_margin=2)
        self.assertIsNone(residual_audit([r])['CBB']['sd'])
        self.assertRaises(ValueError,residual_audit,[r,r])
        r.update(date='2026-12-20',ot=True,pace=71,native_total=150,actual_total=168,challenger_total=153)
        self.assertEqual(pace_ot_audit([r],'2026-12-20')[(70,True)]['delta_mae'],-3)
