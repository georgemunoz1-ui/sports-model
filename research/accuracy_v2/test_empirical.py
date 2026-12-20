import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from . import empirical as e


class EmpiricalTests(unittest.TestCase):
    def test_signed_scores_and_tie_policy(self):
        rows = [dict(home_margin=m, pred_margin=1, total_points=42,
                     pred_total=44, p_home=.75) for m in (0, 2)]
        result = e._metrics(rows)
        self.assertEqual(result["n_ties"], 1)
        self.assertEqual(result["margin"]["n"], 2)
        self.assertEqual(result["margin"]["bias"], 0)
        self.assertEqual(result["total"]["bias"], -2)
        self.assertEqual(result["brier"], .0625)
        self.assertIsNone(e._summary([1])["sd"])
        with self.assertRaises(ValueError):
            e._summary([float("nan")])

    def test_tampered_source_keeps_other_track_and_fails_command(self):
        with TemporaryDirectory() as tmp, patch.object(e, "ROOT", Path(tmp)), \
                patch.object(e, "_wnba", return_value=dict(status="HOLD", reasons=["NO_EVENT_IDS"])):
            path = Path(tmp) / e.OOF
            path.parent.mkdir(parents=True)
            path.write_bytes(b"invalid")
            with self.assertRaisesRegex(ValueError, "INPUT_HASH_MISMATCH"):
                e._verified(e.OOF)
            output = Path(tmp)/"result.json"
            with self.assertRaises(SystemExit):
                e.main(["--output", str(output)])
            result = json.loads(output.read_bytes())
            self.assertEqual(result["tracks"]["NFL"]["reasons"][0], "SOURCE_ERROR")
            self.assertEqual(result["tracks"]["WNBA"]["reasons"], ["NO_EVENT_IDS"])
            self.assertFalse(result["action_authority"])
            self.assertEqual(result["regulation_eligible"], [])

    def test_duplicate_and_mismatched_result_fail_closed(self):
        game = "2023_01_A_B"
        schedule = dict(game_id=game, market="moneyline", season="2023", week="1",
                        home_team="B", away_team="A", game_type="REG", home_score=20, away_score=17)
        oof = dict(game_id=game, arm="qb", season=2023, week=1, home_margin=5,
                   total_points=37, p_home=.5, home_win="1.0", pred_margin=2, pred_total=35)
        with patch.object(e, "_csv", side_effect=[[schedule, schedule], [oof]]):
            with self.assertRaisesRegex(ValueError, "SCHEDULE_IDENTITY"):
                e.nfl_rows()
        with patch.object(e, "_csv", side_effect=[[schedule], [oof]]):
            with self.assertRaisesRegex(ValueError, "OOF_FINAL_MISMATCH"):
                e.nfl_rows()

    @unittest.skipUnless(os.getenv("GITHUB_ACTIONS") == "true", "Hosted archive audit only")
    def test_hosted_empirical_command(self):
        with TemporaryDirectory() as tmp:
            output = Path(tmp)/"empirical.json"
            e.main(["--output", str(output)])
            data = json.loads(output.read_bytes())
        nfl, wnba = (data["tracks"][k] for k in ("NFL", "WNBA"))
        self.assertEqual((nfl["n_games"], nfl["n_ties"], nfl["n_score_crosschecked"]), (1871,6,816))
        self.assertEqual(nfl["period"], "FULL_GAME_OT_REGULAR")
        self.assertEqual(wnba["n_residuals"], 1721)
        self.assertIsNone(wnba["n_games"])
        self.assertEqual(data["regulation_eligible"], [])
        self.assertTrue(all(r["status"]=="HOLD" for r in data["tracks"].values()))
        print("EMPIRICAL_V2", json.dumps(dict(
            nfl_n=nfl["n_games"], nfl_sd=nfl["margin"]["sd"], nfl_total_sd=nfl["total"]["sd"],
            nfl_brier=nfl["brier"], nfl_decided=nfl["n_decided"], nfl_period=nfl["period"],
            wnba_sd=wnba["margin"]["sd"], wnba_period=wnba["period"], status=data["status"]
        ), sort_keys=True), flush=True)
