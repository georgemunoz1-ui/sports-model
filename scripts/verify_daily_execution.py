"""Read-only daily execution evidence audit. Never grants action authority."""
from __future__ import annotations

import argparse
import datetime as dt
import hashlib
import io
import json
import re
import sys
from collections import Counter
from pathlib import Path
from urllib.parse import parse_qs, urlparse
import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from scripts.daily_card_workflow import PACIFIC, ROUTES, SCHEDULE_BASE, instant
from scripts.nhl_history_applicability import receipt as source_receipt
from models.common import discrete_research as discrete
from pipelines.cards.forecast_review import cbb_products
from pipelines.cards import semantic_identity as stochastic
from models.current import baseline
from models.current.linear import predict

PROVIDER_LEAGUES = {"nba": "46", "nhl": "90"}

LEAGUES = ("cfb", "cbb", "nba", "nhl", "nfl", "mlb", "wnba", "mls")
PRODUCTS = ("winner", "margin", "total")
EMPTY = {"NO_SCHEDULED_EVENTS_IN_RECONCILED_SCOPE", "NO_SCHEDULED_EVENTS_IN_FBS_SOURCE_SCOPE",
         "NO_SCHEDULED_EVENTS_IN_CAPTURED_PROVIDER_SCOPE"}
SHA = re.compile(r"[0-9a-f]{64}")
DRAWS = 100000


def read(path):
    return json.loads(path.read_text(encoding="utf-8"))


def sha(path):
    h = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


def verify_manifest(root, name="manifest.json"):
    if not root.is_dir() or root.is_symlink() or any(p.is_symlink() for p in root.rglob("*")):
        raise ValueError("MISSING_DIRECTORY_OR_SYMLINK")
    expected = read(root / name)
    actual = {str(p.relative_to(root)): sha(p) for p in root.rglob("*")
              if p.is_file() and p != root / name}
    if not isinstance(expected, dict) or not expected or expected != actual:
        raise ValueError("MANIFEST_BYTES_OR_CENSUS_MISMATCH")
    return sha(root / name)


def identifiers(values):
    if not isinstance(values, list) or any(not isinstance(v, str) or not v for v in values):
        raise ValueError("INVALID_EVENT_IDS")
    if len(values) != len(set(values)):
        raise ValueError("DUPLICATE_EVENT_IDS")
    return set(values)


def probability(value):
    return type(value) in (int, float) and 0 <= value <= 1


def retained_review_laws(stage, aggregate, league, card_path, card, verified):
    """Read actual native research PMFs. This audit never confers typed product admission."""
    local = (stage if league in {"nfl", "cbb"} else card_path.parent) / "forecast_review.json"
    published = aggregate / "native" / league / "forecast_review.json"
    found, errors = {}, []
    if not local.is_file() or not published.is_file():
        return found, ["RETAINED_REVIEW_UNAVAILABLE"]
    try:
        if sha(local) != sha(published):
            raise ValueError("REVIEW_ARCHIVE_MISMATCH")
        review = read(local)
        if (review.get("schema") != "sports.cross_league_forecast_review.v1"
                or review.get("league") != league or review.get("phase") != "pregame"
                or review.get("research_only") is not True or review.get("action_authority") is not False
                or review.get("prospective_grade_eligible") is not False
                or review.get("parent_card_sha256") != discrete.digest(card)):
            raise ValueError("REVIEW_PARENT_OR_SCOPE_MISMATCH")
        finished = instant(review["created_at_utc"])
        if finished < instant(card["generated_at_utc"]):
            raise ValueError("REVIEW_BEFORE_PARENT")
        parents = {r["event_id"]: r for r in card["forecasts"]}
        if identifiers([r["event_id"] for r in review["rows"]]) != set(parents):
            raise ValueError("REVIEW_EVENT_CENSUS_MISMATCH")
    except (KeyError, ValueError, TypeError, OSError) as exc:
        return found, ["RETAINED_REVIEW_INVALID:" + str(exc)]

    for row in review["rows"]:
        event = row["event_id"]
        if event not in verified:
            continue
        parent = parents[event]
        if (not parent.get("model_id") or not parent.get("start_time_utc")
                or row.get("parent_row_sha256") != discrete.digest(parent)
                or any(row.get(k) != parent.get(v) for k, v in (
                    ("home", "home_team"), ("away", "away_team"), ("model_id", "model_id"),
                    ("start", "start_time_utc"), ("status", "forecast_status")))
                or row.get("status") != "FORECAST_GENERATED" or row.get("timing") != "PRE_START"
                or finished >= instant(parent["start_time_utc"])):
            errors.append("RETAINED_REVIEW_ROW_BINDING:" + event)
            continue
        laws = row.get("products")
        if not isinstance(laws, dict):
            errors.append("RETAINED_REVIEW_PRODUCTS_INVALID:" + event)
            continue
        for product in ("margin", "total"):
            if product not in laws:
                continue
            try:
                law = laws[product]
                if (law["product"] != product or law["league"] != league
                        or league == "mlb" or (league == "nfl" and product != "margin")):
                    raise ValueError("LAW_SCOPE")
                if league == "cbb":
                    if cbb_products(parent)[product] != law:
                        raise ValueError("CBB_PARENT_LAW_MISMATCH")
                else:
                    discrete.validate(law)
                    if (law["provenance"]["event_id"] != event
                            or instant(law["provenance"]["cutoff"]) != instant(card["as_of_utc"])):
                        raise ValueError("LAW_EVENT_OR_CUTOFF")
                found.setdefault(event, {})[product] = law["distribution_sha256"]
            except (KeyError, ValueError, TypeError, OverflowError) as exc:
                errors.append("RETAINED_LAW_INVALID:" + event + ":" + product + ":" + str(exc))
    return found, errors


