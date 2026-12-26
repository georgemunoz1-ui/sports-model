"""Pacific admission and acquisition tests. No live APIs or clock assumptions."""
from datetime import date, datetime, timedelta, timezone
import json
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import patch

import yaml

from scripts import capture_training as fetcher
from scripts import training_slot as slot
from scripts.training_boundary import verify_training_receipt

SHA = "a" * 40
WINTER = datetime(2026, 12, 27, 15, 30, tzinfo=timezone.utc)
ENV = dict(GITHUB_EVENT_NAME="schedule", GITHUB_REPOSITORY=slot.REPO, GITHUB_REF="refs/heads/main",
           GITHUB_RUN_ID="31", GITHUB_RUN_ATTEMPT="1", GITHUB_SHA=SHA, PACIFIC_DAY="2026-12-27",
           CAPTURE_CRON="17 7 * * *")


def run(now, rid=31):
    return dict(id=rid, workflow_id=42, path=slot.PATH, repository=dict(full_name=slot.REPO, id=slot.REPO_ID),
                head_repository=dict(id=slot.REPO_ID),
                head_branch="main", head_sha=SHA, event="schedule", status="in_progress",
                run_attempt=1, created_at=now.isoformat(), run_started_at=now.isoformat())


def api(now=WINTER, prior=None, conclusion="success"):
    runs = [run(now)] + ([prior] if prior else [])
    def get(path):
        if path == slot.FLOW:
            return dict(id=42, path=slot.PATH, state="active")
        if path.startswith(slot.FLOW + "/runs?"):
            return dict(total_count=len(runs), workflow_runs=runs)
        assert "/runs/30/attempts/1/jobs?" in path
        job = dict(id=22, run_id=30, run_attempt=1, head_sha=SHA, name=slot.JOB,
                   status="completed", conclusion=conclusion)
        return dict(total_count=1, jobs=[job])
    return get


def response(league="NBA", events=None):
    slug, lid = fetcher.ROUTES[league]
    return json.dumps(dict(leagues=[dict(id=lid, slug=slug.split("/")[1])],
                           events=[] if events is None else events)).encode()


def game():
    def team(which, number):
        return dict(id=number, team=dict(id=number), homeAway=which, score="10"+number)
    return dict(id="45", date="2026-12-27T01:00Z",
                status={"type":dict(completed=True, name="STATUS_FINAL", state="post")},
                competitions=[dict(id="45", neutralSite=False, odds=["hidden"],
                                   competitors=[team("home", "1"), team("away", "2")])])


class Admission(unittest.TestCase):
    def test_native_release_season_and_window(self):
        for d, year in [("2026-09-30", 2026), ("2026-10-01", 2027), ("2027-01-02", 2027)]:
            t = datetime.fromisoformat(d + "T07:19").replace(tzinfo=slot.PT)
            self.assertEqual(slot.season_in_window(d, t), year)
            with self.assertRaisesRegex(ValueError, "TIMING_HOLD"):
                slot.season_in_window(d, t.replace(minute=55))

    def test_separate_clocks_and_permissions(self):
        root = Path(__file__).resolve().parents[1] / ".github/workflows"
        def read(name):
            return yaml.load((root/name).read_text(), Loader=yaml.BaseLoader)
        wf = read("training-capture.yml")
        self.assertEqual(wf["on"]["schedule"], [dict(cron=k, timezone=slot.PT.key) for k in slot.TRIGGERS])
        self.assertEqual(["11 8 * * *", "23 8 * * *"],
                         [s["cron"] for s in read("daily-card.yml")["on"]["schedule"]])
        self.assertEqual("false", wf["concurrency"]["cancel-in-progress"])
        self.assertEqual(wf["jobs"]["capture"]["name"], slot.JOB)
        self.assertEqual(wf["jobs"]["capture"]["needs"], "guard")
        self.assertEqual(wf["permissions"], {"contents": "read"})
        for job in wf["jobs"].values():
            permissions = job.get("permissions", wf["permissions"])
            self.assertLessEqual(set(permissions), {"actions", "contents"})
            self.assertEqual(set(permissions.values()), {"read"})
        self.assertNotIn("workflow_dispatch", wf["on"])

    def test_dst_transition_days_use_correct_local_hour(self):
        for dt, hour in [("2026-03-07", 15), ("2026-03-08", 14),
                         ("2026-11-01", 15), ("2026-10-31", 14)]:
            t = datetime.fromisoformat(f"{dt}T{hour}:17:00+00:00")
            self.assertTrue(slot.decide(api(t), ENV, t)["admit"])
            for delta in [-1, 1]:
                self.assertFalse(slot.decide(None, ENV, t+timedelta(hours=delta))["admit"])

    def test_timing_and_reruns_never_read_or_produce(self):
        for offset in [-14, 25, 454]:
            self.assertEqual(slot.decide(None, ENV, WINTER+timedelta(minutes=offset))["status"], "TIMING_HOLD")
        self.assertFalse(slot.decide(None, dict(ENV, GITHUB_RUN_ATTEMPT="2"), WINTER)["admit"])

    def test_reserve_first_and_suppression_after_failure(self):
        reserve = dict(ENV, CAPTURE_CRON="29 7 * * *")
        self.assertTrue(slot.decide(api(), reserve, WINTER)["admit"])
        prior = dict(run(WINTER, 30), status="completed", conclusion="failure")
        for result in ("success", "cancelled", "failure"):
            for event in [reserve, ENV]:
                out = slot.decide(api(prior=prior, conclusion=result), event, WINTER)
                self.assertFalse(out["admit"])
                self.assertEqual(out["producer"], 30)
        self.assertTrue(slot.decide(api(prior=prior, conclusion="skipped"), reserve, WINTER)["admit"])

    def test_closed_on_malformed_ambiguous_foreign_or_late(self):
        for change in [dict(head_branch="fork"), dict(workflow_id=8), dict(id=31), dict(status="in_progress"),
                       dict(created_at="2026-12-26T15:17:00Z")]:
            other = dict(run(WINTER, 30), status="completed", conclusion="failure")
            other.update(change)
            with self.assertRaises(ValueError):
                slot.decide(api(prior=other), ENV, WINTER)
        for change in [dict(GITHUB_REF="refs/heads/dev"), dict(GITHUB_EVENT_NAME="pull_request"),
                       dict(CAPTURE_CRON="17 15 * * *"), dict(GITHUB_SHA="b"*40)]:
            with self.assertRaises(ValueError):
                slot.decide(api(), dict(ENV, **change), WINTER)
        with self.assertRaises(ValueError):
            slot.decide(api(WINTER-timedelta(minutes=20)), ENV, WINTER)


