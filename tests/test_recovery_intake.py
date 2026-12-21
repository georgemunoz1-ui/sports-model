import hashlib
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from scripts import recovery_intake as ri


def digest(raw):
    return hashlib.sha256(raw).hexdigest()


class TestRecoveryIntake(unittest.TestCase):
    def setUp(self):
        t = TemporaryDirectory()
        self.addCleanup(t.cleanup)
        self.root = Path(t.name)
        self.c = self.root / 'catalog.json'
        self.rows = {}
        self.slot = ri.SLOTS[0]
        for i, s in enumerate(ri.SLOTS):
            raw = f'test {s}'.encode()
            (self.root / (s + '.report')).write_bytes(raw)
            self.rows[s] = dict(event_id=f'e{i//2}',team_id=f't{i}',
                start_utc='2026-08-25T23:00:00Z', published_utc='2026-08-25T20:00:00Z',
                captured_utc='2026-08-25T21:00:00Z', url='https://www.wnba.com/example',
                report_sha256=digest(raw), section_bytes=[0,len(raw)],section_sha256=digest(raw))

    def run_case(self, pin=None):
        raw = json.dumps(dict(schema='rj005.catalog.v1',slots=self.rows)).encode()
        self.c.write_bytes(raw)
        return ri.inspect_wnba(self.c,pin or digest(raw),self.root,ri.utc('2026-09-01T00:00:00Z'))

    def test_archive(self):
        self.rows[self.slot]['captured_utc']='2026-08-26T01:00:00Z'
        r=self.run_case()
        self.assertEqual(r[self.slot], 'ARCHIVE_ONLY')
        self.assertEqual(list(r.values()).count('PRESTART_REVIEW_REQUIRED'),5)

    def test_untrusted_catalog(self):
        with self.assertRaisesRegex(ValueError,'DIGEST_MISMATCH'):
            self.run_case('0'*64)

    def test_partial(self):
        self.rows.pop(self.slot)
        with self.assertRaisesRegex(ValueError,'INCOMPLETE_COHORT'):
            self.run_case()

    def test_duplicate(self):
        self.rows[ri.SLOTS[1]]=self.rows[self.slot]
        self.assertIn('REPEATED_TEAM_EVENT',self.run_case()[ri.SLOTS[1]])

    def test_invalid(self):
        for k,v in [('url','https://wnba.com.test/fake'),('published_utc','2026-08-26T11:00:00Z'),
                    ('section_bytes',[1,1]),('section_sha256','bad'),('report_sha256','bad')]:
            with self.subTest(field=k):
                old=self.rows[self.slot][k]
                self.rows[self.slot][k]=v
                self.assertTrue(self.run_case()[self.slot].startswith('BLOCKED'))
                self.rows[self.slot][k]=old

    def test_absent(self):
        r=ri.audit(self.root)
        self.assertEqual(len(r['RJ-005']),6)
        self.assertTrue(r['RJ-006'].startswith('BLOCKED'))
        self.assertFalse(r['credited_units'] or r['action_authority'] or r['publication'] or r['registration'])

    def test_tampered_registry(self):
        self.c.write_text('{}')
        with self.assertRaisesRegex(ValueError,'DIGEST_MISMATCH'):
            ri.inspect_nfl(self.c)

    def test_same_section_cannot_bind_different_teams(self):
        slot = ri.SLOTS[1]
        self.rows[slot] = dict(self.rows[self.slot], team_id='other')
        (self.root/(slot+'.report')).write_bytes((self.root/(self.slot+'.report')).read_bytes())
        result = self.run_case()
        self.assertTrue(all(result[s].startswith("BLOCKED") for s in (slot,self.slot)))

    def test_contradictory_tip_times(self):
        self.rows[self.slot]['start_utc']='2026-08-25T23:15:00Z'
        result = self.run_case()
        for slot in ri.SLOTS[:2]:
            self.assertEqual(result[slot], 'BLOCKED CONFLICTING_TIP')
