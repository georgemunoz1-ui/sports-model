#!/usr/bin/env python3
"""Research-only current-day orchestration; no registration, model promotion or wager authority."""
from __future__ import annotations

import argparse
from collections import Counter
import csv
import datetime as dt
import hashlib
import html
import json
import os
from pathlib import Path
import re
import shutil
import stat
import subprocess
import sys
from urllib.parse import parse_qs, urlparse
from zipfile import ZipFile
from zoneinfo import ZoneInfo

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from scripts import run_start_manifest

PACIFIC = ZoneInfo("America/Los_Angeles")
EASTERN = ZoneInfo("America/New_York")
UTC = dt.timezone.utc
CBB_COMMIT = "7efcddbba8d7b5fcc410cb6c4120be1fce44c522"
SCOPE = ROOT / "research/nhl-season-scope-2026-27-v2.json"
LEAGUES = ("cfb", "cbb", "nba", "nhl", "nfl", "mlb", "wnba", "mls")
EMPTY_PROVIDER = "NO_SCHEDULED_EVENTS_IN_CAPTURED_PROVIDER_SCOPE"
DRAWS = 100000
EMPTY_FBS_STATUS = "NO_SCHEDULED_EVENTS_IN_FBS_SOURCE_SCOPE"
SHA = re.compile(r"[0-9a-f]{64}")
SCHEDULE_BASE = "https://site.api.espn.com/apis/site/v2/sports/"
ROUTES = {"nba": "basketball/nba", "nhl": "hockey/nhl", "nfl": "football/nfl", "mlb":"baseball/mlb", "mls":"soccer/usa.1", "wnba":"basketball/wnba"}
NFL_URL = "https://raw.githubusercontent.com/nflverse/nfldata/master/data/games.csv"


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