class Scoreboards(unittest.TestCase):
    def read(self, raw):
        return fetcher.espn("NBA", date(2026,12,26), request=lambda u:raw, clock=lambda:WINTER)

    def test_identity_and_empty_scope(self):
        self.assertEqual(self.read(response())["status"], "OUT_OF_SCOPE")
        for raw in [b"{}", response("NFL"), response(events=[game(),game()]), response(events=[{}])]:
            self.assertEqual(self.read(raw)["status"], "SCHEDULE_HOLD")
        self.assertEqual(self.read(b"bad")["status"], "PIPELINE_FAILURE")
        duplicate = response().replace(b'"events":', b'"events": [], "events":')
        self.assertEqual(self.read(duplicate)["status"], "PIPELINE_FAILURE")
        row = self.read(response(events=[game()]))
        self.assertEqual(row["events"][0]["home_points"], 101)
        self.assertNotIn("hidden", str(row))

    def test_http_status_and_hard_time_limit(self):
        for status in (403, 429, 502):
            cp = subprocess.CompletedProcess([], 0, stdout=b"{}\n"+str(status).encode())
            with patch.object(subprocess, "run", return_value=cp) as call:
                row = fetcher.espn("NBA", WINTER.date())
                self.assertEqual(row["status"], "PIPELINE_FAILURE")
                self.assertEqual(row["reason"], "HTTP_"+str(status))
                self.assertLessEqual(call.call_args.kwargs["timeout"], 14)
        with patch.object(subprocess, "run", side_effect=subprocess.TimeoutExpired("curl", 14)):
            row = fetcher.espn("NBA", WINTER.date())
            self.assertEqual(row["reason"], "REQUEST_TIMEOUT")

    def test_complete_bounded_training_capture_cannot_be_a_forward_receipt(self):
        from scripts.training_boundary import forward_json
        def get(url):
            if "espn.com" not in url:
                raise TimeoutError
            league = next(k for k, v in fetcher.ROUTES.items() if v[0] in url)
            return response(league, [game()] if league == "NBA" and "20261226" in url else [])
        with tempfile.TemporaryDirectory() as tmp, patch.object(fetcher, "ROOT", Path(tmp)):
            payload = fetcher.capture(ENV, clock=lambda:WINTER, request=get)
            self.assertTrue(payload["capture_complete"])
            self.assertFalse(payload["action_authority"] or payload["forward_eligible"])
            original, = Path(tmp).rglob("receipt.json")
            copied = Path(tmp) / "forward.json"
            copied.write_bytes(original.read_bytes())
            with self.assertRaisesRegex(ValueError, "TRAINING_ONLY_RECEIPT"):
                forward_json(copied)

    def test_late_start_and_rollover_never_fetch(self):
        with tempfile.TemporaryDirectory() as tmp, patch.object(fetcher, "ROOT", Path(tmp)):
            data = fetcher.capture(ENV, clock=lambda:WINTER+timedelta(days=1), request=None)
            self.assertFalse(data["capture_complete"])
            self.assertEqual({r["status"] for r in data["sources"]}, {"TIMING_HOLD"})

    def test_partial_failure_and_append_only_receipt(self):
        def get(url):
            if "espn.com" not in url:
                raise TimeoutError
            if "nba/" in url:
                raise TimeoutError
            return response("NFL" if "nfl" in url else "CBB")
        with tempfile.TemporaryDirectory() as tmp, patch.object(fetcher, "ROOT", Path(tmp)):
            payload = fetcher.capture(ENV, clock=lambda:WINTER, request=get)
            path, = Path(tmp).rglob("receipt.json")
            receipt = json.loads(path.read_bytes())
            self.assertEqual(receipt["lane"], "TRAINING_ONLY")
            self.assertEqual(verify_training_receipt(receipt), payload)
            self.assertFalse(payload["forward_eligible"] or payload["capture_complete"])
            self.assertEqual(sum(r["status"]=="OUT_OF_SCOPE" for r in payload["sources"]), 4)
            with self.assertRaises(FileExistsError):
                fetcher.capture(ENV, clock=lambda:WINTER, request=None)


