from copy import deepcopy

import pytest

from models.common import discrete_research as D
from pipelines.cards.forecast_review import BINARY_SETTLEMENT, cbb_products, score_contract
from scripts.card_market_directions import market_cells


SETTLEMENTS = {
    **BINARY_SETTLEMENT,
    "mls": "REGULATION_90_STOPPAGE",
    "nfl": "FULL_GAME_OT_REGULAR",
}
START = "2026-12-05T21:00:00Z"
RETRIEVED = "2026-12-05T19:00:00Z"


def fixture(league):
    row = dict(event_id="example:1", home_team="Buffalo", away_team="Toledo",
               start_time_utc=START, model_id="example", settlement=SETTLEMENTS[league])
    distributions = {
        "margin": dict(support=[-9, -7, 3], masses=[.25, .15, .60]),
        "total": dict(support=[40, 43, 50], masses=[.30, .50, .20]),
    }
    if league == "cbb":
        row["distributions"] = distributions
        products = cbb_products(row)
    else:
        products = {product: D.make_distribution(
            law["support"], law["masses"], league=league, product=product,
            settlement=SETTLEMENTS[league], model_id="example", provenance={"event_id": row["event_id"]})
            for product, law in distributions.items()}
    review = dict(event_id=row["event_id"], home="Buffalo", away="Toledo", start=START,
                  parent_row_sha256=D.digest(row), products=products, contracts=[], timing="PRE_START")
    return row, review


def quote(review, product, side, line, price, **changes):
    law = review["products"]["margin" if product == "moneyline" else product]
    q = dict(kind="contract", home=review["home"], away=review["away"], event_start=START,
             retrieved=RETRIEVED, observed=None, clock_basis="RETRIEVAL_ONLY",
             source_sha256="b" * 64, provider="Example book", settlement=law["settlement"],
             product=product, side=side, line=line, american_odds=price)
    q.update(changes)
    probabilities = {} if product == "moneyline" else score_contract(law, q)
    review["contracts"].append(dict(snapshot=q, probabilities=probabilities))


@pytest.mark.parametrize("league", SETTLEMENTS)
def test_each_sport_signed_spread_reversal_push_exact_total_and_incomplete_moneyline(league):
    row, review = fixture(league)
    quote(review, "margin", "AWAY", -7, -110)
    quote(review, "total", "OVER", 43, -105)
    if league != "nfl":  # This upstream review schema does not yet score the NFL moneyline.
        quote(review, "moneyline", "HOME", None, +125)
    market, spread, total = market_cells(league, row, review, True)
    assert market.startswith("Unavailable")
    assert spread.startswith("Buffalo +7 (price unavailable) 60.0% win, 15.0% push")
    assert total.startswith("Under 43 (price unavailable) 30.0% win, 50.0% push")
    assert all("Example book" in cell and RETRIEVED in cell for cell in (spread, total))


def test_two_way_market_does_not_mix_sources_and_preserves_book_disagreement():
    row, review = fixture("nba")
    quote(review, "moneyline", "HOME", None, -200)
    quote(review, "moneyline", "AWAY", None, -200, provider="Second book")
    assert "no-vig" not in market_cells("nba", row, review, True)[0]
    quote(review, "moneyline", "AWAY", None, +160)
    quote(review, "moneyline", "HOME", None, +160, provider="Second book")
    market, _, _ = market_cells("nba", row, review, True)
    assert "Buffalo 63.4% no-vig [Example book" in market
    assert "Toledo 63.4% no-vig [Second book" in market


def test_three_way_favorite_and_ties_from_complete_price_sets():
    row, review = fixture("mls")
    quote(review, "moneyline", "HOME", None, 200)
    quote(review, "moneyline", "AWAY", None, 200)
    assert "incomplete moneyline prices" in market_cells("mls", row, review, True)[0]
    quote(review, "moneyline", "DRAW", None, 100)
    assert market_cells("mls", row, review, True)[0].startswith("Draw 42.9% no-vig")
    review["contracts"][-1]["snapshot"]["american_odds"] = 200
    assert market_cells("mls", row, review, True)[0].startswith("Tie (Toledo / Draw / Buffalo) 33.3%")


