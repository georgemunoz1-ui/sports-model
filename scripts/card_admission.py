"""Pre-print controls for the native daily and manual research cards."""
import hashlib
import json
import math
from datetime import datetime, timedelta
from pathlib import Path

from models.common.discrete_research import digest

ROOT = Path(__file__).resolve().parents[1]
# Repository current snapshot TTL; earlier information-release dates are retained separately.
CAPTURE_TTL = timedelta(hours=6)
# NFL personnel freshness in models/nfl/contextual/capabilities.py.
NFL_EDITION_TTL = timedelta(hours=24)
COMBINED = "nfl.integrated_context.combined.v1.research"


class AdmissionError(ValueError):
    pass


def require(ok, reason):
    if not ok:
        raise AdmissionError(reason)


def stamp(value):
    t = datetime.fromisoformat(value.replace("Z", "+00:00"))
    require(t.utcoffset() is not None, "AVAILABILITY_CLOCK_NO_ZONE")
    return t


def bound_file(root, entry):
    relative = Path(entry["path"])
    path = (root / relative).resolve()
    require(not relative.is_absolute() and path.is_relative_to(root.resolve()), "SOURCE_PATH")
    raw = path.read_bytes()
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


def verify_nfl_total(row, review, root):
    """Admit only a producer-bound fitted total and reproduced final designation features."""
    trace = row.get("availability_execution")
    require(isinstance(trace, dict), "NFL_TOTAL_MISSING_AVAILABILITY_EXECUTION")
    require(row["model_id"] == COMBINED, "NFL_TOTAL_UNSUPPORTED_PRIMARY_OR_CHILD")
    reports = verify_observations(row, trace, root)
    event = trace["event"]
    require((event["event_id"], event["away_team"], event["home_team"], stamp(event["start_time_utc"])) ==
            (row["event_id"], row["away_team"], row["home_team"], stamp(row["start_time_utc"])), "NFL_EVENT_BINDING")
    require(event["event_id"].split("_")[:2] == [str(event["season"]), f'{int(event["week"]):02d}'], "NFL_GAME_WEEK_IDENTITY")
    from scripts.nfl_official_status import decode

    by_team = {}
    for team, (item, packet, raw) in reports.items():
        require(stamp(trace["cutoff_utc"]) - stamp(item["issued_utc"]) <= NFL_EDITION_TTL, "NFL_REPORT_EDITION_STALE")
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
    joint = summary(*kernel(pred["home_margin"], pred["total_points"], pred["home_win"],
                            artifact["final_score_residuals"], artifact["simulation_v2"]["tie_rate"]))
    require(joint == row["diagnostics"]["joint_distribution"]
            and row["projected_total"] == joint["mean_total"]
            and row["projected_home_points"] == joint["mean_home_score"]
            and row["projected_away_points"] == joint["mean_away_score"], "NFL_TOTAL_DISPLAY_BINDING")
    # A native point estimate is not settlement proof for a new total distribution.
    require("total" not in review.get("products", {}), "REGISTERED_NFL_TOTAL_DISTRIBUTION_ADAPTER_REQUIRED")


def carries_total(row, review):
    value = row.get("projected_total")
    # Explicit native unavailable sentinels carry no numerical product.
    return ((value is not None and value not in ("UNSUPPORTED_BY_TIER", "UNSUPPORTED_SETTLEMENT"))
            or (row.get("diagnostics") or {}).get("joint_distribution") is not None
            or (row.get("projected_home_points") is not None and row.get("projected_away_points") is not None)
            or "total" in review.get("products", {})
            or any(c.get("snapshot", {}).get("product") == "total" for c in review.get("contracts", [])))


def input_gate(league, row, review, root, generated):
    if not generated and row.get("forecast_status") != "FORECAST_GENERATED":
        return
    if league in {"nba", "nhl"}:
        # Neither registered daily primary has an availability input in its fitted vector.
        # Attaching a report, a changed ID or a separately run scenario cannot qualify it.
        raise AdmissionError(league.upper() + "_AVAILABILITY_CONSUMING_PRIMARY_REQUIRED")
    if league == "nfl" and carries_total(row, review):
        try:
            verify_nfl_total(row, review, root)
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

    research_only(card)
    league = card["league"].lower()
    if league in {"nba", "nhl", "nfl"} and card.get("coverage_breach_event_ids"):
        raise AdmissionError("REQUIRED_FIXTURE_INPUT_OR_EXECUTION_MISSING")
    for row in card["forecasts"]:
        research_only(row)
        reject_graded_pregame(row)
        generated = row.get("forecast_status") == "FORECAST_GENERATED"
        input_gate(league, row, {}, source_root, generated)
        if generated:
            favorite_cells(league, row, source_root, True)
            score_comparison(league, row, True)
