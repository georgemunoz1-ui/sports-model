#!/usr/bin/env python3
"""Research-only current-day orchestration; no registration, model promotion or wager authority."""
from __future__ import annotations

import argparse
from collections import Counter
import csv
import datetime as dt
import hashlib
import json
import math
import os
from pathlib import Path
import re
import shutil
import stat
import subprocess
import sys
import tempfile
from urllib.parse import parse_qs, urlparse
from zipfile import ZipFile
from zoneinfo import ZoneInfo

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
PACIFIC = ZoneInfo("America/Los_Angeles")
EASTERN = ZoneInfo("America/New_York")
UTC = dt.timezone.utc
CBB_COMMIT = "7efcddbba8d7b5fcc410cb6c4120be1fce44c522"
SCOPE = ROOT / "research/nhl-season-scope-2026-27-v2.json"
LEAGUES = ("cfb", "cbb", "nba", "nhl", "nfl", "mlb", "wnba", "mls")
EMPTY_PROVIDER = "NO_SCHEDULED_EVENTS_IN_CAPTURED_PROVIDER_SCOPE"
DRAWS = 100000
NBA_DRAWS = 150000
EMPTY_FBS_STATUS = "NO_SCHEDULED_EVENTS_IN_FBS_SOURCE_SCOPE"
SHA = re.compile(r"[0-9a-f]{64}")
SCHEDULE_BASE = "https://site.api.espn.com/apis/site/v2/sports/"
ROUTES = {"nba": "basketball/nba", "nhl": "hockey/nhl", "nfl": "football/nfl", "mlb":"baseball/mlb", "mls":"soccer/usa.1", "wnba":"basketball/wnba",
          "cfb":"football/college-football"}
NFL_URL = "https://raw.githubusercontent.com/nflverse/nfldata/master/data/games.csv"


def draws_per_event(league):
    """Daily generation and retained-array verification share one fixed count."""
    return NBA_DRAWS if league == "nba" else DRAWS


def now():
    return dt.datetime.now(UTC)


def instant(s):
    t = dt.datetime.fromisoformat(str(s).replace("Z", "+00:00"))
    if t.tzinfo is None:
        raise ValueError("TIMEZONE_REQUIRED")
    return t.astimezone(UTC)


def validate_date(value, clock=None):
    clock = clock or now()
    if not re.fullmatch(r"\d{4}-\d{2}-\d{2}", value or ""):
        raise ValueError("EXACT_ISO_DATE_REQUIRED")
    day = dt.date.fromisoformat(value)
    if day.isoformat() != value or day != clock.astimezone(PACIFIC).date():
        raise ValueError("LIVE_PACIFIC_DATE_REQUIRED")
    return day


def resolve_request_date(value, event, clock=None):
    """Resolve scheduled/authorized PR dates from the actual Pacific writer clock."""
    clock = clock or now()
    if not value and event in {"pull_request", "schedule"}:
        value = clock.astimezone(PACIFIC).date().isoformat()
    return validate_date(value, clock)


REVIEW_REQUEST_PATH = "card_requests/daily/2026-11-29.json"
REVIEW_REQUEST_REF = "refs/heads/research/daily-card-workflow-20261128"
REVIEW_REQUEST_DATE = "2026-11-29"
REVIEW_CHECKS = {
    "Daily Card Generation": "pull_request",
    "Research integrity and selection": "pull_request",
    "PR reconciliation acceptance": "pull_request",
    "Consolidation verification": "pull_request",
    "phase1-1-durability": "pull_request",
    "timestamp-anchor": "push",
}


def validate_review_request(payload, *, before, after, ref, head, parents, changes,
                            attempt, clock=None):
    """Accept only a fresh, single-use Nov 29 request-only commit on the review ref."""
    if ref != REVIEW_REQUEST_REF or attempt != "1":
        raise ValueError("REVIEW_REQUEST_SCOPE_OR_ATTEMPT")
    if not all(re.fullmatch(r"[0-9a-f]{40}", x or "") for x in (before, after, head)):
        raise ValueError("REVIEW_REQUEST_COMMIT_FORMAT")
    if after != head or parents != [before] or before == after:
        raise ValueError("REVIEW_REQUEST_PARENT_MISMATCH")
    if changes != ["A\t" + REVIEW_REQUEST_PATH]:
        raise ValueError("REVIEW_REQUEST_MUST_ADD_ONLY_EXACT_FILE")
    if not isinstance(payload, dict) or set(payload) != {
        "schema", "date", "requested_parent_sha", "mode", "request_id"
    }:
        raise ValueError("REVIEW_REQUEST_SCHEMA")
    if (payload["schema"] != "sports.daily_review_request.v1"
            or payload["date"] != REVIEW_REQUEST_DATE
            or payload["requested_parent_sha"] != before
            or payload["mode"] != "diagnostic_shadow"
            or payload["request_id"] != "owner-requested-2026-11-29-native-recovery"):
        raise ValueError("REVIEW_REQUEST_BINDING")
    return validate_date(payload["date"], clock).isoformat()


def verify_review_parent_checks(runs, parent):
    """Require actual completed, successful latest checks for the exact parent."""
    if not isinstance(runs, list):
        raise ValueError("REVIEW_PARENT_CI_RESPONSE")
    selected = {}
    for run in runs:
        name = run.get("name")
        if (name not in REVIEW_CHECKS or run.get("head_sha") != parent
                or run.get("event") != REVIEW_CHECKS[name]):
            continue
        if not isinstance(run.get("id"), int):
            raise ValueError("REVIEW_PARENT_CI_ID")
        prior = selected.get(name)
        key = (run["id"], run.get("run_attempt", 1))
        if prior is None or key > (prior["id"], prior.get("run_attempt", 1)):
            selected[name] = run
    missing = sorted(set(REVIEW_CHECKS) - set(selected))
    blocked = sorted(name for name, run in selected.items()
                     if run.get("status") != "completed" or run.get("conclusion") != "success")
    if missing or blocked:
        raise ValueError("REVIEW_PARENT_CI_NOT_GREEN:" + json.dumps({
            "missing": missing, "not_successful": blocked}, sort_keys=True))
    return {name: {k: run.get(k) for k in ("id", "run_attempt", "head_sha", "event",
                                            "status", "conclusion", "html_url")}
            for name, run in sorted(selected.items())}


def review_request_date():
    """Live GitHub-hosted operator bridge; no request can mutate executable code."""
    receipt = {"schema": "sports.daily_review_request_receipt.v1",
               "run_id": os.getenv("GITHUB_RUN_ID"),
               "run_attempt": os.getenv("GITHUB_RUN_ATTEMPT"),
               "observed_at_utc": now().isoformat(), "action_authority": False,
               "market_overlay": False, "official_units": 0,
               "qualification": "NO_PICK", "release": "RED/HOLD"}
    path = ROOT / REVIEW_REQUEST_PATH
    def git(*args):
        return subprocess.check_output(["git", *args], cwd=ROOT, text=True).strip()
    try:
        if os.getenv("GITHUB_REPOSITORY") != "georgemunoz1-ui/sports-model":
            raise ValueError("REVIEW_REQUEST_REPOSITORY")
        before = os.environ["REQUEST_EVENT_BEFORE"]
        after = os.environ["REQUEST_EVENT_AFTER"]
        if not all(re.fullmatch(r"[0-9a-f]{40}", x) for x in (before, after)):
            raise ValueError("REVIEW_REQUEST_COMMIT_FORMAT")
        head = git("rev-parse", "HEAD")
        parents = git("rev-list", "--parents", "-n", "1", "HEAD").split()[1:]
        changes = git("diff", "--name-status", "--no-renames", before, after, "--").splitlines()
        if path.is_symlink() or not path.is_file() or not git("ls-tree", "HEAD", "--",
                REVIEW_REQUEST_PATH).startswith("100644 blob "):
            raise ValueError("REVIEW_REQUEST_FILE_MODE")
        if git("status", "--porcelain", "--untracked-files=no"):
            raise ValueError("REVIEW_REQUEST_DIRTY_CHECKOUT")
        day = validate_review_request(read(path), before=before, after=after,
                ref=os.environ["GITHUB_REF"], head=head, parents=parents, changes=changes,
                attempt=os.environ["GITHUB_RUN_ATTEMPT"])
        receipt.update(date=day, parent_sha=before, request_commit=after,
                       request_sha256=digest(path))
        response = json.loads(subprocess.check_output(
            ["gh", "api", "--method", "GET",
             "repos/georgemunoz1-ui/sports-model/actions/runs",
             "-f", "head_sha=" + before, "-f", "per_page=100"], cwd=ROOT, text=True))
        if response.get("total_count", 101) > 100:
            raise ValueError("REVIEW_PARENT_CI_CENSUS_TOO_LARGE")
        receipt["parent_checks"] = verify_review_parent_checks(response["workflow_runs"], before)
        receipt["status"] = "REQUEST_VERIFIED_FOR_DIAGNOSTIC_EXECUTION"
    except Exception as exc:
        receipt.update(status="REQUEST_REFUSED", reason=type(exc).__name__ + ":" + str(exc))
        write(ROOT / "review-request-receipt.json", receipt)
        raise
    write(ROOT / "review-request-receipt.json", receipt)
    return day


def digest(path):
    h = hashlib.sha256()
    with Path(path).open("rb") as handle:
        for block in iter(lambda: handle.read(1024 * 1024), b""):
            h.update(block)
    return h.hexdigest()


def read(path):
    return json.loads(Path(path).read_text())


def write(path, value):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("x") as f:
        json.dump(value, f, indent=2, sort_keys=True, allow_nan=False)
        f.write("\n")


def inside(root, relative):
    root = Path(root).resolve()
    relative = Path(relative)
    path = (root / relative).resolve()
    if relative.is_absolute() or not path.is_relative_to(root) or not path.is_file():
        raise ValueError("MISSING_OR_ESCAPING_ARTIFACT_PATH:" + str(relative))
    return path


def manifest(root, name="manifest.json"):
    root = Path(root)
    return {str(p.relative_to(root)): digest(p) for p in sorted(root.rglob("*"))
            if p.is_file() and p != root / name}


def verify_manifest(root, name="manifest.json"):
    root = Path(root)
    expected = read(root / name)
    if not isinstance(expected, dict) or not expected:
        raise ValueError("EMPTY_MANIFEST:" + str(root))
    for rel, sha in expected.items():
        if not isinstance(sha, str) or not SHA.fullmatch(sha) or digest(inside(root, rel)) != sha:
            raise ValueError("MANIFEST_MISMATCH:" + str(rel))
    if set(expected) != set(manifest(root, name)):
        raise ValueError("MANIFEST_FILE_CENSUS_MISMATCH:" + str(root))
    return expected


def run(script, *args, cwd=ROOT, env=None, allowed=(0,)):
    command = [sys.executable, str(Path(cwd) / "scripts" / (script + ".py")), *map(str, args)]
    print("RUN", json.dumps(command), flush=True)
    rc = subprocess.run(command, cwd=cwd, env=env, check=False).returncode
    if rc not in allowed:
        raise RuntimeError(script + ":EXIT_" + str(rc))
    return rc


def research_only_stage():
    scope = os.environ.get("DAILY_NATIVE_SCOPE", "ordinary")
    if scope not in {"ordinary", "research_only"}:
        raise ValueError("UNKNOWN_DAILY_NATIVE_SCOPE")
    return scope == "research_only"


