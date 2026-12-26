"""Pre-print controls for the native daily and manual research cards."""
import hashlib
import json
import math
from datetime import datetime, timedelta
from pathlib import Path

from scripts import training_boundary as boundary
from models.common.discrete_research import digest

ROOT = Path(__file__).resolve().parents[1]
# Repository current snapshot TTL; earlier information-release dates are retained separately.
CAPTURE_TTL = timedelta(hours=6)
# NFL personnel freshness in models/nfl/contextual/capabilities.py.
NFL_EDITION_TTL = timedelta(hours=24)
COMBINED = "nfl.integrated_context.combined.v1.research"
DESIGNATION_TOTAL = COMBINED + ".official_designations.total.v1"
QB_DIRECT = "nfl.integrated_context.qb.v1.research"
TOTAL_LOCATION_REVIEW_POINTS = 5.0


class AdmissionError(ValueError):
    def __init__(self, message, findings=None):
        self.findings = findings or []
        reasons = [f"{f.get('event_id') or f.get('stage', '')} {f['gate']}: {f['reason']}"
                   for f in self.findings]
        super().__init__(message + (" | " + " | ".join(reasons) if reasons else ""))


def capture(checks, gate, event, function, *args, **kwargs):
    """Execute independent checks even when an earlier one fails on the same row."""
    result = {"gate": gate, "event_id": event, "status": "PASS"}
    try:
        value = function(*args, **kwargs)
    except (ValueError, KeyError, OSError, TypeError, AttributeError, IndexError) as exc:
        result.update(status="FAIL", reason=str(exc))
        value = None
    checks.append(result)
    return value


def require(ok, reason):
    if not ok:
        raise AdmissionError(reason)


def stamp(value):
    t = datetime.fromisoformat(value.replace("Z", "+00:00"))
    require(t.utcoffset() is not None, "AVAILABILITY_CLOCK_NO_ZONE")
    return t


def require_fresh_nfl_edition(edition, cutoff, kickoff):
    published, as_of, start = (stamp(clock) for clock in (edition, cutoff, kickoff))
    require(published <= as_of < start, "NFL_REPORT_EDITION_OR_CUTOFF_CLOCK")
    require(start - published <= NFL_EDITION_TTL, "NFL_REPORT_EDITION_STALE")


def bound_file(root, entry):
    relative = Path(entry["path"])
    path = (root / relative).resolve()
    require(not relative.is_absolute() and path.is_relative_to(root.resolve()), "SOURCE_PATH")
    boundary.forward_record(entry)
    boundary.forward_path(root / relative)
    raw = path.read_bytes()
    boundary.check_bytes(raw)
    require(hashlib.sha256(raw).hexdigest() == entry["sha256"], "SOURCE_DIGEST")
    return raw


def verify_observations(row, trace, root):
    """Read the producer's two normalized team reports and their underlying source bytes."""
    key = row["event_id"]
    require(trace["event_id"] == key and trace["model_id"] == row["model_id"], "AVAILABILITY_PARENT")
    start, cutoff = stamp(row["start_time_utc"]), stamp(trace["cutoff_utc"])
    require(row["away_team"] != row["home_team"], "REPORT_TEAM_IDENTITY")
    require(cutoff < start, "AVAILABILITY_CUTOFF")
    reports = {}
    for item in trace["teams"]:
        team = item["team"]
        require(team in {row["away_team"], row["home_team"]} and team not in reports, "REPORT_TEAM")
        require(item["event_id"] == key and stamp(item["start_utc"]) == start, "REPORT_FIXTURE")
        published, captured = stamp(item["issued_utc"]), stamp(item["captured_utc"])
        require(published <= captured <= cutoff and cutoff - captured <= CAPTURE_TTL, "REPORT_STALE_OR_FUTURE")
        require(item["complete"] is True and item["source_url"].startswith("https://"), "REPORT_INCOMPLETE")
        raw = bound_file(root, item["source"])
        receipt = json.loads(bound_file(root, item["receipt"]))
        require(receipt["status"] == 200 and receipt["url"] == item["source_url"]
                and receipt["sha256"] == item["source"]["sha256"]
                and stamp(receipt["start_utc"]) <= captured == stamp(receipt["fetched_utc"]),
                "REPORT_CAPTURE_RECEIPT")
        require(bool(raw), "REPORT_EMPTY_SOURCE")
        packet = json.loads(bound_file(root, item["normalized"]))
        require(packet["event_id"] == key and packet["team"] == team
                and packet["raw_sha256"] == item["source"]["sha256"]
                and packet["source_url"] == item["source_url"]
                and stamp(packet["issued_utc"]) == published
                and packet["start_utc"] == item["start_utc"], "REPORT_NORMALIZATION_BINDING")
        require(isinstance(packet["players"], list) and (packet["players"] or packet.get("affirmative_no_designations") is True),
                "REPORT_ABSENT_AS_EMPTY")
        reports[team] = (item, packet, raw)
    require(set(reports) == {row["away_team"], row["home_team"]}, "BOTH_TEAM_REPORTS_REQUIRED")
    return reports