def stage(output, day, label, fn):
    output = Path(output).resolve()
    output.mkdir(parents=True, exist_ok=False)
    receipt = {"schema": "sports.daily_card_stage.v1", "stage": label,
               "date": day, "started_at_utc": now().isoformat(),
               "run_id": os.getenv("GITHUB_RUN_ID"), "run_attempt": os.getenv("GITHUB_RUN_ATTEMPT"),
               "code_sha": subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=ROOT, text=True).strip(),
               "action_authority": False, "official_units": 0, "qualification": "NO_PICK"}
    rc = 0
    try:
        validate_date(day)
        if os.getenv("VALIDATED_ATTEMPT") and os.getenv("VALIDATED_ATTEMPT") != os.getenv("GITHUB_RUN_ATTEMPT"):
            raise ValueError("RERUN_ALL_JOBS_OR_NEW_DISPATCH_REQUIRED")
        manifest_binding = run_start_manifest.binding(day, repo=ROOT, output=output)
        receipt["run_start_manifest"] = manifest_binding
        result = fn(output)
        receipt.update(result)
        if result["status"] not in {"ACQUIRED", "VERIFIED_NATIVE_OUTPUT", "NO_SCHEDULED_EVENTS_IN_RECONCILED_SCOPE", EMPTY_FBS_STATUS, EMPTY_PROVIDER}:
            rc = 2
    except Exception as exc:
        receipt.update(status="BLOCKED_OR_FAILED", reason=type(exc).__name__ + ":" + str(exc))
        rc = 2
    receipt["finished_at_utc"] = now().isoformat()
    write(output / "stage_receipt.json", receipt)
    write(output / "stage_manifest.json", manifest(output, "stage_manifest.json"))
    print(json.dumps(receipt, indent=2), flush=True)
    return rc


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
        if not isinstance(raw_events, list) or len(raw_events) >= 1000:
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
    card_path = Path(card_path)
    card = read(card_path)
    if (card["card_date"] != day or card["league"].lower() != league or card["actionable"] is not False
            or card["authority"] != "SHADOW_ONLY" or card["simulation_count"] != DRAWS):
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
        if not arrays or any(len(a) != DRAWS for a in arrays.values()):
            raise ValueError("DRAW_COUNT_MISMATCH")
        probability = retained_winner_probability(league, arrays, r, DRAWS)
        if abs(probability - float(r["sim_p"])) > 1e-12:
            raise ValueError("DRAW_PROBABILITY_MISMATCH")
        if league != "nfl" and r.get("identity_semantics") != "market_blind_numeric.v2":
            raise ValueError("MARKET_BLIND_IDENTITY_REQUIRED")
        if generated_at >= instant(r["start_time_utc"]):
            late.append(r["event_id"])
        else:
            verified.append(r["event_id"])
    return {"card_sha256": digest(card_path), "native_scheduled": card["scheduled_game_count"],
            "native_forecast_count": len(rows), "verified_event_ids": verified, "late_event_ids": late,
            "retained_winner_draws_verified": len(rows) * DRAWS, "native_incidents": len(card["incidents"]),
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


def shared(league, day, inputs, output, operational_inputs=None):
    operational, recovery = (operational_inputs or inputs) / "operational", inputs / "recovery"
    packages = output / "packages"
    if league in {"mlb","wnba","mls"}:
        verify_manifest(operational)
        receipts,captured = captured_schedule(operational,league,day)
        target=[rec for rec in captured.values() if instant(rec["event"]["date"]).astimezone(PACIFIC).date().isoformat()==day]
        if not target:
            write(output / "schedule_census.json", {"league":league, "date":day, "request_sha256":[r["raw_sha256"] for r in receipts],
                  "events":[], "scope":"CAPTURED_PROVIDER_ONLY"})
            return dict(status=EMPTY_PROVIDER, native_scheduled=None, observed_provider_events=0,
                        source_scope_census_sha256=digest(output / "schedule_census.json"),
                        independent_full_slate_census_verified=False)
        if league == "mls":
            history=output / "history"
            run("capture_team_histories","--league","mls","--output",history)
            verify_manifest(history)
            run("prepare_initial_baselines","--league","mls","--history",history,"--current",operational,"--output",packages)
            roots=[history,operational]
        else:
            verify_manifest(recovery)
            args=["--current",operational] if league=="wnba" else []
            builder="prepare_wnba_current" if league=="wnba" else "prepare_mlb_official_current"
            run(builder,"--source",recovery,"--output",packages,*args)
            roots=[recovery,operational]
    elif league == "cfb":
        verify_manifest(recovery)
        run("prepare_cfb_current", "--source", recovery, "--output", packages)
        roots = [recovery]
    else:
        verify_manifest(operational)
        # Verify adjacent-day census before fitting. Native NBA uses the full
        # operational window for source-bound provider-season inference.
        _, captured = captured_schedule(operational, league, day)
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
            "--output", packages, *extra)
        roots = [current, history]
    pkg = read(packages / league / "package.json")
    env = dict(os.environ, SPORTS_RESEARCH_PACKAGE_DIR=str(packages), SPORTS_SOURCE_BUNDLES=json.dumps([str(p.resolve()) for p in roots]))
    flags = ["--initial-research-baselines"] if league in {"nba", "nhl","mls"} else []
    context_args = []
    if league in {"nba","nhl"}:
        from pipelines.cards.forecast_review import scoreboard_context
        context_path=output / "forecast_review_inputs.json"
        write(context_path,scoreboard_context(league,captured,pkg["events"]))
        context_args = ["--context", context_path]
    card_dir = output / "card"
    native_rc = run("generate_card_force", "--league", league, "--date", day, "--as-of-utc", now().isoformat(),
        "--simulations", DRAWS, "--identity-semantics", "market_blind_numeric.v2", "--output-dir", card_dir,
        *flags, env=env, allowed=(0, 2))
    result = verify_draws(card_dir / "diagnostic_card.json", day, league, pkg["model_id"])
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
    code = subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=checkout, text=True).strip()
    if code != CBB_COMMIT:
        raise ValueError("CBB_COMMIT_PIN_MISMATCH")
    recon, inputs, native = output / "reconciliation", output / "inputs", output / "native"
    for script in ("capture_cbb_daily", "cbb_shadow", "verify_cbb_shadow"):
        run(script, "--help", cwd=checkout)
    rc = run("capture_cbb_daily", "--date", day, "--output", recon, cwd=checkout, allowed=(0, 2))
    coverage = read(recon / "coverage.json")
    if coverage.get("status") == "BLOCKED" or not (recon / "manifest.json").is_file():
        raise ValueError("CBB_RECONCILIATION_BLOCKED:" + str(coverage.get("reason")))
    run("cbb_shadow", "capture", "--date", day, "--inputs", inputs, cwd=checkout)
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
    review_input=output / "forecast_review_inputs.json"
    write(review_input,scoreboard_context("cbb",capture,events))
    write_review(card, output / "forecast_review.json",context_path=review_input)
    status = "VERIFIED_NATIVE_OUTPUT" if rc == 0 and rows else "PARTIAL_NATIVE_OUTPUT"
    return {"status": status, "card": "native/card.json", "card_sha256": digest(path),
            "native_scheduled": card["scheduled"], "native_forecast_count": len(rows),
            "verified_event_ids": [r["event_id"] for r in rows], "retained_paired_draws_verified": len(rows) * DRAWS,
            "cbb_code_sha": code, "reconciliation_status": coverage["status"],
            "held_or_excluded_rows": card["scheduled"] - len(rows),
            "scope": "CBB_MENS_D1_NATIVE_RECONCILIATION", "market_comparison": "NOT_PERFORMED"}