def replay_binary_winner(card_dir, card, league, row, package, package_sha):
    """Replay a semantic-v2 selected winner from its frozen fitted head and event features."""
    event = row["event_id"]
    if league not in PROVIDER_LEAGUES or row.get("model_id") != baseline.IDS[league]:
        raise ValueError("WINNER_PROCEDURE_UNSUPPORTED")
    if not re.fullmatch(league.upper() + r":[0-9]+", event):
        raise ValueError("WINNER_EVENT_ID")
    if not instant(card["as_of_utc"]) <= instant(card["generated_at_utc"]) < instant(row["start_time_utc"]):
        raise ValueError("WINNER_CUTOFF")
    sim = row["simulation"]
    folder = card_dir / "draws" / (event.replace(":", "_") + ".semantic-v2")
    if folder.name != Path(sim["draw_directory"]).name or not folder.resolve().is_relative_to(card_dir.resolve()):
        raise ValueError("WINNER_DRAW_DIRECTORY")
    manifest_sha = verify_manifest(folder)
    inputs = read(folder / "numeric_inputs.json")
    identity = stochastic.validate_numeric_parent(row, league=league, cutoff=card["as_of_utc"])
    events = [e for e in package["events"] if e["event_id"] == event]
    if (package["league"] != league or package["model_id"] != row["model_id"] or len(events) != 1
            or any(events[0].get(k) != row.get(k) for k in ("home_team", "away_team", "start_time_utc"))
            or package["action_authority"] is not False or row["diagnostics"]["package_sha256"] != package_sha
            or package["model_sha256"] != row["model_state_config_hash"]):
        raise ValueError("WINNER_PACKAGE_EVENT_BINDING")
    snapshot = baseline.feature(package["team_state"], events[0], package["prior"])
    features, fitted, engine = stochastic._current_material(league, events[0], {"package": package},
        {"model_id": row["model_id"], "model_input_snapshot": snapshot})
    if (inputs != {"numerical_identity": identity, "features": features, "fitted_state": fitted}
            or fitted["winner"]["kind"] != "logistic" or features != row["model_input_snapshot"]):
        raise ValueError("WINNER_FITTED_INPUTS_MISMATCH")
    provenance = read(folder / "identity_provenance.json")
    if (provenance != row["diagnostics"]["identity_provenance"]
            or provenance["legacy_package_sha256"] != stochastic.digest(package)):
        raise ValueError("WINNER_PROVENANCE")
    archived = provenance["identity_components"]
    procedures = stochastic._components(league, row["model_id"], features, feature_configuration={"prior": package["prior"]})
    n = identity["draw_count"]
    regenerated = stochastic._identity(league, row, card["as_of_utc"], row["model_id"], features,
                                       fitted, n, engine, procedures)
    if procedures != archived or regenerated != identity:
        raise ValueError("WINNER_NUMERICAL_IDENTITY_OR_RUNTIME")

    home_p = predict(fitted["winner"], list(features.values()))
    home = home_p >= .5
    if (home_p != row["diagnostics"]["home_win"] or row["model_winner"] != row["home_team" if home else "away_team"]
            or row["model_p"] != (home_p if home else 1 - home_p)):
        raise ValueError("WINNER_FITTED_PROBABILITY_OR_SIDE")
    draws, summary = stochastic.bernoulli_simulation(home_p, identity["identity_sha256"], n)
    rate = summary["home_win_probability"]
    if (summary != sim["binary"] or sim["draw_sha256"].get("winner_draws") != summary["sha256"]
            or row["sim_p"] != (rate if home else 1 - rate)):
        raise ValueError("WINNER_SAMPLER_RECEIPT")
    expected = io.BytesIO()
    np.save(expected, draws, allow_pickle=False)
    path = folder / "winner_draws.npy"
    if path.stat().st_size != expected.tell() or path.read_bytes() != expected.getvalue():
        raise ValueError("WINNER_ARRAY_BYTES")
    return {"model_id": row["model_id"], "package_sha256": package_sha, "count": n, "home_wins": int(draws.sum()),
            "home_probability": home_p, "seed": summary["seed"], "numpy_version": np.__version__,
            "identity_sha256": identity["identity_sha256"], "draw_sha256": summary["sha256"],
            "npy_bytes": expected.tell(), "npy_sha256": sha(path), "draw_manifest_sha256": manifest_sha}


