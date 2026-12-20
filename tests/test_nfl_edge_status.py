import unittest
from scripts.nfl_official_status import decode, ABBR

class TestPosition(unittest.TestCase):
    def report(self, pos):
        url='https://www.nfl.com/news/nfl-week-15-injury-report-2026-season'
        at='2026-12-19T22:03:00Z'
        raw=(f'<link rel="canonical" href="{url}"><time dateTime="{at}"></time>'
             f'<h3>{ABBR["NYJ"]}</h3><ul><li>OUT: OL First Player (knee), {pos} Second Player (foot)</li></ul>')
        return decode(raw.encode(),'NYJ',dict(week=15,season=2026),url,at)
    def test_title_case(self):
        self.assertEqual(self.report('Edge'),self.report('EDGE'))
        self.assertEqual(len(self.report('Edge')),2)
    def test_other_words_preserved_as_errors(self):
        with self.assertRaises(ValueError):
            self.report('Other')