def nfl_source(root, filename, expected_url):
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
    if instant(r["requested_at_utc"]) > fetched or not dt.timedelta(0) <= now() - fetched <= dt.timedelta(hours=6):
        raise ValueError("NFL_SOURCE_CLOCK:" + filename)
    return path, r


def nfl_schedule(root, day):
    from models.nfl.contextual import weekly_state as ws
    schedule_path, rec = nfl_source(root, "games.csv", NFL_URL)
    date = dt.date.fromisoformat(day)
    season = date.year if date.month >= 7 else date.year - 1
    source = ws.capture(schedule_path, rec)
    frame = ws._schedule(source, season, now().isoformat())
    games = []
    for r in frame.to_dict("records"):
        if not isinstance(r["gameday"], str) or not isinstance(r["gametime"], str):
            raise ValueError("NFL_SCHEDULE_TIME_UNKNOWN")
        t = dt.datetime.fromisoformat(r["gameday"] + "T" + r["gametime"]).replace(tzinfo=EASTERN)
        if t.astimezone(PACIFIC).date() == date:
            games.append({"event_id": r["game_id"], "week": int(r["week"]), "gameday": r["gameday"],
                          "start_time_utc": t.astimezone(UTC).isoformat(),
                          "home_team": r["home_team"], "away_team": r["away_team"]})
    provider_receipts, events = captured_schedule(root, "nfl", day)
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


def nfl_recovery(day, inputs, output, checkout):
    """Run the separately pinned reviewed NFL recovery procedure in its own process."""
    from scripts.daily_nfl_recovery import CHECKOUT_SHA, SEED_ID, WRAPPER_SHA256
    rc = run("daily_nfl_recovery", "--date", day, "--inputs", inputs, "--output", output,
             "--checkout", checkout, allowed=(0, 2))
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
        from pipelines.cards.forecast_review import write_review
        path = inside(output, result["card"])
        write_review(read(path), output / "forecast_review.json")
    result["recovery_schema"] = result.pop("schema")
    result["recovery_result_sha256"] = digest(output / "recovery_result.json")
    return result


def _load_product_sources(day, inputs, manifest_binding):
    # Tests substitute only this trusted external-I/O boundary. There is no
    # command-line/environment flag accepting a fixture catalog or a PASS row.
    from scripts.daily_product_source import load_sources
    return load_sources(day, inputs, sys.modules[__name__], manifest_binding)


PRODUCT_FIELDS = [
    "record_id", "league", "event_id", "product_identity", "market", "model_id",
    "record_kind", "admission_status", "disposition", "coverage_reason",
    "winner_product_status", "margin_product_status", "total_product_status",
    "winner", "winner_probability", "simulated_winner_probability",
    "projected_winner_margin", "projected_total", "probabilities", "reported_ev",
    "settlement", "clv_status", "clv_points", "current_context_coverage",
    "forecast_frozen_at_utc", "event_start_utc", "cohort_id", "evaluation_window_id",
    "denominator_key", "action_authority", "qualification", "admission_receipt_digest",
]
BOARD_FIELDS = [
    "league", "event_id", "away", "home", "start_utc", "native_status", "verified_pregame",
    "model_id", "winner", "winner_probability", "simulated_winner_probability",
    "projected_winner_margin", "projected_total", "market_status", "qualification",
    "winner_product_status", "margin_product_status", "total_product_status",
    "current_context_coverage", "card_status",
]


