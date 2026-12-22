"""Offline navigation checks. No forecast imports or network activity."""
import argparse
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from scripts import feature_map as fm


class TestMap(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.routes = fm.read(fm.DOC/'routes.json')
        cls.fields = fm.groups()
        cls.reviews = fm.read(fm.DOC/'reviews.json')
        cls.tracked = set(fm.git('ls-files').splitlines())

    def select(self, query='', **kw):
        options = dict(query=query, id=None, file=None, track=None, market=None)
        options.update(kw)
        return [r['id'] for r in fm.select(self.routes,self.fields,argparse.Namespace(**options))]

    def test_compiled_source_contract(self):
        command = [sys.executable, str(fm.ROOT/'scripts/feature_map.py')]
        result = json.loads(subprocess.check_output(command+['--check']))
        self.assertEqual(result['routes'],len(self.routes))
        self.assertEqual(fm.read(fm.DOC/'fields.json'),self.fields)
        self.assertIn('nfl-context',self.select('report_missing_count',track='NFL'))
        self.assertNotIn('nfl-qb',self.select('report_missing_count'))
        self.assertIn('nfl-base',self.select('wind_mph'))
        self.assertIn('cfb-eff',self.select('home_pass_epa',track='CFB'))
        self.assertIn('availability',self.select('away_uncertain',market='ATS'))
        self.assertNotIn('availability',self.select('away_uncertain',market='TOTAL'))
        self.assertNotIn('cfb',self.select(track='FCS'))
        self.assertNotIn('news',self.select('qb_limited',track='NHL'))
        self.assertIn('news',self.select('qb_limited',track='FBS'))

    def test_missing_files_and_unmapped_workflow_rejected(self):
        for paths in (self.tracked-{'scripts/slate_draws.py'},self.tracked|{'.github/workflows/new.yml'}):
            with self.assertRaises(ValueError):
                fm.validate(self.routes,self.fields,self.reviews,paths)

    def test_reverse_lookup_and_role(self):
        self.assertIn('register',self.select(file='scripts/register_daily_card.py'))
        self.assertIn('nfl-context',self.select(file='tests/test_nfl_flip_contract.py'))
        cmd = [sys.executable,str(fm.ROOT/'scripts/feature_map.py'),'--agent','personnel','--json']
        output = json.loads(subprocess.check_output(cmd))
        self.assertEqual([x['id'] for x in output['handoffs']],['personnel'])
        self.assertEqual(output['scope'],'SOURCE_ONLY')
        self.assertFalse(output['action_authority'])
        self.assertFalse(output['automatic_promotion'])
        self.assertIn('214',str(output['review_snapshots']))

    def test_inventory_and_review_separation(self):
        self.assertEqual(next(fm.inventory(['models/current/cfb.py'],'feature_row'))['path'],
                         'models/current/cfb.py')
        # Numerical code now has a scoped route. Preserve the earlier review snapshot.
        live = {r['id'] for r in self.routes if any('shadow_council/' in p for p in r['sources'])}
        self.assertEqual(live, {'council-lab'})
        self.assertEqual(self.select(file='research/shadow_council/freeze.py'), ['council-lab'])
        self.assertEqual(self.select(file='.github/workflows/council-lab.yml'), ['council-lab'])
        self.assertIn(214,{entry['number'] for entry in self.reviews})

    def test_supplementary_source_coverage(self):
        self.assertIn('nfl-state',self.select(file='models/nfl/contextual/operating.py'))
        self.assertIn('margins',self.select(file='pipelines/margins/nhl.py'))
        synthetic={'models/example.py','tests/test_example.py','research/tests/helpers.py'}
        self.assertEqual(fm.coverage(self.routes,synthetic)['unassigned'],['models/example.py'])
        self.assertEqual(fm.coverage(self.routes,{'models/nfl/contextual/operating.py'})['unassigned'],[])

    def test_offline_html(self):
        with tempfile.TemporaryDirectory() as tmp:
            dest=Path(tmp)/'map.html'
            cmd=[sys.executable,str(fm.ROOT/'scripts/feature_map.py'),'--html',str(dest)]
            subprocess.run(cmd,check=True)
            html=dest.read_text()
            self.assertNotIn('__PAYLOAD__',html)
            self.assertNotIn('<script src=',html)
            self.assertIn('report_missing_count',html)
            self.assertIn('nfl.integrated_context.qb.v1.research',html)


if __name__=='__main__':
    unittest.main()
