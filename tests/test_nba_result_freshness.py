import datetime as dt
import hashlib
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock

from models.current.baseline import feature, update
from models.current.common import digest
from models.current.freshness import state_freshness_receipt
from scripts import nba_result_freshness as nf
from scripts.prepare_initial_baselines import causal_rows, parse
from scripts.recovery_capture import write_once


class ResultFreshness(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.current = self.root / "current"
        self.current.mkdir()
        self.clock = dt.datetime(2026, 12, 3, 16, tzinfo=dt.timezone.utc)
        self.start = self.clock + dt.timedelta(hours=3)
        self.old = self.event("old", self.clock - dt.timedelta(days=4), True)
        self.latest = self.event("latest", self.clock - dt.timedelta(days=2), True)
        self.target = self.event("target", self.start, False)
        self.scope = {"team_ids": ["11", "12"], "first_provider_season": 2027, "last_provider_season": 2027}
        self.urls = sorted(nf.history_urls(self.scope))

    def event(self, eid, start, final):
        return {"id": eid, "date": start.isoformat(),
                "season": {"year": 2027, "slug": "regular-season"}, "seasonType": {"name": "Regular Season"},
                "competitions": [{"status": {"type": {"completed": final, "state": "post" if final else "pre"}},
                    "competitors": [dict(homeAway=s, team={"id": tid, "displayName": tid}, score=val)
                                    for s, tid, val in (("home","11","100"), ("away","12","97"))]}]}

    def source(self, folder, url, payload, stamp, kind):
        raw = json.dumps(payload).encode()
        sha = hashlib.sha256(raw).hexdigest()
        # Concurrent team responses can share a digest, just as in the live collector.
        write_once(folder / sha, raw)
        return {"url": url, "raw_sha256": sha, "raw_path": sha, "status": "CAPTURED", "http_status": 200,
                "requested_at_utc": stamp.isoformat(), "retrieved_at_utc": stamp.isoformat(),
                "league": "nba", "kind": kind}

    def current_capture(self):
        records = [self.target, self.latest]
        s = self.source(self.current, nf.BASE+"/scoreboard", {"events": records}, self.clock, "schedule")
        (self.current/"report.json").write_text(json.dumps({"date": "2026-12-03", "sources":[s]}))
        (self.current/"events.json").write_text(json.dumps({"nba":{
            g["id"]: {"event": g, "source_sha256": s["raw_sha256"], "retrieved_at_utc":s["retrieved_at_utc"]} for g in records}}))

    def entries(self):
        rows = []
        for i, url in enumerate(self.urls):
            pack = {"events": [] if not i else [self.latest]}
            rows.append((self.source(self.root, url, pack, self.clock, "team_season_schedule"), pack))
        return rows

    def retry(self, rows, now, retrieved):
        clock = [now]
        def acquire(root, spec):
            clock[0] = max(now, retrieved)
            payload = {"events":[self.latest]}
            return self.source(root, spec[2], payload, retrieved, "team_season_schedule"), payload
        fetch = Mock(side_effect=acquire)
        out = nf.recover_history(self.root, self.current, rows, self.scope, clock=lambda: clock[0], fetch=fetch)
        return out, fetch

    def test_only_affected_source_recovered_prior_to_forecast(self):
        self.current_capture()
        rows = self.entries()
        old_sha = rows[0][0]["raw_sha256"]
        out, fetch = self.retry(rows, self.clock, self.clock + dt.timedelta(seconds=1))
        self.assertEqual(fetch.call_count, 1)
        self.assertNotEqual(out[0][0]["raw_sha256"], old_sha)
        self.assertEqual(out[1], rows[1])
        stale = json.loads((self.root/"nba_history_recovery/primary.json").read_text())
        captured = self.root / "nba_history_primary_sources.json"
        self.assertEqual(json.loads(captured.read_text())["sources"][0]["raw_sha256"], old_sha)
        self.assertEqual(stale["primary_sources_sha256"], hashlib.sha256(captured.read_bytes()).hexdigest())
        self.assertEqual(stale["requested"], {self.urls[0]: "SCOREBOARD_FINAL_MISSING_OR_CONFLICTED"})
        successor = json.loads((self.root/"nba_history_recovery/result.json").read_text())
        self.assertEqual(successor["attempts"][self.urls[0]], "RECAPTURED_PENDING_PACKAGE_VERIFICATION")
        self.assertEqual(len(list((self.root/"nba_history_recovery").glob("*.start.json"))), 1)

    def mixed_recovery(self, failed):
        self.current_capture()
        entries = [(r, {"events": []}) for r, _ in self.entries()]
        def acquire(root, spec):
            if spec[2] == self.urls[0]:
                return failed(root, spec)
            payload = {"events": [self.latest]}
            return self.source(root, spec[2], payload, self.clock, "team_season_schedule"), payload
        out = dict((r["url"],r) for r, _ in nf.recover_history(
            self.root, self.current, entries, self.scope, clock=lambda: self.clock, fetch=acquire))
        journal = self.root / "nba_history_recovery"
        evidence = [json.loads(p.read_text()) for p in journal.glob("*.result.json")]
        self.assertEqual(len(evidence), 2)
        failure = next(e for e in evidence if e["url"] == self.urls[0])
        self.assertEqual(failure["status"], "RETRY_SOURCE_FAILED")
        self.assertEqual(out[self.urls[0]]["status"], "FAILED")
        self.assertEqual(out[self.urls[1]]["status"], "CAPTURED")
        self.assertEqual(json.loads((journal/"result.json").read_text())["attempts"][self.urls[1]],
                         "RECAPTURED_PENDING_PACKAGE_VERIFICATION")
        return failure

    def test_fetch_exception_is_journaled_and_other_request_finishes(self):
        def timeout(root, spec):
            raise TimeoutError("synthetic timeout")
        failure = self.mixed_recovery(timeout)
        self.assertIn("TimeoutError", failure["reason"])
        self.assertIsNone(failure["source"])

    def test_invalid_raw_receipt_is_journaled_and_other_request_finishes(self):
        def malformed(root, spec):
            payload = {"events": [self.latest]}
            rec = self.source(root, spec[2], payload, self.clock, "team_season_schedule")
            return {**rec, "raw_sha256": "f"*64}, payload
        failure = self.mixed_recovery(malformed)
        self.assertIn("SOURCE_RAW_DIGEST_MISMATCH", failure["reason"])
        self.assertEqual(failure["source"]["raw_sha256"], "f"*64)

    def test_after_start_does_not_fetch(self):
        self.current_capture()
        out, fetch = self.retry(self.entries(), self.start, self.start)
        fetch.assert_not_called()
        self.assertEqual(out[0][0]["freshness_failure"], "POST_START_OR_NO_TARGET")

    def test_retrieval_at_start_not_admitted(self):
        self.current_capture()
        out, fetch = self.retry(self.entries(), self.clock, self.start)
        self.assertEqual(fetch.call_count, 1)
        self.assertEqual(out[0][0]["freshness_failure"], "RETRIEVAL_OUTSIDE_PREGAME_WINDOW")

    def audit(self, games, used, state=None):
        event = parse(self.target, "nba")
        parsed = [parse(g, "nba") for g in games]
        if state is None:
            state = {}
            for g in parsed:
                if g["event_id"] in used:
                    update(state, g)
        pkg = {"events":[event], "consumed_game_ids":used, "team_state":state, "model_id":"model",
               "model_sha256":"a"*64, "training_cutoff_utc":self.clock.isoformat(),
               "model_lineage":{"embargo":"PREVIOUS_UTC_DAY_EXCLUDED"}}
        features = feature(state, event, 99)
        receipt = state_freshness_receipt(pkg, event, features, cutoff_utc=self.clock.isoformat())
        row = {"forecast_status":"FORECAST_GENERATED","event_id":event["event_id"],"model_id":"model",
               "input_snapshot_hash":digest(features),"model_state_config_hash":"a"*64,
               "diagnostics":{"state_freshness_receipt":receipt}}
        return nf.result_watermarks(pkg, {"forecasts":[row]}, parsed, "b"*64)["events"][event["event_id"]]["sides"]["home"]

    def test_newly_acquired_eligible_final_requires_actual_consumption(self):
        side = self.audit([self.old,self.latest], ["NBA:old"])
        self.assertEqual(side["status"], "MISSING_ELIGIBLE_FINALS")
        self.assertEqual(side["missing_eligible_ids"], ["NBA:latest"])
        self.assertEqual(side["latest_consumed_final"], "NBA:old")
        fixed = self.audit([self.old,self.latest], ["NBA:old", "NBA:latest"])
        self.assertEqual(fixed["status"], "CURRENT_IN_CAPTURED_SCOPE")
        self.assertEqual(fixed["latest_consumed_final"], "NBA:latest")

    def test_recaptured_final_reaches_native_state_and_feature_receipt(self):
        self.current_capture()
        recovered, _ = self.retry(self.entries(), self.clock, self.clock + dt.timedelta(seconds=1))
        # The numerical producer deduplicates copies by event ID before building its state.
        finals = {e["id"]: e for _, payload in recovered for e in payload["events"]}
        parsed = [parse(e, "nba", historical=True) for e in finals.values()]
        _, state, actual_used = causal_rows(parsed, 99, self.clock.isoformat())
        side = self.audit(list(finals.values()), actual_used, state)
        self.assertEqual(side["status"], "CURRENT_IN_CAPTURED_SCOPE")
        self.assertEqual(side["latest_consumed_final"], "NBA:latest")

    def test_incumbent_embargo_disclosed_separately(self):
        embargoed = self.event("newer", self.clock-dt.timedelta(days=1), True)
        side = self.audit([self.latest,embargoed], ["NBA:latest"])
        self.assertEqual(side["status"], "NEWER_FINALS_EXCLUDED_BY_MODEL_POLICY")
        self.assertEqual(side["missing_eligible_ids"], [])
        self.assertEqual(side["policy_embargoed_ids"], ["NBA:newer"])