def _cell(value):
    if value is None:
        return ""
    if isinstance(value, (dict, list)):
        return json.dumps(value, sort_keys=True, separators=(",", ":"), allow_nan=False)
    return str(value)


def _write_table(root, stem, fields, rows, heading):
    with (root / (stem + ".csv")).open("x", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=fields)
        writer.writeheader()
        writer.writerows({key: _cell(row.get(key)) for key in fields} for row in rows)
        f.flush()
        os.fsync(f.fileno())
    cells = lambda values, tag: "".join("<" + tag + ">" + html.escape(_cell(value)) + "</" + tag + ">" for value in values)
    body = "".join("<tr>" + cells([r.get(k) for k in fields], "td") + "</tr>" for r in rows)
    with (root / (stem + ".html")).open("x", encoding="utf-8") as f:
        f.write("<!doctype html><meta charset=utf-8><title>Research daily card</title><h1>" +
                html.escape(heading) + "</h1><p>RED/HOLD; NO_PICK; ACTION OFF; 0 official units. "
                "Forecasting, betting evaluation and external diagnostics have separate populations. "
                "Native evidence is research only; canonical registration and full-slate scope are separate.</p>"
                "<table><thead><tr>" + cells(fields, "th") + "</tr></thead><tbody>" + body + "</tbody></table>")
        f.flush()
        os.fsync(f.fileno())


def _product_views(decisions, metrics):
    products = {"records": [], "coverage": [], "external_diagnostics": [], "rejected": [], "metrics": metrics}
    rendered = []
    for decision in decisions:
        if decision["route"] == "rejected":
            # Audit keeps the raw input; the board gets only identity and refusal.
            products["rejected"].append({k: v for k, v in decision.items() if k != "input_record"})
            raw = decision.get("input_record")
            raw = raw if isinstance(raw, dict) else {}
            safe = {k: raw.get(k) for k in ("league", "event_id", "product_identity", "market", "model_id")}
            safe.update(record_id=decision["record_id"], disposition=decision["disposition"],
                        admission_status=decision["disposition"], coverage_reason=decision["detail"],
                        action_authority="OFF", qualification="NO_PICK")
            rendered.append(safe)
            continue
        row = decision["record"]
        route = "external_diagnostics" if row["product_identity"] == "EXTERNAL_DIAGNOSTIC" else decision["route"]
        products[route].append(row)
        rendered.append({**row, "disposition": decision["disposition"]})
    return products, rendered


def _forecast_view(products):
    """Compatibility board, derived exclusively from admitted forecast records."""
    groups = {}
    for row in products["records"] + products["coverage"]:
        if row["product_identity"] != "FORECASTING":
            continue
        key = (row["event_id"], row["model_id"], row["cohort_id"], row["evaluation_window_id"])
        if key not in groups:
            groups[key] = {"league": row["league"].lower(), "event_id": row["event_id"], "away": row.get("away"),
                "home": row.get("home"), "start_utc": row.get("event_start_utc"),
                "native_status": row.get("native_status", row.get("forecast_status")), "verified_pregame": False,
                "model_id": row["model_id"], "winner": None, "winner_probability": None,
                "simulated_winner_probability": None, "projected_winner_margin": None, "projected_total": None,
                "market_status": "NO_AUTHENTIC_EXACT_LINE_COMPARISON", "qualification": "NO_PICK",
                "winner_product_status": "NOT_EXECUTED", "margin_product_status": "NOT_EXECUTED",
                "total_product_status": "NOT_EXECUTED", "current_context_coverage": row.get("current_context_coverage", "UNKNOWN"),
                "card_status": products["metrics"]["card_status"]}
        target = groups[key]
        head = "winner" if row["market"] in {"MONEYLINE", "THREE_WAY"} else "total" if row["market"] == "TOTAL" else "margin"
        target[head + "_product_status"] = row[head + "_product_status"]
        if row["record_kind"] == "NUMERICAL":
            target["verified_pregame"] = True
            for field in ("winner", "winner_probability", "simulated_winner_probability", "projected_winner_margin", "projected_total"):
                if row.get(field) is not None:
                    target[field] = row[field]
    return list(groups.values())


