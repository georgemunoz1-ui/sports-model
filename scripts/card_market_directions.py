"""Derive the three market summary cells from one frozen forecast review row."""

from collections import defaultdict
import math

from models.common import discrete_research as D
from pipelines.cards.forecast_review import BINARY_SETTLEMENT, cbb_products, score_contract
from pipelines.cards.rolling_rows import digest_quote, paired_price
from scripts.card_admission import AdmissionError


# Diagnostic display threshold, fixed in code before the next slate. No selection or price authority.
COMPARATOR_REVIEW_GAP = 0.05


def _native_side_probability(league, row, side):
    if league == "mls":
        from scripts.card_favorites import _soccer_vector
        vector = _soccer_vector(row, "analytic_probabilities")
        return None if vector is None else vector[("AWAY", "DRAW", "HOME").index(side)]
    if league == "cbb":
        home = row.get("p_home_win")
        return None if home is None else home if side == "HOME" else 1 - home
    p = row.get("model_p")
    winner = row.get("model_winner")
    if p is None or winner not in (row["home_team"], row["away_team"]):
        return None
    return p if winner == row[side.lower() + "_team"] else 1 - p


def _check_ml(league, row, q, saved):
    if not saved:  # Price-only quotes, including legitimate unsupported winner products.
        return
    if set(saved) != {"win", "push", "loss"} or any(
            type(v) not in (float, int) or not math.isfinite(v) or not 0 <= v <= 1
            for v in saved.values()) or not math.isclose(math.fsum(saved.values()), 1, abs_tol=1e-10, rel_tol=0):
        raise AdmissionError("MONEYLINE_SETTLEMENT_MASS")
    if league == "nfl" and q.get("tie_policy") != "REFUND":
        return
    p = _native_side_probability(league, row, q["side"])
    if p is None:
        raise AdmissionError("MONEYLINE_PROBABILITY_SUBJECT_UNAVAILABLE")
    if league != "nfl" and saved["push"] != 0:
        raise AdmissionError("UNEXPECTED_MONEYLINE_PUSH")
    if not math.isclose(saved["win"], p * (1 - saved["push"]), abs_tol=1e-10, rel_tol=0):
        raise AdmissionError("MONEYLINE_WINNER_PROBABILITY_BINDING")


def comparator_range(model_probability, observations):
    """Input is already oriented to one contract. Multiple vintages from a provider are not votes."""
    if model_probability is None or len(observations) < 2:
        return "External range unavailable (requires two comparable sources)"
    lo, hi = min(observations.values()), max(observations.values())
    gap = max(lo - model_probability, model_probability - hi, 0)
    label = "OUTLIER" if gap > COMPARATOR_REVIEW_GAP + 1e-12 else "Within review threshold"
    names = ", ".join(f"{provider} {p:.1%}" for provider, p in sorted(observations.items()))
    return f"{label} · model {model_probability:.1%}, {names} · outside range by {gap:.1%} (review threshold 5 pp)"


def _comparison(league, row, review, q, cutoff, market):
    if league == "mls":
        # A two-way decisive prediction does not identify a regulation three-outcome vector.
        return "External comparison unavailable (three-way target)"
    if league == "nfl" and q.get("tie_policy") != "REFUND":
        return "External comparison unavailable (tie handling differs)"
    side = q["side"]
    vintages = defaultdict(dict)
    cutoff_clock = D.stamp(cutoff)
    for c in review.get("comparisons", []):
        if (c.get("kind") != "external_forecast" or c.get("product") != "moneyline"
                or c.get("line") is not None or c.get("settlement") != q["settlement"]
                or c.get("side") not in ("HOME", "AWAY") or not c.get("observed")
                or c.get("clock_basis") == "RETRIEVAL_ONLY" or not c.get("event_start")
                or not c.get("retrieved") or c.get("p_decisive") is None):
            continue
        if (c.get("home"), c.get("away")) != (row["home_team"], row["away_team"]):
            continue
        if (D.stamp(c["event_start"]) != D.stamp(row["start_time_utc"])
                or not D.stamp(c["observed"]) <= D.stamp(c["retrieved"]) <= cutoff_clock):
            continue
        D.source_hash(c["source_sha256"])
        provider = D.identity(c["provider"], "COMPARATOR_PROVIDER")
        p = D.finite(c["p_decisive"])
        if not 0 <= p <= 1:
            raise AdmissionError("INVALID_EXTERNAL_PROBABILITY")
        p = p if c["side"] == side else 1 - p
        clock = D.stamp(c["observed"])
        if clock in vintages[provider] and not math.isclose(vintages[provider][clock], p, rel_tol=0, abs_tol=1e-12):
            raise AdmissionError("CONFLICTING_EXTERNAL_SAME_PROVIDER_VINTAGE")
        vintages[provider][clock] = p
    observations = {provider: by_time[max(by_time)] for provider, by_time in vintages.items()}
    if (market is not None and q.get("observed") and q.get("clock_basis") != "RETRIEVAL_ONLY"
            and D.stamp(q["observed"]) == cutoff_clock and D.stamp(q["retrieved"]) <= cutoff_clock):
        if q["provider"] not in observations:
            observations[q["provider"]] = market
    return _label(side, row) + " · " + comparator_range(_native_side_probability(league, row, side), observations)


