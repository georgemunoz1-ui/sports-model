"""Offline checks. All game and price examples below are synthetic."""
import datetime as dt
import hashlib
import json

import pytest

from scripts import capture_public_book_board as sbr
from scripts import capture_source_schedules as sources
from scripts import capture_specialist_boards as boards

DAY = dt.date(2026, 12, 22)
KICK = "2026-12-23T01:30:00Z"
EARLY = "2026-12-23T01:00:00Z"


def slate(**changes):
    price = dict(homeOdds=-105, awayOdds=-115, homeSpread=-1.5, awaySpread=1.5)
    view = dict(gameId=101, sportsbook="sample", viewType="PointspreadDataOpeningAndLatestOddsDataView",
                openingLine=price, currentLine=price)
    game = dict(gameId=101, leagueName="NCAAF", startDate=KICK, status="6",
                homeTeam=dict(fullName="Alpha"), awayTeam=dict(fullName="Beta"))
    table = dict(sportsbooks=[dict(machineName="sample")], gameRows=[dict(gameView=game, oddsViews=[view])])
    page = dict(league="NCAAF", stringScope="", oddsTables=[dict(league="NCAAF", oddsTableModel=table)])
    query = dict(date=str(DAY), league="college-football")
    query.update(changes.get("query", {}))
    game.update(changes.get("game", {}))
    view.update(changes.get("view", {}))
    payload = json.dumps(dict(query=query, props=dict(pageProps=page)))
    raw = ('<script id="__NEXT_DATA__">'+payload+'</script>').encode()
    return sbr.parse(raw, "CFB", "ATS", "FG", str(DAY), changes.get("retrieved", EARLY))


def test_no_backfill_of_latest():
    assert [r["kind"] for r in slate()["quotes"]] == ["REPORTED_OPEN", "PRESTART_RETRIEVAL_ONLY"]
    assert [r["kind"] for r in slate(retrieved=KICK)["quotes"]] == ["REPORTED_OPEN"]
    assert len(slate(game={"status": "4"})["quotes"]) == 1
    assert not slate(game={"startDate": "2026-12-24T01:30:00Z"})["quotes"]


@pytest.mark.parametrize("params", [
    {"query": {"date": "2026-12-23"}}, {"query": {"oddsScope": ["1st-half"]}},
    {"view": {"sportsbook": "unknown"}}, {"retrieved": "2026-12-22T20:00:00"},
])
def test_hold_source_mismatch(params):
    with pytest.raises(ValueError):
        slate(**params)


@pytest.mark.parametrize("value", [True, -95, 0, None])
def test_bad_price(value):
    with pytest.raises(ValueError):
        sbr.pair(dict(homeOdds=value, awayOdds=-105), "ML", "NBA")


def test_football_sign_and_soccer_draw():
    with pytest.raises(ValueError):
        sbr.pair(dict(homeSpread=-3, awaySpread=-3, homeOdds=-105, awayOdds=-110), "ATS", "NFL")
    with pytest.raises(ValueError):
        sbr.pair(dict(homeOdds=-120, awayOdds=210), "ML", "MLS")
    p = sbr.pair(dict(homeOdds=-120, awayOdds=210, drawOdds=270), "ML", "MLS")
    assert p["american"]["draw"] == 270


def test_reject_rolling_season_and_placeholder():
    raw = {"leagueSchedule": {"seasonYear": "2027", "gameDates": []}}
    with pytest.raises(ValueError, match="SEASON_MISMATCH"):
        sources.parse(json.dumps(raw).encode(), "WNBA", DAY)
    g = dict(gameId="00012", homeTeam=dict(teamId=2), awayTeam=dict(teamId=1),
             gameDateTimeUTC=KICK, gameTimeUTC="1900-01-01T00:00:00Z")
    data = dict(leagueSchedule=dict(seasonYear="2026", gameDates=[dict(games=[g])]))
    assert sources.parse(json.dumps(data).encode(), "WNBA", DAY)[0]["provider_id"] == "00012"


