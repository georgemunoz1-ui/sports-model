"""Derive the three market summary cells from one frozen forecast review row."""

from collections import defaultdict
import math

from models.common import discrete_research as D
from pipelines.cards.forecast_review import BINARY_SETTLEMENT, cbb_products, score_contract
from pipelines.cards.rolling_rows import digest_quote, paired_price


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


def _moneyline(group, row, league):
    # paired_price requires the exact book, settlement, clocks and source hash on all sides.
    expected = ("AWAY", "DRAW", "HOME") if league == "mls" else ("AWAY", "HOME")
    quotes = {digest_quote(q): q for q in group.values()}
    probabilities = {side: paired_price(q, quotes)["p"] for side, q in group.items()}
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


def distribution_mean_label(product, mean, home, model_id):
    """Label the center of the same law that priced the displayed side."""
    mean = D.finite(mean)
    if product == "margin":
        return f"Mean {home} margin {mean:+.2f} (home minus away, {model_id})"
    if product == "total":
        return f"Mean game total {mean:.2f} ({model_id})"
    raise ValueError("UNKNOWN_SCORE_PRODUCT")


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
    if len(best) > 1:
        text = "Tie on full wins: " + text
    mean = math.fsum(x * p for x, p in zip(law["support"], law["masses"], strict=True))
    return text + ". " + distribution_mean_label(product, mean, row["home_team"], law["model_id"])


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


def market_cells(league, row, review, verified):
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
        if product != "moneyline":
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
        if product == "moneyline":
            selection = _moneyline(group, row, league)
        else:
            selection = _direction(group, products[product], line, row)
        detail = f"{_stamp_label(q)}, {settlement}"
        if review.get("timing") == "POST_START_REPLAY":
            detail += ", review after start"
        rendered[product].append(f"{selection} [{detail}]")

    def cell(product):
        if rendered[product]:
            return " | ".join(rendered[product])
        if product == "moneyline":
            return "Unavailable (no accepted moneyline quotes)"
        if product not in products:
            return "Unavailable (no saved " + ("spread" if product == "margin" else "total") + " distribution)"
        return "Unavailable (no quoted exact line)"
    return cell("moneyline"), cell("margin"), cell("total")
