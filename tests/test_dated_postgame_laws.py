"""A different dated board, raw receipt, missing result, and tampered source."""
import hashlib
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
from zipfile import ZipFile

from scripts import canonical_results as canonical
from scripts.postgame_law_diagnostics import diagnose, freeze_hosted


DAY = '2026-02-21'
START = DAY+'T21:00:00Z'
ISSUED = DAY+'T18:00:00Z'
CAPTURE = DAY+'T23:50:00Z'
SETTLEMENT = 'FULL_GAME_OT'
EVENT = 'NBA:123'


def board_zip(destination, *, archived_date=DAY, tamper=False, timing='PRE_START',
              league='nba', event=EVENT, home='H', away='A', settlement=SETTLEMENT,
              start=START, issued=ISSUED):
    member = f'native/{league}/forecast_review.json'
    snapshot = {'side':'OVER','product':'total','line':201.5,'settlement':settlement,
                'home':home,'away':away,'event_start':start,'retrieved':issued}
    contract = {'snapshot':snapshot,'probabilities':{'win':.75,'push':0.}}
    native = {'rows':[{'event_id':event,'home':home,'away':away,'timing':timing,'products':{'total':
              {'model_id':league+'.test','support':[200,205], 'masses':[.25,.75],'settlement':settlement}}}],
              'parent_writer_utc':issued}
    board = [{'event_id':event,'league':league,'home':home,'away':away,'start_utc':start,
              'forecast_review':member,'verified_pregame':True,'total_forecast':'Over 201.5 (-110)',
              'exact_contracts':json.dumps([contract])}]
    report = {'date':archived_date,'board_rows':1,'schema':'sports.daily_card_aggregate.v1',
              'full_slate_certified':False,'status':'RESEARCH_ONLY'}
    members = {k:json.dumps(v).encode() for k,v in (('board.json',board),('report.json',report),(member,native))}
    manifest = {k:hashlib.sha256(v).hexdigest() for k,v in members.items()}
    if tamper:
        manifest[member] = '1'*64
    with ZipFile(destination,'w') as z:
        for k,v in members.items():
            z.writestr(k,v)
        z.writestr('manifest.json',json.dumps(manifest))


def captured_bytes(url):
    kind = {'completed':True,'state':'post','name':'STATUS_FINAL'}
    teams = [{'homeAway':s,'score':str(v),'team':{'displayName':t}} for s,t,v in
             [('home','H',109),('away','A',100)]]
    game = {'id':'123','date':START,'competitions':[{'competitors':teams,'status':{'type':kind,'period':4}}]}
    return json.dumps({'events':[game] if 'dates=20260221' in url else []}).encode(), CAPTURE


class DatedDiagnosticTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.path = Path(temp.name)
        self.board = self.path/'aggregate.zip'
        board_zip(self.board)

    def test_fresh_read_only_capture_and_relocated_verified_replay(self):
        with patch.object(canonical,'_fetch',side_effect=captured_bytes):
            packet=freeze_hosted(self.board,DAY,capture_dir=self.path/'capture')
        results_path=self.path/'capture'/'results.json'
        replay=freeze_hosted(self.board,DAY,results_path=results_path)
        self.assertEqual(packet,replay)
        report=diagnose(replay)
        self.assertEqual(report['dated_aggregate']['slate_date'],DAY)
        self.assertEqual(report['result_dispositions'],{'FINAL':1})
        self.assertEqual(report['report_status'],'ALL_ISSUED_CONTRACTS_GRADED')
        self.assertEqual(report['fixture_contracts'][0]['actual'],209)
        raw_files=list((results_path.parent/'raw').glob('*.json'))
        for f in raw_files:
            f.write_bytes(b'{}')
        with self.assertRaisesRegex(ValueError,'RESULT_RAW_HASH_MISMATCH'):
            freeze_hosted(self.board,DAY,results_path=results_path)

    def test_nfl_regular_ot_contract_requires_bound_provider_season_and_week(self):
        # Synthetic byte-level provider responses exercise the native canonical NFL event convention.
        day = '2025-09-14'
        start, issued, captured = (day+'T'+t for t in ('17:00:00Z','16:00:00Z','22:00:00Z'))
        event = '2025_02_HOU_PIT'
        board_zip(self.board, archived_date=day, league='nfl', event=event, home='PIT', away='HOU',
                  settlement='FULL_GAME_OT_REGULAR', start=start, issued=issued)
        for phase, week, expected in ((2, 2, 'GRADED'), (3, 2, 'UNSUPPORTED_SETTLEMENT'), (2, 3, 'BLOCKED')):
            with self.subTest(phase=phase,week=week):
                teams = [{'homeAway':side,'score':str(score),'team':{'abbreviation':team}} for side, score, team in
                         (('away',17,'HOU'),('home',20,'PIT'))]
                game = {'id':'777','date':start,'season':{'year':2025,'type':phase},'week':{'number':week},
                        'competitions':[{'competitors':teams,'status':{'period':5,'type':
                                        {'name':'STATUS_FINAL_OT','state':'post','completed':True}}}]}
                def response(url):
                    return json.dumps({'events':[game] if 'dates=20250914' in url else []}).encode(), captured
                with patch.object(canonical,'_fetch',side_effect=response):
                    packet=freeze_hosted(self.board,day,capture_dir=self.path/f'capture-{phase}-{week}')
                graded=diagnose(packet)['fixture_contracts'][0]
                self.assertEqual(graded['status'],expected)
                if expected == 'GRADED':
                    self.assertEqual((graded['actual'],packet['fixtures'][event]['score_period']),(37,'FULL_GAME'))
                else:
                    self.assertNotIn('actual',graded)

    def test_missing_pending_and_blocked_have_separate_dispositions(self):
        results_path=self.path/'results.json'
        for status in ('MISSING_RESULT','PENDING','BLOCKED'):
            rows=[] if status=='MISSING_RESULT' else [{'event_id':EVENT,'status':status,'reason':'test'}]
            results_path.write_text(json.dumps(rows))
            report=diagnose(freeze_hosted(self.board,DAY,results_path=results_path))
            self.assertEqual(report['report_status'],'PARTIAL')
            self.assertEqual(report['fixture_contracts'][0]['status'],status)
            self.assertEqual(report['by_product'][0]['graded'],0)
            self.assertEqual(report['by_product'][0]['pending'],int(status=='PENDING'))
            self.assertEqual(report['by_product'][0]['ungraded'],1)

    def test_wrong_date_damaged_aggregate_and_late_issue_are_blocked(self):
        results_path=self.path/'results.json'
        results_path.write_text('[]')
        for kwargs,reason in (({'archived_date':'2026-02-20'},'identity mismatch'),
                              ({'tamper':True},'digest mismatch'),
                              ({'timing':'POST_START_REPLAY'},'issue time')):
            board_zip(self.board,**kwargs)
            with self.assertRaisesRegex(ValueError,reason):
                freeze_hosted(self.board,DAY,results_path=results_path)


if __name__=='__main__':
    unittest.main()
