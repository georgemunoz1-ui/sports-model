"""Read-only product coverage for an already verified native card.

This is an evidence-completeness check, not a schedule census, predictive
qualification, registration, or permission to publish or wager. It never fills
missing forecasts or substitutes another model for the native winner.
"""
from __future__ import annotations

from collections import Counter, defaultdict
from datetime import datetime, timezone
import hashlib
import json
import math
import re


PRODUCTS = ("winner", "margin", "total")
CONTRACTS = ("moneyline", "margin", "total")
SETTLEMENTS = {
    "cbb": {"FULL_GAME_INCLUDING_OVERTIME"},
    "cfb": {"FULL_GAME_OT"},
    "nba": {"FULL_GAME_OT"},
    "wnba": {"FULL_GAME_OT"},
    "nfl": {"FULL_GAME_OT_REGULAR", "FULL_GAME_OT_POSTSEASON"},
    "nhl": {"FULL_GAME_OT_SO_PLUS_ONE", "REGULATION"},
    "mlb": {"COMPLETED_GAME_EXTRA_INNINGS"},
    "mls": {"REGULATION_90_STOPPAGE"},
}
TIE_SETTLEMENTS = {("nfl", "FULL_GAME_OT_REGULAR"), ("nhl", "REGULATION"),
                   ("mls", "REGULATION_90_STOPPAGE")}


def _digest(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True, separators=(",", ":"),
                                     allow_nan=False).encode()).hexdigest()


def _stamp(value):
    if not isinstance(value, str):
        raise ValueError("TIMESTAMP_REQUIRED")
    result = datetime.fromisoformat(value.replace("Z", "+00:00"))
    if result.tzinfo is None:
        raise ValueError("TIMEZONE_REQUIRED")
    return result.astimezone(timezone.utc)


def _number(value):
    return type(value) in (int, float) and math.isfinite(value)


def _identity(value):
    return isinstance(value, str) and bool(value.strip())


def _hash(value):
    return isinstance(value, str) and re.fullmatch(r"[0-9a-f]{64}", value) is not None


def _law(league, product, law, row, cutoff):
    if not isinstance(law, dict):
        return "DISTRIBUTION_MISSING"
    if (law.get("league") != league or law.get("product") != product
            or not _identity(law.get("model_id"))
            or law.get("settlement") not in SETTLEMENTS.get(league, set())):
        return "DISTRIBUTION_IDENTITY"
    support, masses = law.get("support"), law.get("masses")
    if (not isinstance(support, list) or not isinstance(masses, list) or not support
            or len(support) != len(masses) or any(type(v) is not int for v in support)
            or support != sorted(set(support))
            or any(not _number(p) or p < 0 for p in masses)
            or not math.isclose(sum(masses), 1.0, rel_tol=0, abs_tol=1e-10)
            or (product == "total" and min(support) < 0)):
        return "DISTRIBUTION_MASS_OR_SUPPORT"
    if ((league, law["settlement"]) not in TIE_SETTLEMENTS
            and any(value == 0 and mass > 0 for value, mass in zip(support, masses))):
        return "DISTRIBUTION_ILLEGAL_FINAL_TIE_OR_ZERO_TOTAL"
    if league == "cbb":
        native = row.get("distributions", {}).get(product)
        if (not isinstance(native, dict) or law.get("model_id") != row.get("model_id")
                or law.get("settlement") != row.get("settlement")
                or native.get("support") != support or native.get("masses") != masses
                or law.get("distribution_sha256") != _digest(native)):
            return "NATIVE_DISTRIBUTION_BINDING"
    else:
        if (law.get("schema") != "sports.discrete_distribution.research.v1"
                or law.get("distribution_sha256") != _digest(
                {k: v for k, v in law.items() if k != "distribution_sha256"})
                or law.get("action_authority") is not False
                or law.get("prospective_grade_eligible") is not False):
            return "DISTRIBUTION_HASH_OR_AUTHORITY"
    provenance = law.get("provenance", {})
    if not isinstance(provenance, dict):
        return "DISTRIBUTION_PROVENANCE"
    if "event_id" in provenance and provenance["event_id"] != row["event_id"]:
        return "DISTRIBUTION_EVENT_BINDING"
    try:
        if ("cutoff" in provenance and _stamp(provenance["cutoff"]) > cutoff
                or "start_time_utc" in provenance
                and _stamp(provenance["start_time_utc"]) != _stamp(row["start_time_utc"])):
            return "DISTRIBUTION_CLOCK_BINDING"
    except (TypeError, ValueError):
        return "DISTRIBUTION_CLOCK_BINDING"
    return None


