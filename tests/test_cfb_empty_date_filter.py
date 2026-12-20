import ast
import datetime as dt
from pathlib import Path
import unittest
from zoneinfo import ZoneInfo
import pandas as pd

# Isolate the date filter without importing training modules.
tree = ast.parse((Path(__file__).parents[1] / 'scripts/prepare_cfb_current.py').read_text())
fn = next(x for x in tree.body if isinstance(x, ast.FunctionDef) and x.name == 'restrict_empty_day')
exec(compile(ast.Module(body=[fn], type_ignores=[]), 'date_filter', 'exec'))


class DateFilter(unittest.TestCase):
    now = dt.datetime.fromisoformat('2026-12-20T10:00:00+00:00')

    def call(self, date, kick='2026-12-21T08:00:00Z'):
        frame = pd.DataFrame({'kick': pd.to_datetime([kick], utc=True)})
        return restrict_empty_day(frame, frame, self.now, date)

    def test_only_other_days(self):
        rows, dates = self.call('2026-12-20')
        self.assertEqual(len(rows), 0)
        self.assertEqual(dates, ['2026-12-20'])

    def test_existing_games_and_legacy(self):
        for kick in ['2026-12-20T08:00:00Z', '2026-12-21T07:59:59Z']:
            rows, dates = self.call('2026-12-20', kick)
            self.assertEqual(len(rows), 1)
            self.assertIsNone(dates)
        self.assertEqual(len(self.call(None)[0]), 1)

    def test_invalid(self):
        with self.assertRaises(ValueError):
            self.call('2026-12-19')
        with self.assertRaises(ValueError):
            self.call('2026-12-20', None)
