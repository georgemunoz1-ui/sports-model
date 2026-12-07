"""Static archived inputs only. No sports inference or board production."""
import csv
import hashlib
import json
from pathlib import Path
import tempfile
import unittest
from zipfile import ZipFile

from scripts import compare_archived_forecasts as compare


class ComparisonTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.census, self.csv, self.zip = [self.root / f for f in ("schedule.csv", "games.csv", "hosted.zip")]
        self.f = dict(event_id="NHL:1", league="NHL", home="Home", away="Away", start_pacific="2040-01-02T12:00:00-08:00")
        self.local = dict(event="NHL:1", home="Home", away="Away", start="2040-01-02T20:00:00Z", league="NHL",
                          model_home_p="0.65", model_away_p="0.35", model_favorite="Home", model="original",
                          cutoff="2040-01-02T08:00:00Z", created="2040-01-02T09:00:00Z", home_points="2", away_points="3")
        self.board = dict(event_id="NHL:1", league="nhl", home="Home", away="Away", start_utc=self.local["start"],
                          verified_pregame=True, model_id="hosted", winner="Away", winner_probability=.6)
        self.native = dict(event_id="NHL:1", home_team="Home", away_team="Away", start_time_utc=self.local["start"],
                           forecast_status="FORECAST_GENERATED", model_id="hosted", model_winner="Away", model_p=.6,
                           diagnostics={"home_win": .4}, projected_home_points=2, projected_away_points=4)
        self.card = dict(league="NHL", card_date="2040-01-02", generated_at_utc=self.local["created"],
                         requested_as_of_utc=self.local["cutoff"], forecasts=[self.native])
        self.write_csv(self.census, [self.f])
        self.write_csv(self.csv, [self.local])

    def write_csv(self, path, rows):
        with path.open("w", newline="") as handle:
            writer = csv.DictWriter(handle, fieldnames=list(rows[0]))
            writer.writeheader()
            writer.writerows(rows)

    def archive(self, corrupt=False):
        def encode(x):
            return json.dumps(x).encode()
        def sha(data):
            return hashlib.sha256(data).hexdigest()
        member = "native/nhl/diagnostic_card.json"
        stage = dict(date=self.card["card_date"], run_id="10", run_attempt="2", code_sha="a"*40,
                     card="card/diagnostic_card.json", card_sha256=sha(encode(self.card)), verified_event_ids=["NHL:1"])
        report = dict(schema="sports.daily_card_aggregate.v1", action_authority=False, board_rows=1,
                      date=self.card["card_date"], stage_results={"nhl":stage})
        members = {"board.json": encode([self.board]), member: encode(self.card), "report.json": encode(report)}
        manifest = {k:sha(v) for k,v in members.items()}
        if corrupt:
            manifest[member] = "0"*64
        with ZipFile(self.zip,"w") as z:
            for name, data in members.items():
                z.writestr(name, data)
            z.writestr("manifest.json", encode(manifest))
        return compare.daily.digest(self.zip)

    def run_comparison(self):
        return compare.compare(self.census, self.csv, self.zip, self.archive())

    def test_home_away_orientation_and_two_independent_disagreements(self):
        output = self.run_comparison()
        row = output["events"][0]
        self.assertEqual(output["coverage"], {"BOTH": 1})
        self.assertTrue(row["winner_disagreement"])
        self.assertTrue(row["local"]["winner_score_disagreement"])
        self.assertFalse(row["hosted"]["winner_score_disagreement"])
        self.assertEqual(row["hosted"]["probabilities"], {"home": .4, "away": .6})
        self.assertAlmostEqual(row["home_probability_delta_hosted_minus_local"], -.25)
        self.assertEqual(output["hosted_archive"]["run_attempt"], "2")
        self.assertFalse(output["publication_allowed"])

    def test_signed_home_margin_retains_home_winner_away_score_leader(self):
        self.native.update(model_winner="Home", model_p=.6, projected_home_points=None, projected_away_points=None,
                           diagnostics={"home_win": .6, "home_margin": -.028})
        self.board["winner"] = "Home"
        row = self.run_comparison()["events"][0]
        for key in ("local", "hosted"):
            self.assertEqual(row[key]["model_favorite"], "Home")
            self.assertEqual(row[key]["score_leader"], "Away")
            self.assertTrue(row[key]["winner_score_disagreement"])
        self.assertEqual(row["hosted"]["score_leader_basis"], "diagnostics.home_margin")
        self.assertIsNone(row["hosted"]["projected_home_score"])

    def test_do_not_credit_late_or_reversed_rows(self):
        self.local["created"] = self.local["start"]
        self.write_csv(self.csv, [self.local])
        self.native["home_team"], self.native["away_team"] = self.native["away_team"], self.native["home_team"]
        row = self.run_comparison()["events"][0]
        self.assertEqual(row["coverage"], "SOURCE_CONFLICT")
        self.assertIn("NOT_PREGAME", row["local"]["conflict"])
        self.assertIn("SIDE_MISMATCH", row["hosted"]["conflict"])
        self.assertIsNone(row["home_probability_delta_hosted_minus_local"])

    def test_display_conflict_and_earliest_native_deadline(self):
        self.board["winner_probability"] = .4
        row = self.run_comparison()["events"][0]
        self.assertIn("DISPLAYED_WINNER", row["hosted"]["conflict"])
        self.board["winner_probability"] = .6
        self.native["pregame_cutoff_utc"] = self.card["generated_at_utc"]
        row = self.run_comparison()["events"][0]
        self.assertEqual(row["hosted"]["status"], "SOURCE_CONFLICT")

    def test_missing_and_off_slate_stay_explicit_without_inventing_rows(self):
        self.write_csv(self.census, [{**self.f, "event_id":"NHL:2"}])
        result = self.run_comparison()
        self.assertEqual(result["coverage"], {"NEITHER": 1})
        self.assertEqual(result["source_ids_outside_census"], ["NHL:1"])
        self.assertIsNone(result["events"][0]["winner_disagreement"])

    def test_refuse_duplicate_ids_archive_and_member_tamper(self):
        sha = self.archive()
        with self.assertRaisesRegex(ValueError, "ARCHIVE_DIGEST"):
            compare.compare(self.census,self.csv,self.zip,"0"*64)
        with self.assertRaisesRegex(ValueError, "MEMBER_DIGEST"):
            compare.compare(self.census,self.csv,self.zip,self.archive(corrupt=True))
        self.write_csv(self.csv, [self.local,self.local])
        with self.assertRaisesRegex(ValueError, "DUPLICATE_OR_MISSING"):
            compare.compare(self.census,self.csv,self.zip,sha)

    def test_three_outcome_draw_is_preserved(self):
        f = {**self.f,"league":"MLS"}
        row = {**self.local, "league":"MLS", "model_home_p":".3", "model_away_p":".29","model_draw_p":".41",
               "model_favorite":"Draw"}
        self.assertEqual(compare.local_read(row,f)["probabilities"], {"home":.3,"away":.29,"draw":.41})
        row["model_draw_p"] = ""
        self.assertEqual(compare.local_read(row,f)["status"], "SOURCE_CONFLICT")