def total_location_check(qb_direct, exact_mean):
    """Cross-arm diagnostic. Only the exact reconstructed total law supplies the contract."""
    require(all(type(x) in (int, float) and math.isfinite(x) for x in (qb_direct, exact_mean)),
            "NFL_NONFINITE_TOTAL_LOCATION")
    delta = exact_mean - qb_direct
    return {"reference_model_id": QB_DIRECT, "qb_direct_points": qb_direct, "law_mean_points": exact_mean,
            "law_minus_qb_points": delta, "review_at_absolute_points": TOTAL_LOCATION_REVIEW_POINTS,
            "status": "REVIEW" if abs(delta) >= TOTAL_LOCATION_REVIEW_POINTS else "WITHIN_THRESHOLD"}


def verify_total_run(row, trace, root, artifact, inputs, values):
    from models.nfl.contextual.margin_distribution import RUNTIME_FILES
    from pipelines.cards import semantic_identity as semantic

    diagnostics = row["diagnostics"]
    native_event = diagnostics["event"]
    require(dict(native_event, season=trace["event"]["season"], week=trace["event"]["week"]) == trace["event"],
            "NFL_NATIVE_EVENT_BINDING")
    hashes = {name: hashlib.sha256((ROOT / "models/nfl/contextual" / name).read_bytes()).hexdigest()
              for name in RUNTIME_FILES}
    require(diagnostics["code_hashes"] == hashes and diagnostics["mode"] == "research_pregame",
            "NFL_NATIVE_RUNTIME_BINDING")
    context = json.loads(bound_file(root, trace["runtime_context"]))
    expected = digest({"event": native_event, "features": inputs, "artifact": artifact, "context": context,
                       "runtime": "nfl.integrated_context.v1", "model_id": COMBINED, "mode": "research_pregame",
                       "code_hashes": hashes})
    require(trace["native_run_id"] == expected, "NFL_NATIVE_RUN_ID")
    if row.get("identity_semantics") == semantic.SEMANTIC:
        numeric = semantic.validate_numeric_parent(row, league="nfl", cutoff=trace["cutoff_utc"])
        arm = artifact["arms"]["combined"]
        model = {"feature_names": arm["feature_names"],
                 "heads": {key: semantic._pick(head, semantic._NFL_HEAD) for key, head in arm["heads"].items()},
                 "engine_code": semantic._code(["models/nfl/contextual/recovered_inference.py", "models/nfl/contextual/model.py"]),
                 "residual_pairs": artifact["final_score_residuals"], "tie_rate": artifact["simulation_v2"]["tie_rate"]}
        config = semantic._components("nfl", COMBINED, values, feature_configuration={"selected_arm": "combined"})
        selected = semantic._identity("nfl", native_event, trace["cutoff_utc"], COMBINED, values, model, 100000,
                                      "NFL_BINARY_AND_COMBINED_JOINT_KERNEL", config)
        require(numeric == selected and selected["identity_sha256"] == diagnostics["identity"], "NFL_NUMERIC_RUN_ID")
    else:
        require(diagnostics["identity"] == expected, "NFL_NATIVE_RUN_ID")


def total_contract_receipt(law, snapshot, probabilities, issued_utc):
    """The research quote, its numerical parent and the exact displayed probabilities."""
    return {
        "procedure_id": DESIGNATION_TOTAL,
        "event_id": law["provenance"]["event_id"],
        "native_run_id": law["provenance"]["native_run_id"], "selected_run_id": law["provenance"]["selected_run_id"],
        "distribution_sha256": law["distribution_sha256"],
        "issued_utc": issued_utc,
        "side": snapshot["side"], "line": snapshot["line"], "settlement": snapshot["settlement"],
        "quote_sha256": digest(snapshot), "probabilities_sha256": digest(probabilities),
    }