def _verify_table(root, stem, fields, rows):
    """Parse independently persisted CSV/HTML; a missing renderer is fatal."""
    from html.parser import HTMLParser
    class Table(HTMLParser):
        def __init__(self):
            super().__init__()
            self.rows, self.row, self.cell = [], None, None
        def handle_starttag(self, tag, attrs):
            if tag == "tr": self.row = []
            if tag in {"td", "th"}: self.cell = []
        def handle_data(self, data):
            if self.cell is not None: self.cell.append(data)
        def handle_endtag(self, tag):
            if tag in {"td", "th"} and self.cell is not None:
                self.row.append("".join(self.cell)); self.cell = None
            if tag == "tr" and self.row is not None:
                self.rows.append(self.row); self.row = None
    expected = [{k: _cell(r.get(k)) for k in fields} for r in rows]
    with (root / (stem + ".csv")).open(newline="", encoding="utf-8") as f:
        reader = csv.DictReader(f)
        if reader.fieldnames != fields or list(reader) != expected:
            raise ValueError("CSV_SEMANTIC_READBACK:" + stem)
    parser = Table()
    parser.feed((root / (stem + ".html")).read_text(encoding="utf-8"))
    if parser.rows != [fields, *[[row[k] for k in fields] for row in expected]]:
        raise ValueError("HTML_SEMANTIC_READBACK:" + stem)