def stage(output, day, label, fn):
    output = Path(output).resolve()
    output.mkdir(parents=True, exist_ok=False)
    receipt = {"schema": "sports.daily_card_stage.v1", "stage": label,
               "date": day, "started_at_utc": now().isoformat(),
               "run_id": os.getenv("GITHUB_RUN_ID"), "run_attempt": os.getenv("GITHUB_RUN_ATTEMPT"),
               "code_sha": subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=ROOT, text=True).strip(),
               "action_authority": False, "official_units": 0, "qualification": "NO_PICK"}
    from scripts import forecast_provenance as provenance
    receipt["producer"] = provenance.execution()
    rc = 0
    try:
        validate_date(day)
        if os.getenv("VALIDATED_ATTEMPT") and os.getenv("VALIDATED_ATTEMPT") != os.getenv("GITHUB_RUN_ATTEMPT"):
            raise ValueError("RERUN_ALL_JOBS_OR_NEW_DISPATCH_REQUIRED")
        if research_only_stage():
            receipt.update(research_only=True, official_release=False, market_overlay=False,
                           registration_eligible=False, publication_eligible=False)
        result = fn(output)
        if (output / "source-model-enrichment.json").is_file():
            verify_source_use(label, output, result)
        receipt.update(result)
        if result.get("card"):
            card_path = inside(output, result["card"])
            if digest(card_path) != result["card_sha256"]:
                raise ValueError("STAGE_PROVENANCE_CARD_HASH")
            record = provenance.stage_evidence(output, {**receipt, **result}, read(card_path))
            write(output / "stage-provenance.json", record)
            receipt["provenance_sha256"] = digest(output / "stage-provenance.json")
        if result["status"] not in {"ACQUIRED", "VERIFIED_NATIVE_OUTPUT", "NO_SCHEDULED_EVENTS_IN_RECONCILED_SCOPE", EMPTY_FBS_STATUS, EMPTY_PROVIDER}:
            rc = 2
    except Exception as exc:
        receipt.update(status="BLOCKED_OR_FAILED", reason=type(exc).__name__ + ":" + str(exc))
        if getattr(exc, "findings", None):
            receipt["gate_failures"] = exc.findings
        rc = 2
    if label == "wnba" and (output / "wnba-inventory.json").is_file():
        receipt["wnba_inventory_sha256"] = digest(output / "wnba-inventory.json")
    inventory = output / "fixture_inventory.json"
    if inventory.is_file():
        receipt["fixture_inventory_sha256"] = digest(inventory)
        receipt["fixture_inventory"] = "fixture_inventory.json"
    receipt["finished_at_utc"] = now().isoformat()
    write(output / "stage_receipt.json", receipt)
    write(output / "stage_manifest.json", manifest(output, "stage_manifest.json"))
    print(json.dumps(receipt, indent=2), flush=True)
    return rc


def scheduled_acquisition(kind, day, output):
    """Keep independent schedule receipts outside the frozen operational manifest."""
    if kind == "operational":
        from scripts.source_workflow import acquire_schedules
        acquire_schedules(day, output / day / "source-checks")
    result = acquire(kind, day, output)
    if kind == "operational":
        result["schedule_scan_sha256"] = digest(output / day / "source-checks/scan.json")
    return result


def preflight_source(league, day, scan, output, *, games=None, packages=None, env=None):
    """Cross-check eligible inputs before prediction. Never pass prices to a model."""
    if not (scan / "scan.json").is_file():
        # Older retained operational bundles have no secondary scan.
        write(output / "source-model-enrichment.json", dict(
            status="NO_SOURCE_SCAN", league=league, date=day, action_authority=False))
        return
    from scripts.source_workflow import check_stage
    check_stage(scan, day, "schedule")
    if league in {"cfb", "nfl", "cbb"}:
        from scripts.source_college_football import preflight
        source = preflight(league, day, scan, output, games=games,
                           package=packages / league / "package.json" if packages else None)
    else:
        from scripts.source_model_enrichment import enrich
        source = enrich(packages, scan, league, day)
        if source["matched_count"] and not source["block_inference"]:
            env["SPORTS_OFFICIAL_SCAN_ROOT"] = str(scan.resolve())
    write(output / "source-model-enrichment.json", source)
    if source.get("block_inference"):
        raise ValueError("SOURCE_SCHEDULE_CONFLICT")


def verify_source_use(league, output, result):
    path = output / "source-model-enrichment.json"
    pre = read(path)
    if not result.get("card") or pre["status"] == "NO_SOURCE_SCAN":
        trace = dict(status="NO_SOURCE_BOUND_INFERENCE", verified_count=0, action_authority=False)
    elif league in {"cfb", "nfl", "cbb"}:
        from scripts.source_college_football import evidence
        trace = evidence(pre, output, result)
    else:
        from scripts.source_model_enrichment import verify_inference
        trace = verify_inference(pre, read(inside(output, result["card"])))
    target = output / "source-model-use.json"
    write(target, trace)
    result.update(source_preflight_sha256=digest(path), source_use_sha256=digest(target),
                  source_use_status=trace["status"], source_verified_count=trace["verified_count"])


def acquire(kind, day, output):
    # Only parent is created. Native collectors own exclusive target creation.
    dest = output / day / kind
    dest.parent.mkdir(parents=True, exist_ok=True)
    script = "capture_operational_inputs" if kind == "operational" else "capture_model_recovery"
    run(script, "--output", dest)
    verify_manifest(dest)
    report = read(dest / "report.json")
    if report.get("action_authority") is not False:
        raise ValueError("RESEARCH_SOURCE_REQUIRED")
    if kind == "operational" and report.get("date") != day:
        raise ValueError("ACQUISITION_DATE_MISMATCH")
    failures = [r for r in report.get("sources", []) + report.get("binary_sources", []) + report.get("nfl_sources", [])
                if str(r.get("status", "")).upper() != "CAPTURED"]
    # Failed unrelated sources do not block unaffected leagues. Each builder
    # rechecks its own source receipts and manifests.
    return {"status": "ACQUIRED", "source_failures": len(failures),
            "bundle": str(dest.relative_to(output)), "bundle_manifest_sha256": digest(dest / "manifest.json")}


def captured_schedule(root, league, day, cutoff=None):
    """Exact adjacent-day ESPN requests; retain provider scope, not an official ID crosswalk."""
    from scripts.nhl_history_applicability import receipt
    root = Path(root)
    cutoff = cutoff or now()
    report = read(root / "report.json")
    if report.get("date") != day or report.get("timezone") != PACIFIC.key or report.get("action_authority") is not False:
        raise ValueError("OPERATIONAL_REPORT_SCOPE")
    dates = {(dt.date.fromisoformat(day) + dt.timedelta(days=i)).strftime("%Y%m%d") for i in (-1, 0, 1)}
    endpoint = SCHEDULE_BASE + ROUTES[league] + "/scoreboard"
    selected = []
    seen = set()
    events = {}
    for row in report["sources"]:
        if row.get("league") != league or row.get("kind") != "schedule":
            continue
        u = urlparse(row["url"])
        q = parse_qs(u.query)
        stamp = q.get("dates", [""])[0]
        if stamp not in dates:
            continue
        if u.scheme + "://" + u.netloc + u.path != endpoint or q.get("limit") != ["1000"] or stamp in seen:
            raise ValueError("SCHEDULE_REQUEST_IDENTITY")
        seen.add(stamp)
        body = receipt(root, row, cutoff)
        raw_events = body.get("events")
        if body.get("error") or body.get("errors") or not isinstance(raw_events, list) or len(raw_events) >= 1000:
            raise ValueError("SCHEDULE_CENSUS_UNVERIFIED")
        ids = set()
        for event in raw_events:
            eid = str(event["id"])
            if not eid or eid in ids:
                raise ValueError("DUPLICATE_PROVIDER_EVENT")
            ids.add(eid)
            instant(event["date"])
            record = {"event": event, "source_sha256": row["raw_sha256"],
                      "retrieved_at_utc": row["retrieved_at_utc"]}
            if eid in events and events[eid]["event"] != event:
                raise ValueError("CONFLICTING_PROVIDER_EVENT:" + eid)
            events[eid] = record
        selected.append(row)
    if seen != dates:
        raise ValueError("ADJACENT_SCHEDULE_CAPTURE_INCOMPLETE:" + league)
    return selected, events


def make_nhl_current(operational, day, dest, cutoff=None):
    from scripts.nhl_history_applicability import load_scope, SCOPE_SHA256
    load_scope(SCOPE)
    if digest(SCOPE) != SCOPE_SHA256:
        raise ValueError("NHL_SCOPE_PIN")
    rows, events = captured_schedule(operational, "nhl", day, cutoff)
    dest.mkdir(parents=True, exist_ok=False)
    for row in rows:
        path = Path(row["raw_path"])
        source = inside(operational, path)
        target = dest / path
        target.parent.mkdir(parents=True, exist_ok=True)
        if not target.exists():
            shutil.copyfile(source, target)
    write(dest / "events.json", {"nhl": events})
    write(dest / "report.json", {"season_scope_sha256": SCOPE_SHA256, "timezone": PACIFIC.key,
          "covered_dates": [day], "pending_requests": 0, "sources": rows,
          "source_capture_only": True, "derived_from_operational_manifest_sha256": digest(operational / "manifest.json"),
          "action_authority": False})
    write(dest / "manifest.json", manifest(dest))
    verify_manifest(dest)


def retained_winner_probability(league, arrays, row, draws):
    import numpy as np
    winner = row["model_winner"]
    if league == "mls":
        home, away = arrays["home_goals"], arrays["away_goals"]
        if any(a.shape != (draws,) or a.dtype.kind not in "iu" or np.any(a < 0) for a in (home, away)):
            raise ValueError("MLS_SCORE_DRAW_DOMAIN")
        outcomes = {row["home_team"]: home > away, row["away_team"]: away > home, "Draw": home == away}
        from scripts.card_favorites import verify_mls_draw_frequencies
        verify_mls_draw_frequencies(row, *(float(mask.mean()) for mask in (away > home, away == home, home > away)))
        if winner not in outcomes:
            raise ValueError("WINNER_IDENTITY")
        return float(outcomes[winner].mean())
    key = "hw" if league == "mlb" else "winner_draws"
    if key not in arrays:
        raise ValueError("WINNER_DRAWS_REQUIRED")
    flags = arrays[key]
    if flags.shape != (draws,) or not np.isin(flags, [0, 1]).all():
        raise ValueError("WINNER_DRAW_DOMAIN")
    if winner not in {row["home_team"], row["away_team"]}:
        raise ValueError("WINNER_IDENTITY")
    p = float(flags.mean())
    return p if winner == row["home_team"] else 1-p


