"""Research controls for totals. No fit, quote mutation, registration or stake."""
from datetime import datetime
from math import isclose, isfinite, fsum
import re

CONTROL_VERSION = "totals_controls.v1"


def number(x):
    return isinstance(x, (int, float)) and not isinstance(x, bool) and isfinite(x)


def flags(game, meta, p):
    """Hold reasons for selection ONLY. Keep every forecast and quoted settlement.

    p is the preferred side's conditional probability given no push at its
    original total. No amount of evidence here authorizes an action.
    """
    league = game.get("league")
    out = []
    ok = number(p) and .5 <= p <= 1.
    if not ok:
        out.append("TOTAL_PROBABILITY_UNAVAILABLE")
    if league == "NFL":
        n = meta.get("report_missing_count")
        if not number(n) or n not in (0, 1, 2):
            out.append("NFL_REPORT_COVERAGE_UNKNOWN")
        elif n:
            out.append("NFL_REPORT_MISSING")
        if meta.get("report_verified") is not True:
            out.append("NFL_REPORT_REPLAY_UNVERIFIED")
        if meta.get("inactives_verified") is not True:
            out.append("NFL_FINAL_INACTIVES_UNVERIFIED")
        if "prior_total" in meta:
            a, b = meta.get("prior_total"), meta.get("total_mean")
            if not all(number(t) for t in (a, b)):
                out.append("NFL_TOTAL_REFRESH_UNVERIFIED")
            elif a != b:
                out.append("NFL_COMPARE_AT_PRIOR_LINE")
        # Zero missing reports still does not validate a model trained
        # with an availability indicator that moves its scoring head.
        out.append("NFL_REPORT_SENSITIVITY_UNQUALIFIED")
    if league == "CBB":
        if ok and p >= .60:
            out.append("CBB_TOTAL_GE60_UNQUALIFIED")
        if game.get("neutral") is True:
            out.append("CBB_NEUTRAL_SITE")
        elif game.get("neutral") is not False:
            out.append("CBB_SITE_UNKNOWN")
        if game.get("orientation") == "CONFLICT" or meta.get("identity_conflict"):
            out.append("CBB_ORIENTATION_CONFLICT")
        if game.get("both_d1") is False or meta.get("pooled") is True:
            out.append("CBB_POOLED_OR_MIXED_DIVISION")
        margin = meta.get("margin_mean")
        if number(margin) and abs(margin) >= 20:
            out.append("CBB_LARGE_MARGIN_REVIEW")
        out.append("CBB_TOTAL_CALIBRATION_UNQUALIFIED")
    return out


def total_control(game, meta, p):
    return dict(version=CONTROL_VERSION, selection_flags=flags(game, meta, p),
                forecast_blocked=False, action_authority=False,
                selection="NO_PICK", official_units=0)


def report_delta(before, after):
    """Decompose *linear scoring-head* change only, not nonlinear MC change."""
    identity = before["event"]
    if (identity != after["event"] or not identity.get("event_id")
            or not before["model_artifact_sha256"]
            or before["model_artifact_sha256"] != after["model_artifact_sha256"]):
        raise ValueError("EVENT_OR_FIT_MISMATCH")
    times = [datetime.fromisoformat(s.replace("Z", "+00:00")) for s in
             (before["cutoff_utc"], after["cutoff_utc"], identity["start_time_utc"])]
    if any(not t.tzinfo for t in times) or not times[0] <= times[1] < times[2]:
        raise ValueError("NOT_ORDERED_PREGAME")
    heads = [x["arms"]["combined"]["contribution_trace"]["total_points"]
             for x in (before, after)]
    a, b = heads
    if a["intercept"] != b["intercept"] or a["features"].keys() != b["features"].keys():
        raise ValueError("HEAD_MISMATCH")
    for h in heads:
        vals = [h["intercept"], *h["features"].values()]
        if not all(number(v) for v in vals) or not isclose(
                fsum(vals), h["linear_value"], abs_tol=1e-8, rel_tol=0):
            raise ValueError("TRACE_SUM")
    delta = {k: b["features"][k] - v for k, v in a["features"].items()}
    missing = delta.pop("report_missing_count")
    unknown = delta.pop("out_role_unknown_count")
    players = fsum(delta.pop(k) for k in list(delta)
                   if re.match(r"^(OL|QB|RB|WRTE|DB|LB|DL|ST|K)_(out|questionable|doubtful|limited|dnp)_", k))
    change = b["linear_value"] - a["linear_value"]
    return dict(id=identity["event_id"], before=a["linear_value"], after=b["linear_value"],
                model_sha=before["model_artifact_sha256"], change=change,
                report_missing=missing, unknown_role=unknown,
                personnel=players, other=fsum(delta.values()),
                shadow_change=change-missing,
                shadow_at_updated_coverage=a["linear_value"]+missing)