def _label(side, row):
    if side in ("HOME", "AWAY"):
        return row[side.lower() + "_team"]
    return side.title()


def _validate_snapshot(q, row, league):
    if (q.get("kind") != "contract" or q.get("home") != row["home_team"]
            or q.get("away") != row["away_team"]
            or D.stamp(q["event_start"]) != D.stamp(row["start_time_utc"])):
        raise ValueError("QUOTED_MATCHUP_MISMATCH")
    D.source_hash(q["source_sha256"])
    D.identity(q["provider"], "QUOTE_PROVIDER")
    retrieved = D.stamp(q["retrieved"])
    observed = q.get("observed")
    if (retrieved >= D.stamp(row["start_time_utc"])
            or (observed is None and q.get("clock_basis") != "RETRIEVAL_ONLY")
            or (observed is not None and D.stamp(observed) > retrieved)):
        raise ValueError("QUOTE_CLOCK_MISMATCH")
    price = q.get("american_odds")
    if price is not None and (type(price) is not int or abs(price) < 100):
        raise ValueError("INVALID_AMERICAN_ODDS")
    if q["product"] == "moneyline":
        if league == "mls":
            settlements, sides = {"REGULATION_90_STOPPAGE"}, ("HOME", "AWAY", "DRAW")
        elif league == "nfl":
            settlements, sides = D.SETTLEMENTS["nfl"], ("HOME", "AWAY")
        else:
            settlements, sides = {BINARY_SETTLEMENT[league]}, ("HOME", "AWAY")
        if (q["settlement"] not in settlements or q["side"] not in sides
                or q["line"] is not None):
            raise ValueError("UNSUPPORTED_MONEYLINE_CONTRACT")
    elif q["product"] in ("margin", "total"):
        D.finite(q["line"])
        sides = ("HOME", "AWAY") if q["product"] == "margin" else ("OVER", "UNDER")
        if q["side"] not in sides:
            raise ValueError("INVALID_CONTRACT_SIDE")
    else:
        raise ValueError("UNKNOWN_CONTRACT_PRODUCT")


def _stamp_label(q):
    if q.get("observed") is None:
        return f"{q['provider']}, retrieved {q['retrieved']}"
    return f"{q['provider']}, observed {q['observed']}, retrieved {q['retrieved']}"


def _moneyline(group, row, league, probabilities):
    # paired_price requires the exact book, settlement, clocks and source hash on all sides.
    expected = ("AWAY", "DRAW", "HOME") if league == "mls" else ("AWAY", "HOME")
    if set(probabilities) != set(expected) or any(p is None for p in probabilities.values()):
        return "Unavailable (incomplete moneyline prices)"
    largest = max(probabilities.values())
    names = [_label(side, row) for side in expected if probabilities[side] == largest]
    label = names[0] if len(names) == 1 else "Tie (" + " / ".join(names) + ")"
    basis = "no-vig"
    representative = next(iter(group.values()))
    if league == "nfl" and representative["settlement"] == "FULL_GAME_OT_REGULAR":
        tie_policy = representative.get("tie_policy")
        if tie_policy == "REFUND":
            basis += " on non-ties"
        elif tie_policy == "LOSS":
            basis += " two-price share (tie loses)"
        else:
            basis += " two-price share (tie terms unavailable)"
    return f"{label} {largest:.1%} {basis}"


def _direction(group, law, home_line, row):
    quote = next(iter(group.values()))
    product = quote["product"]
    sides = ("HOME", "AWAY") if product == "margin" else ("OVER", "UNDER")
    lines = {side: -home_line if side == "AWAY" else home_line for side in sides}
    results = {side: score_contract(law, dict(quote, side=side, line=lines[side])) for side in sides}
    # Choose an actual side from the unrounded full-win probability. A refunded push,
    # half win, and half loss each have their own probabilities on the same contract.
    largest = max(p["win"] for p in results.values())
    best = [side for side in sides if math.isclose(results[side]["win"], largest, rel_tol=0, abs_tol=1e-14)]
    labels = []
    for side in best:
        signed_line = f"{lines[side]:+g}" if product == "margin" else f"{lines[side]:g}"
        odds = group.get(side, {}).get("american_odds")
        price = f"{odds:+d}" if odds is not None else "price unavailable"
        p = results[side]
        text = f"{_label(side, row)} {signed_line} ({price}) {p['win']:.1%} win, {p['push']:.1%} push"
        if p["half_win"] or p["half_loss"]:
            text += f", {p['half_win']:.1%} half-win, {p['half_loss']:.1%} half-loss"
        labels.append(text)
    text = " / ".join(labels)
    return "Tie on full wins: " + text if len(best) > 1 else text