def verify_draws(card_path, day, league, expected_model=None):
    """Check retained native draw arrays, exact hashes, clocks and authority; no new forecasts."""
    import numpy as np
    # The reviewed NFL checkout predates the NBA/NHL availability adapter.
    availability_adapter = None
    if league in {"nba", "nhl"}:
        from models.current import availability as availability_adapter
    card_path = Path(card_path)
    card = read(card_path)
    expected_count = draws_per_event(league)
    if (card["card_date"] != day or card["league"].lower() != league or card["actionable"] is not False
            or card["authority"] != "SHADOW_ONLY" or card["simulation_count"] != expected_count):
        raise ValueError("CARD_IDENTITY_OR_AUTHORITY")
    if card["pit_provenance"]["source_attestation"]["status"] != "RAW_BYTES_AND_RECEIPTS_VERIFIED":
        raise ValueError("SOURCE_ATTESTATION_REQUIRED")
    generated_at = instant(card["generated_at_utc"])
    cutoff = instant(card["as_of_utc"])
    if cutoff > generated_at:
        raise ValueError("CARD_CLOCK_ORDER")
    rows = [r for r in card["forecasts"] if r.get("forecast_status") == "FORECAST_GENERATED"]
    if len({r["event_id"] for r in rows}) != len(rows) or len(rows) != card["forecast_count"]:
        raise ValueError("FORECAST_COUNT_OR_DUPLICATE")
    verified, late = [], []
    retained_count = 0
    for r in rows:
        if (r.get("action_authority") is not False or r.get("dose") != 0
                or not r.get("model_id") or not r.get("input_snapshot_hash") or not r.get("model_state_config_hash")):
            raise ValueError("ROW_AUTHORITY_OR_BINDING")
        if expected_model and r["model_id"] != expected_model:
            raise ValueError("MODEL_ID_MISMATCH")
        # Paths persisted on the producing runner are not portable. Resolve from
        # the event-bound directory name below the downloaded card's draws root.
        folder_name = Path(r["simulation"]["draw_directory"]).name
        event_name = r["event_id"].replace(":", "_")
        if folder_name not in {event_name, event_name + ".semantic-v2"}:
            raise ValueError("DRAW_DIRECTORY_IDENTITY")
        folder = card_path.parent / "draws" / folder_name
        verify_manifest(folder)
        arrays = {p.stem: np.load(p, allow_pickle=False) for p in folder.glob("*.npy")}
        if not arrays or any(len(a) != expected_count for a in arrays.values()):
            raise ValueError("DRAW_COUNT_MISMATCH")
        probability = retained_winner_probability(league, arrays, r, expected_count)
        if league == "nba":
            binary = r["simulation"].get("binary", {})
            if binary.get("count") != expected_count:
                raise ValueError("NBA_BINARY_DRAW_COUNT")
            if binary.get("sha256") != hashlib.sha256(arrays["winner_draws"].tobytes()).hexdigest():
                raise ValueError("NBA_BINARY_DRAW_HASH")
        # All retained arrays above have the same event count.
        retained_count += len(next(iter(arrays.values())))
        if not math.isclose(probability, float(r["sim_p"]), rel_tol=0, abs_tol=1e-12):
            raise ValueError("DRAW_PROBABILITY_MISMATCH")
        if availability_adapter is not None and r["model_id"] == availability_adapter.IDS[league]:
            availability_adapter.verify(r, None, card_path.parent, card["as_of_utc"])
        elif league != "nfl" and r.get("identity_semantics") != "market_blind_numeric.v2":
            raise ValueError("MARKET_BLIND_IDENTITY_REQUIRED")
        if generated_at >= instant(r["start_time_utc"]):
            late.append(r["event_id"])
        else:
            verified.append(r["event_id"])
    return {"card_sha256": digest(card_path), "native_scheduled": card["scheduled_game_count"],
            "native_forecast_count": len(rows), "verified_event_ids": verified, "late_event_ids": late,
            "retained_winner_draws_verified": retained_count, "native_incidents": len(card["incidents"]),
            "missing_pregame_ids": card.get("coverage_breach_event_ids", []),
            "pit_status": card["pit_provenance"]["pit_status"],
            "qualification": "NO_PICK", "action_authority": False}


def native_status(result):
    if result["native_incidents"] or result["missing_pregame_ids"] or result["late_event_ids"]:
        return "PARTIAL_NATIVE_OUTPUT"
    if not result["verified_event_ids"]:
        return "NO_NATIVE_FORECAST_CENSUS_NOT_ESTABLISHED"
    return "VERIFIED_NATIVE_OUTPUT"


def capture_nhl_history(history):
    """Run the unchanged native collector in a fresh, private stage root."""
    history = Path(history)
    if history.exists() or history.is_symlink():
        raise FileExistsError("FRESH_NHL_HISTORY_ROOT_REQUIRED")
    run("capture_team_histories", "--league", "nhl", "--season-scope", SCOPE, "--output", history)


def verify_nhl_transport(root):
    """Allow the original empty collector lock through transport, not model features.

    No source manifest is rewritten. Only the exact root history coordination
    file may be hidden; unexpected hidden files or symlinks fail closed before
    enabling any NHL stage upload. A failed check publishes only an isolated
    refusal receipt, never an unsafe stage tree.
    """
    root = Path(root)
    if root.is_symlink() or not root.is_dir():
        raise ValueError("INVALID_NHL_STAGE_ROOT")
    for path in root.rglob("*"):
        relative = path.relative_to(root)
        if path.is_symlink():
            raise ValueError("NHL_TRANSPORT_SYMLINK_REFUSED:" + str(relative))
        if any(part.startswith(".") for part in relative.parts):
            if relative.as_posix() != "history/.collector.lock":
                raise ValueError("NHL_TRANSPORT_UNEXPECTED_HIDDEN_PATH:" + str(relative))
            if not path.is_file() or path.stat().st_size != 0:
                raise ValueError("UNEXPECTED_NHL_COLLECTOR_LOCK")
    verify_manifest(root, "stage_manifest.json")


def provider_card_census(league, day, captured, card):
    """Compare provider fixture IDs with all native rows, including explicit holds.

    These three adapters use the provider's event IDs with a league prefix.
    Never apply this join to leagues requiring an official-ID crosswalk.
    """
    if league not in {"mls", "nba", "nhl"} or card["league"].lower() != league or card["card_date"] != day:
        raise ValueError("PROVIDER_CARD_SCOPE")
    provider = {}
    for rec in captured.values():
        event = rec["event"]
        if instant(event["date"]).astimezone(PACIFIC).date().isoformat() != day:
            continue
        eid = event.get("id")
        if not isinstance(eid, (str, int)) or isinstance(eid, bool) or not str(eid).isascii() or not str(eid).isdigit():
            raise ValueError("INVALID_PROVIDER_EVENT_ID")
        key = f"{league.upper()}:{eid}"
        if key in provider:
            raise ValueError("DUPLICATE_PROVIDER_EVENT_ID")
        provider[key] = {"event_id": key, "start_utc": event["date"],
                         "source_sha256": rec["source_sha256"], "retrieved_at_utc": rec["retrieved_at_utc"]}
    rows = [row["event_id"] for row in card["forecasts"]]
    counts = Counter(rows)
    missing = sorted(provider.keys() - counts.keys())
    extra = sorted(counts.keys() - provider.keys())
    duplicate = sorted(k for k, n in counts.items() if n > 1)
    agrees = not (missing or extra or duplicate) and len(rows) == card["scheduled_game_count"]
    return {"scope": "CAPTURED_PROVIDER_ONLY", "identity_match": agrees, "provider_count": len(provider),
            "native_row_count": len(rows), "native_scheduled": card["scheduled_game_count"],
            "missing_from_native": [provider[k] for k in missing],
            "native_only_ids": extra, "duplicate_native_ids": duplicate}


def verify_mls_provider_slate(receipt, card, report=None):
    """Recount native identities, including holds, from the manifest-bound MLS receipt."""
    ids = receipt.get("provider_ids")
    if not isinstance(ids, list) or not all(isinstance(i, str) and i.isascii() and i.isdigit() for i in ids):
        raise ValueError("MLS_PROVIDER_IDS_UNVERIFIED")
    if len(set(ids)) != len(ids) or receipt.get("observed_provider_events", len(ids)) != len(ids):
        raise ValueError("MLS_PROVIDER_ID_COUNT_MISMATCH")
    if card.get("league", "").lower() != "mls" or card.get("card_date") != receipt["date"]:
        raise ValueError("MLS_PROVIDER_SLATE_RECEIPT_BINDING")
    expected = {"MLS:" + i for i in ids}
    listed = Counter(r["event_id"] for r in card["forecasts"])
    missing = sorted(expected - listed.keys())
    extra = sorted(listed.keys() - expected)
    duplicate = sorted(i for i, n in listed.items() if n > 1)
    count = len(card["forecasts"])
    agrees = not (missing or extra or duplicate) and count == card["scheduled_game_count"]
    # Older receipts list provider IDs without the newer structured census.
    saved = receipt.get("provider_card_census")
    if saved is not None:
        if (saved["identity_match"] is not agrees or saved["provider_count"] != len(ids)
                or saved["native_scheduled"] != card["scheduled_game_count"] or saved["native_row_count"] != count
                or [item["event_id"] for item in saved["missing_from_native"]] != missing
                or saved["native_only_ids"] != extra or saved["duplicate_native_ids"] != duplicate):
            raise ValueError("MLS_PROVIDER_SLATE_RECEIPT_MISMATCH")
    if not agrees and (receipt["status"] != "PARTIAL_NATIVE_PROVIDER_CENSUS_DISAGREEMENT"
                       or (report is not None and (report["status"] != "PARTIAL_OR_BLOCKED"
                                                    or "mls" not in report["failed_stages"]))):
        raise ValueError(f"MLS_PROVIDER_SLATE_UNDISCLOSED: missing={missing}, extra={extra}, duplicate={duplicate}")
    return {"scope": "CAPTURED_PROVIDER_ONLY", "identity_match": agrees,
            "missing_native_event_ids": missing, "unexpected_native_event_ids": extra,
            "duplicate_native_event_ids": duplicate}


def retain_fixture_inventory(league, day, captured, operational, output):
    from scripts.daily_fixture_coverage import fixture_disposition
    cutoff = now()
    sources = read(operational / "report.json")["sources"]
    rows = [fixture_disposition(league, rec, day, cutoff, root=operational, sources=sources)
            for rec in captured.values()]
    fixtures = sorted((row for row in rows if row), key=lambda row: (instant(row["start_time_utc"]), row["event_id"]))
    write(output / "fixture_inventory.json", {"date": day, "league": league, "as_of_utc": cutoff.isoformat(),
          "scope": "CAPTURED_PROVIDER_ONLY", "fixtures": fixtures, "action_authority": False})