def verify_nfl_total(row, review, root, *, cutoff=None, issued_utc=None):
    """Admit only a producer-bound fitted total and reproduced final designation features."""
    trace = row.get("availability_execution")
    require(isinstance(trace, dict), "NFL_TOTAL_MISSING_AVAILABILITY_EXECUTION")
    require(row["model_id"] == COMBINED, "NFL_TOTAL_UNSUPPORTED_PRIMARY_OR_CHILD")
    require(cutoff is not None and stamp(trace["cutoff_utc"]) == stamp(cutoff), "NFL_TOTAL_PARENT_CUTOFF")
    reports = verify_observations(row, trace, root)
    event = trace["event"]
    require((event["event_id"], event["away_team"], event["home_team"], stamp(event["start_time_utc"])) ==
            (row["event_id"], row["away_team"], row["home_team"], stamp(row["start_time_utc"])), "NFL_EVENT_BINDING")
    require(event["event_id"].split("_") == [str(event["season"]), f'{int(event["week"]):02d}', event["away_team"],
                                             event["home_team"]], "NFL_GAME_WEEK_IDENTITY")
    from scripts.nfl_official_status import decode

    by_team = {}
    for team, (item, packet, raw) in reports.items():
        require_fresh_nfl_edition(item["issued_utc"], trace["cutoff_utc"], event["start_time_utc"])
        parsed = decode(raw, team, event, item["source_url"], item["issued_utc"])
        require(parsed == packet["players"], "OFFICIAL_REPORT_REPARSE")
        by_team[team] = parsed
    from models.nfl.contextual.features import availability_features
    from models.nfl.contextual.joint_distribution import kernel, summary
    from models.nfl.contextual.model import load_artifact
    from models.nfl.contextual.recovered_inference import predict

    artifact = load_artifact(ROOT / "data/nfl/contextual_v1/model_packed.json")
    require(trace["fit_sha256"] == digest(artifact) and trace["cutoff_utc"] == row["diagnostics"]["cutoff_utc"],
            "NFL_FIT_OR_CUTOFF")
    features, _ = availability_features(event, by_team, artifact["state"]["roles"])
    inputs = row["model_input_snapshot"]
    require(row["diagnostics"]["selected_arm"] == "combined" and row["diagnostics"]["model_id"] == COMBINED
            and row["model_state_config_hash"] == row["diagnostics"]["model_artifact_sha256"] == digest(artifact)
            and row["input_snapshot_hash"] == digest(inputs) and inputs == row["diagnostics"]["features"],
            "NFL_SELECTED_INPUT_OR_FIT_BINDING")
    # The 12 frozen designation-only parents uniformly used the missing-weather baseline.
    # The weather+designations scenario has its own inputs and cannot mint this procedure.
    require(inputs["temperature_f"] is None and inputs["wind_mph"] is None and inputs["weather_missing"] == 1,
            "NFL_TOTAL_DESIGNATION_ONLY_WEATHER_SCOPE")
    require(features["report_missing_count"] == 0 and all(inputs.get(k) == v for k, v in features.items()),
            "NFL_AVAILABILITY_NOT_CONSUMED")
    arm = artifact["arms"]["combined"]
    require(arm["model_id"] == COMBINED and set(features) <= set(arm["feature_names"]), "NFL_TOTAL_FEATURE_SET")
    values = {k: inputs[k] for k in arm["feature_names"]}
    replay = predict(arm, values)
    require(replay == row["diagnostics"]["arms"]["combined"] and trace["feature_vector_sha256"] == digest(values)
            and replay["prediction"] == row["diagnostics"]["prediction"], "NFL_TOTAL_NUMERICAL_REPLAY")
    # The native adapter displays the joint weighted mean, not the Ridge center.
    pred = replay["prediction"]
    support, weights = kernel(pred["home_margin"], pred["total_points"], pred["home_win"],
                              artifact["final_score_residuals"], artifact["simulation_v2"]["tie_rate"])
    joint = summary(support, weights)
    require(joint == row["diagnostics"]["joint_distribution"]
            and row["projected_total"] == joint["mean_total"]
            and row["projected_home_points"] == joint["mean_home_score"]
            and row["projected_away_points"] == joint["mean_away_score"], "NFL_TOTAL_DISPLAY_BINDING")
    from models.common import discrete_research as D
    from models.nfl.contextual.margin_distribution import _regular_season

    _regular_season(event)
    require(trace.get("total_procedure_id") == DESIGNATION_TOTAL, "NFL_SELECTED_TOTAL_PROCEDURE")
    verify_total_run(row, trace, root, artifact, inputs, values)
    qb = artifact["arms"]["qb"]
    qb_replay = predict(qb, {name: inputs[name] for name in qb["feature_names"]})
    require(qb["model_id"] == QB_DIRECT and qb_replay == row["diagnostics"]["arms"]["qb"], "NFL_QB_REFERENCE_REPLAY")
    observations = []
    for team, (item, _, _) in sorted(reports.items()):
        observations.append({"team": team, "observation_id": item["normalized"]["sha256"],
                             "source_sha256": item["source"]["sha256"], "receipt_sha256": item["receipt"]["sha256"],
                             "effective_utc": item["issued_utc"], "captured_utc": item["captured_utc"]})
    provenance = {"event_id": row["event_id"], "parent_model_id": COMBINED,
                  "native_run_id": trace["native_run_id"], "selected_run_id": row["diagnostics"]["identity"],
                  "cutoff_utc": trace["cutoff_utc"],
                  "fit_sha256": trace["fit_sha256"], "feature_vector_sha256": trace["feature_vector_sha256"],
                  "weather_rule": "FROZEN_MISSING_WEATHER_BASELINE",
                  "observations": observations}
    law = D.make_distribution(support[:, 0] + support[:, 1], weights, league="nfl", product="total",
                              settlement="FULL_GAME_OT_REGULAR", model_id=DESIGNATION_TOTAL,
                              provenance=provenance)
    weighted_mean = math.fsum(v * p for v, p in zip(law["support"], law["masses"], strict=True))
    require(math.isclose(weighted_mean, joint["mean_total"], rel_tol=0, abs_tol=1e-9), "NFL_TOTAL_LAW_MEAN")
    location = total_location_check(qb_replay["prediction"]["total_points"], joint["mean_total"])
    if issued_utc is not None:
        require(stamp(trace["cutoff_utc"]) <= stamp(issued_utc) < stamp(row["start_time_utc"]),
                "NFL_TOTAL_ISSUANCE_CLOCK")
    if review:
        require(review.get("products", {}).get("total") == law, "NFL_TOTAL_SELECTED_LAW_MISMATCH")
        require(review.get("total_location_check") == location, "NFL_TOTAL_LOCATION_REVIEW_MISSING_OR_CHANGED")
        issue = review["parent_issued_utc"]
        require(stamp(trace["cutoff_utc"]) <= stamp(issue) < stamp(row["start_time_utc"]), "NFL_TOTAL_ISSUANCE_CLOCK")
        for contract in review.get("contracts", []):
            quote = contract["snapshot"]
            if quote.get("product") != "total":
                continue
            require(quote.get("kind") == "contract" and quote["home"] == row["home_team"] and quote["away"] == row["away_team"]
                    and stamp(quote["event_start"]) == stamp(row["start_time_utc"]) and stamp(quote["retrieved"]) <= stamp(cutoff)
                    and ((quote.get("observed") is None and quote.get("clock_basis") == "RETRIEVAL_ONLY")
                         or (quote.get("observed") is not None and stamp(quote["observed"]) <= stamp(quote["retrieved"]))),
                    "NFL_TOTAL_QUOTE_IDENTITY_OR_CUTOFF")
            probabilities = D.price(law, quote["line"], quote["side"])
            require(quote["settlement"] == law["settlement"] and probabilities == contract["probabilities"]
                    and contract.get("total_receipt") == total_contract_receipt(law, quote, probabilities, issue),
                    "NFL_TOTAL_CONTRACT_RECEIPT_MISMATCH")
    return law