def _contract_pairs(league, row, review_row, products, cutoff):
    """Count complete quoted markets (two sides, or all MLS 1X2 outcomes)."""
    groups = defaultdict(dict)
    errors = []
    contracts = review_row.get("contracts", [])
    if not isinstance(contracts, list):
        return {p: 0 for p in CONTRACTS}, ["CONTRACT_LIST_INVALID"]
    for contract in contracts:
        try:
            q, probabilities = contract["snapshot"], contract["probabilities"]
            product = q["product"]
            if product not in CONTRACTS or products["winner"]["status"] != "AVAILABLE":
                raise ValueError("CONTRACT_PRODUCT_OR_FORECAST")
            if product != "moneyline" and products[product]["status"] != "AVAILABLE":
                raise ValueError("CONTRACT_DISTRIBUTION_UNAVAILABLE")
            expected_settlement = (products[product].get("settlement") if product != "moneyline"
                                   else None)
            if (q.get("kind") != "contract" or q.get("settlement") not in SETTLEMENTS[league]
                    or (expected_settlement and q["settlement"] != expected_settlement)
                    or q.get("home") != row.get("home_team") or q.get("away") != row.get("away_team")
                    or _stamp(q.get("event_start")) != _stamp(row["start_time_utc"])
                    or not _identity(q.get("provider")) or not _hash(q.get("source_sha256"))):
                raise ValueError("CONTRACT_IDENTITY")
            retrieved = _stamp(q.get("retrieved"))
            observed = q.get("observed")
            if (retrieved > cutoff or (observed is None and q.get("clock_basis") != "RETRIEVAL_ONLY")
                    or (observed is not None and _stamp(observed) > retrieved)):
                raise ValueError("CONTRACT_CLOCK_ORDER")
            price = q.get("american_odds")
            if type(price) is not int or abs(price) < 100:
                raise ValueError("CONTRACT_PRICE")
            sides = ({"HOME", "DRAW", "AWAY"} if league == "mls" and product == "moneyline"
                     else {"OVER", "UNDER"} if product == "total" else {"HOME", "AWAY"})
            if q.get("side") not in sides:
                raise ValueError("CONTRACT_SIDE")
            line = q.get("line")
            if product == "moneyline":
                if line is not None:
                    raise ValueError("MONEYLINE_HAS_LINE")
            elif not _number(line):
                raise ValueError("CONTRACT_LINE")
            states = {"win", "push", "loss", "half_win", "half_loss"}
            if (not isinstance(probabilities, dict) or not {"win", "push", "loss"} <= probabilities.keys()
                    or not set(probabilities) <= states
                    or any(not _number(p) or not 0 <= p <= 1 for p in probabilities.values())
                    or not math.isclose(sum(probabilities.values()), 1, rel_tol=0, abs_tol=1e-10)):
                raise ValueError("CONTRACT_PROBABILITY_MASS")
            # Opposing spreads have opposite signs; totals share the same line.
            line_key = -line if product == "margin" and q["side"] == "AWAY" else line
            key = (product, q["provider"], q["source_sha256"], q["settlement"],
                   retrieved.isoformat(), observed, line_key)
            if q["side"] in groups[key]:
                raise ValueError("DUPLICATE_CONTRACT_SIDE")
            groups[key][q["side"]] = probabilities
        except (KeyError, TypeError, ValueError, OverflowError) as exc:
            errors.append(str(exc))
    counts = {p: 0 for p in CONTRACTS}
    for key, sides in groups.items():
        three_way = league == "mls" and key[0] == "moneyline"
        expected = ({"HOME", "DRAW", "AWAY"} if three_way
                    else {"OVER", "UNDER"} if key[0] == "total" else {"HOME", "AWAY"})
        if set(sides) != expected:
            continue
        if three_way:
            native = dict(zip(("AWAY", "DRAW", "HOME"), row["diagnostics"]["analytic_probabilities"]))
            if (not math.isclose(sum(p["win"] for p in sides.values()), 1, rel_tol=0, abs_tol=1e-10)
                    or any(not math.isclose(p["win"], native[side], rel_tol=0, abs_tol=1e-10)
                           or any(p.get(k, 0) != 0 for k in ("push", "half_win", "half_loss"))
                           for side, p in sides.items())):
                errors.append("THREE_WAY_CONTRACT_PROBABILITIES")
                continue
            counts[key[0]] += 1
            continue
        a, b = (sides[s] for s in sorted(sides))
        if not all(math.isclose(a.get(x, 0), b.get(y, 0), rel_tol=0, abs_tol=1e-10)
                   for x, y in (("win", "loss"), ("loss", "win"), ("push", "push"),
                                ("half_win", "half_loss"), ("half_loss", "half_win"))):
            errors.append("OPPOSING_CONTRACT_PROBABILITIES")
            continue
        counts[key[0]] += 1
    return counts, sorted(set(errors))