if __name__ == "__main__":
    unittest.main()


def test_murray_state_different_side_and_threshold():
    from scripts.compare_archived_forecasts import archived_contracts
    local = dict(spread_direction="Murray State Racers -9.5")
    fixture = dict(home="Georgia Tech Yellow Jackets", away="Murray State Racers", start_pacific="2026-12-06T21:00Z")
    q = dict(home=fixture["home"], away=fixture["away"], event_start=fixture["start_pacific"],
             product="margin", provider="example", settlement="FULL_GAME_INCLUDING_OVERTIME",
             retrieved="2026-12-06T20:34Z", source_sha256="b"*64, observed=None)
    board = dict(exact_contracts=json.dumps([dict(snapshot=dict(q, side=side, line=line), probabilities=dict(win=prob))
                        for side,line,prob in [("HOME",10.5,.518), ("AWAY",-10.5,.482)]]))
    entry, = archived_contracts(local, board, fixture)
    assert (entry["status"], entry["local_side"], entry["hosted_side"]) == ("SIDE_AND_THRESHOLD_SPLIT", "AWAY", "HOME")
    assert (entry["local_line_home_or_total"], entry["hosted_line_home_or_total"]) == (9.5, 10.5)


def test_probability_parity_requires_bound_lineage():
    from scripts.compare_archived_forecasts import winner_parity
    a = dict(status="ISSUED_PREGAME", model="a", model_state_config_hash="a"*64, input_snapshot_hash="b"*64,
             winner_target="home_win_binary", cutoff="2026-12-06T22:00Z", probabilities=dict(home=.51,away=.49))
    assert winner_parity(a,dict(a)) == "MATCHED_LINEAGE_AGREEMENT"
    assert winner_parity(a,dict(a, input_snapshot_hash="")) == "LINEAGE_INCOMPLETE"
    assert winner_parity(a,dict(a, model="b")) == "DIFFERENT_MODEL_INPUT_TARGET_OR_CUTOFF"
    assert winner_parity(a,dict(a, probabilities=dict(home=.49,away=.51))) == "MATCHED_LINEAGE_PROBABILITY_CONFLICT"


def test_dec06_saved_contract_census_and_changed_draw_count_rejected():
    import pytest
    from scripts.replay_dec06_source_comparison import board_bytes, contract_counts, FIXTURES
    data = board_bytes(FIXTURES / "dec06_nfl_total_sources.zip")["board/contracts.csv"]
    result = contract_counts(data)
    assert (result["rows_with_declared_draws"], result["rows_without_declared_draws"]) == (375, 42)
    assert result["american_ucf"]["wins"] == 49_951 and result["american_ucf"]["losses"] == 50_049
    mutated = data.replace(b",100000,", b",99999,", 1)
    assert mutated != data
    with pytest.raises(ValueError, match="FROZEN_DRAW_SETTLEMENT_COUNT"):
        contract_counts(mutated)