def test_ambiguous_event():
    g = dict(id=2, awayTeam=dict(id=4), homeTeam=dict(id=3), startTimeUTC=KICK)
    with pytest.raises(ValueError, match="EVENT_IDENTITY"):
        sources.parse(json.dumps(dict(games=[g, g], currentDate=str(DAY))).encode(), "NHL", DAY)


def test_sportsline_excludes_draw_singleton_and_wrong_team():
    odds = dict(home=dict(side="HOME", teamId=1, openingOutcomeOdds="-120"),
                away=dict(side="AWAY", teamId=2, openingOutcomeOdds="+110"))
    g = dict(__typename="OddsCompetitionDTO", id=100, league="NBA", scheduledTime=KICK, abbr="test",
             competitionStatus="SCHEDULED", homeTeamId=1, awayTeamId=2, sportsBookOdds=dict(example=dict(moneyline=odds)))
    def check():
        return boards.sportsline(json.dumps(g, separators=(",", ":")).encode(), "NBA", DAY)["rows"]
    assert len(check()) == 1
    odds["draw"] = dict(openingOutcomeOdds="+500")
    assert not check()
    del odds["draw"]
    odds["home"]["teamId"] = 2
    assert not check()
    del odds["home"]
    assert not check()


def test_raw_binding():
    url = boards.addresses("NBA")["SportsLine"]
    receipt = dict(url=url, final_url=url, sha256=hashlib.sha256(b"a").hexdigest(), retrieved_utc=EARLY)
    with pytest.raises(ValueError, match="CONTENT"):
        boards.extract(b"b", receipt, "NBA", "SportsLine", DAY)
    assert all("espn" not in u for u in sources.routes(DAY).values())


def test_no_first_half_fabricated_from_missing_cells():
    pytest.importorskip("bs4")
    def row(label, value):
        return f'<td class="sp-cell-game-{label}">{value}</td><td>-</td><td>-</td><td>-</td>'
    body = ('<table><thead><tr><th class="sp-book-group" colspan="3">Test</th></tr></thead>'
            '<tbody class="sp-tbody-1h"><tr class="sp-row-open"><td>'
            '<button class="sp-detail-btn" onclick="openGameDetail(\'20261222CFB00012\')">time</button>'
            '</td><td>-</td><td>-</td><td>-</td></tr><tr>'+row("road", "A")+'</tr><tr>'+
            row("home", "B")+'</tr></tbody></table>')
    result = boards.vsin(body.encode(), "CFB", DAY)
    assert result["holds"]["EMPTY_PANEL"] == 1 and not result["rows"]


def test_scheduled_routes_exclude_legacy_displays_and_pin_parsers():
    assert set(boards.LEAGUES) == set(sbr.LEAGUES)
    for league in boards.LEAGUES:
        urls = boards.addresses(league, DAY)
        if league == "MLS":
            assert urls == {"BettingPros-mls": f"https://www.bettingpros.com/soccer/matchups/?date={DAY}"}
            continue
        assert "VegasInsider" in urls and all("vsin" not in u.lower() for u in urls.values())
        assert len([v for k,v in urls.items() if k.startswith("BettingPros-") and str(DAY) in v]) == 3
        assert len(set(urls.values())) == len(urls)
    assert len(boards.parser_hashes()) == 4
    assert f"season={DAY.year}&regionId=1" in sources.routes(DAY)["WNBA"]


def test_scoresandodds_context_is_required_and_must_precede_the_quote():
    odds, events = boards.sao.urls("CBB",DAY)
    def receipt(url, raw, now):
        return dict(url=url, final_url=url, http=200, retrieved_utc=now,
                    sha256=hashlib.sha256(raw).hexdigest())
    doc = receipt(odds,b"odds",EARLY)
    doc["schedule"] = receipt(events,b"context",EARLY)
    with pytest.raises(ValueError,match="SCHEDULE_CONTENT"):
        boards.extract(b"odds",doc,"CBB","ScoresAndOdds",DAY,b"other")
    doc["schedule"]["retrieved_utc"] = KICK
    with pytest.raises(ValueError,match="SCHEDULE_CLOCK"):
        boards.extract(b"odds",doc,"CBB","ScoresAndOdds",DAY,b"context")
