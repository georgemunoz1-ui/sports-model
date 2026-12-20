import json
import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path
from unittest.mock import patch
from scripts import fixture_recovery as f

class Recovery(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        self.rows = [dict(event_id=str(i), action_authority=False) for i in range(3)]
        self.meta = dict(status='VERIFIED_NATIVE_OUTPUT', verified_event_ids=['0','1','2'],
                         provenance_sha256='ok',card='card.json')
    def run_stage(self, sport):
        data = json.dumps(dict(forecasts=self.rows)).encode()
        (self.root/'card.json').write_bytes(data)
        self.meta.update(stage=sport, card_sha256=f.digest(data))
        f.journal(self.root,self.meta)
        index = self.root/'recovery-journal/index.json'
        if not index.exists():
            index = next(index.parent.glob('incomplete-*.json'))
        return json.loads(index.read_bytes())['events']
    def test_each_sport_and_repeat(self):
        for league in f.LEAGUES:
            with tempfile.TemporaryDirectory() as tmp:
                self.root=Path(tmp)
                first=self.run_stage(league)
                self.assertEqual(first,self.run_stage(league))
                self.assertEqual(['RETAINED']*3,[r[0] for r in first.values()])
    def test_bad_row_isolation(self):
        self.rows[1]['action_authority']=True
        self.assertEqual(['RETAINED','ERROR','RETAINED'],[r[0] for r in self.run_stage('nba').values()])
    def test_hold(self):
        self.meta['status']='BLOCKED_OR_FAILED'
        self.assertEqual(self.run_stage('cbb')['1'][0],'HELD')
    def test_direct(self):
        row=dict(event_id='e',model_id='nfl.integrated_context.qb.v1.research',
                 diagnostics=dict(event=dict(event_id='e'),selected_arm='qb',
                 arms={k:dict(prediction=dict(total_points=v)) for k,v in zip(
                   ('base','qb','availability','combined'),(45,44,55,54))}))
        self.assertEqual(f.qb_total(row)['qb_direct_points'],44)
        row['diagnostics']['selected_arm']='combined'
        with self.assertRaises(ValueError):f.qb_total(row)
    def test_capture(self):
        from scripts import capture_availability_reports as cap
        game=dict(event_id='NBA:19',home_team='A',away_team='B',home_id=1,away_id=2,start_time_utc='2030-01-01T00:00:00Z')
        with patch.object(cap,'capture',side_effect=[TimeoutError(),dict(status='FAILED',reason='X')]) as fetch:
            result=cap.collect('nba',[game],self.root)
            self.assertEqual(fetch.call_count,2)
            self.assertEqual(result['NBA:19']['hold']['reason'],'X')