def test_missing_lines_hypothetical_alternates_and_unverified_rows():
    row, review = fixture("cfb")
    review["hypothetical_alternates"] = {"margin": [{"line": -3.5}]}
    del review["products"]["total"]
    market, spread, total = market_cells("cfb", row, review, True)
    assert "no accepted moneyline quotes" in market
    assert "no quoted exact line" in spread
    assert "no saved total distribution" in total
    assert market_cells("cfb", row, review, False) == ("Unavailable (unverified forecast)",) * 3


def test_mutated_source_fields_fail_closed_before_any_direction_is_displayed():
    row, review = fixture("nba")
    quote(review, "margin", "HOME", 7, -110)
    for changes, reason in [
        ({"line": -7}, "DIFFER_FROM_LAW"),
        ({"side": "AWAY"}, "DIFFER_FROM_LAW"),
        ({"home": "Toledo"}, "MATCHUP_MISMATCH"),
        ({"retrieved": START}, "CLOCK_MISMATCH"),
        ({"source_sha256": ""}, "SHA256_REQUIRED"),
        ({"american_odds": True}, "INVALID_AMERICAN_ODDS"),
    ]:
        broken = deepcopy(review)
        broken["contracts"][0]["snapshot"].update(changes)
        with pytest.raises(ValueError, match=reason):
            market_cells("nba", row, broken, True)
    with pytest.raises(ValueError, match="ROW_BINDING"):
        market_cells("nba", dict(row, event_id="different"), review, True)


def test_equal_full_wins_show_both_exact_directions():
    row, review = fixture("cbb")
    row["distributions"]["margin"] = dict(support=[-9, -7, 3], masses=[.3, .4, .3])
    review.update(parent_row_sha256=D.digest(row), products=cbb_products(row))
    quote(review, "margin", "HOME", 7, -106)
    quote(review, "margin", "AWAY", -7, -114)
    spread = market_cells("cbb", row, review, True)[1]
    assert spread.startswith("Tie on full wins")
    assert "Buffalo +7 (-106) 30.0% win, 40.0% push" in spread
    assert "Toledo -7 (-114) 30.0% win, 40.0% push" in spread


def test_mls_quarter_market_discloses_half_outcomes_separately():
    row, review = fixture("mls")
    quote(review, "total", "UNDER", 43.25, 100)
    total = market_cells("mls", row, review, True)[2]
    assert "Under 43.25 (+100) 30.0% win, 0.0% push, 50.0% half-win" in total


def test_nfl_diagnostic_price_favorite_survives_unscored_moneyline_without_imputing_tie_mass():
    row, review = fixture("nfl")
    quote(review, "moneyline", "HOME", None, -200)
    quote(review, "moneyline", "AWAY", None, +160)
    review["exclusions"] = [
        {"record": c["snapshot"], "reason": "BINARY_WINNER_SETTLEMENT_REQUIRED"}
        for c in review.pop("contracts")
    ]
    review["contracts"] = []
    market = market_cells("nfl", row, review, True)[0]
    assert market.startswith("Buffalo 63.4% no-vig two-price share (tie terms unavailable)")
    review["exclusions"][0]["record"]["tie_policy"] = "REFUND"
    assert "63.4%" not in market_cells("nfl", row, review, True)[0]
    review["exclusions"][1]["record"]["tie_policy"] = "REFUND"
    assert market_cells("nfl", row, review, True)[0].startswith("Buffalo 63.4% no-vig on non-ties")
    review["exclusions"][1]["reason"] = "INPUT_CLOCK_ORDER"
    assert "no-vig" not in market_cells("nfl", row, review, True)[0]