def operational_bundle(root, report, day, run_id, attempt, source_sha):
    label = "raw-operational"
    stage = root / f"evidence-{label}-{day}-{run_id}-{attempt}"
    stage_sha = verify_manifest(stage, "stage_manifest.json")
    if report.get("stage_results", {}).get(label, {}).get("stage_manifest_sha256") != stage_sha:
        raise ValueError("OPERATIONAL_AGGREGATE_STAGE_BINDING")
    rec = read(stage / "stage_receipt.json")
    expected = {"schema": "sports.daily_card_stage.v1", "stage": label, "date": day,
                "run_id": run_id, "run_attempt": attempt, "code_sha": source_sha,
                "status": "ACQUIRED", "bundle": f"{day}/operational", "qualification": "NO_PICK"}
    if (any(rec.get(k) != v for k, v in expected.items())
            or rec.get("action_authority") is not False or rec.get("official_units") != 0):
        raise ValueError("OPERATIONAL_STAGE_IDENTITY")
    bundle = stage / day / "operational"
    manifest_sha = verify_manifest(bundle)
    if manifest_sha != rec.get("bundle_manifest_sha256"):
        raise ValueError("OPERATIONAL_BUNDLE_HASH")
    started, finished = instant(rec["started_at_utc"]), instant(rec["finished_at_utc"])
    if started > finished or started.astimezone(PACIFIC).date().isoformat() != day:
        raise ValueError("OPERATIONAL_STAGE_CLOCK")
    return bundle, {"stage_manifest_sha256": stage_sha, "bundle_manifest_sha256": manifest_sha,
                    "started_at_utc": started.isoformat(), "finished_at_utc": finished.isoformat()}


