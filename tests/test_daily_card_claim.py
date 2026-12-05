"""Offline date ownership and downstream admission regressions."""
import datetime as dt
import hashlib
import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from urllib.error import HTTPError, URLError

import yaml

from scripts import daily_card_claim as c


SHA1 = "1" * 40
SHA2 = "2" * 40
DAY = "2026-12-04"


class GitAPI:
    repository = c.REPOSITORY

    def __init__(self):
        self.refs = {}
        self.tags = {}
        self.call_before_ref = None
        self.lose_ack = False
        self.run = {}

    def request(self, method, path, payload=None):
        if method == "GET" and path.startswith("/actions/runs/"):
            return self.run
        if method == "GET" and path.startswith("/git/ref/"):
            ref = "refs/" + path.removeprefix("/git/ref/")
            if ref not in self.refs:
                raise HTTPError(path, 404, "Not found", {}, None)
            return self.refs[ref]
        if method == "GET" and path.startswith("/git/tags/"):
            return self.tags[path.rsplit("/", 1)[1]]
        if method == "POST" and path == "/git/tags":
            tag_sha = hashlib.sha1(json.dumps(payload, sort_keys=True).encode()).hexdigest()
            self.tags[tag_sha] = {**payload, "sha": tag_sha, "object": {"type": "commit", "sha": payload["object"]}}
            return self.tags[tag_sha]
        if method == "POST" and path == "/git/refs":
            callback, self.call_before_ref = self.call_before_ref, None
            if callback is not None:
                callback()
            ref = payload["ref"]
            if ref in self.refs:
                raise HTTPError(path, 422, "Reference already exists", {}, None)
            self.refs[ref] = {"ref": ref, "object": {"type": "tag", "sha": payload["sha"]}}
            if self.lose_ack:
                raise URLError("lost response")
            return self.refs[ref]
        raise AssertionError((method, path))


