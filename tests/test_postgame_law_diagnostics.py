"""Frozen comparisons use published contracts and finals only, with distinct source denominators."""
import copy
import hashlib
import json
import unittest
from pathlib import Path
from zipfile import ZipFile

from scripts.postgame_law_diagnostics import diagnose, score_contract, summarize


FIXTURE = Path(__file__).parent / 'fixtures' / 'dec06_postgame_laws.zip'


class FrozenLawDiagnostics(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        actual_sha = hashlib.sha256(FIXTURE.read_bytes()).hexdigest()
        if actual_sha != '3de0d7a411db1c03f12f271414f90dcdad115e612a26927778c9bdd3d966aabd':
            raise ValueError('December 6 frozen fixture evidence changed')
        with ZipFile(FIXTURE) as archive:
            cls.packet = json.loads(archive.read('inputs.json'))
        cls.report = diagnose(cls.packet)
        cls.products = {(row['source'],row['league'],row['product']):row for row in cls.report['by_product']}

    def test_separate_local_and_hosted_populations(self):
        covered = self.report['coverage']
        for source, expected in (('local',62),('hosted',23)):
            for product in ('margin','total'):
                subset = [r for r in covered if r['product']==product and r['source']==source]
                self.assertEqual(sum(r['scheduled'] for r in subset),69)
                self.assertEqual(sum(r['with_contract'] for r in subset),expected)
                self.assertEqual(sum(r['without_contract'] for r in subset),69-expected)
        self.assertNotIn(('hosted','NFL','total'),self.products)
        for level in ('by_product','by_confidence','by_contract'):
            self.assertEqual(sum(r['issued'] for r in self.report[level]),170)

    def test_frozen_nfl_location_and_discrete_coverage(self):
        for product, bias, mae, inside, expected_inside in (
                ('total', 10.0451891674, 14.4927646260, 8, 10.8761372038),
                ('margin', -9.0342789590, 10.5056920867, 11, 10.8890218316)):
            row=self.products[('local','NFL',product)]
            self.assertEqual(row['graded'],12)
            self.assertEqual(row['pending'],0)
            self.assertAlmostEqual(row['signed_error'],bias,places=8)
            self.assertAlmostEqual(row['mae'],mae,places=8)
            self.assertEqual(row['observed_interval_count'],inside)
            self.assertAlmostEqual(row['expected_interval_count'],expected_inside,places=8)

    def test_three_postselected_hosted_cbb_dogs_and_actual_tail_mass(self):
        group=self.report['cbb_hosted_underdogs_ge70']
        self.assertEqual((group['graded'],group['observed_losses'],group['observed_pushes']),(3,3,0))
        self.assertAlmostEqual(group['expected_losses'],.5764663145,places=8)
        self.assertEqual(group['observed_adverse_tail_count'],2)
        self.assertAlmostEqual(group['expected_adverse_tail_count'],.1333738241,places=8)
        fixtures={r['event']:r for r in self.report['fixture_contracts'] if
                  r['source']=='hosted' and r['product']=='margin' and r['event'] in group['events']}
        for event, actual, low, high, expected_cdf in (
                ('CBB:401920800',-35,-42,-3,.1307463730),
                ('CBB:401920812',-78,-57,-18,.0022600834),
                ('CBB:401925868',-25,-22,18,.0313845050)):
            row=fixtures[event]
            self.assertEqual((row['selected_direction_actual'],row['selected_direction_q05'],
                              row['selected_direction_q95']),(actual,low,high))
            self.assertAlmostEqual(row['lower_cdf_at_outcome'],expected_cdf,places=8)

    def test_pending_does_not_dilute_scored_denominators(self):
        c=self.packet['contracts'][0]
        f={**self.packet['fixtures'][c['event']], 'final':'False', 'away_score':'', 'home_score':''}
        pending=score_contract(c,f,self.packet['laws'][c['law']])
        self.assertEqual(summarize([pending]),{'issued':1,'graded':0,'pending':1,'ungraded':1,'dispositions':{'PENDING_FINAL':1}})
        settled=self.report['fixture_contracts'][0]
        group=summarize([settled,pending])
        self.assertEqual((group['issued'],group['graded'],group['pending']),(2,1,1))
        self.assertEqual(group['mae'],settled['absolute_error'])

    def test_integrity_and_exact_quote_checks(self):
        damaged=copy.deepcopy(self.packet)
        x=next(iter(damaged['laws'].values()))
        x['masses'][0]+=0.0001
        with self.assertRaisesRegex(ValueError,'digest mismatch'):
            diagnose(damaged)
        c=self.packet['contracts'][0]
        f=self.packet['fixtures'][c['event']]
        with self.assertRaisesRegex(ValueError,'win/push mass disagrees'):
            score_contract({**c,'line':c['line']+30},f,self.packet['laws'][c['law']])
        with self.assertRaisesRegex(ValueError,'Unsupported score period'):
            score_contract({**c,'settlement':'FIRST_HALF'},f,self.packet['laws'][c['law']])

    def test_source_drift_preserves_original_opposite_contracts(self):
        games=[r for r in self.report['fixture_contracts'] if
               'Murray State' in (r['away']+' '+r['home']) and r['product']=='margin']
        self.assertEqual(sorted((r['source'], r['line'], r['realized_loss']) for r in games),
                         [('hosted',10.5,True),('local',-9.5,False)])


if __name__ == '__main__':
    unittest.main()