def provider_census(bundle, league, day, cutoff, rows):
    """Independent board comparison within one captured provider's unfiltered slate."""
    observed = read(bundle / "report.json")
    if (observed.get("date") != day or observed.get("timezone") != PACIFIC.key
            or observed.get("action_authority") is not False or not isinstance(observed.get("sources"), list)):
        raise ValueError("OPERATIONAL_REPORT_SCOPE")
    date = dt.date.fromisoformat(day)
    if cutoff.astimezone(PACIFIC).date() != date:
        raise ValueError("LEAGUE_STAGE_DATE_MISMATCH")
    dates = {(date + dt.timedelta(days=d)).strftime("%Y%m%d") for d in (-1, 0, 1)}
    endpoint = SCHEDULE_BASE + ROUTES[league] + "/scoreboard"
    requests, fixtures = {}, {}
    for row in observed["sources"]:
        if row.get("league") != league or row.get("kind") != "schedule":
            continue
        url = urlparse(row["url"])
        params = parse_qs(url.query, keep_blank_values=True)
        stamps = params.get("dates", [])
        if dates.isdisjoint(stamps):
            continue
        if (len(stamps) != 1 or stamps[0] in requests or params != {"dates": stamps, "limit": ["1000"]}
                or url._replace(query="").geturl() != endpoint):
            raise ValueError("SCHEDULE_REQUEST_IDENTITY")
        data = source_receipt(bundle, row, cutoff)
        if (not isinstance(data, dict) or not isinstance(data.get("events"), list)
                or len(data["events"]) >= 1000
                or [(x.get("slug"), x.get("id")) for x in data.get("leagues", [])] != [(league, PROVIDER_LEAGUES[league])]):
            raise ValueError("SCHEDULE_PAYLOAD_SCOPE")
        requests[stamps[0]] = {"sha256": row["raw_sha256"], "requested_at_utc": row["requested_at_utc"],
                               "retrieved_at_utc": row["retrieved_at_utc"]}
        page_ids = set()
        for event in data["events"]:
            raw_id = event["id"]
            if not isinstance(raw_id, str) or not raw_id.isdecimal() or raw_id in page_ids:
                raise ValueError("INVALID_OR_DUPLICATE_PROVIDER_EVENT")
            page_ids.add(raw_id)
            sides = event["competitions"][0]["competitors"]
            teams = {side["homeAway"]: side["team"]["displayName"] for side in sides}
            if (len(sides) != 2 or set(teams) != {"home", "away"}
                    or any(not isinstance(v, str) or not v.strip() for v in teams.values())
                    or teams["home"] == teams["away"]):
                raise ValueError("PROVIDER_TEAM_IDENTITY")
            eid = f"{league.upper()}:{raw_id}"
            key = (instant(event["date"]), teams["home"], teams["away"])
            if eid in fixtures and fixtures[eid] != key:
                raise ValueError("CONFLICTING_PROVIDER_FIXTURE:" + eid)
            fixtures[eid] = key
    if requests.keys() != dates:
        raise ValueError("ADJACENT_SCHEDULE_CAPTURE_INCOMPLETE")
    target = {eid: data for eid, data in fixtures.items() if data[0].astimezone(PACIFIC).date() == date}
    board = {row["event_id"]: row for row in rows}
    conflicts = [eid for eid in target.keys() & board.keys() if target[eid] !=
                 (instant(board[eid]["start_utc"]), board[eid]["home"], board[eid]["away"])]
    missing, extra = sorted(target.keys() - board.keys()), sorted(board.keys() - target.keys())
    return {"scope": "CAPTURED_ESPN_PROVIDER_ONLY", "cutoff_utc": cutoff.isoformat(),
            "status": "MISMATCH" if missing or extra or conflicts else "MATCHED",
            "requests": requests, "provider_event_ids": sorted(target),
            "missing_from_board": missing, "absent_from_provider": extra, "identity_conflicts": sorted(conflicts)}


