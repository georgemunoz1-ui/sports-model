"""Fixture-only tests for the same-arm diagnostic sidecar."""
import hashlib
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from scripts import nfl_contract_products as products
from scripts import daily_card_workflow as daily
from . import nfl_joint as joint

DAY = '2026-12-20'
CUTOFF = DAY+'T17:00:00Z'
EVENT = dict(event_id='2026_15_XX_YY', week=15, away_team='XX', home_team='YY',
             start_time_utc=DAY+'T18:00:00Z')
P = dict(home_win=.4, home_margin=0, total_points=40)
SOURCE = hashlib.sha256(b'{}').hexdigest()


def quotes():
    return [dict(product=k, side=side, line=line, american_odds=price, provider='DraftKings',
                 source_sha256=SOURCE, provider_event_id='123', retrieved=CUTOFF, observed=None,
                 kind='contract', settlement='FULL_GAME_OT_REGULAR', home='YY', away='XX',
                 event_start=EVENT['start_time_utc'], clock_basis='RETRIEVAL_ONLY')
            for k,side,line,price in [('moneyline','HOME',None,-150),('moneyline','AWAY',None,130),
                                      ('margin','HOME',-1,-110),('margin','AWAY',1,-110),
                                      ('total','OVER',40,-110),('total','UNDER',40,-110)]]


def parent():
    d = dict(model_id=joint.MODEL_ID, selected_arm='qb', identity='a'*64, features={},
             event=EVENT, cutoff_utc=CUTOFF, market_input=False, research_only=True,
             mode='research_pregame', action_authority=False, prediction=P, arms={'qb':{'prediction':P}},
             model_artifact_sha256=joint.MODEL_SHA256)
    return dict(EVENT, forecast_status='FORECAST_GENERATED', model_id=joint.MODEL_ID, diagnostics=d,
                model_input_snapshot={}, input_snapshot_hash=joint.digest({}),
                model_state_config_hash=joint.MODEL_SHA256)


class JointTests(unittest.TestCase):
    def test_pool(self):
        residuals, tie = joint.qb_pool()
        self.assertEqual(len(residuals),1871)
        self.assertAlmostEqual(tie,6.5/1872)

    def test_parent(self):
        row = parent()
        self.assertEqual(joint.validate_parent(row,EVENT,CUTOFF),P)
        row['diagnostics']['selected_arm'] = 'combined'
        with self.assertRaisesRegex(ValueError,'QB_PARENT_BINDING'):
            joint.validate_parent(row,EVENT,CUTOFF)

    def test_conflicts(self):
        for i,changes in [(0,dict(american_odds=180)),(1,dict(provider='other')),
                          (2,dict(line=-1.5)),(4,dict(source_sha256='0'*64)),
                          (5,dict(observed=CUTOFF))]:
            with self.subTest(i=i):
                q = quotes()
                q[i].update(changes)
                self.assertRaises(ValueError,joint.paired_quotes,q,EVENT,CUTOFF,.4)
        self.assertRaises(ValueError,joint.paired_quotes,quotes()[:-1],EVENT,CUTOFF,.4)

    def test_exact_joint(self):
        pairs, info = joint.paired_quotes(quotes(),EVENT,CUTOFF,.4)
        self.assertEqual(info['flag'],'FIT_QUARANTINE')
        # Symmetric residual pairs. Independent team rounding produces
        # 21–20, 19–20 and 20–20, with mass .36, .54 and .10.
        pool = ([(.51,.49),(-.51,-.49),(0.,0.)]*40,.1)
        markets = joint.settle(P,pool,pairs)['markets']
        self.assertAlmostEqual(markets['moneyline']['HOME']['win'],.36)
        self.assertAlmostEqual(markets['moneyline']['AWAY']['push'],.10)
        self.assertAlmostEqual(markets['margin']['AWAY']['push'],.36)
        self.assertAlmostEqual(markets['total']['UNDER']['win'],.54)
        for sides in markets.values():
            a,b = sides.values()
            self.assertAlmostEqual(a['win'],b['loss'])
            self.assertAlmostEqual(a['push'],b['push'])
            self.assertAlmostEqual(a['win']+a['push']+a['loss'],1)

    def test_stage(self):
        for state in (False,True,None):
            with self.subTest(qb_out=state), tempfile.TemporaryDirectory() as temp:
                stage = Path(temp)
                card = dict(card_date=DAY, as_of_utc=CUTOFF, generated_at_utc=CUTOFF, forecasts=[parent()])
                path = stage/'card/diagnostic_card.json'
                daily.write(path,card)
                daily.write(stage/'card/fresh_run_receipt.json',dict(forecast_consumption_verified=True,
                            card_sha256=daily.digest(path),market_overlay_enabled=False,action_authority=False))
                daily.write(stage/'schedule.json',dict(date=DAY,games=[EVENT]))
                teams = {k:dict(qb_linked=True,scheduled_qb_inactive=None,scheduled_qb_out=state)
                         for k in ('XX','YY')}
                evidence = dict(teams=teams,reasons=['STARTERS_UNCONFIRMED'],weekly_verified=True)
                daily.write(stage/'nfl-personnel.json',dict(date=DAY,cutoff_utc=CUTOFF,
                            schema='sports.nfl.personnel_evidence.v1',action_authority=False,
                            events={EVENT['event_id']:evidence}))
                raw = stage/'operational/raw'/(SOURCE+'.json')
                raw.parent.mkdir(parents=True)
                raw.write_bytes(b'{}')
                with (patch('scripts.daily_nfl_recovery.verify_recovered_winner_scope'),
                      patch.object(daily,'verify_manifest'), patch.object(daily,'captured_schedule',return_value=([],{})),
                      patch.object(daily,'now',return_value=daily.instant(CUTOFF)),
                      patch.object(products,'quotes_for_event',return_value=quotes())):
                    result = products.build_joint_stage(DAY,stage,stage,card)
                self.assertEqual(result['nfl_joint_count'],int(state is False))
                r = daily.read(stage/result['nfl_joint_path'])['events'][EVENT['event_id']]
                self.assertEqual(r['status'],'HOLD')
                self.assertFalse(r['action_authority'])
                self.assertEqual(r['personnel_reasons'],['STARTERS_UNCONFIRMED'])
                self.assertEqual(bool(r['markets']),state is False)
                self.assertEqual(card,daily.read(path))