def finalize(day, inputs, output):
    """Single production admission path, staged rendering, independent readback."""
    from scripts import card_product_gate as gate
    import tempfile
    output = Path(output)
    output.parent.mkdir(parents=True, exist_ok=True)
    if output.exists() or output.is_symlink() or output.with_name(output.name + ".failure.json").exists():
        raise FileExistsError("IMMUTABLE_EDITION_ALREADY_EXISTS")
    work = Path(tempfile.mkdtemp(prefix="." + output.name + ".staging-", dir=output.parent))
    sources, decisions = {}, []
    manifest_binding = None
    published = False
    try:
        manifest_binding = run_start_manifest.binding(day, repo=ROOT, output=work)
        sources = _load_product_sources(day, Path(inputs), manifest_binding)
        resolver = sources["resolver"]
        expected = sources.get("expected_slots")
        context = sources.get("context", {})
        decisions = [gate.admit_record(row, resolver, context) for row in sources["records"]]
        metrics = gate.derive_metrics(decisions, expected)
        for index, claim in enumerate(sources.get("aggregate_claims", [])):
            # Derived metrics are the sole published aggregates. Caller claims
            # receive a separately auditable refusal when populations differ.
            try:
                gate.validate_aggregate_claim(claim, metrics)
            except gate.GateError as exc:
                decisions.append({"record_id": "aggregate:" + str(index), "route": "rejected",
                    "disposition": exc.disposition, "failing_step": exc.failing_step, "detail": exc.detail,
                    "input_record": claim, "raw_record_digest": gate.content_digest(claim),
                    "aggregate_published": False, "action_authority": "OFF"})
        metrics = gate.derive_metrics(decisions, expected)
        products, rendered = _product_views(decisions, metrics)
        board = _forecast_view(products)
        stages, jobs = sources.get("stages", {}), sources.get("jobs", {})
        accepted = {"ACQUIRED", "VERIFIED_NATIVE_OUTPUT", "NO_SCHEDULED_EVENTS_IN_RECONCILED_SCOPE", EMPTY_FBS_STATUS, EMPTY_PROVIDER}
        failed = [key for key, stage in stages.items() if stage.get("status") not in accepted]
        failed_jobs = [key for key, job in jobs.items() if job.get("result") != "success"]
        partial = metrics["card_status"] != "COMPLETE" or failed or failed_jobs
        status = "PARTIAL_OR_BLOCKED" if partial else "NATIVE_EVIDENCE_AVAILABLE_FULL_SLATE_NOT_CERTIFIED"
        report = {"schema": "sports.daily_card_aggregate.v1", "date": day, "status": status,
            "run_start_manifest": manifest_binding,
            "job_results": {k: v.get("result") for k, v in jobs.items()}, "stage_results": stages,
            "failed_stages": failed, "failed_jobs": failed_jobs, "board_rows": len(board),
            "product_metrics": metrics, "full_slate_certified": False, "durable_archive_verified": False,
            "official_release": "RED/HOLD", "action_authority": False, "official_units": 0, "qualification": "NO_PICK"}
        write(work / "decisions.json", decisions)
        write(work / "products.json", products)
        write(work / "board.json", board)
        write(work / "report.json", report)
        if sources.get("source_objects"):
            write(work / "source_evidence.json", sources["source_objects"])
        write(work / "expected_census.json", expected)
        for label, path, source_sha256 in sources.get("native_files", []):
            target = work / "native" / label / Path(path).name
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(path, target)
            if digest(target) != source_sha256:
                raise gate.GateError("MANIFEST_RECEIPT_INVALID", "M3", "native copy readback mismatch")
        _write_table(work, "products", PRODUCT_FIELDS, rendered, day + " — " + metrics["card_status"]
                     + "; forecasting " + metrics["forecasting_status"] + "; betting " + metrics["betting_status"])
        _write_table(work, "board", BOARD_FIELDS, board, day + " — " + status)
        typed = gate.build_manifest(decisions, sources["provenance"], resolver, expected,
                                    generated_at_utc=now().isoformat(), context=context)
        typed["artifact_files"] = manifest(work, "product_manifest.json")
        typed["aggregate_digest"] = gate.content_digest({k: v for k, v in typed.items() if k != "aggregate_digest"})
        write(work / "product_manifest.json", typed)
        # Read from disk, never validate only the object that was sent to write.
        run_start_manifest.verify_stage(work, read(work / "report.json"), manifest_binding)
        stored_decisions = read(work / "decisions.json")
        stored_manifest = read(work / "product_manifest.json")
        gate.verify_product_manifest(stored_manifest, stored_decisions, resolver, expected, context=context)
        if (stored_decisions != decisions or read(work / "products.json") != products
                or read(work / "board.json") != board or read(work / "report.json") != report
                or read(work / "expected_census.json") != expected
                or (sources.get("source_objects") and read(work / "source_evidence.json") != sources["source_objects"])):
            raise gate.GateError("MANIFEST_INCONSISTENT", "M3", "persisted record projection changed")
        if stored_manifest.get("artifact_files") != manifest(work, "product_manifest.json"):
            raise gate.GateError("MANIFEST_RECEIPT_INVALID", "M3", "staged artifact bytes changed")
        _verify_table(work, "products", PRODUCT_FIELDS, rendered)
        _verify_table(work, "board", BOARD_FIELDS, board)
        write(work / "manifest.json", manifest(work))
        verify_manifest(work)
        for file in work.rglob("*"):
            if file.is_file():
                with file.open("rb") as f: os.fsync(f.fileno())
        if output.exists() or output.is_symlink():
            raise FileExistsError("IMMUTABLE_EDITION_ALREADY_EXISTS")
        os.rename(work, output)
        published = True
        directory = os.open(output.parent, os.O_RDONLY)
        try:
            os.fsync(directory)
        finally:
            os.close(directory)
        print(json.dumps({"disposition": "MANIFEST_PUBLISHED", "status": status, "card_status": metrics["card_status"],
            "record_count": typed["record_count"], "admitted_count": typed["admitted_count"], "rejected_count": typed["rejected_count"],
            "execution_run_id": typed["execution_run_id"], "action_authority": "OFF"}))
        return 2 if partial else 0
    except Exception as exc:
        disposition = getattr(exc, "disposition", "MANIFEST_INCONSISTENT")
        failing_step = getattr(exc, "failing_step", "M3")
        if "NO_ELIGIBLE_RUN" in str(exc):
            disposition, failing_step = "NO_ELIGIBLE_RUN", "M1"
        failure = {"schema": "sports.daily_card_publication_failure.v2", "date": day,
            "run_start_manifest": manifest_binding,
            "disposition": disposition, "failing_step": failing_step, "detail": str(exc),
            "generated_at_utc": now().isoformat(), "manifest_published": False,
            "stage_results": sources.get("stages", {}), "action_authority": "OFF", "official_units": 0,
            "qualification": "NO_PICK", "non_publishable": True}
        # Never overwrite another attempt. Failed bytes remain audit-only, with
        # no final card path and no success-shaped artifact upload.
        failed_path = output.with_name(output.name + ".failed")
        if published and output.exists():
            os.rename(output, failed_path)
        elif work.exists():
            os.rename(work, failed_path)
        write(output.with_name(output.name + ".failure.json"), failure)
        print(json.dumps(failure))
        return 2


