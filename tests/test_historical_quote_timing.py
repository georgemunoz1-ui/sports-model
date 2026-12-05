from datetime import datetime, timedelta, timezone

import pytest

from harness import backtest_causal as backtest

history = backtest.market_history
START = datetime(2026, 12, 4, 22, tzinfo=timezone.utc)


def clock(minutes):
    return (START + timedelta(minutes=minutes)).isoformat()


def quote(source=-10, capture=-9, **changes):
    values = dict(event_id="A", league="NBA", start_time_utc=clock(0),
                  home_team="Home", away_team="Away", sportsbook="novig",
                  market_type="spread", outcome="Home", point=1.5, american_price=-110,
                  snapshot_time_utc=clock(source), timestamp_captured=clock(capture) if capture is not None else None,
                  source="fixture", line_kind="BEST_AVAILABLE")
    return history.make_history_record(**{**values, **changes})


def test_historical_retrieval_or_absent_clock_is_unavailable_for_pregame_use():
    valid = quote()
    late = quote(-20, 1)
    missing = quote(-10, None)
    with pytest.raises(history.TemporalFirewallError) as error:
        history.pregame_read([late, missing], clock(-5))
    assert {x["code"] for x in error.value.refused} == {history.TEMPORAL_VIOLATION, history.UNKNOWN_CAPTURE}
    rows = [late, missing, valid, quote(-7, -7, line_kind="CLOSING")]
    assert backtest.entry_line(rows, clock(-5), "novig", "spread", "Home") is valid
    assert backtest.entry_line(rows, clock(0), "novig", "spread", "Home") is None
    assert backtest.entry_executable(rows, clock(-20), "novig", "spread", "Home", 0) is valid


def test_entry_is_ordered_by_availability_and_cannot_read_another_event():
    first_seen = quote(-7, -6)
    older_but_delayed = quote(-12, -4)
    other = quote(-14, -14, event_id="B")
    rows = [older_but_delayed, other, first_seen]
    with pytest.raises(ValueError, match="AMBIGUOUS_EVENT"):
        backtest.entry_executable(rows, clock(-16), "novig", "spread", "Home")
    assert backtest.entry_executable(rows, clock(-16), "novig", "spread", "Home", event_id="A") is first_seen


def test_consensus_requires_matching_points_for_a_price_and_prestart_clocks():
    valid = quote(-4, -3)
    rows = [valid, quote(0, 0, sportsbook="at_tip"), quote(-2, 0, sportsbook="late"),
            quote(-3, None, sportsbook="missing"), quote(-2, -2, event_id="B")]
    args = (clock(0), "spread", "Home")
    assert backtest.closing_line(rows, *args, event_id="A")[0] is valid
    single = backtest.consensus_close(rows, *args, event_id="A")
    assert single["books"] == ["novig"]
    assert single["benchmark_type"] == "OBSERVED_PRESTART_WINDOW"
    assert single["consensus_price"] == -110
    paired = backtest.consensus_close([valid, quote(sportsbook="second", american_price=110)], *args)
    assert paired["consensus_price"] == pytest.approx(100.454545)
    alternate = quote(-2, -2, sportsbook="second", point=2.5)
    mixed = backtest.consensus_close([valid, alternate], *args)
    assert mixed["consensus_price"] is None and mixed["point_range"] == [1.5, 2.5]
    assert backtest.clv(valid, alternate)["clv_implied"] is None
    same = dict(valid, start_time_utc="2026-12-04T22:00:00Z")
    assert backtest.clv(valid, same)["clv_implied"] == 0
    with pytest.raises(ValueError, match="ordered prestart"):
        backtest.clv(valid, quote(-1, 1))
    with pytest.raises(ValueError, match="event_id"):
        backtest.clv(valid, rows[-1])