def audit(root, run_id, attempt, source_sha, conclusion):
    """Reconcile the actual producer attempt, not the scheduler's success flag.

    A successful byte/coverage audit is not prospective registration, predictive
    calibration or release qualification. The existing producer does not supply
    independent all-league census or durable external archive readback yet.
    """
    root = Path(root)
    result = {"schema": "sports.daily_execution_audit.v1", "run_id": run_id,
              "run_attempt": attempt, "source_sha": source_sha,
              "producer_conclusion": conclusion, "action_authority": False,
              "official_units": 0, "qualification": "NO_PICK", "leagues": {},
              "blockers": [], "completion_allowed": False,
              "status": "PARTIAL_OR_BLOCKED"}
    issues = result["blockers"]
    suffix = "-" + run_id + "-" + attempt
    if not run_id.isdigit() or not attempt.isdigit() or not re.fullmatch(r"[0-9a-f]{40}", source_sha):
        issues.append("INVALID_PRODUCER_IDENTITY")
        return result
    matches = [p for p in root.glob("daily-card-*" + suffix)
               if re.fullmatch(r"daily-card-\d{4}-\d{2}-\d{2}" + re.escape(suffix), p.name)]
    if len(matches) != 1:
        issues.append("MISSING_OR_AMBIGUOUS_AGGREGATE")
        return result
    aggregate = matches[0]
    day = aggregate.name[len("daily-card-"):-len(suffix)]
    result["date"] = day
    try:
        result["aggregate_manifest_sha256"] = verify_manifest(aggregate)
        report, board = read(aggregate / "report.json"), read(aggregate / "board.json")
        if (report.get("date") != day or report.get("action_authority") is not False
                or report.get("official_units") != 0 or report.get("qualification") != "NO_PICK"
                or not isinstance(board, list) or report.get("board_rows") != len(board)):
            raise ValueError("AGGREGATE_IDENTITY_OR_COUNT")
        if any(not isinstance(r, dict) or r.get("league") not in LEAGUES
               or not isinstance(r.get("event_id"), str) or not r["event_id"]
               or r.get("qualification") != "NO_PICK" for r in board):
            raise ValueError("BOARD_ROW_IDENTITY")
        keys = [(r["league"], r["event_id"]) for r in board]
        if len(keys) != len(set(keys)):
            raise ValueError("DUPLICATE_NATIVE_BOARD_EVENT")
    except (OSError, ValueError, TypeError, KeyError) as exc:
        issues.append("AGGREGATE_INVALID:" + str(exc))
        return result
    if conclusion != "success":
        issues.append("PRODUCER_NOT_SUCCESS")
    if report.get("failed_jobs") or report.get("failed_stages"):
        issues.append("PRODUCER_REPORTED_FAILURES")
    if report.get("status") == "PARTIAL_OR_BLOCKED":
        issues.append("PRODUCER_PARTIAL")
    # A producer flag or a re-read of its own provider cannot certify all leagues.
    issues.append("INDEPENDENT_FULL_SLATE_CENSUS_UNAVAILABLE")
    if report.get("durable_archive_verified") is not True:
        issues.append("DURABLE_ARCHIVE_UNVERIFIED")
    try:
        bundle, result["operational_source"] = operational_bundle(root, report, day, run_id, attempt, source_sha)
    except (OSError, ValueError, TypeError, KeyError, AttributeError) as exc:
        bundle = None
        result["operational_source"] = {"status": "UNVERIFIED", "reason": str(exc)}
    for league in LEAGUES:
        entry = {"expected_native_scope": None, "verified_events": 0,
                 "numeric_products": dict.fromkeys(PRODUCTS, 0), "blockers": []}
        result["leagues"][league] = entry
        if league in PROVIDER_LEAGUES:
            entry["provider_schedule_census"] = {"status": "UNVERIFIED", "reason": "STAGE_NOT_VERIFIED"}
        errors = entry["blockers"]
        rows = [r for r in board if r["league"] == league]
        stage = root / ("evidence-" + league + "-" + day + suffix)
        try:
            entry["stage_manifest_sha256"] = verify_manifest(stage, "stage_manifest.json")
            receipt = read(stage / "stage_receipt.json")
            if (receipt.get("schema") != "sports.daily_card_stage.v1"
                    or receipt.get("stage") != league or receipt.get("date") != day
                    or str(receipt.get("run_id")) != run_id or str(receipt.get("run_attempt")) != attempt
                    or receipt.get("code_sha") != source_sha or receipt.get("action_authority") is not False
                    or receipt.get("official_units") != 0 or receipt.get("qualification") != "NO_PICK"):
                raise ValueError("STAGE_IDENTITY_OR_AUTHORITY")
            published = report.get("stage_results", {}).get(league, {})
            if published.get("stage_manifest_sha256") != entry["stage_manifest_sha256"]:
                raise ValueError("AGGREGATE_STAGE_BINDING")
            entry["producer_status"] = receipt.get("status")
            if league in PROVIDER_LEAGUES:
                try:
                    if bundle is None:
                        raise ValueError(result["operational_source"]["reason"])
                    cutoff = instant(receipt["started_at_utc"])
                    if instant(result["operational_source"]["finished_at_utc"]) > cutoff:
                        raise ValueError("OPERATIONAL_ACQUISITION_AFTER_LEAGUE_START")
                    census = provider_census(bundle, league, day, cutoff, rows)
                    # The schedule was observed by this raw stage, before the league started.
                    source_started = instant(result["operational_source"]["started_at_utc"])
                    source_finished = instant(result["operational_source"]["finished_at_utc"])
                    if any(not source_started <= instant(r["requested_at_utc"]) <= instant(r["retrieved_at_utc"]) <= source_finished
                           for r in census["requests"].values()):
                        raise ValueError("SCHEDULE_CAPTURE_OUTSIDE_OPERATIONAL_STAGE")
                    entry["provider_schedule_census"] = census
                    if census["status"] == "MISMATCH":
                        errors.append("PROVIDER_SCHEDULE_MISMATCH")
                except (OSError, ValueError, TypeError, KeyError, AttributeError, IndexError) as exc:
                    entry["provider_schedule_census"] = {"status": "UNVERIFIED", "reason": str(exc)}
                    errors.append("PROVIDER_SCHEDULE_UNVERIFIED")
            n = receipt.get("native_scheduled")
            entry["expected_native_scope"] = n
            if receipt.get("status") in EMPTY:
                if rows or n not in (0, None) or receipt.get("native_forecast_count") not in (0, None):
                    raise ValueError("FALSE_EMPTY_SCOPE")
                # Provider-scope emptiness is not an independent all-slate census.
                errors.append("EMPTY_SCOPE_INDEPENDENT_CENSUS_REQUIRED")
                continue
            if type(n) is not int or n < 1:
                raise ValueError("NATIVE_SCOPE_COUNT_REQUIRED")
            verified = identifiers(receipt.get("verified_event_ids"))
            entry["verified_events"] = len(verified)
            if len(rows) != n:
                errors.append("NATIVE_BOARD_SCOPE_COUNT_MISMATCH")
            seen = {r["event_id"] for r in rows if r.get("verified_pregame") is True}
            if seen != verified:
                errors.append("VERIFIED_EVENT_CENSUS_MISMATCH")
            if len(verified) != n or receipt.get("status") != "VERIFIED_NATIVE_OUTPUT":
                errors.append("NATIVE_SCOPE_PARTIAL")
            if receipt.get("late_event_ids") or receipt.get("missing_pregame_ids") or receipt.get("native_incidents"):
                errors.append("NATIVE_EXECUTION_INCIDENTS")
            relative = receipt.get("card")
            if not isinstance(relative, str):
                raise ValueError("NATIVE_CARD_REQUIRED")
            card_path = stage / relative
            if not card_path.resolve().is_relative_to(stage.resolve()) or not card_path.is_file():
                raise ValueError("NATIVE_CARD_PATH")
            card_sha = sha(card_path)
            if card_sha != receipt.get("card_sha256"):
                raise ValueError("NATIVE_CARD_HASH")
            published_card = aggregate / "native" / league / card_path.name
            if not published_card.is_file() or sha(published_card) != card_sha:
                raise ValueError("PUBLISHED_NATIVE_CARD_HASH")
            card = read(card_path)
            native = [r for r in card["forecasts"] if r.get("forecast_status") == "FORECAST_GENERATED"]
            native_ids = identifiers([r["event_id"] for r in native])
            if len(native_ids) != receipt.get("native_forecast_count") or not verified <= native_ids:
                raise ValueError("NATIVE_FORECAST_CENSUS")
            count_field = "retained_paired_draws_verified" if league == "cbb" else "retained_winner_draws_verified"
            if receipt.get(count_field) != DRAWS * len(native_ids):
                errors.append("PRODUCER_DRAW_COUNT_NOT_RECONCILED")
            entry["producer_attested_draws"] = receipt.get(count_field)
            # Producer-attested draws are not an independently rerun simulation.
            entry["independent_replay"] = "NOT_PERFORMED_BY_THIS_AUDIT"
            if league in PROVIDER_LEAGUES and verified:
                replayed = {}
                entry["winner_draw_replay"] = replayed
                entry["unreplayed_products"] = ["margin", "total"]
                eligible_rows = {r["event_id"]: r for r in rows if r.get("verified_pregame") is True}
                package_path = stage / "packages" / league / "package.json"
                package = None
                try:
                    package_sha = sha(package_path)
                    if package_sha != receipt.get("package_sha256"):
                        raise ValueError("WINNER_PACKAGE_HASH")
                    package = read(package_path)
                except (ValueError, OSError) as exc:
                    errors.append("WINNER_REPLAY_PACKAGE_UNVERIFIED:" + str(exc))
                for parent in native:
                    eid = parent["event_id"]
                    if package is None or eid not in verified or eid not in eligible_rows:
                        continue
                    try:
                        projected = eligible_rows[eid]
                        for key, native_key in (("model_id", "model_id"), ("home", "home_team"),
                                                ("away", "away_team"), ("start_utc", "start_time_utc"),
                                                ("winner", "model_winner"), ("winner_probability", "model_p"),
                                                ("simulated_winner_probability", "sim_p")):
                            if projected.get(key) != parent.get(native_key):
                                raise ValueError("WINNER_BOARD_BINDING")
                        replayed[eid] = replay_binary_winner(card_path.parent, card, league, parent, package, package_sha)
                    except (KeyError, IndexError, TypeError, ValueError, OSError, AttributeError, ArithmeticError) as exc:
                        errors.append(f"WINNER_REPLAY_UNVERIFIED:{eid}:{exc}")
                entry["independent_replay"] = "REPLAYED_RECORDED_WINNER_EVENTS_ONLY" if replayed else "NO_MATCHED_WINNER_REPLAYS"
            laws, law_errors = retained_review_laws(stage, aggregate, league, card_path, card, verified)
            errors.extend(law_errors)
            entry["retained_research_laws"] = laws
            entry["typed_product_admission"] = "NOT_ASSESSED_BY_THIS_AUDIT"
            for row in rows:
                if row["event_id"] not in verified or row.get("verified_pregame") is not True:
                    continue
                if probability(row.get("winner_probability")) and row.get("winner"):
                    entry["numeric_products"]["winner"] += 1
                for product in ("margin", "total"):
                    if product in laws.get(row["event_id"], {}):
                        entry["numeric_products"][product] += 1
            for product, count in entry["numeric_products"].items():
                if count != n:
                    errors.append("PRODUCT_COVERAGE_" + product.upper())
        except (OSError, ValueError, TypeError, KeyError) as exc:
            errors.append("STAGE_UNVERIFIED:" + str(exc))
        finally:
            issues.extend(league + ":" + error for error in errors)
    # Registration is its own product. A nonzero count or a successful writer
    # flag is not full reconciliation. Do not use it to grant forecast credit.
    registration = root / ("registration-" + day + suffix)
    try:
        result["registration_manifest_sha256"] = verify_manifest(registration)
        persistence = read(registration / "persistence.json")
        writer = read(registration / "writer" / "report.json")
        ids = []
        for row in writer.get("leagues", {}).values():
            if row.get("status") in {"REGISTERED", "ALREADY_REGISTERED"}:
                ids.extend(row.get("added", []))
                ids.extend(row.get("existing", []))
        if len(ids) != len(identifiers(ids)):
            raise ValueError("REGISTRATION_DUPLICATES")
        result["writer_registration_ids"] = len(ids)
        if (persistence.get("remote_registration_verified") is not True
                or persistence.get("registered_event_models") != len(ids)):
            issues.append("REGISTRATION_READBACK_UNVERIFIED")
        # Current persistence format does not bind every expected event-model
        # identity to an independently fetched remote receipt.
        issues.append("REGISTRATION_IDENTITY_RECONCILIATION_REQUIRED")
    except (OSError, ValueError, TypeError, KeyError) as exc:
        issues.append("REGISTRATION_UNVERIFIED:" + str(exc))
    result["numeric_products"] = {p: sum(e["numeric_products"][p] for e in result["leagues"].values())
                                  for p in PRODUCTS}
    result["blockers"] = sorted(set(issues))
    # This increment is intentionally fail-closed. A future reviewed census,
    # replay and remote archive/registration adapter must establish the missing
    # admission evidence before a COMPLETE status becomes possible.
    result["blockers"].append("FULL_COMPLETION_ADMISSION_ADAPTER_NOT_IMPLEMENTED")
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--inputs", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--run-id", required=True)
    parser.add_argument("--attempt", required=True)
    parser.add_argument("--source-sha", required=True)
    parser.add_argument("--conclusion", required=True)
    args = parser.parse_args()
    result = audit(args.inputs, args.run_id, args.attempt, args.source_sha, args.conclusion)
    args.output.parent.mkdir(parents=True, exist_ok=True)
    with args.output.open("x", encoding="utf-8") as f:
        json.dump(result, f, indent=2, allow_nan=False)
        f.write("\n")
    print(json.dumps(result))
    return 0 if result["completion_allowed"] else 2


if __name__ == "__main__":
    raise SystemExit(main())