def carries_total(row, review):
    value = row.get("projected_total")
    # Explicit native unavailable sentinels carry no numerical product.
    return ((value is not None and value not in ("UNSUPPORTED_BY_TIER", "UNSUPPORTED_SETTLEMENT"))
            or (row.get("diagnostics") or {}).get("joint_distribution") is not None
            or (row.get("projected_home_points") is not None and row.get("projected_away_points") is not None)
            or "total" in review.get("products", {})
            or any(c.get("snapshot", {}).get("product") == "total" for c in review.get("contracts", [])))


def input_gate(league, row, review, root, generated, *, cutoff=None, issued_utc=None):
    if not generated and row.get("forecast_status") != "FORECAST_GENERATED":
        return
    if league in {"nba", "nhl"}:
        from models.current.availability import IDS, verify
        require(row.get("model_id") == IDS[league], league.upper() + "_AVAILABILITY_CONSUMING_PRIMARY_REQUIRED")
        try:
            verify(row, review, root, cutoff)
        except (AttributeError, KeyError, TypeError, OSError, ValueError) as exc:
            raise AdmissionError("AVAILABILITY_INPUT_REJECTED: " + str(exc)) from exc
    if league == "nfl" and carries_total(row, review):
        try:
            verify_nfl_total(row, review, root, cutoff=cutoff, issued_utc=issued_utc)
        except (AttributeError, KeyError, TypeError, OSError, ValueError) as exc:
            raise AdmissionError("NFL_TOTAL_INPUT_REJECTED: " + str(exc)) from exc