def shared(league, day, inputs, output, operational_inputs=None):
    operational, recovery = (operational_inputs or inputs) / "operational", inputs / "recovery"
    packages = output / "packages"
    if league in {"mlb","wnba","mls"}:
        verify_manifest(operational)
        receipts,captured = captured_schedule(operational,league,day)
        target=[rec for rec in captured.values() if instant(rec["event"]["date"]).astimezone(PACIFIC).date().isoformat()==day]
        if league == "wnba" and operational_inputs is not None:
            from scripts.source_wnba_inventory import retain
            retain(recovery, operational, day, output, target)
        if not target:
            write(output / "schedule_census.json", {"league":league, "date":day, "request_sha256":[r["raw_sha256"] for r in receipts],
                  "events":[], "scope":"CAPTURED_PROVIDER_ONLY"})
            return dict(status=EMPTY_PROVIDER, native_scheduled=None, observed_provider_events=0,
                        source_scope_census_sha256=digest(output / "schedule_census.json"),
                        independent_full_slate_census_verified=False)
        if league == "mls":
            retain_fixture_inventory(league, day, captured, operational, output)
            history=output / "history"
            run("capture_team_histories","--league","mls","--output",history)
            verify_manifest(history)
            run("prepare_initial_baselines","--league","mls","--history",history,"--current",operational,"--output",packages,"--fixture-date",day)
            roots=[history,operational]
        else:
            verify_manifest(recovery)
            args=["--current",operational] if league=="wnba" else []
            builder="prepare_wnba_current" if league=="wnba" else "prepare_mlb_official_current"
            run(builder,"--source",recovery,"--output",packages,*args)
            roots=[recovery,operational]
    elif league == "cfb":
        verify_manifest(recovery)
        rc = run("prepare_cfb_current", "--source", recovery, "--output", packages,
                 "--scope-day", day, allowed=(0,3))
        if rc == 3:
            hold = read(packages / "bowl-hold.json")
            if (hold.get("status") != "BLOCKED_OR_FAILED" or hold.get("absence_class") != "MODEL_NOT_APPROVED"
                    or not hold.get("reason","").startswith("MODEL_NOT_APPROVED:CFB_POSTSEASON")
                    or hold.get("card") or hold.get("action_authority",False) is not False):
                raise ValueError("INVALID_BOWL_SCOPE_RECEIPT")
            from scripts.source_bowl_scope import retain_readiness
            hold["bowl_readiness"] = retain_readiness(recovery, operational, packages, hold)
            return hold
        roots = [recovery]
    else:
        verify_manifest(operational)
        # Verify adjacent-day census before fitting. Native NBA uses the full
        # operational window for source-bound provider-season inference.
        price_sources, captured = captured_schedule(operational, league, day)
        retain_fixture_inventory(league, day, captured, operational, output)
        if league == "nhl" and not any(instant(rec["event"]["date"]).astimezone(PACIFIC).date().isoformat() == day
                                        for rec in captured.values()):
            from scripts.nhl_empty_scope import proof
            official = proof(operational, day, now(), dict(run_id=os.getenv("GITHUB_RUN_ID"),
                             run_attempt=os.getenv("GITHUB_RUN_ATTEMPT"), code_sha=os.getenv("GITHUB_SHA")), price_sources)
            write(output / "schedule_census.json", dict(league=league, date=day, events=[],
                  request_sha256=[r["raw_sha256"] for r in price_sources], official_schedule=official,
                  scope="CAPTURED_PROVIDER_ONLY"))
            return dict(status=EMPTY_PROVIDER, native_scheduled=None, observed_provider_events=0,
                        source_scope_census_sha256=digest(output / "schedule_census.json"),
                        native_forecast_count=0, independent_full_slate_census_verified=False)
        history = output / "history"
        if league == "nba":
            current = operational
            run("capture_team_histories", "--league", league, "--nba-current-bundle", current, "--output", history)
            extra = ["--nba-acquisition-scope", history / "nba_acquisition_scope.json"]
        elif league == "nhl":
            current = output / "current"
            make_nhl_current(operational, day, current)
            capture_nhl_history(history)
            extra = ["--season-scope", SCOPE]
        else:
            raise ValueError("UNSUPPORTED_SHARED_LEAGUE")
        verify_manifest(history)
        run("prepare_initial_baselines", "--league", league, "--history", history, "--current", current,
            "--output", packages, "--fixture-date", day, *extra)
        roots = [current, history]
    pkg = read(packages / league / "package.json")
    env = dict(os.environ, SPORTS_RESEARCH_PACKAGE_DIR=str(packages), SPORTS_SOURCE_BUNDLES=json.dumps([str(p.resolve()) for p in roots]))
    env.pop("SPORTS_OFFICIAL_SCAN_ROOT", None)
    preflight_source(league, day, operational.parent / "source-checks", output, packages=packages, env=env)
    flags = ["--initial-research-baselines"] if league in {"nba", "nhl","mls"} else []
    context_args = []
    expected_model = pkg["model_id"]
    if league in {"nba","nhl"}:
        from models.current import availability
        from pipelines.cards.forecast_review import scoreboard_context
        from scripts.capture_availability_reports import preflight_holds
        availability_root = output / "availability"
        fit_ids = availability.ENROLLED_FITS[league]
        fit_args = []
        if fit_ids:
            # Enrollment is append-only. The last reviewed content hash selects the active version.
            active = fit_ids[-1]
            if not SHA.fullmatch(active):
                raise ValueError("AVAILABILITY_ENROLLMENT_IDENTITY")
            fit_path = ROOT / "data/model_selection/availability_fits" / (active + ".json")
            if not fit_path.is_file() or digest(fit_path) != active:
                raise ValueError("AVAILABILITY_ENROLLED_FIT_UNAVAILABLE")
            fit_args = ["--fit", fit_path]
        run("capture_availability_reports","--package",packages/league/"package.json","--date",day,
            "--output",availability_root,*fit_args,allowed=(0,1))
        bundle_path = availability_root / "bundle.json"
        bundle = read(bundle_path)
        holds = preflight_holds(bundle, pkg["events"], day, league, fit_enrolled=bool(fit_args))
        if holds:
            write(output / "availability-holds.json", holds)
            # Separate, non-registerable display lane. Never substitute for the
            # approved availability model or populate the canonical card field.
            from scripts.availability_fallback_preview import write_fallback
            result = {"status": "AVAILABILITY_SOURCE_HELD" if fit_args else "AVAILABILITY_FIT_UNENROLLED",
                      "availability_holds": "availability-holds.json", "source_bundle": "availability/bundle.json",
                      "native_forecast_count": 0, "action_authority": False}
            if research_only_stage():
                return result
            try:
                fallback = write_fallback(league, day, packages, operational, captured,
                                          holds, output / "fallback-preview")
                result.update(fallback_preview="fallback-preview/preview.json",
                              fallback_preview_sha256=digest(output / "fallback-preview/preview.json"),
                              fallback_forecast_count=fallback["forecast_count"],
                              fallback_registration_eligible=False)
            except Exception as exc:
                write(output / "fallback-failure.json", {"reason":type(exc).__name__+":"+str(exc),
                      "action_authority":False,"registration_eligible":False})
                result.update(fallback_preview_status="FAILED", fallback_failure="fallback-failure.json")
            return result
        if fit_args:
            flags = ["--availability-bundle",bundle_path]
            expected_model = availability.IDS[league]
        if not research_only_stage():
            context_path=output / "forecast_review_inputs.json"
            write(context_path,scoreboard_context(league,captured,pkg["events"]))
            from scripts.canonical_market_contracts import retain_quote_sources
            retain_quote_sources(output, operational, price_sources)
            context_args = ["--context", context_path]
    card_dir = output / "card"
    native_rc = run("generate_card_force", "--league", league, "--date", day, "--as-of-utc", now().isoformat(),
        "--simulations", draws_per_event(league), "--identity-semantics", "market_blind_numeric.v2", "--output-dir", card_dir,
        *flags, env=env, allowed=(0, 2))
    result = verify_draws(card_dir / "diagnostic_card.json", day, league, expected_model)
    if not research_only_stage():
        run("review_frozen_card", card_dir / "diagnostic_card.json", card_dir / "forecast_review.json", *context_args, env=env)
    result.update(status="PARTIAL_NATIVE_OUTPUT" if native_rc == 2 else native_status(result),
                  native_exit_code=native_rc, card="card/diagnostic_card.json",
                  package_sha256=digest(packages / league / "package.json"), scope="NATIVE_PACKAGE_SCOPE_ONLY",
                  market_comparison="NOT_PERFORMED", independent_full_slate_census_verified=False)
    if league in {"mlb", "wnba", "mls"}:
        result["observed_provider_events"] = len(target)
        result["provider_ids"] = sorted(str(rec["event"]["id"]) for rec in target)
        result["schedule_receipt_hashes"] = [rec["raw_sha256"] for rec in receipts]
        if result["native_scheduled"] != len(target):
            result["status"] = "PARTIAL_NATIVE_PROVIDER_CENSUS_DISAGREEMENT"
    if league in {"mls", "nba", "nhl"}:
        census = provider_card_census(league, day, captured, read(card_dir / "diagnostic_card.json"))
        result["provider_card_census"] = census
        holds = pkg.get("schedule_holds", [])
        native = read(card_dir / "diagnostic_card.json")
        held = {r["event_id"]: r for r in native["forecasts"] if r.get("reason")}
        for row in holds:
            if not (row["event_id"] in held and held[row["event_id"]].get("forecast_status") == "UNAVAILABLE"
                    and all(held[row["event_id"]].get(k) == v for k, v in row.items())):
                raise ValueError("SCHEDULE_HOLD_NATIVE_BINDING")
        if holds:
            result["schedule_holds"] = holds
            result["status"] = "PARTIAL_NATIVE_OUTPUT"
        # Keep issuer eligibility unchanged for valid rows. The aggregate independently
        # fails coverage; a same-size substitution in MLS must retain its stage refusal.
        if league == "mls" and not census["identity_match"]:
            result["status"] = "PARTIAL_NATIVE_PROVIDER_CENSUS_DISAGREEMENT"
    if league == "cfb" and result["status"] == "NO_NATIVE_FORECAST_CENSUS_NOT_ESTABLISHED":
        from scripts.daily_cfb_scope import verify_empty_cfb_scope
        census = verify_empty_cfb_scope(recovery, operational, day, native_result=result)
        if census.get("status") != EMPTY_FBS_STATUS or census.get("independent_full_slate_census_verified") is not False:
            raise ValueError("CFB_EMPTY_SOURCE_SCOPE_IDENTITY")
        census_path = output / "cfb_scope_census.json"
        write(census_path, census)
        result.update(status=EMPTY_FBS_STATUS, scope="CFB_FBS_VS_FBS_SOURCE_SCOPE",
                      source_scope_census="cfb_scope_census.json", source_scope_census_sha256=digest(census_path),
                      retained_empty_card=result.pop("card"))
    return result


def cbb(day, checkout, output):
    from scripts.cbb_identity_checkout import reviewed_identity_checkout
    from scripts.source_workflow import acquire_schedules
    acquire_schedules(day, output / "source-checks", {"CBB"})
    with reviewed_identity_checkout(checkout, output, CBB_COMMIT) as (runtime, mapping):
        result = _cbb_native(day, runtime, output)
        return {**result, "cbb_code_sha": CBB_COMMIT, "cbb_identity_mapping": mapping}


def _cbb_native(day, checkout, output):
    recon, inputs, native = output / "reconciliation", output / "inputs", output / "native"
    for script in ("capture_cbb_daily", "cbb_shadow", "verify_cbb_shadow"):
        run(script, "--help", cwd=checkout)
    rc = run("capture_cbb_daily", "--date", day, "--output", recon, cwd=checkout, allowed=(0, 2))
    coverage = read(recon / "coverage.json")
    if coverage.get("status") == "BLOCKED" or not (recon / "manifest.json").is_file():
        raise ValueError("CBB_RECONCILIATION_BLOCKED:" + str(coverage.get("reason")))
    preflight_source("cbb", day, output / "source-checks", output)
    run("cbb_history_capture", "--checkout", checkout, "--date", day, "--inputs", inputs)
    run("cbb_shadow", "card", "--date", day, "--inputs", inputs, "--output", native,
        "--reconciliation-inputs", recon, "--reconciliation-manifest-sha256", digest(recon / "manifest.json"), cwd=checkout)
    path = native / "card.json"
    run("verify_cbb_shadow", "--inputs", inputs, "--run", native, "--out", output / "verification.json",
        "--card-sha256", digest(path), "--reconciliation-inputs", recon, cwd=checkout)
    card, verified = read(path), read(output / "verification.json")
    rows = [r for r in card["forecasts"] if r["forecast_status"] == "FORECAST_GENERATED"]
    if (card["action_authority"] is not False or card["canonical_registration"] is not False
            or verified["status"] != "PASS" or verified["forecasts_replayed"] != len(rows)
            or verified["paired_draws_replayed"] != len(rows) * DRAWS):
        raise ValueError("CBB_VERIFICATION_CONTRACT")
    if any(instant(card["generated_at_utc"]) >= instant(r["start_time_utc"]) for r in rows):
        raise ValueError("CBB_WRITER_AFTER_START")
    from pipelines.cards.forecast_review import write_review
    from pipelines.cards.forecast_review import scoreboard_context
    capture={}
    for source in read(inputs / "manifest.json")["entries"]:
        if source["kind"]!="scoreboard":
            continue
        raw=inside(inputs,source["file"])
        if digest(raw)!=source["sha256"]:
            raise ValueError("CBB_SCOREBOARD_HASH")
        for event in read(raw)["events"]:
            capture[str(event["id"])]=dict(event=event,source_sha256=source["sha256"],
                                         retrieved_at_utc=source["retrieved_at_utc"])
    events=[dict(row,home_id=row["model_input_snapshot"]["h"],away_id=row["model_input_snapshot"]["a"]) for row in rows]
    if not research_only_stage():
        review_input=output / "forecast_review_inputs.json"
        write(review_input,scoreboard_context("cbb",capture,events))
        write_review(card, output / "forecast_review.json",context_path=review_input)
    from scripts.daily_fixture_coverage import cbb_dispositions
    slate_path = recon / ("schedule-" + day.replace("-", "") + ".json")
    slate = read(slate_path)
    division = slate["division_source"]
    raw = inside(recon, division["file"])
    if digest(raw) != division["sha256"] or division not in read(recon / "manifest.json")["sources"]:
        raise ValueError("CBB_DIVISION_SOURCE_BINDING")
    division_members = {entry["team"]["id"] for group in read(raw)["children"]
                        for entry in group["standings"]["entries"]}
    scope = cbb_dispositions(slate, card["forecasts"], day, division_members, instant(card["generated_at_utc"]),
                             coverage_rows=coverage["events"])
    status = "VERIFIED_NATIVE_OUTPUT" if rc == 0 and rows else "PARTIAL_NATIVE_OUTPUT"
    if any(r["disposition"] not in {"FORECAST_GENERATED", "OUTSIDE_VERIFIED_D1_PAIR"} for r in scope):
        status = "PARTIAL_NATIVE_OUTPUT"
    return {"status": status, "card": "native/card.json", "card_sha256": digest(path),
            "native_scheduled": card["scheduled"], "native_forecast_count": len(rows),
            "verified_event_ids": [r["event_id"] for r in rows], "retained_paired_draws_verified": len(rows) * DRAWS,
            "reconciliation_status": coverage["status"],
            "unmatched_ncaa_contests": coverage["unmatched_ncaa"],
            "fixture_dispositions": scope, "reconciled_schedule_sha256": digest(slate_path),
            "division_source_sha256": division["sha256"],
            "held_or_excluded_rows": card["scheduled"] - len(rows),
            "scope": "CBB_MENS_D1_NATIVE_RECONCILIATION", "market_comparison": "NOT_PERFORMED"}


