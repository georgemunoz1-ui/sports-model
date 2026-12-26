"""Multi-provider scoreboard snapshots, never forward evidence. No forecast, fit or registration."""
from datetime import date, datetime, timedelta
import csv
import hashlib
import json
import os
from pathlib import Path
import re
import subprocess
from zoneinfo import ZoneInfo

from scripts.check_training_capture import REPO, UTC, instant, require
from scripts.training_boundary import make_training_receipt, verify_training_receipt
from scripts import training_sources
from scripts.training_slot import in_window

ROOT = Path(__file__).resolve().parents[1]
EASTERN = ZoneInfo("America/New_York")
ROUTES = {"NBA": ("basketball/nba", "46"), "CBB": ("basketball/mens-college-basketball", "41"),
          "NFL": ("football/nfl", "28")}
LIMIT = 1000
MAX_SIZE = 16_000_000


def utc():
    return datetime.now(UTC)


def fetch(url):
    # Hard limit over name resolution, connection and body, including trickle responses.
    res = subprocess.run(["curl", "-q", "--silent", "--show-error", "--proto", "=https",
                          "--connect-timeout", "4", "--max-time", "12", "--max-filesize", str(MAX_SIZE),
                          "--write-out", "\n%{http_code}", url], capture_output=True, timeout=14)
    if res.returncode == 28:
        raise TimeoutError("WALL_TIMEOUT")
    if res.returncode:
        raise OSError(f"CURL_{res.returncode}")
    body, status = res.stdout.rsplit(b"\n", 1)
    require(status == b"200", "HTTP_" + status.decode("ascii"))
    require(0 < len(body) <= MAX_SIZE, "RESPONSE_SIZE")
    return body


def unique_fields(items):
    fields = dict(items)
    require(len(fields) == len(items), "AMBIGUOUS_SCOREBOARD")
    return fields


def scoreboard(league, day, doc):
    """Only keep league-specific schedule and final-score fields. Day is ESPN's Eastern date."""
    entries = doc["leagues"]
    require(len(entries) == 1 and str(entries[0]["id"]) == ROUTES[league][1] and
            entries[0]["slug"] == ROUTES[league][0].split("/")[1], "LEAGUE")
    events = doc["events"]
    require(type(events) is list and len(events) < LIMIT, "INCOMPLETE_PAGE")
    seen, rows = set(), []
    for event in events:
        key, tip = event["id"], instant(event["date"])
        require(isinstance(key, str) and key.isdigit() and key not in seen, "EVENT_ID")
        seen.add(key)
        require(tip.astimezone(EASTERN).date() == day, "SCHEDULE_DAY")
        game, = event["competitions"]
        require(game["id"] == key and type(game["neutralSite"]) is bool, "FIXTURE")
        teams = {t["homeAway"]: t for t in game["competitors"]}
        require(len(game["competitors"]) == 2 and set(teams) == {"home", "away"}, "SIDES")
        h, a = teams["home"], teams["away"]
        require(h["id"] != a["id"] and all(isinstance(t["id"], str) and t["id"].isdigit()
                and t["id"] == t["team"]["id"] for t in (h, a)), "TEAM_ID")
        state = event["status"]["type"]
        require(type(state["completed"]) is bool and state["state"] in {"pre", "in", "post"}
                and state["name"] in {"STATUS_SCHEDULED", "STATUS_IN_PROGRESS", "STATUS_HALFTIME",
                                      "STATUS_END_PERIOD", "STATUS_FINAL", "STATUS_FINAL_OT"},
                "UNRESOLVED_SCHEDULE")
        final = state["name"] in {"STATUS_FINAL", "STATUS_FINAL_OT"}
        phase = "post" if final else "pre" if state["name"] == "STATUS_SCHEDULED" else "in"
        require(final == state["completed"] and state["state"] == phase, "FINAL_STATUS")
        row = dict(id=key, provider="ESPN", start=tip.isoformat(), home=h["id"], away=a["id"],
                   neutral=game["neutralSite"], status=state["name"])
        if final:
            require(all(re.fullmatch("[0-9]{1,3}", str(t["score"])) for t in (h, a)), "SCORE")
            row.update(home_points=int(h["score"]), away_points=int(a["score"]))
            require(league == "NFL" or row["home_points"] != row["away_points"], "UNRESOLVED_TIE")
        rows.append(row)
    return rows


def espn(league, day, *, request=fetch, clock=utc):
    route = ROUTES[league][0]
    url = (f"https://site.api.espn.com/apis/site/v2/sports/{route}/scoreboard"
           f"?dates={day:%Y%m%d}&limit={LIMIT}" + ("&groups=50" if league == "CBB" else ""))
    started = clock()
    row = dict(provider="ESPN", league=league, date_et=str(day), url=url, requested=started.isoformat(),
               status="PIPELINE_FAILURE", events=[])
    try:
        raw = request(url)
        row["source_sha256"] = hashlib.sha256(raw).hexdigest()
        doc = json.loads(raw, object_pairs_hook=unique_fields)
        try:
            events = scoreboard(league, day, doc)
        except (KeyError, TypeError, AttributeError, ValueError, OverflowError) as exc:
            row.update(status="SCHEDULE_HOLD", reason=str(exc) if isinstance(exc, ValueError)
                       and str(exc).isidentifier() else "INVALID_SCHEDULE")
        else:
            row.update(status="CAPTURED" if events else "OUT_OF_SCOPE", events=events)
    except (subprocess.TimeoutExpired, TimeoutError):
        row.update(reason="REQUEST_TIMEOUT")
    except (OSError, ValueError) as exc:
        row.update(reason=str(exc)[:90])
    finished = clock()
    row["observed"] = finished.isoformat()
    if finished < started or any(instant(e["start"]) >= finished for e in row["events"] if "home_points" in e):
        row.update(status="TIMING_HOLD", reason="SOURCE_CLOCK", events=[])
    return row


