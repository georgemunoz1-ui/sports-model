"""One manual US NBA h2h request. Publish a diagnostic receipt only.

The Odds API /v4/sports/{sport}/odds costs one credit for one market and
region. No subscription introspection is available from the quota headers.
Dispatch requires the operator's confirmation of a free account and terms.
https://the-odds-api.com/liveapi/guides/v4/
https://the-odds-api.com/terms-and-conditions.html

Raw bytes remain in a private temporary directory on the GitHub runner.
Never publish a reusable feed or normalized quote table from a public repo.
"""
from collections import defaultdict
from hashlib import sha256
import json
import os
from pathlib import Path
import sys
from tempfile import TemporaryDirectory

from research.accuracy_v2 import quote_intake as intake
from scripts import capture_cross_sport_current_odds as collector


POLICY = dict(schema="sports.issue173.pilot.v1", sport="NBA", market="h2h", region="us",
              max_requests=1, max_credits=1, raw_retained=False, cohort="ALL_PROVIDER_EVENTS",
              status="RED/HOLD", action_authority=False, market_overlay=False, pick="NO_PICK",
              official_units=0, qualified_n=0, close_verified=False, clv=None, authenticated_n=0)
REPO = "georgemunoz1-ui/sports-model"
FRESHNESS = 900  # diagnostic age at retrieval only, no decision time certification


def _identity():
    return {"run_id": os.environ["GITHUB_RUN_ID"], "commit": os.environ["GITHUB_SHA"],
            "attempt": os.environ["GITHUB_RUN_ATTEMPT"]}


def _review(report, directory, frozen, clock, fetch):
    kwargs = {} if fetch is None else {"fetch": fetch}
    r = collector.capture("NBA", "h2h", directory, free_plan_confirmed=True, clock=clock, **kwargs)
    sealed = clock()
    digest = sha256((directory / "receipt.json").read_bytes()).hexdigest()
    report.update(requests=r["request_attempts"], http_status=r["http_status"], quota=r["quota"],
                  collector_status=r["status"], requested_at=r["request_started_at"],
                  retrieved_at=r["retrieved_at"], finished_at=r["finished_at"],
                  sealed_at=sealed.isoformat(), receipt_sha256=digest)
    # Never expose a hash of a potential error response containing credentials.
    if r["status"] in ("CAPTURED", "CAPTURED_WITH_HOLDS"):
        report["raw_sha256"] = r["response_sha256"]
    r, payload = intake._read_capture(directory, digest, sealed, frozen, 1)
    received = intake._clock(r["retrieved_at"])
    by_book = defaultdict(list)
    for q in r["quotes"]:
        by_book[q["provider_event_id"], q["bookmaker"]].append(q)
    market_pairs, book_pairs, stale, incomplete = 0, 0, 0, 0
    covered = set()
    for (event, _), pair in by_book.items():
        if len(pair) != 2 or {q["side"] for q in pair} != {pair[0]["home"], pair[0]["away"]}:
            incomplete += 1
        elif any((received - intake._clock(q["source_update_at"])).total_seconds() > FRESHNESS
                 for q in pair):
            stale += 1
        elif pair[0]["update_field"] == "market.last_update":
            market_pairs += 1
            covered.add(event)
        else:
            book_pairs += 1
    report.update(provider_events=len(payload), returned_book_groups=len(by_book),
                  market_clock_pairs=market_pairs, book_clock_pairs=book_pairs,
                  market_clock_events=len(covered), max_age_seconds=FRESHNESS,
                  stale_pairs=stale, incomplete_pairs=incomplete, holds=r["holds"],
                  disposition="SOURCE_LIMITATION")
    if r["holds"] or incomplete or stale or not market_pairs:
        report["stop"] = "SOURCE_LIMITATION" if not market_pairs else "PARTIAL_OR_INVALID_CAPTURE"


def run_once(destination, *, fetch=None, clock=collector.utc):
    """A unique local directory, main branch and first dispatch attempt are mandatory."""
    destination = Path(destination)
    destination.mkdir(mode=0o700, exist_ok=False)
    frozen = clock()
    report = dict(POLICY, **_identity(), frozen_at=frozen.isoformat(), stop=None, requests=0)
    if (os.getenv("GITHUB_REPOSITORY") != REPO or os.getenv("GITHUB_REF") != "refs/heads/main"
            or os.getenv("GITHUB_EVENT_NAME") != "workflow_dispatch" or report["attempt"] != "1"):
        report["stop"] = "FIRST_MANUAL_MAIN_ATTEMPT_ONLY"
    elif os.getenv("CONFIRM_FREE_PLAN_AND_TERMS") != "true":
        report["stop"] = "FREE_PLAN_OR_TERMS_UNCONFIRMED"
    else:
        # Capture and normalize privately. Only the allowlisted public summary leaves this directory.
        try:
            with TemporaryDirectory() as scratch:
                _review(report, Path(scratch) / "private", frozen, clock, fetch)
        except (OSError, KeyError, TypeError, ValueError, OverflowError) as exc:
            report["stop"] = intake._reason(exc)
    body = (intake._canonical(report) + "\n").encode()
    with (destination / "summary.json").open("xb") as f:
        f.write(body)
    return sha256(body).hexdigest()


def verify(folder, expected):
    folder = Path(folder)
    if {p.name for p in folder.iterdir()} != {"summary.json"}:
        raise ValueError("UNEXPECTED_ARTIFACT_CONTENTS")
    body = (folder / "summary.json").read_bytes()
    if sha256(body).hexdigest() != expected:
        raise ValueError("ARTIFACT_DIGEST")
    report = json.loads(body, object_pairs_hook=intake._unique)
    for k, v in {**POLICY, **_identity()}.items():
        if k not in report or intake._canonical(report[k]) != intake._canonical(v):
            raise ValueError("ARTIFACT_POLICY_OR_IDENTITY")
    if report["stop"] is None:
        if (report.get("disposition") != "SOURCE_LIMITATION" or report.get("requests") != 1
                or report.get("http_status") != 200 or not report.get("market_clock_pairs")):
            raise ValueError("INCOMPLETE_READBACK")
    return report


if __name__ == "__main__":
    command, directory = sys.argv[1:3]
    if command == "capture":
        digest = run_once(directory)
        with open(os.environ["GITHUB_OUTPUT"], "a", encoding="utf-8") as output:
            output.write(f"digest={digest}\n")
    elif command == "verify":
        summary = verify(directory, os.environ["EXPECTED_DIGEST"])
        print(intake._canonical(summary))
        if summary["stop"]:
            raise SystemExit(2)
    else:
        raise SystemExit("Unknown subcommand")
