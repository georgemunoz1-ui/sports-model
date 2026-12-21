import json, os, hashlib, tempfile, unittest
from pathlib import Path
from unittest.mock import patch
from scripts.slate_context import reasons, context

class Status(unittest.TestCase):
    def test_context(self):
        with tempfile.TemporaryDirectory() as t, patch.dict(os.environ,GITHUB_RUN_ID='15',GITHUB_RUN_ATTEMPT='1',GITHUB_SHA='head'):
            p=Path(t)/'evidence-cbb-2026-12-21-15-1'
            p.mkdir()
            z=dict(stage='cbb',date='2026-12-21',run_id='15',run_attempt='1',code_sha='head',
                   status='PARTIAL_NATIVE_OUTPUT',fixture_dispositions=[dict(event_id='CBB:1',
                   disposition='HOLD',identity_hold_reason='REVERSED_NEUTRAL_NCAA_EVIDENCE_MISSING')])
            r=p/'stage_receipt.json'
            r.write_text(json.dumps(z))
            (p/'stage_manifest.json').write_text(json.dumps({r.name:hashlib.sha256(r.read_bytes()).hexdigest()}))
            holds=reasons(t,z['date'])
            self.assertTrue(context(dict(league='CBB',id='1'),holds).startswith('REVERSED_NEUTRAL'))
            self.assertNotIn('REVERSED_NEUTRAL',context(dict(league='CBB',id='2'),holds))
            r.write_text('{}')
            self.assertEqual(reasons(t,z['date']),{})