def nfl_source(root, filename, expected_url, *, cutoff=None):
    report = read(root / "report.json")
    receipts = read(root / "nfl/receipt.json")
    if receipts != report["nfl_sources"]:
        raise ValueError("NFL_RECEIPT_LIST_MISMATCH")
    matches = [r for r in receipts if r["filename"] == filename]
    if len(matches) != 1:
        raise ValueError("NFL_RECEIPT_REQUIRED:" + filename)
    r = matches[0]
    path = inside(root, "nfl/" + filename)
    if r["status"] != "captured" or r["source_url"] != expected_url or digest(path) != r["sha256"]:
        raise ValueError("NFL_SOURCE_INVALID:" + filename)
    fetched = instant(r["retrieved_at_utc"])
    if instant(r["requested_at_utc"]) > fetched or not dt.timedelta(0) <= (cutoff or now()) - fetched <= dt.timedelta(hours=6):
        raise ValueError("NFL_SOURCE_CLOCK:" + filename)
    return path, r


def nfl_schedule(root, day, *, cutoff=None):
    from models.nfl.contextual import weekly_state as ws
    cutoff = cutoff or now()
    schedule_path, rec = nfl_source(root, "games.csv", NFL_URL, cutoff=cutoff)
    date = dt.date.fromisoformat(day)
    season = date.year if date.month >= 7 else date.year - 1
    source = ws.capture(schedule_path, rec)
    frame = ws._schedule(source, season, cutoff.isoformat())
    games = []
    for r in frame.to_dict("records"):
        if not isinstance(r["gameday"], str) or not isinstance(r["gametime"], str):
            raise ValueError("NFL_SCHEDULE_TIME_UNKNOWN")
        t = dt.datetime.fromisoformat(r["gameday"] + "T" + r["gametime"]).replace(tzinfo=EASTERN)
        if t.astimezone(PACIFIC).date() == date:
            games.append({"event_id": r["game_id"], "week": int(r["week"]), "gameday": r["gameday"],
                          "start_time_utc": t.astimezone(UTC).isoformat(),
                          "home_team": r["home_team"], "away_team": r["away_team"]})
    provider_receipts, events = captured_schedule(root, "nfl", day, cutoff=cutoff)
    scoped = [v["event"] for v in events.values()
              if instant(v["event"]["date"]).astimezone(PACIFIC).date() == date]
    # Any postseason/preseason event is outside the native weekly contract.
    if any(e["season"]["type"] != 2 for e in scoped):
        raise ValueError("NFL_PROVIDER_OUTSIDE_REGULAR_SEASON_SCOPE")
    if Counter(instant(e["date"]) for e in scoped) != Counter(instant(g["start_time_utc"]) for g in games):
        raise ValueError("NFL_PROVIDER_KICKOFF_CENSUS_CONFLICT")
    return games, rec, source, season, {"nflverse_full_regular_season_verified": True,
            "provider_kickoff_census_match": True, "provider_event_identity_crosswalk_verified": False,
            "schedule_source_sha256": rec["sha256"], "provider_source_sha256": [r["raw_sha256"] for r in provider_receipts]}


def restore_state(output, expected_id, seed):
    pin = os.getenv("NFL_WEEKLY_STATE_SEED_SHA256", "")
    artifact_id = os.getenv("NFL_STATE_ARTIFACT_ID", "")
    archive_sha = os.getenv("NFL_STATE_ARCHIVE_SHA256", "")
    if not (SHA.fullmatch(expected_id or "") and SHA.fullmatch(seed or "") and seed == pin
            and re.fullmatch(r"[1-9]\d*", artifact_id) and SHA.fullmatch(archive_sha)):
        raise ValueError("BLOCKED_NFL_STATE:INDEPENDENT_SEED_STATE_AND_ARCHIVE_PINS_REQUIRED")
    archive = output / "state-input.zip"
    repo = os.environ["GITHUB_REPOSITORY"]
    with archive.open("xb") as f:
        subprocess.run(["gh", "api", "repos/" + repo + "/actions/artifacts/" + artifact_id + "/zip"],
                       stdout=f, check=True)
    if digest(archive) != archive_sha:
        raise ValueError("NFL_ARCHIVE_DIGEST_MISMATCH")
    restored = output / "restored"
    restored.mkdir()
    with ZipFile(archive) as z:
        if sum(i.file_size for i in z.infolist()) > 8 * 1024**3:
            raise ValueError("NFL_ARCHIVE_SIZE_LIMIT")
        seen = set()
        for i in z.infolist():
            name = Path(i.filename)
            target = (restored / name).resolve()
            if name.is_absolute() or not target.is_relative_to(restored) or stat.S_ISLNK(i.external_attr >> 16):
                raise ValueError("NFL_ARCHIVE_PATH_UNSAFE")
            if target in seen:
                raise ValueError("NFL_ARCHIVE_DUPLICATE_PATH")
            seen.add(target)
            if i.is_dir():
                target.mkdir(parents=True, exist_ok=True)
            else:
                target.parent.mkdir(parents=True, exist_ok=True)
                with z.open(i) as src, target.open("xb") as dst:
                    shutil.copyfileobj(src, dst)
    store = restored / "state"
    if (store / "HEAD").read_text().strip() != expected_id:
        raise ValueError("NFL_STATE_HEAD_MISMATCH")
    shutil.copytree(store, output / "state")
    return output / "state", restored, {"artifact_id": artifact_id, "archive_sha256": archive_sha}


def retain_nfl_schedule(state, source_root, dest):
    """A future state restore must keep the exact schedule receipt, not refresh its clock."""
    from scripts.source_attestation import attest_sources
    receipt = state["schedule_source"]["receipt"]
    fetch = {"source": receipt["source_url"], "sha256": receipt["sha256"],
             "fetched_at_utc": receipt["retrieved_at_utc"]}
    attest_sources([fetch], [source_root], now().isoformat())
    dest.mkdir()
    (dest / "nfl").mkdir()
    path = dest / "nfl/games.csv"
    path.write_bytes(state["schedule_source"]["text"].encode("utf-8"))
    if digest(path) != receipt["sha256"]:
        raise ValueError("STATE_SCHEDULE_BYTE_MISMATCH")
    write(dest / "report.json", {"nfl_sources": [{**receipt, "filename": "games.csv", "status": "captured"}],
                                  "sources": [], "action_authority": False})
    write(dest / "manifest.json", manifest(dest))
    verify_manifest(dest)


def nfl(day, inputs, output):
    from models.nfl.contextual import weekly_state as ws
    from models.nfl.contextual.model import load_artifact
    root = inputs / "operational"
    verify_manifest(root)
    games, schedule_receipt, schedule, season, census = nfl_schedule(root, day)
    preflight_source("nfl", day, inputs / "source-checks", output, games=games)
    write(output / "schedule.json", {"date": day, "games": games, **census})
    if not games:
        return {"status": "NO_SCHEDULED_EVENTS_IN_RECONCILED_SCOPE", "native_scheduled": 0,
                "native_forecast_count": 0, "scope": "NFL_REGULAR_SEASON", **census}
    future = [g for g in games if instant(g["start_time_utc"]) > now()]
    if not future:
        return {"status": "POST_START_NO_NEW_FORECAST", "native_scheduled": len(games), "native_forecast_count": 0}
    if {g["gameday"] for g in future} != {day} or len({g["week"] for g in future}) != 1:
        raise ValueError("NFL_PACIFIC_EASTERN_OR_WEEK_SCOPE_CONFLICT")
    state_id, seed = os.getenv("NFL_STATE_ID", ""), os.getenv("NFL_SEED_ID", "")
    store, restored, archive = restore_state(output, state_id, seed)
    model = load_artifact(ROOT / "data/nfl/contextual_v1/model_packed.json")
    state = ws.load_verified(store, state_id, model, now().isoformat(), seed)
    week = future[0]["week"]
    if state["season"] != season or state["completed_week"] > week - 1:
        raise ValueError("NFL_STATE_WRONG_SEASON_OR_WEEK")
    source_root = restored / "state_source"
    if state["completed_week"] < week - 1:
        filename = "play_by_play_" + str(season) + ".csv"
        url = "https://github.com/nflverse/nflverse-data/releases/download/pbp/" + filename
        pbp_path, pbp_receipt = nfl_source(root, filename, url)
        pbp = ws.capture(pbp_path, pbp_receipt)
        for w in range(state["completed_week"] + 1, week):
            state_id = ws.advance(store, state_id, seed, model, schedule, pbp, w, now().isoformat())
        state = ws.load_verified(store, state_id, model, now().isoformat(), seed)
        source_root = root
    else:
        verify_manifest(source_root)
    retain_nfl_schedule(state, source_root, output / "state_source")
    write(output / "state_binding.json", {"state_id": state_id, "seed_id": seed, "completed_week": state["completed_week"], **archive})
    # Native code refuses a stale schedule or incomplete state; no fallback to archived default package.
    run("run_fresh_nfl_research", "--store", store, "--state-id", state_id, "--seed-id", seed,
        "--source-bundles", output / "state_source", "--date", day, "--output", output / "card", "--simulations", DRAWS)
    path = output / "card/diagnostic_card.json"
    native = read(output / "card/fresh_run_receipt.json")
    if native.get("forecast_consumption_verified") is not True or native.get("state_id") != state_id:
        raise ValueError("NFL_NATIVE_STATE_CONSUMPTION_UNVERIFIED")
    result = verify_draws(path, day, "nfl")
    expected = {g["event_id"] for g in future}
    if set(result["verified_event_ids"]) != expected:
        result["missing_pregame_ids"] = sorted(expected - set(result["verified_event_ids"]))
    result.update(status=native_status(result), card="card/diagnostic_card.json", state_id=state_id,
                  native_schedule_census=len(games), scope="NFL_REGULAR_SEASON_SELECTED_QB", **census)
    return result


