"""Cross-document date, market and participant binding. No external requests."""
import json
from datetime import date

import pytest

from scripts.source_scoresandodds import parse, urls

DAY = date(2026, 12, 23)
STAMP = "2026-12-23T04:00:00Z"
STATUS = "https://schema.org/EventScheduled"


def example(book="draftkings"):
    def team(name):
        return {"@type": "SportsTeam", "name": name, "sport": "NCAAB"}
    game = {"@type": "SportsEvent", "name": "NJIT @ Wagner", "identifier": 1234,
            "awayTeam": team("NJIT Highlanders"), "homeTeam": team("WAG Seahawks"),
            "url": "https://www.scoresandodds.com/ncaab/njit-vs-wagner", "eventStatus": STATUS,
            "startDate": "2026-12-23T19:00:00-05:00"}
    html = ('<table data-role="sorter" class="odds-table game-table divided"><thead>'
            f'<tr><th></th><th class="book-logo"><img src="/icn-{book}.png" alt="{book}"/></th></tr></thead>')
    for market, values in [("spread", ["+2.5", "-2.5"]), ("total", ["o131.5", "u131.5"]),
                           ("moneyline", ["+125", "-150"])]:
        html += f'<tbody id="odds-table-{market}--0">'
        for i, name in enumerate(["NJIT", "Wagner"]):
            html += "<tr>"
            if not i:
                html += ('<td class="game-time"><a href="/ncaab/njit-vs-wagner" data-role="localtime" '
                         'data-value="2026-12-24T00:00:00Z"></a></td>')
            html += (f'<td class="game-team" data-event="ncaab/1234" data-market="{market}">'
                     f'<a href="/ncaab/teams/{name}" aria-label="{name}"></a></td><td class="game-odds">')
            if market == "moneyline":
                html += f'<span class="data-moneyline">{values[i]}</span>'
            else:
                html += f'<span class="data-value">{values[i]}</span><small class="data-odds"> -110 </small>'
            html += '</td></tr>'
        html += '</tbody>'
    return html + "</table>", game


def run(html, game, capture=STAMP):
    events = '<script type="application/ld+json">' + json.dumps(game) + '</script>'
    return parse(html.encode(), events.encode(), "CBB", DAY, capture)


def test_bound_grid():
    odds, events = urls("CBB", DAY)
    assert odds.endswith("/ncaab/odds?date=2026-12-23")
    assert events.endswith("/ncaab?date=2026-12-23")
    assert urls("MLS", DAY) is None
    result = run(*example())
    assert not result["holds"]
    spread, total, ml = result["rows"]
    assert spread["home"] == "Wagner Seahawks" and spread["away"] == "NJIT Highlanders"
    assert spread["provider_status"] == STATUS and spread["book"] == "draftkings"
    assert spread["lines"] == {"away": 2.5, "home": -2.5}
    assert spread["kind"] == "PRESTART_RETRIEVAL_ONLY" and spread["quote_time"] is None
    assert total["lines"] == {"over": 131.5, "under": 131.5}
    assert ml["american"] == {"away": 125, "home": -150}


@pytest.mark.parametrize("key,bad", [("eventStatus", None), ("eventStatus", "Cancelled"), ("identifier", 12),
                                     ("startDate", "2026-12-23T19:05:00-05:00"),
                                     ("url", "https://www.scoresandodds.com/ncaab/other"),
                                     ("name", "Wagner @ NJIT")])
def test_require_second_page(key, bad):
    html, game = example()
    game[key] = bad
    assert not run(html, game)["rows"]


@pytest.mark.parametrize("before,after", [("ncaab/1234", "ncaab/1235"), ("+2.5", "+3.5"),
                                        ("u131.5", "o131.5"), ("-150", ""), ("-110", "sao-qs-web-live"),
                                        ('data-market="spread"', 'data-market="total"'),
                                        ('aria-label="NJIT"', 'aria-label="Elsewhere"')])
def test_one_bad_pair(before, after):
    html, game = example()
    assert len(run(html.replace(before, after, 1), game)["rows"]) == 2


def test_reject_exchange_and_wrong_clock():
    assert not run(*example("kalshi"))["rows"]
    assert not run(*example(), capture="2026-12-24T00:00:00Z")["rows"]
    html, game = example()
    game["startDate"] = "2026-12-24T00:00:00-05:00"
    assert not run(html.replace("00:00:00Z", "05:00:00Z"), game)["rows"]


def test_conflicting_logo():
    html, game = example()
    with pytest.raises(ValueError, match="BOOK_LOGO"):
        run(html.replace("icn-draftkings", "icn-betmgm"), game)


def test_blank_requires_both_documents_and_exact_date():
    def page(suffix):
        return (f'<meta property="og:url" content="/nba{suffix}?date={DAY}" />'
                '<div class="module-body blank-slate"> <h3>There are no games scheduled today.').encode()
    table='<table data-role="sorter" class="odds-table game-table ">'
    table+="".join(f'<tbody id="odds-table-{k}--0"> </tbody>' for k in ("spread","total","moneyline"))
    grid,events=page("/odds")+(table+"</table>").encode(),page("")
    with pytest.raises(ValueError):
        parse(grid.replace(b" </tbody>",b"<td>150</td></tbody>"),events,"NBA",DAY,STAMP)
    assert parse(grid,events,"NBA",DAY,STAMP)==dict(rows=[],holds={"EXPLICIT_EMPTY_BOARD":1},page_events=0)
    for wrong in (b"",grid,events+b"SportsEvent",events.replace(b"12-23",b"12-24")):
        with pytest.raises(ValueError):
            parse(grid,wrong,"NBA",DAY,STAMP)
    with pytest.raises(ValueError):
        parse(grid,events,"CBB",DAY,STAMP)