def assess_card(league, card, verified_event_ids, review=None):
    """Return ``{rows, summary}`` without modifying any supplied object.

    The caller must already verify stage artifacts and native draws. Supplied
    verification IDs alone are not evidence of execution. Every requested event
    needs winner, margin and total outputs; only an exact native CBB
    OUTSIDE_VERIFIED_D1_PAIR exclusion leaves that denominator.
    """
    league = league.lower()
    errors = []
    forecasts = card.get("forecasts", [])
    if not isinstance(forecasts, list) or any(not isinstance(r, dict) for r in forecasts):
        forecasts = []
        errors.append("FORECAST_ROWS_INVALID")
    ids = [r.get("event_id") for r in forecasts]
    valid_ids = [eid for eid in ids if _identity(eid)]
    duplicate_ids = {eid for eid, count in Counter(valid_ids).items() if count > 1}
    if len(valid_ids) != len(ids) or duplicate_ids:
        errors.append("EVENT_IDENTITY_OR_DUPLICATE")
    verified = list(verified_event_ids)
    if (any(not _identity(eid) for eid in verified)
            or len({eid for eid in verified if _identity(eid)}) != len(verified)):
        errors.append("VERIFIED_EVENT_IDS_INVALID")
    verified_set = {eid for eid in verified if _identity(eid)}
    generated = {r.get("event_id") for r in forecasts if r.get("forecast_status") == "FORECAST_GENERATED"
                 and _identity(r.get("event_id"))}
    if verified_set != generated:
        errors.append("VERIFIED_GENERATED_EVENT_SET_MISMATCH")
    declared_counts = []
    for name in ("scheduled", "scheduled_game_count"):
        if name in card:
            if type(card[name]) is not int or card[name] < len(forecasts):
                errors.append("SCHEDULED_COUNT_MISMATCH")
            else:
                declared_counts.append(card[name])
    if len(set(declared_counts)) > 1:
        errors.append("SCHEDULED_COUNT_CONFLICT")
    declared_count = max(declared_counts) if declared_counts else None
    # The native shared runner retains unresolved events in its incident list,
    # not necessarily as forecast rows. Their unknown identities cannot be
    # invented, and they cannot erase independently verified sibling forecasts.
    unrepresented_count = max((declared_count or 0) - len(forecasts), 0)
    header_ok = card.get("league", "").lower() == league and league in SETTLEMENTS
    if not header_ok:
        errors.append("CARD_LEAGUE_IDENTITY")
    try:
        created, cutoff = _stamp(card.get("generated_at_utc")), _stamp(card.get("as_of_utc"))
        if cutoff > created:
            raise ValueError("CARD_CLOCK_ORDER")
    except (TypeError, ValueError):
        created = cutoff = None
        errors.append("CARD_CLOCK_ORDER")
    review_ok = False
    review_rows = {}
    review_created = None
    if review is not None:
        try:
            review_created = _stamp(review.get("created_at_utc"))
            rr = review["rows"]
            if (review.get("schema") != "sports.cross_league_forecast_review.v1"
                    or review.get("league", "").lower() != league or review.get("phase") != "pregame"
                    or review.get("parent_card_sha256") != _digest(card)
                    or review.get("action_authority") is not False
                    or not isinstance(rr, list) or any(not isinstance(r, dict) for r in rr)
                    or any(not _identity(r.get("event_id")) for r in rr)
                    or len({r["event_id"] for r in rr}) != len(rr)
                    or set(r["event_id"] for r in rr) - set(valid_ids)
                    or created is None or review_created < created):
                raise ValueError("REVIEW_PARENT_OR_IDENTITY")
            review_rows = {r["event_id"]: r for r in rr}
            review_ok = True
        except (TypeError, ValueError, KeyError):
            errors.append("REVIEW_PARENT_OR_IDENTITY")
    rows = []
    for native in forecasts:
        eid = native.get("event_id")
        excluded = (league == "cbb" and native.get("forecast_status") == "UNAVAILABLE"
                    and native.get("reason") == "OUTSIDE_VERIFIED_D1_PAIR" and eid not in verified_set)
        reasons = []
        probability = native.get("p_home_win") if league == "cbb" else native.get("model_p")
        if (not header_ok or not _identity(eid) or not eid.startswith(league.upper() + ":")
                or eid in duplicate_ids or not _identity(native.get("home_team"))
                or not _identity(native.get("away_team")) or native.get("home_team") == native.get("away_team")):
            reasons.append("EVENT_IDENTITY")
        try:
            start = _stamp(native.get("start_time_utc"))
            limit = min(start, _stamp(native["pregame_cutoff_utc"])) if native.get("pregame_cutoff_utc") else start
            if created is None or not cutoff <= created < limit:
                raise ValueError("PARENT_NOT_PRE_START")
        except (TypeError, ValueError):
            start = None
            reasons.append("PARENT_NOT_PRE_START")
        if native.get("forecast_status") != "FORECAST_GENERATED" or eid not in verified_set:
            reasons.append("NATIVE_FORECAST_NOT_VERIFIED")
        if not _identity(native.get("model_id")) or not _number(probability) or not 0 <= probability <= 1:
            reasons.append("WINNER_PROBABILITY_OR_MODEL")
        if league == "mls":
            diagnostics = native.get("diagnostics", {})
            values = diagnostics.get("analytic_probabilities") if isinstance(diagnostics, dict) else None
            outcomes = (native.get("away_team"), "Draw", native.get("home_team"))
            winner = native.get("model_winner")
            if (not isinstance(values, list) or len(values) != 3
                    or diagnostics.get("outcome_order") != ["away", "draw", "home"]
                    or any(not _number(p) or not 0 <= p <= 1 for p in values)
                    or not math.isclose(sum(values), 1, rel_tol=0, abs_tol=1e-10)
                    or winner not in outcomes or not _number(probability)
                    or not math.isclose(probability, values[outcomes.index(winner)], rel_tol=0, abs_tol=1e-10)):
                reasons.append("WINNER_1X2_IDENTITY_OR_MASS")
        elif league != "cbb" and native.get("model_winner") not in (native.get("home_team"), native.get("away_team")):
            reasons.append("WINNER_SIDE")
        products = {"winner": {"status": "AVAILABLE" if not reasons else "MISSING_OR_INVALID",
                               "model_id": native.get("model_id"), "reasons": list(reasons)}}
        reviewed = review_rows.get(eid, {})
        bound = review_ok and bool(reviewed)
        if bound:
            try:
                bound = (reviewed.get("parent_row_sha256") == _digest(native)
                         and reviewed.get("timing") == "PRE_START"
                         and reviewed.get("status") == native.get("forecast_status")
                         and reviewed.get("model_id") == native.get("model_id")
                         and reviewed.get("home") == native.get("home_team")
                         and reviewed.get("away") == native.get("away_team")
                         and _stamp(reviewed.get("start")) == start
                         and start is not None and review_created < start)
            except (TypeError, ValueError):
                bound = False
        for product in ("margin", "total"):
            law = reviewed.get("products", {}).get(product) if bound else None
            reason = "NATIVE_FORECAST_NOT_VERIFIED" if reasons else (
                "REVIEW_MISSING_OR_UNBOUND" if not bound else _law(league, product, law, native, cutoff))
            products[product] = {"status": "AVAILABLE" if reason is None else "MISSING_OR_INVALID",
                                 "model_id": law.get("model_id") if isinstance(law, dict) else None,
                                 "settlement": law.get("settlement") if isinstance(law, dict) else None,
                                 "reasons": [reason] if reason else []}
        pairs, contract_errors = ({p: 0 for p in CONTRACTS}, [])
        if bound and cutoff is not None:
            pairs, contract_errors = _contract_pairs(league, native, reviewed, products, cutoff)
        missing = [p for p in PRODUCTS if products[p]["status"] != "AVAILABLE"]
        rows.append({"event_id": eid, "required": not excluded, "scope_exclusion": native.get("reason") if excluded else None,
                     "products": products, "missing_required_products": [] if excluded else missing,
                     "all_three": not excluded and not missing,
                     "diagnostic_contract_pairs": pairs, "contract_errors": contract_errors})
    required = [r for r in rows if r["required"]]
    contract_events = {p: sum(r["diagnostic_contract_pairs"][p] > 0 for r in required) for p in CONTRACTS}
    required_count = len(required) + unrepresented_count
    summary = {"raw_count": len(rows), "declared_scheduled_count": declared_count,
               "unrepresented_event_count": unrepresented_count,
               "unrepresented_required_products": {p: unrepresented_count for p in PRODUCTS},
               "required_count": required_count, "excluded_count": len(rows) - len(required),
               "generated_count": len(generated), "supplied_verified_count": len(verified_set),
               "verified_winner_count": sum(r["products"]["winner"]["status"] == "AVAILABLE" for r in required),
               "all_three_count": sum(r["all_three"] for r in required),
               "product_counts": {p: sum(r["products"][p]["status"] == "AVAILABLE" for r in required) for p in PRODUCTS},
               "missing_required_products": [{"event_id": r["event_id"], "products": r["missing_required_products"]}
                                             for r in required if r["missing_required_products"]],
               "full_forecast_products": not errors and not unrepresented_count and all(r["all_three"] for r in required),
               "diagnostic_contract_events": contract_events,
               "full_diagnostic_contracts": not errors and all(contract_events[p] == required_count for p in CONTRACTS),
               "errors": sorted(set(errors)), "independent_full_slate_census_verified": False,
               "predictive_validation": "NOT_ASSESSED", "action_authority": False}
    return {"schema": "sports.daily_card_completeness.v1", "league": league, "rows": rows, "summary": summary}
