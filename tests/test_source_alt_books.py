"""Synthetic, fully offline checks for scheduled price extraction."""
from datetime import date
import json

import pytest

from scripts.source_alt_books import current, vegas, STATUS


DAY = date(2026, 12, 23)
EARLY = "2026-12-23T23:30:00Z"
START = "2026-12-24T00:00:00Z"


def sportsline(ids=True):
    teams = [dict(__typename="CompetitionDTOTeam", id=str(i), league="NBA",
                  location=loc, nickName=nick, abbr=abbr)
             for i, loc, nick, abbr in [(1, "Alpha", "Falcons", "ALP"), (2, "Beta", "Bears", "BET")]]
    sides = {}
    for side, i, line in [("home", 1, "-3.5"), ("away", 2, "+3.5")]:
        sides[side] = dict(source="MARKET", bookId="30", bookName="DraftKings",
                           enabled=True, timestamp=None, type="POINT_SPREAD", side=side.upper(),
                           value=line, teamId=i if ids else None, outcomeOdds="-110",
                           openingOutcomeOdds="-210", openingValue="-8")
    event = dict(__typename="OddsCompetitionDTO", id="17", abbr="NBA_20261223_BET@ALP",
                 league="NBA", homeTeamId=1, awayTeamId=2, competitionStatus="SCHEDULED",
                 homeTeam={"__ref": "CompetitionDTOTeam:1"}, awayTeam={"__ref": "CompetitionDTOTeam:2"},
                 scheduledTime=START, sportsBookOdds={"draftkings": {"spread": sides}})
    return teams + [event]


def read(data, clock=EARLY, day=DAY):
    return current(json.dumps(data, separators=(",", ":")).encode(), "NBA", day, clock)["rows"]


@pytest.mark.parametrize("ids", [True, False])
def test_sportsline_bound_event_and_quote(ids):
    rows = read(sportsline(ids))
    q, = rows
    assert q["book"] == "draftkings" and q["home"] == "Alpha Falcons"
    assert q["american"] == {"home": -110, "away": -110} and q["lines"]["home"] == -3.5
    assert q["kind"] == "PRESTART_RETRIEVAL_ONLY" and q["quote_time"] is None
    assert q["team_binding"] == ("EXPLICIT_IDS" if ids else "EVENT_REFS_AND_DATED_LABEL")
    assert not read(sportsline(ids), START)
    assert not read(sportsline(ids), day=date(2026, 12, 24))


@pytest.mark.parametrize("key,val", [
    ("side", "AWAY"), ("teamId", 2), ("teamId", None), ("bookName", "MGM"), ("bookId", "34"),
    ("enabled", False), ("timestamp", "unknown"), ("value", "3.5"), ("outcomeOdds", None),
    ("source", "SIM"), ("type", "OVER_UNDER"),
])
def test_partial_or_conflicting_quote_is_held(key, val):
    data = sportsline()
    data[-1]["sportsBookOdds"]["draftkings"]["spread"]["home"][key] = val
    assert not read(data)


@pytest.mark.parametrize("key,val", [
    ("competitionStatus", "IN_PROGRESS"), ("competitionStatus", "DELAYED"),
    ("homeTeam", {"__ref": "CompetitionDTOTeam:2"}), ("abbr", "NBA_20261223_ALP@BET"),
])
def test_missing_ids_do_not_override_inconsistent_events(key, val):
    data = sportsline(False)
    data[-1][key] = val
    assert not read(data)


def board():
    meta = {"@type": "SportsEvent", "identifier": 100, "eventStatus": STATUS,
            "name": "Bears @ Falcons", "awayTeam": {"name": "BET Bears", "sport": "NBA"},
            "homeTeam": {"name": "ALP Falcons", "sport": "NBA"}, "startDate": START}
    doc = ['<script type="application/ld+json">'+json.dumps(meta)+'</script>',
           '<div id="full" class="matchup-odds-table-period-full"><table class="odds-table"><thead><tr>']
    for name in ("Open", "DraftKings", "Consensus", ""):
        doc.append(f'<th class="book-pinup">{name}</th>')
    doc.append('</tr></thead>')
    for market in ("moneyline", "spread", "total"):
        doc.append(f"""<tbody id="odds-table-{market}--0"><tr>
        <td class="game-time" data-content='[content path="/nba/events/100/odds/"]'>
        <span data-role="localtime" data-value="{START}"></span></td>
        <th>Open</th><th><img alt="draftkings"></th><th><img alt="Consensus"></th></tr>""")
        for city, nick, abbr, ml, ats, total in [
                ("Beta", "Bears", "BET", "+130", "+3.5", "o220"),
                ("Alpha", "Falcons", "ALP", "-150", "-3.5", "u220")]:
            doc.append(f"""<tr><td class="game-team"><img alt="{city} {nick}">
            <a class="team-name" data-abbr="{abbr}" aria-label="{nick}"></a></td>
            <td class="game-odds"><span class="data-moneyline">-999</span></td><td class="game-odds">""")
            if market == "moneyline":
                doc.append(f'<span class="data-moneyline">{ml}</span>')
            else:
                line = total if market == "total" else ats
                doc.append(f'<span class="data-value">{line}</span><small class="data-odds">-110</small>')
            doc.append('</td><td class="game-odds"></td><td class="game-odds blank"></td></tr>')
        doc.append('<tr><td class="game-links"></td></tr></tbody>')
    return "".join(doc + ['</table></div>']).encode()


def test_vegas_two_teams_three_markets_only_one_actual_book():
    ml, ats, total = vegas(board(), "NBA", DAY, EARLY)["rows"]
    assert ml["event_id"] == "100" and ml["status"] == STATUS
    assert ml["american"] == {"home": -150, "away": 130}
    assert ats["lines"] == {"home": -3.5, "away": 3.5}
    assert total["lines"] == {"over": 220, "under": 220}
    assert all(q["book"] == "draftkings" for q in (ml, ats, total))
    assert not vegas(board(), "NBA", DAY, START)["rows"]


@pytest.mark.parametrize("a,b", [
    (b"EventScheduled", b"EventPostponed"), (b'img alt="draftkings"', b'img alt="FanDuel"'),
    (b'data-abbr="BET"', b'data-abbr="ALP"'), (b"/events/100/", b"/events/198/"),
    (b'data-value="2026-12-24T00:', b'data-value="2026-12-24T01:'),
])
def test_vegas_unmatched_clock_status_side_or_book_rejected(a, b):
    assert not vegas(board().replace(a, b), "NBA", DAY, EARLY)["rows"]


def test_vegas_market_isolation_and_unknown_period():
    rows = vegas(board().replace(b"u220", b"u221"), "NBA", DAY, EARLY)["rows"]
    assert [r["market"] for r in rows] == ["moneyline", "spread"]
    with pytest.raises(ValueError, match="NO_FULL_GAME_BOARD"):
        vegas(board().replace(b'id="full"', b'id="half"'), "NBA", DAY, EARLY)