def _retained_contracts(review, league, row):
    yield from review["contracts"]
    # Older review files preserve the original quote when the winner head cannot
    # score it. Only scoring-stage exclusions have already passed the as-of gate.
    # A full-game price comparison is still possible independently of that head.
    model_only = {
        "BINARY_WINNER_SETTLEMENT_REQUIRED", "WINNER_UNAVAILABLE",
        "INVALID_WIN_PROBABILITY", "'winner_1x2'",
    }
    for exclusion in review.get("exclusions", []):
        q = exclusion["record"]
        if (q.get("kind") != "contract" or q.get("product") != "moneyline"
                or exclusion["reason"] not in model_only):
            continue
        try:
            _validate_snapshot(q, row, league)
        except (ValueError, KeyError, TypeError):
            continue  # An unsupported settlement or invalid quote stays excluded.
        yield {"snapshot": q}


def market_cells(league, row, review, verified, cutoff=None):
    """Return market ML favorite, modeled exact spread and total for every retained snapshot."""
    if not verified:
        return ("Unavailable (unverified forecast)",) * 3
    if not review:
        return ("Unavailable (no saved forecast review)",) * 3
    league = league.lower()
    if (review.get("event_id") != row["event_id"]
            or review.get("home") != row["home_team"] or review.get("away") != row["away_team"]
            or D.stamp(review["start"]) != D.stamp(row["start_time_utc"])
            or review.get("parent_row_sha256") != D.digest(row)):
        raise ValueError("FORECAST_REVIEW_ROW_BINDING")

    products = review["products"]
    if league == "cbb" and products and products != cbb_products(row):
        raise ValueError("CBB_SOURCE_DISTRIBUTION_MISMATCH")
    groups = defaultdict(dict)
    for contract in _retained_contracts(review, league, row):
        q = contract["snapshot"]
        _validate_snapshot(q, row, league)
        key = digest_quote(q)
        provider, product, settlement, sha, retrieved, observed, line, side = key
        if product == "moneyline":
            _check_ml(league, row, q, contract.get("probabilities"))
        else:
            law = products.get(product)
            if not law or law.get("league") != league or law.get("product") != product:
                raise ValueError("QUOTED_CONTRACT_WITHOUT_MATCHING_LAW")
            scored = score_contract(law, q)
            saved = contract["probabilities"]
            if (not {"win", "push", "loss"} <= saved.keys() or set(saved) - set(scored)
                    or any(not math.isclose(D.finite(saved.get(state, 0)), p, rel_tol=0, abs_tol=1e-10)
                           for state, p in scored.items())):
                raise ValueError("SAVED_CONTRACT_PROBABILITIES_DIFFER_FROM_LAW")
        home_line = -line if product == "margin" and side == "AWAY" else line
        group = groups[(product, provider, settlement, retrieved, observed or "", sha,
                        home_line, q.get("tie_policy") or "")]
        if side in group and group[side] != q:
            raise ValueError("CONFLICTING_QUOTE_FOR_SAME_SNAPSHOT")
        group[side] = q

    rendered = defaultdict(list)
    for (product, _, settlement, _, _, _, line, _), group in sorted(groups.items()):
        q = next(iter(group.values()))
        prices = {digest_quote(snap): snap for snap in group.values()}
        paired = {side: paired_price(snap, prices)["p"] for side, snap in group.items()}
        if paired and all(p is not None for p in paired.values()):
            if not math.isclose(math.fsum(paired.values()), 1, abs_tol=1e-10, rel_tol=0):
                raise AdmissionError("PAIRED_NO_VIG_MASS")
        if product == "moneyline":
            selection = _moneyline(group, row, league, paired)
        else:
            selection = _direction(group, products[product], line, row)
        detail = f"{_stamp_label(q)}, {settlement}"
        if review.get("timing") == "POST_START_REPLAY":
            detail += ", review after start"
        text = f"{selection} [{detail}]"
        if product == "moneyline" and cutoff:
            text += " · " + _comparison(league, row, review, q, cutoff, paired[q["side"]])
        rendered[product].append(text)

    def cell(product):
        if rendered[product]:
            return " | ".join(rendered[product])
        if product == "moneyline":
            return "Unavailable (no accepted moneyline quotes)"
        if product not in products:
            return "Unavailable (no saved " + ("spread" if product == "margin" else "total") + " distribution)"
        return "Unavailable (no quoted exact line)"
    return cell("moneyline"), cell("margin"), cell("total")
