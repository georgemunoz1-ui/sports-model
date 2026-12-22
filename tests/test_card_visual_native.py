"""Native visual contract. Fixtures never execute a producer or enroll a quote."""
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

import numpy as np

from scripts import card_simulation_view as view
from scripts import verify_single_card_display as manual
from scripts import slate_panels

DAY = "2026-12-05"
CLOCK = DAY + "T13:00:00Z"
START = DAY + "T21:00:00Z"


class NativePanels(unittest.TestCase):
    def test_only_verified_scores_are_bundled(self):
        row = dict(event_id="CBB:1", home_team="H", away_team="A", start_time_utc=START,
                   home_margin=1, model_id="fixture", simulation={"n": 4})
        card = dict(as_of_utc=CLOCK, generated_at_utc=CLOCK)
        receipt = dict(card_sha256="f"*64, verified_event_ids=["CBB:1"])
        h, a = np.asarray([7, 7, 7, 2]), np.asarray([2, 2, 2, 7])
        with patch.object(view, "samples", return_value=(h, a, 4, 2, "test", "scope", {})) as read:
            result = view.panel("cbb", row, {}, card, receipt, Path("."), {})
            self.assertEqual(result["visual"], slate_panels.bundle(h, a, None, None))
            self.assertEqual(result["quote"], {})
            receipt["verified_event_ids"] = []
            held = view.panel("cbb", row, {}, card, receipt, Path("."), {})
            self.assertNotIn("visual", held)
            read.assert_called_once()
        self.assertEqual(view.panel_game(result, {})["cutoff"], CLOCK)
        self.assertNotIn("cutoff", view.panel_game(held, {}))

    def test_no_mixing_across_books_or_lines(self):
        def contract(book, side, line):
            return {"snapshot": dict(product="margin", provider=book, side=side, line=line,
                                     source_sha256="a"*64, observed=CLOCK, retrieved=CLOCK,
                                     american_odds=-110)}
        quotes = [contract("A", "AWAY", 4)]
        def display():
            return view._panel_quote("cbb", {}, {}, {"margin": {"contracts": quotes}},
                                     set(), CLOCK, "scope")
        self.assertEqual(display()["home_line"], -4)
        self.assertEqual(display()["captured"], CLOCK)
        self.assertNotIn("home_ats", display())
        quotes.append(contract("A", "HOME", -3))
        self.assertEqual(display(), {})
        quotes[-1] = contract("B", "HOME", -4)
        self.assertEqual(display(), {})

    def test_manual_card_preserves_summary_and_rejects_tampering(self):
        board = [dict(event_id="1", league="nfl", home="H", away="A", start_utc=START,
                      native_status="FORECAST_GENERATED", model_favorite="Home 55.0%")]
        with TemporaryDirectory() as folder:
            path = Path(folder) / "simulation-view.html"
            with patch.object(slate_panels, "embed", wraps=slate_panels.embed) as embed:
                path.write_bytes(manual._manual_panels(DAY, board))
                game = embed.call_args.args[0][0]
                self.assertIn("Home 55.0%", game["summary"].values())
                self.assertNotIn("visual", game)
            manual._verify_panels(path.parent, DAY, board)
            path.write_bytes(path.read_bytes() + b" ")
            with self.assertRaisesRegex(ValueError, "MANUAL_SIMULATION_VIEW_MISMATCH"):
                manual._verify_panels(path.parent, DAY, board)