def score_comparison(league, row, verified):
    if not verified:
        return "Unavailable (unverified forecast)"
    home, away = row["home_team"], row["away_team"]
    details = row.get("diagnostics") or {}
    winner = row.get("model_winner")
    if league == "cbb" and row.get("p_home_win") is not None:
        win_p = row["p_home_win"]
        winner = home if win_p > .5 else away if win_p < .5 else "Tie"
    elif row.get("model_p") == .5 and league != "mls":
        winner = "Tie"
    pair = next(((row[a], row[h]) for a, h in (("projected_away_points","projected_home_points"),
                    ("projected_away_runs","projected_home_runs"), ("away_score_center","home_score_center"))
                 if row.get(a) is not None and row.get(h) is not None), None)
    if pair is None and league == "nfl" and details.get("score_centers"):
        centers = details["score_centers"]
        pair = (centers["away"], centers["home"])
    margin = row.get("home_margin") if league == "cbb" else details.get("home_margin")
    if pair is not None:
        margin = pair[1] - pair[0]
    if margin is None:
        return "Winner model authoritative for ML. Score estimate unavailable."
    require(winner in {home, away, "Tie", "Draw"}, "WINNER_MODEL_AUTHORITY_UNAVAILABLE")
    require(type(margin) in (float, int) and math.isfinite(margin), "NONFINITE_SCORE_MARGIN")
    leader = home if margin > 0 else away if margin < 0 else "Tie"
    status = "DISAGREEMENT" if leader != winner else "Agreement"
    return f"{status} · Winner model: {winner or 'unavailable'} (ML authority). Score estimate: {leader} (home margin {margin:+.3f})."


def reject_graded_pregame(row):
    grading = row.get("grading") or {}
    require(all(grading.get(key) is None for key in ("actual_result", "graded_at_utc", "home_won", "brier_analytic", "brier_sim",
                                                    "brier_normal_margin_candidate", "log_loss_analytic", "log_loss_sim")),
            "PREGAME_CARD_CONTAINS_RESULT_OR_GRADE")


def prewrite(card, source_root):
    """Validate every emitted native row before the card, summary or ranking writer runs."""
    from scripts.card_favorites import favorite_cells
    from scripts.ranking_approvals import research_only

    league = card["league"].lower()
    checks = []
    capture(checks, "authority", None, research_only, card)
    for event in card.get("coverage_breach_event_ids") or []:
        checks.append({"gate": "coverage", "event_id": event, "status": "FAIL",
                       "reason": "REQUIRED_FIXTURE_INPUT_OR_EXECUTION_MISSING"})
    for incident in card.get("incidents") or []:
        checks.append({"gate": "coverage", "event_id": incident.get("event_id") or
                       (incident.get("event") or {}).get("event_id"), "status": "FAIL",
                       "reason": incident.get("detail") or incident.get("incident") or "UNCLASSIFIED_INCIDENT"})
    for row in card["forecasts"]:
        event = row.get("event_id")
        capture(checks, "authority", event, research_only, row)
        capture(checks, "display", event, reject_graded_pregame, row)
        generated = row.get("forecast_status") == "FORECAST_GENERATED"
        if generated:
            if league in {"nba", "nhl"} or (league == "nfl" and carries_total(row, {})):
                capture(checks, "availability", event, input_gate, league, row, {}, source_root, True,
                        cutoff=card.get("as_of_utc"), issued_utc=card.get("generated_at_utc"))
            capture(checks, "display", event, favorite_cells, league, row, source_root, True)
            capture(checks, "winner_score", event, score_comparison, league, row, True)
    failures = [entry for entry in checks if entry["status"] == "FAIL"]
    if failures:
        raise AdmissionError("NATIVE_PREFLIGHT_REFUSED", failures)
    return checks
