from datetime import date, datetime, timezone
import hashlib
from http.server import BaseHTTPRequestHandler, HTTPServer
import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Thread
import unittest

from scripts import independent_start_watch as outside, slate_research_monitor as study
from scripts.quote_clock_counts import quote_counts, clock_notice
from scripts.visible_card import write_visible_card, verify_visible_card

ROOT = Path(__file__).resolve().parents[1]


class FollowupControls(unittest.TestCase):
    def test_known_signs_and_missing_denominator_for_gap_fire_rate(self):
        rows = [{"law_minus_qb": n} for n in (5, -5, 4.99, None)]
        summary = study.gap_summary(rows)
        self.assertEqual((summary["flags"], summary["comparable"], summary["unmeasured"]), (2, 3, 1))
        self.assertEqual(summary["fire_rate_among_comparable"], 2/3)
        self.assertIsNone(study.gap_summary([])["fire_rate_among_comparable"])

    def test_quote_counts_and_both_rendered_formats(self):
        values = quote_counts([{"snapshot": q} for q in ({}, {"observed": None, "retrieved": "t"},
                                                          {"observed": "t", "retrieved": "t"})])
        self.assertEqual(values, {"quoted_sides": 3, "untimed_quote_sides": 2})
        row = dict(values, league="nfl", event_id="X", away="A", home="B", start_utc="2026-12-06T18:00Z", verified_pregame=True, model_favorite="A",
                   simulation_favorite="A", market_favorite="B", total_forecast="Unavailable",
                   spread_forecast="Unavailable", score_comparison="Unavailable")
        with TemporaryDirectory() as tmp:
            base = Path(tmp)
            from test_visible_card import admit_display
            admit_display(base, "2026-12-06", [row])
            write_visible_card(base, "2026-12-06", "RESEARCH", [], [row])
            verify_visible_card(base, [row])
            for name in ("board.html", "board-summary.md"):
                p = base / name
                original = p.read_text()
                self.assertIn("2 of 3", original)
                p.write_text(original.replace("2 of 3", "0 of 3"))
                with self.assertRaises(ValueError):
                    verify_visible_card(base, [row])
                p.write_text(original)

    def test_untouched_cbb_membership_is_bound_before_results(self):
        issued, start, observed = ("2026-12-08T10:00:00Z", "2026-12-08T23:00:00Z", "2026-12-08T09:45:00Z")
        q = {"home":"Home", "away":"Away", "product":"margin", "side":"AWAY", "line":1.5,
             "settlement":"FULL_GAME_OT", "event_start":start, "retrieved":observed}
        contract = {"snapshot":q, "probabilities":{"win":.70}}
        law = {"masses":[.3,.7], "support":[-5,2], "settlement":"FULL_GAME_OT", "model_id":"frozen"}
        board = [{"league":"cbb","event_id":"CBB:1","verified_pregame":True,"forecast_review":"r.json",
                  "home":"Home","away":"Away","start_utc":start,"spread_forecast":"Away +1.5 (-110)",
                  "exact_contracts":[contract]}]
        doc = {"parent_writer_utc":issued,"rows":[{"event_id":"CBB:1","home":"Home","away":"Away",
               "products":{"margin":law},"contracts":[contract]}]}
        enrolled = study.enroll("2026-12-08", board, lambda _:doc)
        r = enrolled["cbb"][0]
        result = {**r, "status":"PENDING_FINAL", "source":"hosted", "league":"CBB", "product":"margin",
                  "law":r["law_digest"]}
        diag = {"fixture_contracts":[result]}
        actual = study.prospective_cbb(enrolled, diag, issued)
        self.assertEqual(actual["prospective_diagnostics"]["pending"], 1)
        self.assertEqual(study.prospective_cbb(enrolled, diag, start)["prospective_diagnostics"]["issued"], 0)
        self.assertEqual(study.prospective_cbb(dict(enrolled,date="2026-12-06"), diag, issued)["dispositions"][0]["status"],
                         "DISCOVERY_OR_TRANSITION_SLATE")
        result["quote_digest"] = "x"
        with self.assertRaisesRegex(ValueError,"ENROLLED_LAW_OR_QUOTE_CHANGED"):
            study.prospective_cbb(enrolled,diag,issued)

    def test_independent_receiver_acknowledges_delayed_producer_before_simulated_start(self):
        # A loopback HTTP receiver uses different execution from the deliberately absent producer.
        # The frozen scenario clock and real transport/acknowledgment clocks are recorded separately.
        at = datetime(2026,12,6,12,37,tzinfo=timezone.utc)
        day = date(2026,12,6)
        event = {"event_id":"MLS:1","home":"A","away":"B","start_utc":"2026-12-06T17:00Z",
                 "phase":"PLAYOFF","eligible":True}
        with TemporaryDirectory() as tmp:
            def census(role, events):
                obj = {"date": str(day), "retrieved_at":"2026-12-06T12:00Z","source_url":f"https://{role}.example",
                       "scopes":["MLS_PLAYOFF"],"fixtures":events}
                p = Path(tmp)/role
                p.write_text(json.dumps(obj))
                return p, hashlib.sha256(p.read_bytes()).hexdigest()
            official, native = census("official",[event]), census("native",[])
            alert = outside.observe(day,at,official,native,read_runs=lambda *args:[])
            earlier_event = dict(event, start_utc="2026-12-06T11:55Z")
            earlier = outside.observe(day,at,official,census("native",[earlier_event]),read_runs=lambda *args:[])
            self.assertIn("CENSUS_CAPTURE_AFTER_START_OR_AT_START", earlier["issues"])
            self.assertEqual(outside.instant(earlier["first_eligible_start"]), outside.instant(earlier_event["start_utc"]))
        self.assertEqual(set(alert["issues"]), {"SCHEDULE_DISAGREEMENT","MISSING_PRODUCER_START"})
        self.assertEqual(alert["mismatched_or_missing_event_ids"], ["MLS:1"])
        self.assertLess(at, outside.instant(alert["first_eligible_start"]))
        received = {}
        class Receiver(BaseHTTPRequestHandler):
            def do_POST(handler):
                packet = json.loads(handler.rfile.read(int(handler.headers["Content-Length"])))
                key = packet["alert_key"]
                if key != handler.headers["Idempotency-Key"]:
                    handler.send_error(400)
                    return
                received.setdefault(key, packet)
                handler.send_response(200)
                handler.end_headers()
                handler.wfile.write(json.dumps({"alert_key":key, "delivery_id":"isolated-receiver-1"}).encode())
            def log_message(self, *args):
                pass
        with HTTPServer(("127.0.0.1",0), Receiver) as server:
            thread = Thread(target=server.serve_forever, daemon=True)
            thread.start()
            try:
                dest = f"http://127.0.0.1:{server.server_port}/"
                ack = outside.deliver(alert, dest)
                self.assertEqual(ack["acknowledged_before_first_eligible_start"],
                                 outside.instant(ack["acknowledged_at"]) < outside.instant(alert["first_eligible_start"]))
                self.assertEqual(outside.deliver(alert,dest)["delivery_id"], ack["delivery_id"])
                self.assertEqual(len(received), 1)
            finally:
                server.shutdown()
                thread.join()
        if path := os.getenv("SPORTS_ALERT_EXERCISE"):
            Path(path).write_text(json.dumps({"exercise":"SIMULATED_DEC6_CLOCK_AND_ISOLATED_HTTP_RECEIVER",
                "production_delivery_verified":False,"alert":alert,"acknowledgement":ack},indent=2)+"\n")