def main():
    p = argparse.ArgumentParser(description=__doc__)
    subs = p.add_subparsers(dest="command", required=True)
    valid = subs.add_parser("validate")
    valid.add_argument("--output", type=Path, help="Retain the run-start receipt and exact supplied bytes")
    transport = subs.add_parser("verify-nhl-transport")
    transport.add_argument("--output", type=Path, required=True)
    transport.add_argument("--receipt", type=Path)
    for command in ("acquire", "shared", "cbb", "nfl", "nfl-recovery", "finalize"):
        s = subs.add_parser(command)
        s.add_argument("--date", required=True)
        s.add_argument("--output", type=Path, required=True)
        if command == "acquire":
            s.add_argument("--kind", choices=("operational", "recovery"), required=True)
        if command == "shared":
            s.add_argument("--league", choices=("cfb", "nba", "nhl", "mlb", "wnba", "mls"), required=True)
            s.add_argument("--operational-inputs", type=Path,
                           help="Separate date root for independently retained CFB operational census")
        if command in {"shared", "nfl", "nfl-recovery", "finalize"}:
            s.add_argument("--inputs", type=Path, required=True)
        if command in {"cbb", "nfl-recovery"}:
            s.add_argument("--checkout", type=Path, required=True)
    a = p.parse_args()
    if a.command == "verify-nhl-transport":
        receipt = {"schema": "sports.nhl_transport_gate.v1",
                   "date": os.getenv("DATE"), "run_id": os.getenv("GITHUB_RUN_ID"),
                   "run_attempt": os.getenv("GITHUB_RUN_ATTEMPT"),
                   "observed_at_utc": now().isoformat(), "action_authority": False}
        try:
            receipt["run_start_manifest"] = run_start_manifest.binding(os.getenv("DATE"), repo=ROOT)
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
        # Each job re-reads the exact dated bytes from the same checkout.
        if a.output:
            a.output.mkdir(parents=True, exist_ok=False)
        start = {"date": day, "run_id": os.getenv("GITHUB_RUN_ID"), "attempt": os.getenv("GITHUB_RUN_ATTEMPT"),
                 "code_sha": os.getenv("GITHUB_SHA"), "observed_at_utc": now().isoformat()}
        try:
            start["run_start_manifest"] = run_start_manifest.binding(day, repo=ROOT, output=a.output)
        except (OSError, ValueError) as exc:
            start["error"] = str(exc)
            raise
        finally:
            if a.output:
                write(a.output / "receipt.json", start)
        with open(os.environ["GITHUB_OUTPUT"], "a") as f:
            schema_validated = start["run_start_manifest"]["schema_validated"] is True
            f.write("manifest_schema_validated=" + str(schema_validated).lower() + "\n")
            f.write("manifest_mode=" + os.getenv("RUN_MANIFEST_MODE", "local_diagnostic") + "\n")
            f.write("manifest_sha256=" + os.getenv("RUN_MANIFEST_SHA256", "") + "\n")
            f.write("date=" + day + "\nattempt=" + os.environ["GITHUB_RUN_ATTEMPT"] + "\n")
        return 0
    if a.command == "finalize":
        # Finalization may occur after midnight; validation belongs to the
        # original acquisition clock, not a new forecast.
        return finalize(a.date, a.inputs.resolve(), a.output.resolve())
    if a.command == "acquire":
        return stage(a.output, a.date, "raw-" + a.kind, lambda out: acquire(a.kind, a.date, out))
    if a.command == "shared":
        return stage(a.output, a.date, a.league, lambda out: shared(
            a.league, a.date, a.inputs.resolve(), out,
            a.operational_inputs.resolve() if a.operational_inputs else None))
    if a.command == "cbb":
        return stage(a.output, a.date, "cbb", lambda out: cbb(a.date, a.checkout.resolve(), out))
    if a.command == "nfl-recovery":
        return stage(a.output, a.date, "nfl", lambda out: nfl_recovery(a.date, a.inputs.resolve(), out, a.checkout.resolve()))
    return stage(a.output, a.date, "nfl", lambda out: nfl(a.date, a.inputs.resolve(), out))


if __name__ == "__main__":
    raise SystemExit(main())