class ClaimTests(unittest.TestCase):
    def test_atomic_race_and_retry(self):
        api = GitAPI()
        api.call_before_ref = lambda: c.claim(api, DAY, "200", SHA2)
        first = c.claim(api, DAY, "100", SHA1)
        self.assertEqual(first["run_id"], "200")
        self.assertEqual(first, c.claim(api, DAY, "200", SHA2))
        self.assertEqual(first, c.read_owner(api, DAY))
        self.assertEqual(1, len(api.refs))
        with self.assertRaisesRegex(ValueError, "changed commit"):
            c.claim(api, DAY, "200", SHA1)

    def test_post_committed_with_lost_response(self):
        api = GitAPI()
        api.lose_ack = True
        self.assertEqual("123", c.claim(api, DAY, "123", SHA1)["run_id"])
        self.assertEqual("123", c.claim(api, DAY, "456", SHA2)["run_id"])

    def test_wrong_record_cannot_be_treated_as_ownership(self):
        api = GitAPI()
        c.claim(api, DAY, "111", SHA1)
        key = "refs/tags/daily-card-owner/" + DAY
        tag = api.tags[api.refs[key]["object"]["sha"]]
        orig = tag["message"]
        for invalid in [{"schema": "other"}, {"date": "2026-12-05"}, {"repository": "fork/repo"},
                        {"run_id": "../42"}, {"head_sha": SHA2}]:
            tag["message"] = json.dumps({**json.loads(orig), **invalid})
            with self.assertRaises(ValueError):
                c.read_owner(api, DAY)
        tag["message"] = orig
        api.refs[key]["object"]["type"] = "commit"
        with self.assertRaises(ValueError):
            c.claim(api, DAY, "999", SHA1)
        self.assertIsNone(c.read_owner(api, "2026-12-05"))

    def test_clock_and_payload_are_from_the_same_exact_tag(self):
        api = GitAPI()
        name = c.owner_tag(DAY)
        self.assertIsNone(c.read_tag_with_clock(api, name))
        winner = c.claim(api, DAY, "123", SHA1)
        tag = api.tags[api.refs["refs/tags/" + name]["object"]["sha"]]
        self.assertNotIn("date", tag["tagger"])  # The client leaves stamping to GitHub.
        tag["tagger"]["date"] = "2026-12-04T20:50:00Z"
        self.assertEqual((winner, "2026-12-04T20:50:00Z"), c.read_tag_with_clock(api, name))

    def test_failed_ref_write_without_winner_is_an_error(self):
        api = GitAPI()
        def denied():
            raise HTTPError("/git/refs", 422, "Tag protection refusal", {}, None)
        api.call_before_ref = denied
        with self.assertRaises(HTTPError):
            c.claim(api, DAY, "33", SHA1)
        self.assertEqual({}, api.refs)

    def test_wrong_clock_context_or_repository_cannot_claim(self):
        api = GitAPI()
        today = dt.datetime.now(c.PACIFIC)
        day = today.date().isoformat()
        api.run = {"id": 11, "head_sha": SHA1, "head_branch": "main", "event": "schedule",
                   "path": c.WORKFLOW, "repository": {"full_name": c.REPOSITORY},
                   "head_repository": {"full_name": c.REPOSITORY},
                   "created_at": today.isoformat()}
        with tempfile.TemporaryDirectory() as tmp:
            env = {"GITHUB_REPOSITORY": c.REPOSITORY, "GITHUB_REF": "refs/heads/main", "GITHUB_RUN_ID": "11",
                   "GITHUB_EVENT_NAME": "schedule", "GITHUB_SHA": SHA1, "GH_TOKEN": "test",
                   "GITHUB_OUTPUT": tmp + "/out"}
            for invalid in [{"GITHUB_REF": "refs/heads/topic"}, {"GITHUB_EVENT_NAME": "pull_request"},
                            {"GITHUB_REPOSITORY": "fork/repo"}, {"GITHUB_SHA": SHA2}]:
                with patch.dict(os.environ, {**env, **invalid}), patch.object(c, "GitHub", return_value=api):
                    with self.assertRaises(ValueError):
                        c.main()
            with patch.dict(os.environ, env), patch.object(c, "GitHub", return_value=api):
                with patch.dict(api.run, {"created_at": (today-dt.timedelta(days=1)).isoformat()}):
                    with self.assertRaisesRegex(ValueError, "current Pacific date"):
                        c.main()
                self.assertEqual({}, api.refs)
                c.main()
                self.assertEqual(Path(env["GITHUB_OUTPUT"]).read_text(), f"is_owner=true\nowner_run_id=11\ndate={day}\n")

    def test_job_guards_all_native_outputs(self):
        wf = yaml.load((Path(__file__).resolve().parents[1] / ".github/workflows/daily-card.yml").read_text(),
                       Loader=yaml.BaseLoader)
        jobs = wf["jobs"]
        self.assertEqual({"contents": "write", "actions": "read"}, jobs["claim"]["permissions"])
        self.assertIn("github.ref == 'refs/heads/main'", jobs["claim"]["if"])
        self.assertIn("github.repository == 'georgemunoz1-ui/sports-model'", jobs["claim"]["if"])
        self.assertNotIn("pull_request", jobs["claim"]["if"])
        self.assertIn("vars.DAILY_CARD_AUTORECOVERY == 'enabled'", jobs["claim"]["if"])
        self.assertIn("vars.DAILY_CARD_AUTORECOVERY != 'enabled'", jobs["validate"]["if"])
        self.assertEqual(jobs["validate"]["needs"], ["checks", "claim"])
        self.assertIn("needs.checks.result == 'success'", jobs["validate"]["if"])
        self.assertIn("github.ref != 'refs/heads/main' ||", jobs["validate"]["if"])
        self.assertIn("needs.claim.result == 'success' && needs.claim.outputs.is_owner == 'true'", jobs["validate"]["if"])
        for k, job in jobs.items():
            if k not in ("checks", "claim", "validate"):
                self.assertIn("validate", job["needs"], k)
                self.assertIn("needs.validate.result == 'success'", job["if"], k)


if __name__ == "__main__":
    unittest.main()
