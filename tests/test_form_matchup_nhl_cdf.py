from datetime import datetime
import json
import unittest
from zoneinfo import ZoneInfo

from research import form_matchup_nhl_cdf as cdf
from research.form_matchup_goal_sports import schedule, SOURCE


class CDFPeriodTests(unittest.TestCase):
    def test_training_ends_before_later_evaluation_and_artifact_is_already_fitted(self):
        rows = schedule((SOURCE/"nhl_oct07_history.csv.gz").read_bytes())
        dates = [datetime.fromisoformat(r["start_time_utc"]).astimezone(ZoneInfo("America/Los_Angeles")).date().isoformat()
                 for r in rows if r["season"] == 2026]
        cutoff, end = cdf.EVAL_WINDOWS[cdf.EVAL_SEASONS[0]]
        early, late = [d for d in dates if d<cutoff], [d for d in dates if cutoff<=d<=end]
        self.assertEqual((len(early),len(late)), (908,404))
        self.assertEqual((max(early),min(late)), ("2026-02-05","2026-02-25"))
        raw=json.loads(cdf.CDF_FILE.read_bytes())
        self.assertEqual(raw["model_id"],cdf.BASELINE_ID)
        self.assertEqual(raw["status"],"FITTED_RESEARCH_NOT_VALIDATED")
        self.assertEqual(raw["fit_as_of_utc"][:10],min(early))
