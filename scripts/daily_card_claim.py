"""Elect one native GitHub run per Pacific slate using an atomic, create-only tag ref."""
from __future__ import annotations

import datetime as dt
import json
import os
import re
import socket
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.parse import quote
from urllib.request import Request, urlopen
from zoneinfo import ZoneInfo

REPOSITORY = "georgemunoz1-ui/sports-model"
OWNER_SCHEMA = "sports.daily_card_owner.v1"
WORKFLOW = ".github/workflows/daily-card.yml"
SHA = re.compile(r"[0-9a-f]{40}")
POSITIVE = re.compile(r"[1-9][0-9]*")
PACIFIC = ZoneInfo("America/Los_Angeles")


class GitHub:
    def __init__(self, token=None, repository=REPOSITORY):
        if repository != REPOSITORY:
            raise ValueError("Trusted repository required")
        self.repository = repository
        self.token = token

    def request(self, method, path, payload=None):
        if not path.startswith("/") or path.startswith("//"):
            raise ValueError("Repository-relative API path required")
        if not self.token and method != "GET":
            raise ValueError("A GitHub token is required for writes")
        req = Request(
            "https://api.github.com/repos/" + self.repository + path,
            method=method, data=json.dumps(payload).encode() if payload is not None else None,
            headers={**({"Authorization": "Bearer " + self.token} if self.token else {}),
                     "Accept": "application/vnd.github+json",
                     "Content-Type": "application/json", "X-GitHub-Api-Version": "2026-03-10",
                     "User-Agent": "daily-card-coordinator"},
        )
        with urlopen(req, timeout=20) as response:
            data = response.read()
            return json.loads(data) if data else None


def read_tag_with_clock(api, name):
    """Read an exact annotated ref, its bound payload and the Git object’s tagger clock."""
    try:
        ref = api.request("GET", "/git/ref/tags/" + quote(name, safe="/"))
    except HTTPError as exc:
        if exc.code == 404:
            return None
        raise
    if ref["ref"] != "refs/tags/" + name or ref["object"]["type"] != "tag":
        raise ValueError("Claim ref identity mismatch")
    tag_sha = ref["object"]["sha"]
    if not SHA.fullmatch(tag_sha):
        raise ValueError("Invalid claim tag SHA")
    tag = api.request("GET", "/git/tags/" + tag_sha)
    payload = json.loads(tag["message"])
    if (not isinstance(payload, dict) or tag["tag"] != name or tag["sha"] != tag_sha
            or tag["object"]["type"] != "commit" or not SHA.fullmatch(str(payload.get("head_sha")))
            or tag["object"]["sha"] != payload["head_sha"]):
        raise ValueError("Claim annotation disagrees with its Git object")
    return payload, tag.get("tagger", {}).get("date")


def read_tag(api, name):
    annotation = read_tag_with_clock(api, name)
    return annotation[0] if annotation is not None else None


def acquire_tag(api, name, head_sha, payload):
    """Only the reference creation elects a writer. Always verify the winning reference."""
    if not SHA.fullmatch(head_sha) or payload.get("head_sha") != head_sha:
        raise ValueError("Claim target must match the payload")
    existing = read_tag(api, name)
    if existing is not None:
        return existing
    tag = api.request("POST", "/git/tags", {
        "tag": name, "message": json.dumps(payload, separators=(",", ":"), sort_keys=True),
        "type": "commit", "object": head_sha,
        "tagger": {"name": "github-actions[bot]",
                   "email": "41898282+github-actions[bot]@users.noreply.github.com"},
    })
    if not SHA.fullmatch(tag["sha"]):
        raise ValueError("Invalid tag creation response")
    try:
        api.request("POST", "/git/refs", {"ref": "refs/tags/" + name, "sha": tag["sha"]})
    except HTTPError as exc:
        # 422 includes "already exists". Permission/policy failures without a ref remain failures.
        if exc.code not in (409, 422) and exc.code < 500:
            raise
        winner = read_tag(api, name)
        if winner is None:
            raise
        return winner
    except (URLError, socket.timeout, ConnectionError):
        # A transport interruption may follow a committed POST. Never issue a second write here.
        winner = read_tag(api, name)
        if winner is None:
            raise
        return winner
    winner = read_tag(api, name)
    if winner is None:
        raise RuntimeError("Claim creation was acknowledged but exact readback was unavailable")
    return winner


def owner_tag(day):
    if dt.date.fromisoformat(day).isoformat() != day:
        raise ValueError("Expected Pacific slate date in YYYY-MM-DD format")
    return "daily-card-owner/" + day


def validate_owner_record(record, day):
    if (set(record) != {"schema", "date", "run_id", "head_sha", "repository"}
            or record["schema"] != OWNER_SCHEMA or record["date"] != day
            or record["repository"] != REPOSITORY or not isinstance(record["run_id"], str)
            or not POSITIVE.fullmatch(record["run_id"]) or not SHA.fullmatch(record["head_sha"])):
        raise ValueError("Invalid dated native owner record")
    return record


def read_owner(api, day):
    record = read_tag(api, owner_tag(day))
    return validate_owner_record(record, day) if record is not None else None


def claim(api, day, run_id, head_sha):
    candidate = validate_owner_record(
        {"schema": OWNER_SCHEMA, "date": day, "run_id": run_id,
         "head_sha": head_sha, "repository": api.repository}, day)
    record = validate_owner_record(acquire_tag(api, owner_tag(day), head_sha, candidate), day)
    if record["run_id"] == run_id and record["head_sha"] != head_sha:
        raise ValueError("Owning run ID changed commit")
    return record


def main():
    event = os.environ["GITHUB_EVENT_NAME"]
    if (os.environ["GITHUB_REPOSITORY"] != REPOSITORY or os.environ["GITHUB_REF"] != "refs/heads/main"
            or event not in ("schedule", "workflow_dispatch")):
        raise ValueError("Only the designated default-branch native workflow can claim a slate")
    api = GitHub(os.environ["GH_TOKEN"])
    run_id = os.environ["GITHUB_RUN_ID"]
    head_sha = os.environ["GITHUB_SHA"]
    if not POSITIVE.fullmatch(run_id) or not SHA.fullmatch(head_sha):
        raise ValueError("Invalid native workflow start identity")
    run = api.request("GET", "/actions/runs/" + run_id)
    if (str(run["id"]) != run_id or run["head_sha"] != head_sha or run["head_branch"] != "main"
            or run["event"] != event or run["path"] != WORKFLOW
            or run["repository"]["full_name"] != REPOSITORY or run["head_repository"]["full_name"] != REPOSITORY):
        raise ValueError("Live native workflow identity mismatch")
    created = dt.datetime.fromisoformat(run["created_at"].replace("Z", "+00:00"))
    if created.tzinfo is None:
        raise ValueError("An offset is required for the GitHub run clock")
    today = dt.datetime.now(PACIFIC).date().isoformat()
    day = os.environ.get("REQUESTED_DATE") if event == "workflow_dispatch" else created.astimezone(PACIFIC).date().isoformat()
    if day != today or created.astimezone(PACIFIC).date().isoformat() != day:
        raise ValueError("Native claim requires the current Pacific date and matching original run date")
    record = claim(api, day, run_id, head_sha)
    own = record["run_id"] == run_id
    with Path(os.environ["GITHUB_OUTPUT"]).open("a") as output:
        output.write(f"is_owner={str(own).lower()}\nowner_run_id={record['run_id']}\ndate={day}\n")
    print(json.dumps({"date": day, "owner": record, "current_run_id": run_id, "admitted": own}))


if __name__ == "__main__":
    main()