def test_bad_or_unsupported_moneyline_stays_excluded_even_with_model_scoring_reason():
    row, review = fixture("nfl")
    quote(review, "moneyline", "HOME", None, -200, settlement="FIRST_HALF")
    quote(review, "moneyline", "AWAY", None, +160, settlement="FIRST_HALF")
    review["exclusions"] = [{"record": c["snapshot"], "reason": "BINARY_WINNER_SETTLEMENT_REQUIRED"}
                            for c in review.pop("contracts")]
    review["contracts"] = []
    assert "no-vig" not in market_cells("nfl", row, review, True)[0]


@pytest.mark.parametrize("league", SETTLEMENTS)
def test_full_price_snapshots_name_the_market_favorite_in_every_league(league):
    row, review = fixture(league)
    quote(review, "moneyline", "HOME", None, +150)
    quote(review, "moneyline", "AWAY", None, -175)
    if league == "mls":
        quote(review, "moneyline", "DRAW", None, +400)
    assert market_cells(league, row, review, True)[0].startswith(
        "Toledo 51.5% no-vig" if league == "mls" else "Toledo 61.4% no-vig")


def test_separate_snapshots_keep_distinct_spreads_totals_and_timestamps():
    row, review = fixture("cbb")
    quote(review, "margin", "HOME", 7, -110)
    quote(review, "total", "OVER", 43, -105)
    later = "2026-12-05T20:00:00Z"
    quote(review, "margin", "AWAY", +3, +100, retrieved=later)
    quote(review, "total", "OVER", 47.5, -105, retrieved=later)
    _, spread, total = market_cells("cbb", row, review, True)
    assert "Buffalo +7 (-110)" in spread and "Toledo +3 (+100)" in spread
    assert "Under 43 " in total and "Under 47.5 " in total
    assert all(RETRIEVED in cell and later in cell for cell in (spread, total))


def test_scored_refunding_moneyline_binds_decisive_native_head_and_push():
    row, review = fixture("nfl")
    row.update(model_p=.6, model_winner="Buffalo")
    review["parent_row_sha256"] = D.digest(row)
    quote(review, "moneyline", "AWAY", None, -110, tie_policy="REFUND")
    product = review["contracts"][0]
    product["probabilities"] = {"win":.38, "push":.05, "loss":.57}
    market_cells("nfl", row, review, True)
    product["probabilities"].update(win=.4, loss=.55)
    with pytest.raises(ValueError, match="MONEYLINE_WINNER_PROBABILITY_BINDING"):
        market_cells("nfl", row, review, True)


def test_no_vig_mass_checked_for_the_paired_snapshot(monkeypatch):
    row, review = fixture("nba")
    for side in ("HOME", "AWAY"):
        quote(review, "moneyline", side, None, -110)
    monkeypatch.setattr("scripts.card_market_directions.paired_price", lambda *args: {"p":.51})
    with pytest.raises(ValueError, match="PAIRED_NO_VIG_MASS"):
        market_cells("nba", row, review, True)


def test_aligned_external_range_review_and_missing_evidence():
    row, review = fixture("nfl")
    row.update(model_winner="Buffalo", model_p=.821)
    def cell():
        review["parent_row_sha256"] = D.digest(row)
        return market_cells("nfl", row, review, True, RETRIEVED)[0]
    quote(review, "moneyline", "HOME", None, -110, tie_policy="REFUND")
    q = review["contracts"][0]["snapshot"]
    a = dict(q, kind="external_forecast", provider="ESPN", observed=RETRIEVED, p_decisive=.872, clock_basis="PROVIDER")
    b = dict(a, provider="nfelo", p_decisive=1-.745, side="AWAY", source_sha256="c"*64)
    review["comparisons"] = [a,b]
    assert "Within review threshold" in cell()
    row["model_p"] = .922
    assert "Within review threshold" in cell()
    row["model_p"] = .93
    assert "OUTLIER" in cell() and "nfelo 74.5%" in cell()
    for change in (dict(provider="ESPN", p_decisive=1-.872), dict(observed=None),
                   dict(retrieved=START), dict(home="Other team"), dict(settlement="MISMATCH")):
        review["comparisons"] = [a,dict(b, **change)]
        assert "requires two comparable sources" in cell()
