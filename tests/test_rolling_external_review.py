import json
import unittest
from pathlib import Path
from scripts.rolling_external_review import paired, review


class ExternalReviewTest(unittest.TestCase):
    def test_first_slate(self):
        path = Path(__file__).resolve().parents[1] / "data/research/external_review/2026-11-30.json"
        rows = json.loads(path.read_text())["rows"]
        cells = review(rows)["cells"]
        self.assertEqual(sum(c["matched_games"] for c in cells if c["comparator"]=="external"),23)
        self.assertEqual(sum(c["matched_games"] for c in cells if c["comparator"]=="price"),67)
        self.assertTrue(all(c["brier"]["se"] is None for c in cells))
        nba = next(c for c in cells if (c["league"],c["market"],c["comparator"])==("NBA","total","price"))
        self.assertAlmostEqual(nba["shrink_mae"]["0.5"],13.045,places=2)
        with self.assertRaises(ValueError):
            review(rows+rows[:1])

    def test_clusters(self):
        result = paired([("a",1),("a",1),("b",3),("b",3)])
        self.assertAlmostEqual(result["se"],1)
        self.assertAlmostEqual(result["t"],2)
        self.assertAlmostEqual(result["mde"],2.801585,places=5)