class ProviderRouting(unittest.TestCase):
    def route(self, league, body, backup=None):
        def request(url):
            if "espn.com" in url:
                if backup is None:
                    self.fail("unnecessary fallback")
                return backup
            if body is None:
                raise TimeoutError
            return body
        return fetcher.collect(league, date(2026,12,26), clock=lambda:WINTER, request=request)

    def test_nba_league_source_and_score(self):
        g = dict(gameId="0022600439", leagueId="00", gameTimeUtc="2026-12-26T20:30Z",
                 gameStatus=3, gameStatusText="Final", homeTeam=dict(teamId=1610612759,score=102),
                 awayTeam=dict(teamId=1610612752,score=96))
        data = dict(selectedDate="2026-12-26", hasError=False,
                    gameCardFeed=dict(modules=[dict(cards=[dict(cardData=g)])]))
        body = b'<script id="__NEXT_DATA__">'+json.dumps(dict(props=dict(pageProps=data))).encode()+b'</script>'
        r = self.route("NBA", body)
        self.assertEqual((r["provider"], r["events"][0]["home_points"]), ("NBA.com",102))
        wrong = self.route("NBA",body.replace(b"2026-12-26",b"2026-12-25"),response(events=[game()]))
        self.assertEqual(wrong["prior_attempt"]["reason"], "NBA_PAGE")
        # Flatten a primary and fallback batch. An ID collision cannot merge them.
        primary, backup = r["events"][0], wrong["events"][0]
        self.assertEqual([e["provider"] for e in (primary, backup)], ["NBA.com", "ESPN"])
        collision = dict(backup, id=primary["id"])
        self.assertNotEqual(fetcher.event_key(r, primary), fetcher.event_key(wrong, collision))
        with self.assertRaisesRegex(ValueError, "PROVIDER_MISMATCH"):
            fetcher.event_key(r, collision)

    def test_ncaa_final_and_explicit_empty_check(self):
        doc = dict(inputMD5Sum="abc",updated_at="2026-12-27", games=[])
        r = self.route("CBB", json.dumps(doc).encode(), response("CBB"))
        self.assertEqual(r["prior_attempt"]["reason"],"EMPTY_REQUIRES_CONFIRMATION")
        self.assertEqual(r["status"], "OUT_OF_SCOPE")
        g = dict(gameState="final",gameID="17",startDate="12/26/2026",
                 startTimeEpoch=str(int(slot.instant("2026-12-26T21:00Z").timestamp())),
                 home=dict(names=dict(seo="tigers"),score="74"),away=dict(names=dict(seo="hawks"),score="69"))
        doc["games"] = [dict(game=g)]
        r = self.route("CBB",json.dumps(doc).encode())
        self.assertEqual(r["events"][0]["home"],"tigers")
        self.assertIsNone(r["events"][0]["neutral"])

    def test_nflverse_and_pending_score(self):
        header = b'game_id,season,week,gameday,gametime,home_team,away_team,home_score,away_score,result,total,overtime,location,spread_line\n'
        b = header+b'2026_16_WAS_MIN,2026,16,2026-12-26,20:00,MIN,WAS,20,10,10,30,0,Home,-7\n'
        r = self.route("NFL",b)
        self.assertEqual(r["provider"],"nflverse")
        self.assertNotIn("spread_line",str(r))
        self.assertEqual(r["events"][0]["start"], "2026-12-27T01:00:00+00:00")
        r = self.route("NFL",b.replace(b"20,10,10,30,0",b",,,,"),response("NFL"))
        self.assertEqual(r["prior_attempt"]["reason"],"NFL_RESULT_PENDING")
        self.assertFalse(r["events"])
        self.assertEqual(r["status"],"SCHEDULE_HOLD")

    def test_timeout_falls_back_once_and_retains_failure(self):
        r = self.route("NBA",None,response(events=[game()]))
        self.assertEqual(r["provider"],"ESPN")
        self.assertEqual(r["prior_attempt"]["reason"],"REQUEST_TIMEOUT")
        self.assertEqual(len(r["events"]),1)
        failed = self.route("NBA",None,b"bad")
        self.assertEqual(failed["status"],"PIPELINE_FAILURE")
