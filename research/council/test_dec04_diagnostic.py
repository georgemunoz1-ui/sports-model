"""Archive replay regression with no network or simulation."""
import json
import unittest
from . import diagnostic_dec04 as d


class Replay(unittest.TestCase):
    def test_blind_fields_and_digest(self):
        packet = d.panel()
        for row in packet.values():
            self.assertLessEqual(set(row), {'start','neutral','teams','forecast_at_utc',
                'forecast_cutoff','model_id','market_input','settlement','margin','total'})
            for key in ('margin','total'):
                if key in row:
                    self.assertEqual(set(row[key]), {'masses','support','forecast_sha256'})
        packet.pop(next(iter(packet)))
        with self.assertRaises(ValueError):
            d.load_votes(packet)

    def test_replay(self):
        report = d.evaluate()
        self.assertEqual(report, json.loads((d.HERE/'report.json').read_text()))
        self.assertFalse(report['auto_promotion'] or report['release_evidence'])
        self.assertEqual(report['scores']['ML']['v2']['n'],16)
        self.assertEqual(report['scores']['ATS']['v1']['price_n'],11)
        self.assertEqual(report['scores']['OU']['v1']['price_n'],4)
        self.assertTrue(report['disagreement']['v2']['discretionary']['redundancy_flag'])
        for cell in report['scores'].values():
            self.assertEqual(cell['v1'],cell['v2'])

    def test_no_vig_and_log_loss(self):
        self.assertAlmostEqual(d.fair([-110,-110]),.5)
        self.assertEqual(d.score([{'p':.25,'outcome':1}], 'p')['brier'],.5625)
        self.assertEqual(d.score([{'p':0.,'outcome':1}], 'p')['log_loss'],'infinite')
        with self.assertRaises(ValueError):
            d.fair([0,100])