def nfl_recovery(day, inputs, output, checkout, resume_from=None):
    """Run the separately pinned reviewed NFL recovery procedure in its own process."""
    from scripts.daily_nfl_recovery import CHECKOUT_SHA, SEED_ID, WRAPPER_SHA256
    # The pinned controller requires a completely empty pre-created output root.
    # Retain the independent check on the outside until that controller returns.
    with tempfile.TemporaryDirectory() as scratch:
        try:
            if (inputs / "source-checks/scan.json").is_file():
                games, *_ = nfl_schedule(inputs / "operational", day)
                preflight_source("nfl", day, inputs / "source-checks", Path(scratch), games=games)
            resume_args = ("--resume-from", resume_from) if resume_from is not None else ()
            rc = run("daily_nfl_recovery", "--date", day, "--inputs", inputs, "--output", output,
                     "--checkout", checkout, *resume_args, allowed=(0, 2))
        finally:
            path = Path(scratch) / "source-model-enrichment.json"
            if path.is_file():
                write(output / path.name, read(path))
    result = read(output / "recovery_result.json")
    if (result.get("schema") != "sports.daily_nfl_recovery.v1"
            or result.get("required_checkout_sha") != CHECKOUT_SHA
            or result.get("reviewed_seed_id") != SEED_ID
            or result.get("required_trace_wrapper_sha256") != WRAPPER_SHA256
            or result.get("action_authority") is not False or result.get("official_units") != 0
            or result.get("model_refitted") is not False or result.get("selected_default_changed") is not False):
        raise ValueError("NFL_RECOVERY_RESULT_IDENTITY")
    accepted = {"VERIFIED_NATIVE_OUTPUT", "NO_SCHEDULED_EVENTS_IN_RECONCILED_SCOPE"}
    if (rc == 0) != (result.get("status") in accepted):
        raise ValueError("NFL_RECOVERY_EXIT_STATUS_CONFLICT")
    if result.get("card") and result.get("status") not in {"VERIFIED_NATIVE_OUTPUT", "PARTIAL_NATIVE_OUTPUT"}:
        raise ValueError("NFL_RECOVERY_BLOCKED_CARD_LINK")
    if result.get("card") and digest(inside(output, result["card"])) != result.get("card_sha256"):
        raise ValueError("NFL_RECOVERY_CARD_HASH")
    if result.get("card"):
        # Keep the reviewed winner bytes and ordinary contracts immutable.
        # Both scopes retain separate research evidence before manifest sealing.
        from research.accuracy_v2.hosted import stage_diagnostics
        result.update(stage_diagnostics(day, inputs, output, inside(output, result["card"])))
    if result.get("card") and not research_only_stage():
        from pipelines.cards.forecast_review import write_review
        path = inside(output, result["card"])
        from scripts.nfl_contract_products import build_stage
        card = read(path)
        supplement = write_review(card, output / "forecast_review.json")
        products = build_stage(day, inputs, output, card, supplement, prior=resume_from)
        result.update(products)
        if products["nfl_held_product_count"] and result["status"] == "VERIFIED_NATIVE_OUTPUT":
            result["status"] = "PARTIAL_NATIVE_OUTPUT"
    result["recovery_schema"] = result.pop("schema")
    result["recovery_result_sha256"] = digest(output / "recovery_result.json")
    return result


def finalize(day, inputs, output):
    # A failed display check cannot leave a publishable card at the upload path.
    if output.exists():
        raise FileExistsError(output)
    output.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=output.parent) as scratch:
        candidate = Path(scratch) / "aggregate"
        from scripts.card_admission import AdmissionError
        from scripts.forecast_provenance import execution
        try:
            result = build_aggregate(day, inputs, candidate)
        except (AdmissionError, KeyError, ValueError, TypeError, OSError) as error:
            write(output.with_name(output.name + "-admission-refusal.json"), {
                "date": day, "run_id": os.getenv("GITHUB_RUN_ID"), "run_attempt": os.getenv("GITHUB_RUN_ATTEMPT"),
                "status": "BLOCKED", "reason": str(error),
                "failures": getattr(error, "findings", None) or [{"gate": "publication", "reason": str(error)}],
                "producer": execution(), "recorded_at_utc": now().isoformat(),
                "action_authority": False,
            })
            raise
        candidate.rename(output)
    return result


def check_stage_status(root, receipt, stage_hashes):
    """A successful stage must supply the source bytes or census that its status promises."""
    stage, status, day = receipt["stage"], receipt["status"], receipt["date"]
    if status == "ACQUIRED":
        if stage not in {"raw-operational", "raw-recovery"} or receipt.get("card"):
            raise ValueError("ACQUISITION_STAGE_SCOPE")
        bundle = f"{day}/{stage.removeprefix('raw-')}"
        if (receipt.get("bundle") != bundle
                or stage_hashes.get(bundle + "/manifest.json") != receipt.get("bundle_manifest_sha256")):
            raise ValueError("ACQUISITION_BUNDLE_BINDING")
        inventory = read(inside(root, bundle + "/manifest.json"))
        expected = {path.removeprefix(bundle + "/"): sha for path, sha in stage_hashes.items()
                    if path.startswith(bundle + "/") and path != bundle + "/manifest.json"}
        if inventory != expected:
            raise ValueError("ACQUISITION_BUNDLE_MANIFEST")
        report = read(inside(root, bundle + "/report.json"))
        sources = report["sources"] + report.get("binary_sources", []) + report.get("nfl_sources", [])
        if (report.get("action_authority") is not False or report.get("source_capture_only") is not True or not sources
                or stage == "raw-operational" and report.get("date") != day):
            raise ValueError("ACQUISITION_SOURCE_SCOPE")
        failed = [r.get("url") or r.get("source_url") for r in sources
                  if str(r.get("status")).upper() != "CAPTURED" or r.get("error") or r.get("error_type")]
        if failed or receipt.get("source_failures") != 0:
            raise ValueError(f"ACQUISITION_SOURCE_FAILURES:{len(failed)}:{failed}")
        for row in sources:
            path = row.get("raw_path") or row.get("path") or "nfl/" + row["filename"]
            sha = row.get("raw_sha256") or row.get("sha256")
            if path not in inventory or inventory[path] != sha:
                raise ValueError("ACQUISITION_SOURCE_BYTES:" + str(path))
        return
    if stage.startswith("raw-"):
        raise ValueError("ACQUISITION_STATUS:" + str(status))
    if status == "VERIFIED_NATIVE_OUTPUT" and not receipt.get("card"):
        raise ValueError("VERIFIED_NATIVE_CARD_MISSING")
    if status not in {EMPTY_PROVIDER, EMPTY_FBS_STATUS, "NO_SCHEDULED_EVENTS_IN_RECONCILED_SCOPE"}:
        return
    if (receipt.get("card") or receipt.get("verified_event_ids") or receipt.get("late_event_ids")
            or receipt.get("missing_pregame_ids") or receipt.get("native_incidents")
            or receipt.get("native_forecast_count", 0) != 0 or receipt.get("native_scheduled") not in (None, 0)):
        raise ValueError("EMPTY_STAGE_NONEMPTY_NATIVE:" + stage)
    attempt = f"{day}-{receipt['run_id']}-{receipt['run_attempt']}"
    operational = root.parent / f"evidence-raw-operational-{attempt}" / day / "operational"
    if status == EMPTY_PROVIDER:
        census = read(inside(root, "schedule_census.json"))
        hashes = census.get("request_sha256", [])
        if stage not in {"mlb", "wnba", "mls", "nba", "nhl"}:
            raise ValueError("EMPTY_PROVIDER_STAGE_SCOPE")
        captured, events = captured_schedule(operational, stage, day, instant(receipt["started_at_utc"]))
        if (hashes != [r["raw_sha256"] for r in captured]
                or any(instant(r["event"]["date"]).astimezone(PACIFIC).date().isoformat() == day
                       for r in events.values())
                or receipt.get("observed_provider_events") != 0
                or receipt.get("independent_full_slate_census_verified") is not False
                or receipt.get("source_scope_census_sha256") != stage_hashes["schedule_census.json"]
                or (census.get("league"), census.get("date"), census.get("events"), census.get("scope"))
                    != (stage, day, [], "CAPTURED_PROVIDER_ONLY")):
            raise ValueError("EMPTY_PROVIDER_SCOPE_CENSUS")
        if stage == "nhl":
            from scripts.nhl_empty_scope import proof
            official = proof(operational, day, instant(receipt["started_at_utc"]),
                             {k:receipt[k] for k in ("run_id","run_attempt","code_sha")}, captured)
            if official != census.get("official_schedule"):
                raise ValueError("NHL_OFFICIAL_CENSUS")
    elif status == EMPTY_FBS_STATUS:
        census = read(inside(root, "cfb_scope_census.json"))
        retained = inside(root, receipt["retained_empty_card"])
        card = read(retained)
        for kind in ("operational", "recovery"):
            parent = root.parent / f"evidence-raw-{kind}-{attempt}"
            proof = census.get(kind + "_artifact_binding", {})
            if (digest(parent / "stage_manifest.json") != proof.get("stage_manifest_sha256")
                    or digest(parent / day / kind / "report.json") != proof.get("report_sha256")):
                raise ValueError("EMPTY_FBS_SOURCE_BINDING:" + kind)
        if (stage != "cfb" or receipt.get("source_scope_census") != "cfb_scope_census.json"
                or receipt.get("source_scope_census_sha256") != stage_hashes["cfb_scope_census.json"]
                or census.get("source_scope_zero_verified") is not True
                or census.get("independent_full_slate_census_verified") is not False
                or (census.get("status"), census.get("date"), census.get("run_id"), census.get("run_attempt"))
                    != (status, day, receipt["run_id"], receipt["run_attempt"])
                or stage_hashes[receipt["retained_empty_card"]] != census.get("native_card_sha256")
                or census["native_card_sha256"] != receipt.get("card_sha256")
                or card.get("league") not in ("CFB", "cfb") or card.get("card_date") != day
                or card.get("scheduled_game_count") != 0 or card.get("forecasts") != []):
            raise ValueError("EMPTY_FBS_SCOPE_CENSUS")
    else:
        census = read(inside(root, "schedule.json"))
        games, _, _, _, verified = nfl_schedule(operational, day, cutoff=instant(receipt["started_at_utc"]))
        if (stage != "nfl" or games or census != {"date": day, "games": [], **verified}
                or any(receipt.get(k) != v for k, v in verified.items())):
            raise ValueError("EMPTY_NFL_SCOPE_CENSUS")


def check_generated_ids(receipt, card):
    """Bind the ordered native rows, receipt counts and unique verified pregame identities."""
    rows = card["forecasts"]
    ids = [r.get("event_id") for r in rows]
    verified = receipt.get("verified_event_ids")
    if (not isinstance(verified, list) or any(not isinstance(i, str) or not i.strip() for i in ids + verified)
            or len(ids) != len(set(ids)) or len(verified) != len(set(verified))):
        raise ValueError("MISSING_OR_DUPLICATE_NATIVE_EVENT_ID")
    generated = {i for i, row in zip(ids, rows) if row.get("forecast_status") == "FORECAST_GENERATED"}
    if receipt["status"] == "VERIFIED_NATIVE_OUTPUT":
        scheduled = card.get("scheduled") if receipt["stage"] == "cbb" else card.get("scheduled_game_count")
        if (not generated or generated != set(verified)
                or len(rows) != scheduled or scheduled != receipt.get("native_scheduled")
                or len(generated) != receipt.get("native_forecast_count")):
            raise ValueError("VERIFIED_EVENT_SET_OR_COUNT")