def event_key(record, event):
    require(event["provider"] == record["provider"], "PROVIDER_MISMATCH")
    return record["league"], event["provider"], event["id"]


def collect(league, day, *, request=fetch, clock=utc, window_day=None):
    provider, url = training_sources.endpoint(league, day)
    started = clock()
    first = dict(league=league, date_et=str(day), provider=provider, url=url,
                 requested=started.isoformat(), events=[], status="PIPELINE_FAILURE")
    try:
        raw = request(url)
        first["source_sha256"] = hashlib.sha256(raw).hexdigest()
        first["events"] = training_sources.parse(league, day, raw, clock(), unique_fields)
        for event in first["events"]:
            event["provider"] = provider
        first["status"] = "CAPTURED"
    except (TimeoutError, subprocess.TimeoutExpired):
        first["reason"] = "REQUEST_TIMEOUT"
    except OSError:
        first["reason"] = "TRANSPORT_ERROR"
    except (ValueError, TypeError, KeyError, AttributeError, OverflowError, csv.Error) as exc:
        first.update(status="SCHEDULE_HOLD",
                     reason=str(exc) if str(exc).isidentifier() else "INVALID_RESPONSE")
    end = clock()
    first["observed"] = end.isoformat()
    if end < started or (window_day and not in_window(end, window_day)):
        return dict(first, status="TIMING_HOLD", reason="SOURCE_CLOCK", events=[])
    if first["status"] == "CAPTURED":
        return first
    other = espn(league, day, request=request, clock=clock)
    other["prior_attempt"] = first
    if other["status"] == "OUT_OF_SCOPE" and first.get("reason") not in (
            "EMPTY_REQUIRES_CONFIRMATION", "REQUEST_TIMEOUT", "TRANSPORT_ERROR"):
        other.update(status="SCHEDULE_HOLD", reason="UNCONFIRMED_EMPTY")
    return other


def capture(env, *, request=fetch, clock=utc):
    day = date.fromisoformat(env["PACIFIC_DAY"])
    run, sha = env["GITHUB_RUN_ID"], env["GITHUB_SHA"]
    require(env["GITHUB_REPOSITORY"] == REPO and env["GITHUB_REF"] == "refs/heads/main" and
            env["GITHUB_EVENT_NAME"] == "schedule" and env["GITHUB_RUN_ATTEMPT"] == "1" and
            re.fullmatch("[1-9][0-9]*", run) and re.fullmatch("[0-9a-f]{40}", sha), "CAPTURE_CONTEXT")
    out = ROOT
    for part in ("data", "training", "scoreboards", str(day), run+"-1"):
        out /= part
        require(not out.is_symlink(), "TRAINING_REDIRECT")
    out.mkdir(exist_ok=False, parents=True)
    sources = []
    for when in (day - timedelta(days=1), day):
        for league in ROUTES:
            if not in_window(clock(), day):
                sources.append(dict(league=league, date_et=str(when), status="TIMING_HOLD",
                                    reason="OUTSIDE_PACIFIC_WINDOW", events=[]))
                continue
            record = collect(league, when, request=request, clock=clock, window_day=day)
            if not in_window(instant(record["observed"]), day):
                record.update(status="TIMING_HOLD", reason="LATE_CAPTURE", events=[])
            sources.append(record)
    seen = set()
    for record in sources:
        for event in record["events"]:
            key = event_key(record, event)
            if key in seen:
                record.update(status="SCHEDULE_HOLD", reason="DUPLICATE_EVENT_ACROSS_DATES")
            seen.add(key)
    ok = all(r["status"] in {"CAPTURED", "OUT_OF_SCOPE"} for r in sources)
    payload = dict(schema="training.scoreboards.v1", source_sha=sha, day_pt=str(day), run_id=run,
                   attempt=1, sources=sources, capture_complete=ok, forward_eligible=False,
                   action_authority=False, model_run=False, official_units=0)
    path = out / "receipt.json"
    with path.open("x", encoding="utf-8") as f:
        json.dump(make_training_receipt(payload), f, sort_keys=True, allow_nan=False)
    require(verify_training_receipt(json.loads(path.read_bytes())) == payload, "RECEIPT_READBACK")
    return payload


if __name__ == "__main__":
    result = capture(os.environ)
    for row in result["sources"]:
        print(row["date_et"], row["league"], row.get("provider", "NONE"), row["status"], len(row["events"]), row.get("reason", ""))
    raise SystemExit(0 if result["capture_complete"] else 1)
