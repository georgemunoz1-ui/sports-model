import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import pyarrow as pa
import pyarrow.parquet as pq

from scripts import pull_training_lane as lane
from scripts.training_boundary import verify_training_receipt

POS = "nba_stats_possessions"
ROW = dict(game_id="0022600001", season=2027, possession_number=1, points=2,
           offense_team_id=1610612737, defense_team_id=1610612740, count_as_possession=True,
           lineup_source="rotation", **{f"{side}_player_{i}": base + i
                                      for side, base in (("off", 0), ("def", 5))
                                      for i in range(1, 6)})


class NativeTests(unittest.TestCase):
    def test_catalog(self):
        for source in lane.SOURCE_REGISTRY.values():
            self.assertEqual(source["license"], "CC-BY-4.0")
            self.assertIn(source["provider"], source["attribution"])
        self.assertIn("/nba_stats_possessions/", lane.SOURCE_REGISTRY[POS]["url"])

    def test_bound_output(self):
        with tempfile.TemporaryDirectory() as tmp, patch.object(lane, "ROOT", Path(tmp)):
            def download(url, dest):
                pq.write_table(pa.Table.from_pylist([ROW, dict(ROW, possession_number=2,
                                                                count_as_possession=False)]), dest)
            with patch.object(lane, "request", download):
                p = lane.pull(POS, 2027)
            self.assertTrue(p.is_relative_to(Path(tmp) / "data/training/native"))
            meta = verify_training_receipt(json.loads((p / "manifest.json").read_text()))
            self.assertEqual((meta["counted"], meta["row_count"]), (1, 2))
            for row in pq.read_table(p / "rows.parquet").to_pylist():
                self.assertEqual(row["provider"], "NBA_STATS")
                self.assertFalse(row["certified_forward_eligible"])
                self.assertEqual(row["canonical_offense_team_id"], ROW["offense_team_id"])
                self.assertTrue(row["provider_lineup_id"].startswith("NBA_STATS:derived:"))

    def test_lineup_order_and_direction(self):
        key = lane.lineup(ROW, set())
        self.assertEqual(key, lane.lineup(dict(ROW, off_player_1=2, off_player_2=1), set()))
        self.assertNotEqual(key, lane.lineup(dict(ROW, off_player_1=6, def_player_1=1), set()))

    def test_fail_closed(self):
        for change in (dict(provider="ESPN"), dict(def_player_1=1), dict(off_player_4=None),
                       dict(season=2026), dict(offense_team_id=1), dict(count_as_possession="true")):
            with self.subTest(change=change), self.assertRaises(ValueError):
                lane.normalize(pa.Table.from_pylist([dict(ROW, **change)]), POS, 2027)
        with self.assertRaises(ValueError):
            lane.normalize(pa.Table.from_pylist([ROW, ROW]), POS, 2027)

    def test_no_espn_substitution(self):
        espn = dict(game_id=1234, game_play_number=1, home_team_id=1, away_team_id=2, season=2027)
        t = pa.Table.from_pylist([espn])
        self.assertEqual(lane.normalize(t, "hoopr_nba_pbp", 2027)["provider"][0].as_py(), "ESPN")
        with self.assertRaises(ValueError):
            lane.normalize(t, POS, 2027)
        with self.assertRaises(ValueError):
            lane.normalize(pa.Table.from_pylist([{**espn, **ROW}]), "hoopr_nba_pbp", 2027)

    def test_symlink(self):
        with tempfile.TemporaryDirectory() as tmp, patch.object(lane, "ROOT", Path(tmp)):
            (Path(tmp) / "data").symlink_to(Path(tmp))
            with self.assertRaisesRegex(ValueError, "TRAINING_REDIRECT"):
                lane.pull(POS, 2027)

    @unittest.skipUnless(os.getenv("CHECK_RELEASE_URLS") == "1", "offline")
    def test_live_registry(self):
        lane.check_urls(2027, 2026)