def build_aggregate(day, inputs, output):
    from scripts.ranking_approvals import research_only
    from scripts.card_admission import AdmissionError
    from scripts.card_summary_evidence import event_reviews, summary_row
    from scripts.card_simulation_view import panel, render
    from scripts.visible_card import visible_values, write_visible_card

    output.mkdir(parents=True, exist_ok=False)
    from scripts import forecast_provenance as provenance
    findings, pending_files, producer_records = [], [], {}
    stages = {}
    panels = []
    board = []
    run_id, attempt = os.getenv("GITHUB_RUN_ID"), os.getenv("GITHUB_RUN_ATTEMPT")
    for label in ("raw-operational", "raw-recovery", *LEAGUES):
        name = f"evidence-{label}-{day}-{run_id}-{attempt}"
        root = inputs / name
        try:
            # An unsafe stage tree must never be downloaded as a full artifact.
            # The isolated gate receipt can establish a refusal, never a forecast.
            gate = root / "transport_gate.json"
            if label == "nhl" and gate.is_file():
                refusal = read(inside(root, "transport_gate.json"))
                if (refusal.get("schema") != "sports.nhl_transport_gate.v1"
                        or refusal.get("status") != "TRANSPORT_REFUSED"
                        or refusal.get("date") != day or refusal.get("run_id") != run_id
                        or refusal.get("run_attempt") != attempt
                        or refusal.get("action_authority") is not False):
                    raise ValueError("NHL_TRANSPORT_REFUSAL_IDENTITY")
                stages[label] = {**refusal, "artifact": name, "receipt_sha256": digest(gate)}
                continue
            stage_hashes = verify_manifest(root, "stage_manifest.json")
            r = read(root / "stage_receipt.json")
            if (r["stage"] != label or r["date"] != day or r["run_id"] != run_id
                    or r["run_attempt"] != attempt or r["action_authority"] is not False):
                raise ValueError("STAGE_RECEIPT_IDENTITY")
            stages[label] = {**r, "artifact": name, "stage_manifest_sha256": digest(root / "stage_manifest.json")}
            findings.extend(provenance.stage_findings(label, root, r))
            check_stage_status(root, r, stage_hashes)
            if r.get("card"):
                path = inside(root, r["card"])
                if digest(path) != r["card_sha256"]:
                    raise ValueError("CARD_READBACK_HASH")
                # Copy only exact native card bytes, not a second copy of huge raw/draw artifacts.
                native = output / "native" / label / path.name
                pending_files.append((path, native, r["card_sha256"]))
                card = read(path)
                research_only(card)
                if label == "mls":
                    verify_mls_provider_slate(r, card)
                check_generated_ids(r, card)
                try:
                    saved = read(inside(root, "stage-provenance.json"))
                    if (digest(root / "stage-provenance.json") != r["provenance_sha256"]
                            or r["producer"]["commit"] != r["code_sha"]
                            or (r["producer"]["run_id"], r["producer"]["run_attempt"]) != (run_id, attempt)
                            or (os.getenv("GITHUB_ACTIONS") == "true" and
                                (r["code_sha"] != os.getenv("GITHUB_SHA") or r["producer"]["execution"] != "github_actions"))
                            or saved != provenance.stage_evidence(root, r, card)):
                        raise ValueError("STAGE_PROVENANCE_BINDING")
                    producer_records[label] = saved
                except (KeyError, OSError, ValueError, TypeError) as exc:
                    findings.extend({**f, "stage": label} for f in (getattr(exc, "findings", None) or [
                        {"gate": "provenance", "reason": str(exc)}]))
                review_path = path.with_name("forecast_review.json")
                if label in {"nfl","cbb"} and (root / "forecast_review.json").is_file():
                    review_path=root / "forecast_review.json"
                supplement = read(review_path) if review_path.is_file() else None
                review_by_event = event_reviews(card, supplement)
                if supplement is not None:
                    pending_files.append((review_path, native.with_name("forecast_review.json"), digest(review_path)))
                eligible = set(r.get("verified_event_ids", []))
                from scripts.nfl_contract_products import rendered_products, display_products
                issued = rendered_products(root, r, output, pending_files=pending_files) if label == "nfl" else {}
                generated_ids = {row["event_id"] for row in card["forecasts"] if row.get("forecast_status") == "FORECAST_GENERATED"}
                if generated_ids != eligible or len(eligible) != len(r["verified_event_ids"]):
                    findings.append({"stage": label, "gate": "coverage", "reason": "VERIFIED_EVENT_SET",
                                     "missing": sorted(generated_ids - eligible), "unexpected": sorted(eligible - generated_ids)})
                stage_panels = []
                stage_board = []
                for row in card["forecasts"]:
                    try:
                        try:
                            research_only(row)
                        except ValueError as exc:
                            findings.append({"stage": label, "gate": "authority",
                                             "event_id": row.get("event_id"), "reason": str(exc)})
                        p = row.get("model_p")
                        sim = row.get("sim_p")
                        winner = row.get("model_winner")
                        margin = row.get("projected_margin")
                        total = row.get("projected_total")
                        if label == "cbb" and row.get("p_home_win") is not None:
                            home = row["p_home_win"] >= .5
                            p = row["p_home_win"] if home else 1 - row["p_home_win"]
                            sim = row["p_home_win_sim"] if home else 1 - row["p_home_win_sim"]
                            winner = row["home_team"] if home else row["away_team"]
                            margin = row.get("home_margin")
                            margin = margin if home else -margin
                            total = row.get("total")
                        verified = row["event_id"] in eligible
                        item=review_by_event.get(row["event_id"],{}) if verified else {}
                        visible = summary_row(label, row, item, path.parent, verified, card.get("as_of_utc"))
                        visible = display_products(visible, issued.get(row["event_id"], []), item.get("contracts", []))
                        visible_values(visible)
                        stage_panels.append(panel(label, row, item, card, r, root, stage_hashes))
                        contract_refs = issued.get(row["event_id"], [])
                        distributions = set(item.get("products", {})) | {v["product"] for v in contract_refs if v.get("law_path")}
                        stage_board.append({**visible, "forecast_review": str(native.with_name("forecast_review.json").relative_to(output)) if item else None,
                                      "exact_contracts": json.dumps(item.get("contracts",[]),separators=(",",":")),
                                      "available_distributions": ", ".join(sorted(distributions)),
                                      "native_status": row.get("forecast_status"),
                                      "model_id": row.get("model_id"), "winner": winner if verified else None,
                                      "winner_probability": p if verified else None,
                                      "simulated_winner_probability": sim if verified else None,
                                      "projected_winner_margin": margin if verified else None,
                                      "projected_total": total if verified else None,
                                      "market_status": ("SAVED_RESEARCH_CONTRACTS" if (item.get("contracts") or contract_refs)
                                                        else "NO_AUTHENTIC_EXACT_LINE_COMPARISON"), "qualification": "NO_PICK"})
                    except (KeyError, OSError, ValueError, TypeError, AttributeError) as exc:
                        details = getattr(exc, "findings", None) or [
                            {"gate": "display", "event_id": row.get("event_id"), "reason": str(exc)}]
                        findings.extend({**detail, "stage": label} for detail in details)
                board.extend(stage_board)
                panels.extend(stage_panels)
        except Exception as e:
            findings.extend({**f, "stage": label} for f in getattr(e, "findings", ()))
            stages[label] = {"status": "MISSING_OR_INVALID_ARTIFACT", "artifact": name, "reason": str(e)}
    try:
        weekly, source_findings = provenance.weekly_nfl_readback(inputs, stages, day, run_id, attempt)
        stages["nfl"]["weekly_capture_readback"] = weekly
        findings.extend(source_findings)
    except (KeyError, OSError, ValueError, TypeError) as exc:
        findings.append({"stage": "nfl", "gate": "official_injuries", "reason": str(exc),
                         "evidence": "nfl-weekly-status"})
    jobs = json.loads(os.getenv("JOB_RESULTS", "{}"))
    accepted = {"ACQUIRED", "VERIFIED_NATIVE_OUTPUT", "NO_SCHEDULED_EVENTS_IN_RECONCILED_SCOPE", EMPTY_FBS_STATUS, EMPTY_PROVIDER}
    failed = [k for k in ("raw-operational", "raw-recovery", *LEAGUES) if (stages[k]["status"] not in accepted
              or stages[k].get("provider_card_census", {}).get("identity_match") is False)]
    for label in failed:
        stage = stages[label]
        findings.append({"stage": label, "gate": "coverage", "reason": stage.get("reason") or stage["status"],
                         "provider_census": stage.get("provider_card_census")})
    failed_jobs = [k for k, v in jobs.items() if v.get("result") != "success"]
    if failed_jobs or os.getenv("DOWNLOAD_OUTCOME") != "success":
        findings.append({"gate": "execution", "reason": "INCOMPLETE_WORKFLOW_OR_DOWNLOAD", "jobs": failed_jobs})
    if findings:
        required = sorted(set(failed) & {"nba", "nfl", "nhl"})
        message = "REQUIRED_INPUT_STAGE_INCOMPLETE:" + ",".join(required) if required else "PUBLICATION_REFUSED"
        raise AdmissionError(message, findings)
    status = "NATIVE_EVIDENCE_AVAILABLE_FULL_SLATE_NOT_CERTIFIED"
    publication = provenance.publication(day, provenance.execution(), producer_records, board, stages)
    write(output / "provenance.json", publication)
    for source_file, target, expected_hash in pending_files:
        target.parent.mkdir(parents=True, exist_ok=True)
        if not target.exists():
            shutil.copyfile(source_file, target)
        if digest(target) != expected_hash:
            raise AdmissionError("PUBLISHED_SOURCE_BYTE_MISMATCH:" + str(target))
    report = {"schema": "sports.daily_card_aggregate.v1", "date": day, "status": status,
              "assembled_at_utc": publication["assembled_at_utc"],
              "job_results": {k: v.get("result") for k, v in jobs.items()}, "stage_results": stages,
              "failed_stages": failed, "failed_jobs": failed_jobs, "board_rows": len(board),
              "full_slate_certified": False, "durable_archive_verified": False,
              "official_release": "RED/HOLD", "action_authority": False, "official_units": 0, "qualification": "NO_PICK"}
    report["quote_clock_counts"] = {k: sum(row[k] for row in board) for k in ("quoted_sides", "untimed_quote_sides")}
    write(output / "report.json", report)
    board.sort(key=lambda row: (instant(row["start_utc"]), row["league"], row["event_id"]))
    from scripts.slate_research_monitor import enroll
    write(output / "slate-research-monitor.json", enroll(day, board, lambda name: read(inside(output, name))))
    write(output / "board.json", board)
    fields = ["league", "event_id", "away", "home", "start_utc", "native_status", "verified_pregame",
              "model_favorite", "simulation_favorite", "market_favorite", "spread_forecast", "total_forecast",
              "model_id", "winner", "winner_probability", "simulated_winner_probability",
              "projected_winner_margin", "projected_total", "score_comparison", "quoted_sides", "untimed_quote_sides", "available_distributions", "exact_contracts", "nfl_contract_receipts", "forecast_review", "market_status", "qualification"]
    with (output / "board.csv").open("x", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=fields)
        writer.writeheader()
        for row in board:
            csv_row = dict(row)
            if "nfl_contract_receipts" in row:
                csv_row["nfl_contract_receipts"] = json.dumps(row["nfl_contract_receipts"],sort_keys=True,separators=(",",":"))
            writer.writerow(csv_row)
    panels.sort(key=lambda p: (instant(p["start"]), p["league"], p["event"]))
    write(output / "simulation-view.json", panels)
    (output / "simulation-view.html").write_text(render(day, panels, board), encoding="utf-8")
    write_visible_card(output, day, status, fields, board)
    receipt = verify_aggregate_display(inputs, output, day)
    write(output / "display-verification.json", receipt)
    write(output / "manifest.json", manifest(output))
    print(json.dumps({"status": status, "failed_stages": failed, "failed_jobs": failed_jobs, "board_rows": len(board)}))
    return 2 if status == "PARTIAL_OR_BLOCKED" else 0



