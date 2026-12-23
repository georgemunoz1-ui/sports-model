"""Synthetic public board fixtures. No network or private service required."""
from copy import deepcopy
from datetime import date
import json
import pytest

from scripts.source_bettingpros import parse, urls

DAY = date(2026, 12, 23)
CAPTURE = "2026-12-23T03:45:00Z"


def board(market="spread"):
    teams = [dict(id=key, name=team, team=dict(city=city, abbreviation=key))
             for key, team, city in (("CLE", "Cavaliers", "Cleveland"), ("WAS", "Wizards", "Washington"))]
    event = dict(id=17, sport="NBA", home="WAS", visitor="CLE", participants=teams,
                 scheduled="2026-12-24 00:00:00", status="scheduled")
    mid = dict(spread=129, total=128, moneyline=127)[market]
    meta = dict(id=mid, sport="NBA", category="game-odds", period="game", slug=market, active=True)
    selections = []
    for i, team in enumerate(teams):
        label = ["over", "under"][i] if market == "total" else ""
        value = {"spread": [-7.5, 7.5][i], "total": 221, "moneyline": 1}[market]
        line = dict(id=f"10_id{i}", main=True, is_off=False, active=True, cost=[-115, 105][i],
                    updated="2026-12-23 03:42:06", line=value)
        selections.append(dict(active=True, participant=None if label else team["id"],
                               selection=label, short_label=label.title() if label else team["id"],
                               books=[dict(id=10, lines=[line])]))
    offer = dict(event_id=17, market_id=mid, active=True, participants=deepcopy(teams[::-1]), selections=selections)
    return dict(sport="NBA", events=dict(_parameters=dict(sport="NBA", date=DAY.isoformat()), events=[event]),
                offers=[offer], markets=[meta], books=[dict(id=10, display_name="FanDuel")])


def run(data, market="spread", retrieved=CAPTURE, league="NBA"):
    raw = '<script type="application/json" class="island-props">' + json.dumps(data) + '</script>'
    return parse(raw.encode(), league, DAY, retrieved, market)


def test_urls():
    assert urls("NHL", DAY)["BettingPros-spread"].endswith("/nhl/odds/puck-line/?date=2026-12-23")
    assert "/mlb/odds/run-line/" in urls("MLB", DAY)["BettingPros-spread"]
    assert "/ncaaf/odds/total/" in urls("CFB", DAY)["BettingPros-total"]
    assert "/ncaab/odds/moneyline/" in urls("CBB", DAY)["BettingPros-moneyline"]
    assert not urls("MLS", DAY)


@pytest.mark.parametrize("market", ["spread", "total", "moneyline"])
def test_complete_pairs(market):
    data = board(market)
    data["offersPagination"] = {"total_items": 5}
    output = run(data, market)
    assert output["holds"] == {"PARTIAL_PAGE": 1}
    row, = output["rows"]
    assert row["period"] == "FG" and row["market"] == market
    assert row["book"] == "FanDuel" and row["provider_book_id"] == 10
    assert row["timestamp_captured"] == CAPTURE and row["quote_time"] is None
    assert row["start"] == "2026-12-24T00:00:00Z" and row["provider_status"] == "scheduled"
    assert row["home"] == "Washington Wizards" and row["away"] == "Cleveland Cavaliers"
    assert row["kind"] == "PRESTART_RETRIEVAL_ONLY"
    side = "over" if market == "total" else "away"
    assert row["american"][side] == -115 and row["side_update_labels"][side] == "2026-12-23 03:42:06"
    assert row["lines"] == {"spread": {"away": -7.5, "home": 7.5}, "moneyline": {},
                            "total": {"over": 221, "under": 221}}[market]


@pytest.mark.parametrize("target,field,value", [
    ("event", "sport", "NFL"), ("event", "status", "inprogress"), ("event", "status", None),
    ("event", "scheduled", "2026-12-24 05:00:00"), ("event", "visitor", "WAS"),
    ("offer", "active", False), ("offer", "market_id", 128), ("offer", "event_id", 18),
    ("offer", "participants", []), ("selection", "participant", "WAS"), ("selection", "active", False),
    ("book", "display_name", "Consensus"), ("selection", "books", []),
    ("line", "active", False), ("line", "main", False), ("line", "is_off", True),
    ("line", "cost", 91), ("line", "line", -7), ("line", "id", "12_xyz"),
])
def test_reject_unverified_pairs(target, field, value):
    data = board()
    offer = data["offers"][0]
    selection = offer["selections"][0]
    objects = dict(event=data["events"]["events"][0], offer=offer, selection=selection,
                   book=data["books"][0], line=selection["books"][0]["lines"][0])
    objects[target][field] = value
    result = run(data)
    assert not result["rows"] and result["holds"]


@pytest.mark.parametrize("book_id", [0, 60, 68, 73])
def test_no_consensus_or_exchange(book_id):
    data = board()
    data["books"][0]["id"] = book_id
    for side in data["offers"][0]["selections"]:
        side["books"][0]["id"] = book_id
        side["books"][0]["lines"][0]["id"] = f"{book_id}_line"
    assert not run(data)["rows"]


def test_timing_and_period():
    data = board()
    assert not run(data, retrieved="2026-12-23T19:00:00-05:00")["rows"]
    with pytest.raises(ValueError):
        run(data, retrieved="2026-12-23 13:10:00")
    data["markets"][0]["period"] = "half"
    with pytest.raises(ValueError, match="MARKET_SCHEMA"):
        run(data)


def test_weekly_still_requires_exact_event_day():
    data = board()
    data["sport"] = data["markets"][0]["sport"] = data["events"]["events"][0]["sport"] = "NFL"
    data["events"]["_parameters"] = dict(sport="NFL", week="16", date=None)
    data["offers"][0]["market_id"] = data["markets"][0]["id"] = 3
    assert len(run(data, league="NFL")["rows"]) == 1
    data["events"]["events"][0]["scheduled"] = "2026-12-24 06:00:00"
    assert not run(data, league="NFL")["rows"]
