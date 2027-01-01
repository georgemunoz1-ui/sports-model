"""Synthetic count and readback regressions. No live inputs or registration."""
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import numpy as np

from models.common import discrete_research as D
from models.nfl.contextual.recovered_inference import bernoulli_simulation
from scripts import availability_fallback_preview as preview
from scripts import daily_card_workflow as daily


DAY = "2027-01-01"
CUTOFF = DAY + "T15:00:00Z"
ISSUED = DAY + "T15:01:00Z"
TIP = DAY + "T23:00:00Z"


class NbaDailyDrawTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)

    def test_only_nba_changes(self):
        for league in daily.LEAGUES:
            self.assertEqual(daily.draws_per_event(league), 150000 if league == "nba" else 100000)

    def test_retained_arrays_and_metadata(self):
        path = self.root / "diagnostic_card.json"
        rows = []
        for index in range(3):
            event = f"NBA:synthetic{index}"
            folder = self.root / "draws" / (event.replace(":", "_") + ".semantic-v2")
            folder.mkdir(parents=True)
            draws, binary = bernoulli_simulation(.6, event, 150000)
            np.save(folder / "winner_draws.npy", draws, allow_pickle=False)
            daily.write(folder / "manifest.json", daily.manifest(folder))
            rows.append(dict(event_id=event, model_id="fixture", forecast_status="FORECAST_GENERATED",
                             action_authority=False, dose=0, input_snapshot_hash="a"*64,
                             model_state_config_hash="b"*64, identity_semantics="market_blind_numeric.v2",
                             home_team="H", away_team="A", model_winner="H", start_time_utc=TIP,
                             simulation=dict(draw_directory=str(folder), binary=binary),
                             sim_p=binary["home_win_probability"]))
        card = dict(card_date=DAY, league="NBA", actionable=False, authority="SHADOW_ONLY",
                    simulation_count=150000, generated_at_utc=ISSUED, as_of_utc=CUTOFF,
                    pit_provenance=dict(source_attestation=dict(status="RAW_BYTES_AND_RECEIPTS_VERIFIED"),
                                        pit_status="TEST_ONLY"),
                    forecasts=rows, incidents=[], forecast_count=3, scheduled_game_count=3)

        def verify():
            path.unlink(missing_ok=True)
            daily.write(path, card)
            return daily.verify_draws(path, DAY, "nba", "fixture")

        result = verify()
        self.assertEqual(result["retained_winner_draws_verified"], 450000)
        self.assertFalse(result["action_authority"])
        for target, key, value, reason in [
            (card, "simulation_count", 100000, "CARD_IDENTITY_OR_AUTHORITY"),
            (binary, "count", 100000, "NBA_BINARY_DRAW_COUNT"),
            (binary, "sha256", "0"*64, "NBA_BINARY_DRAW_HASH"),
            (rows[-1], "sim_p", 0., "DRAW_PROBABILITY_MISMATCH"),
        ]:
            with patch.dict(target, {key: value}), self.assertRaisesRegex(ValueError, reason):
                verify()
        np.save(folder / "winner_draws.npy", draws[:100000], allow_pickle=False)
        (folder / "manifest.json").unlink()
        daily.write(folder / "manifest.json", daily.manifest(folder))
        with self.assertRaisesRegex(ValueError, "DRAW_COUNT_MISMATCH"):
            verify()

    def test_research_preview_winner_margin_total(self):
        event = dict(event_id="NBA:synthetic", start_time_utc=TIP)
        folder = self.root / "draws" / "NBA_synthetic"
        pkg = dict(model_id=preview.baseline.IDS["nba"], model_sha256="a"*64,
                   training_cutoff_utc=CUTOFF, captured_at_utc=CUTOFF,
                   source_fetches=[dict(fetched_at_utc=CUTOFF)], team_state={}, prior={},
                   fitted_model={"margin": {}, "total": {}})
        laws = {k: D.make_distribution(values, [.4, .6], league="nba", product=k,
                                       settlement="FULL_GAME_OT", model_id="test", provenance={})
                for k, values in (("margin", [-2, 3]), ("total", [200, 205]))}
        features = dict.fromkeys(preview.baseline.FEATURES, 1.)
        with (patch.object(preview.baseline, "feature", return_value=features),
              patch.object(preview.baseline, "probabilities", return_value=[.4, .6]),
              patch.object(preview, "predict", side_effect=[1., 203.]),
              patch.object(preview.review, "FITS", self.root),
              patch.object(preview.review, "fitted_products", return_value=laws)):
            daily.write(self.root / "manifest.json", {})
            winner, products, failures = preview.numerical_preview("nba", event, (pkg, "b"*64), CUTOFF, folder)
        self.assertEqual(failures, {})
        self.assertEqual(set(products), {"margin", "total"})
        row = dict(**event, state="AVAILABILITY_FALLBACK", input_cutoff_utc=CUTOFF, issued_utc=ISSUED,
                   action_authority=False, registration_eligible=False, primary_eligible=False,
                   winner=winner, laws=products)
        preview.verify_numeric_row(row, self.root, "nba")
        for key in ("winner", "margin", "total"):
            self.assertEqual(np.load(folder / f"{key}_draws.npy", allow_pickle=False).shape, (150000,))
        for product in products.values():
            with (patch.dict(product["simulation"], count=100000),
                  self.assertRaisesRegex(ValueError, "FALLBACK_PMF_DRAW_COUNT")):
                preview.verify_numeric_row(row, self.root, "nba")
        with patch.dict(row, registration_eligible=True), self.assertRaisesRegex(ValueError, "FALLBACK_AUTHORITY"):
            preview.verify_numeric_row(row, self.root, "nba")