def verify_aggregate_display(inputs, output, day):
    """Re-open the original stage evidence, independent of board JSON and the renderer."""
    from scripts.card_summary_evidence import event_reviews, summary_row
    from scripts.card_simulation_view import panel, render
    from scripts.visible_card import verify_visible_card

    report = read(output / "report.json")
    if report["date"] != day:
        raise ValueError("DISPLAY_DATE_MISMATCH")
    expected = []
    panels = []
    from scripts import forecast_provenance as provenance
    sources, producer_records = {}, {}
    for league in LEAGUES:
        stage = report["stage_results"][league]
        stage_name = f"evidence-{league}-{day}-{os.getenv('GITHUB_RUN_ID')}-{os.getenv('GITHUB_RUN_ATTEMPT')}"
        root = inputs / stage_name
        if stage["artifact"] != stage_name:
            raise ValueError("DISPLAY_STAGE_IDENTITY")
        receipt_path = root / "stage_receipt.json"
        if not stage.get("card"):
            # Stage faults remain explicit and independent. A missing or edited
            # public report cannot erase a manifest-valid original card.
            try:
                original = read(receipt_path)
                if not original.get("card"):
                    continue
                hashes = verify_manifest(root, "stage_manifest.json")
                declared = original["card"]
                original_card = inside(root, declared)
            except (OSError, ValueError, KeyError):
                continue
            if ((original.get("stage"), original.get("date"), original.get("run_id"), original.get("run_attempt"))
                    == (league, day, os.getenv("GITHUB_RUN_ID"), os.getenv("GITHUB_RUN_ATTEMPT"))
                    and original.get("action_authority") is False
                    and hashes[declared] == original.get("card_sha256") == digest(original_card)):
                raise ValueError(f"DISPLAY_MISSING_ORIGINAL_STAGE: {league}: {stage.get('reason', '')}")
            continue
        stage_manifest = root / "stage_manifest.json"
        if digest(stage_manifest) != stage["stage_manifest_sha256"]:
            raise ValueError("DISPLAY_STAGE_MANIFEST_MISMATCH")
        file_hashes = read(stage_manifest)
        receipt = read(inside(root, "stage_receipt.json"))
        if (digest(receipt_path) != file_hashes["stage_receipt.json"]
                or (receipt["stage"], receipt["date"], receipt["run_id"], receipt["run_attempt"])
                != (league, day, os.getenv("GITHUB_RUN_ID"), os.getenv("GITHUB_RUN_ATTEMPT"))
                or receipt["action_authority"] is not False
                or any(stage.get(key) != value for key, value in receipt.items())):
            raise ValueError("DISPLAY_STAGE_RECEIPT_MISMATCH")
        card_path = inside(root, receipt["card"])
        native = output / "native" / league / card_path.name
        if (digest(card_path) != receipt["card_sha256"] or receipt["card_sha256"] != file_hashes[receipt["card"]]
                or digest(native) != receipt["card_sha256"]):
            raise ValueError("DISPLAY_NATIVE_HASH_MISMATCH")
        card = read(card_path)
        producer_records[league] = provenance.stage_evidence(root, receipt, card)
        if (producer_records[league] != read(inside(root, "stage-provenance.json")) or
                digest(root / "stage-provenance.json") != receipt["provenance_sha256"]):
            raise ValueError("DISPLAY_PRODUCER_PROVENANCE_MISMATCH")
        review_path = card_path.with_name("forecast_review.json")
        if league in {"nfl", "cbb"} and (root / "forecast_review.json").is_file():
            review_path = root / "forecast_review.json"
        supplement = None
        review_sha = None
        if review_path.is_file():
            review_sha = file_hashes[str(review_path.relative_to(root))]
            if digest(review_path) != review_sha or digest(native.with_name("forecast_review.json")) != review_sha:
                raise ValueError("DISPLAY_REVIEW_HASH_MISMATCH")
            supplement = read(review_path)
        reviews = event_reviews(card, supplement)
        from scripts.nfl_contract_products import rendered_products, display_products
        issued = rendered_products(root, receipt, output, verify_only=True) if league == "nfl" else {}
        eligible = set(receipt.get("verified_event_ids", []))
        for row in card["forecasts"]:
            event = row["event_id"]
            panels.append(panel(league, row, reviews.get(event, {}), card, receipt, root, file_hashes))
            visible = summary_row(league, row, reviews.get(event, {}), card_path.parent, event in eligible, card.get("as_of_utc"))
            expected.append(display_products(visible, issued.get(event, []), reviews.get(event, {}).get("contracts", [])))
        sources[league] = {"native_card_sha256": receipt["card_sha256"], "review_sha256": review_sha,
                           "stage_manifest_sha256": stage["stage_manifest_sha256"]}
        if league == "mls":
            sources[league]["provider_slate"] = verify_mls_provider_slate(receipt, card, report)
    expected.sort(key=lambda row: (instant(row["start_utc"]), row["league"], row["event_id"]))
    if report["board_rows"] != len(expected):
        raise ValueError("DISPLAY_REPORT_COVERAGE")
    panels.sort(key=lambda p: (instant(p["start"]), p["league"], p["event"]))
    if (panels != read(output / "simulation-view.json") or
            render(day, panels, expected).encode() != (output / "simulation-view.html").read_bytes()):
        raise ValueError("DISPLAY_SIMULATION_VIEW_MISMATCH")
    if report.get("quote_clock_counts") != {k: sum(r[k] for r in expected) for k in ("quoted_sides", "untimed_quote_sides")}:
        raise ValueError("DISPLAY_QUOTE_CLOCK_CENSUS_MISMATCH")
    weekly, weekly_findings = provenance.weekly_nfl_readback(inputs, report["stage_results"], day,
            os.getenv("GITHUB_RUN_ID"), os.getenv("GITHUB_RUN_ATTEMPT"))
    if weekly_findings or weekly != report["stage_results"]["nfl"].get("weekly_capture_readback"):
        raise ValueError("DISPLAY_WEEKLY_NFL_SOURCE_READBACK")
    saved = read(output / "provenance.json")
    if saved != provenance.publication(day, provenance.assembler_for_readback(saved), producer_records, expected,
                                        report["stage_results"], assembled_at=report["assembled_at_utc"]):
        raise ValueError("DISPLAY_PUBLICATION_PROVENANCE_MISMATCH")
    stats = verify_visible_card(output, expected)
    board = read(output / "board.json")
    from scripts.slate_research_monitor import enroll
    if enroll(day, board, lambda name: read(inside(output, name))) != read(output / "slate-research-monitor.json"):
        raise ValueError("PREGAME_MONITOR_READBACK_MISMATCH")
    with (output / "board.csv").open(newline="") as f:
        csv_rows = list(csv.DictReader(f))
    if not len(expected) == len(board) == len(csv_rows):
        raise ValueError("DISPLAY_EXPORT_COVERAGE")
    for source, saved, csv_row in zip(expected, board, csv_rows, strict=True):
        for key, value in source.items():
            csv_value = json.dumps(value,sort_keys=True,separators=(",",":")) if key == "nfl_contract_receipts" else str(value) if value is not None else ""
            if saved[key] != value or csv_row[key] != csv_value:
                raise ValueError(f"DISPLAY_EXPORT_MISMATCH: {source['event_id']} {key}")
    return {"schema": "sports.visible_card_verification.v1", "date": day, "sources": sources,
            "rows": len(expected), "rendered": stats, "files": {
                name: digest(output / name) for name in ("provenance.json", "board.json", "board.csv", "board.html", "board-summary.md", "simulation-view.json", "simulation-view.html")},
            "action_authority": False}



def main():
    p = argparse.ArgumentParser(description=__doc__)
    subs = p.add_subparsers(dest="command", required=True)
    subs.add_parser("validate")
    transport = subs.add_parser("verify-nhl-transport")
    transport.add_argument("--output", type=Path, required=True)
    transport.add_argument("--receipt", type=Path)
    for command in ("acquire", "shared", "cbb", "nfl", "nfl-recovery", "finalize", "verify-display"):
        s = subs.add_parser(command)
        s.add_argument("--date", required=True)
        s.add_argument("--output", type=Path, required=True)
        if command == "acquire":
            s.add_argument("--kind", choices=("operational", "recovery"), required=True)
        if command == "shared":
            s.add_argument("--league", choices=("cfb", "nba", "nhl", "mlb", "wnba", "mls"), required=True)
            s.add_argument("--operational-inputs", type=Path,
                           help="Separate date root for independently retained CFB operational census")
        if command in {"shared", "nfl", "nfl-recovery", "finalize", "verify-display"}:
            s.add_argument("--inputs", type=Path, required=True)
        if command == "nfl-recovery":
            s.add_argument("--resume-from", type=Path, help="Read a prepared NFL stage into a new output")
        if command in {"cbb", "nfl-recovery"}:
            s.add_argument("--checkout", type=Path, required=True)
    a = p.parse_args()
    if a.command == "verify-nhl-transport":
        receipt = {"schema": "sports.nhl_transport_gate.v1",
                   "date": os.getenv("DATE"), "run_id": os.getenv("GITHUB_RUN_ID"),
                   "run_attempt": os.getenv("GITHUB_RUN_ATTEMPT"),
                   "observed_at_utc": now().isoformat(), "action_authority": False}
        try:
            verify_nhl_transport(a.output)
        except (OSError, ValueError) as exc:
            receipt.update(status="TRANSPORT_REFUSED", reason=type(exc).__name__ + ":" + str(exc))
            if a.receipt:
                write(a.receipt, receipt)
            print(json.dumps(receipt), file=sys.stderr)
            return 2
        receipt.update(status="TRANSPORT_VERIFIED")
        if a.receipt:
            write(a.receipt, receipt)
        return 0
    if a.command == "validate":
        if os.getenv("GITHUB_EVENT_NAME") == "push":
            day = review_request_date()
        else:
            day = resolve_request_date(os.getenv("REQUESTED_DATE", ""), os.getenv("GITHUB_EVENT_NAME")).isoformat()
        with open(os.environ["GITHUB_OUTPUT"], "a") as f:
            f.write("date=" + day + "\nattempt=" + os.environ["GITHUB_RUN_ATTEMPT"] + "\n")
        return 0
    if a.command == "verify-display":
        receipt = verify_aggregate_display(a.inputs.resolve(), a.output.resolve(), a.date)
        if receipt != read(a.output / "display-verification.json"):
            raise ValueError("DISPLAY_VERIFICATION_RECEIPT_MISMATCH")
        return 0
    if a.command == "finalize":
        # Finalization may occur after midnight; validation belongs to the
        # original acquisition clock, not a new forecast.
        return finalize(a.date, a.inputs.resolve(), a.output.resolve())
    if a.command == "acquire":
        return stage(a.output, a.date, "raw-" + a.kind, lambda out: scheduled_acquisition(a.kind, a.date, out))
    if a.command == "shared":
        return stage(a.output, a.date, a.league, lambda out: shared(
            a.league, a.date, a.inputs.resolve(), out,
            a.operational_inputs.resolve() if a.operational_inputs else None))
    if a.command == "cbb":
        return stage(a.output, a.date, "cbb", lambda out: cbb(a.date, a.checkout.resolve(), out))
    if a.command == "nfl-recovery":
        resume = {}
        if a.resume_from:
            from scripts.daily_nfl_recovery import distinct_stage
            distinct_stage(a.resume_from, a.output)
            resume["resume_from"] = a.resume_from.absolute()
        return stage(a.output, a.date, "nfl", lambda out: nfl_recovery(
            a.date, a.inputs.resolve(), out, a.checkout.resolve(), **resume))
    return stage(a.output, a.date, "nfl", lambda out: nfl(a.date, a.inputs.resolve(), out))


if __name__ == "__main__":
    raise SystemExit(main())
