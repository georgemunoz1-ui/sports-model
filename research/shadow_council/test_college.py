import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from . import college as c


class OfflineHistory(unittest.TestCase):
    def setUp(self):
        self.card = dict(day='2026-12-21', built='2026-12-21T18:00:00Z', authority=False,
                         run='1', revision='f'*40, games=[dict(league='FBS',id='100',hid='12',
                         aid='14',neutral=True,start='2026-12-21T21:00:00Z')])
        self.clock = c.daily.instant(self.card['built'])
        self.rows = [dict(home_division='fbs',away_division='fbs',season=2026,game_id=i,
                          home_id=12,away_id=14,start_date=f'2026-10-{i:02}T20:00:00Z',
                          start_time_tbd=False,season_type='regular',completed=True,neutral_site=False,
                          home_points=21,away_points=14) for i in range(1,25)]
        self.rows.append(dict(self.rows[0], game_id=100, start_date='2026-12-21T21:00:00Z',
                              completed=False, neutral_site=True, season_type='postseason',
                              home_points=None,away_points=None))

    def check(self,league='FBS'):
        return c.extract(self.rows,self.card['games'],league,{'100','99'},2026,self.clock)

    def test_scope(self):
        self.rows += [dict(self.rows[0],game_id=99),dict(self.rows[0],game_id=98,away_division='fcs'),
                      dict(self.rows[0],game_id=97,season_type='postseason')]
        self.assertEqual(len(self.check()[0]),24)
        self.card['games'][0]['league']='FCS'
        with self.assertRaises(ValueError):
            self.check('FCS')
        for r in self.rows:
            r.update(home_division='fcs',away_division='fcs')
        self.rows.pop(-2)
        self.assertEqual(len(self.check('FCS')[0]),24)

    def test_leak_and_identity(self):
        for i, change in [(0,dict(start_date='2026-12-22T01:00:00Z')),(0,dict(game_id=2)),
                          (0,dict(home_points=None)),(-1,dict(home_id=7)),
                          (-1,dict(completed=True)),(-1,dict(start_time_tbd=True))]:
            with self.subTest(change=change),patch.dict(self.rows[i],change),self.assertRaises(ValueError):
                self.check()

    def test_same_attempt(self):
        with TemporaryDirectory() as d, patch.dict(os.environ, GITHUB_RUN_ID='1',
                GITHUB_RUN_ATTEMPT='2',VALIDATED_ATTEMPT='2',GITHUB_SHA='f'*40):
            day = self.card['day']
            root = Path(d)/f'evidence-raw-recovery-{day}-1-2'
            bundle = root/day/'recovery'
            p = bundle/'binary/cfb_current.parquet'
            p.parent.mkdir(parents=True)
            p.write_bytes(b'synthetic fixture')
            def save(path, obj):
                path.write_text(json.dumps(obj))
            src = dict(name=p.name,status='CAPTURED',path='binary/'+p.name,
                       url='https://raw.githubusercontent.com/sportsdataverse/cfbfastR-data/main/schedules/parquet/cfb_schedules_2026.parquet',
                       sha256=c.daily.digest(p),retrieved_at_utc='2026-12-21T17:50:00Z')
            save(bundle/'report.json',dict(binary_sources=[src],action_authority=False,
                 source_capture_only=True,created_at_utc='2026-12-21T17:51:00Z'))
            save(bundle/'manifest.json', c.daily.manifest(bundle,'manifest.json'))
            save(root/'stage_receipt.json', dict(schema='sports.daily_card_stage.v1',
                 stage='raw-recovery',status='ACQUIRED',run_id='1',run_attempt='2',
                 code_sha='f'*40,date=day,bundle=day+'/recovery',action_authority=False,
                 bundle_manifest_sha256=c.daily.digest(bundle/'manifest.json'),
                 started_at_utc='2026-12-21T17:49:00Z',finished_at_utc='2026-12-21T17:52:00Z'))
            save(root/'stage_manifest.json', c.daily.manifest(root,'stage_manifest.json'))
            args = (d,self.card,'FBS',{'100'},self.clock)
            with patch.object(c,'read_rows',return_value=self.rows):
                self.assertEqual(c.history(*args)[2]['finals'],24)
                with patch.dict(os.environ,GITHUB_RUN_ATTEMPT='3'),self.assertRaises(ValueError):
                    c.history(*args)
                p.write_bytes(b'changed')
                with self.assertRaises(ValueError):
                    c.history(*args)
