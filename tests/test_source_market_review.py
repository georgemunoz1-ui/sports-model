"""Synthetic price joins only. These tests confer no pricing or grading authority."""
from hashlib import sha256
import json

import numpy as np
import pytest

from scripts.source_market_review import review, same_team

START = "2026-09-22T23:00:00Z"
CUTOFF = "2026-09-22T22:00:00Z"
CAPTURE = "2026-09-22T19:00:00Z"
LATE = "2026-09-23T00:00:00Z"


def game(**args):
    return dict(dict(league="CFB", event_id="a", home="Washington", away="Arizona State",
                     start=START, model_id="test", cutoff=CUTOFF, model_p_home=.7,
                     scores=np.array([[31, 21], [26, 16], [21, 27], [41, 23]], dtype=np.uint16),
                     forecast_sha256="a"*64), **args)


def price(**args):
    return dict(dict(league="CFB", provider_event_id=23, provider_status="6",
                     scheduled_start="2026-09-22T19:00:00-04:00", home="Washington Huskies",
                     away="Arizona State Sun Devils", sportsbook="betmgm", period="FG",
                     timestamp_captured=CAPTURE, timestamp_source=None, market="ML",
                     home_line_or_total=None, kind="REPORTED_OPEN", american={"home": -150, "away": 125}),
                **args)


def save(tmp, quotes, provider="SBR", raw=b"static", **args):
    name = "books" if provider == "SBR" else "specialists"
    folder = tmp/name
    folder.mkdir(exist_ok=True)
    (folder/"page").write_bytes(raw)
    page = dict(dict(league="CFB", status="PARSED", url="https://example.invalid",
                     file="page", sha256=sha256(raw).hexdigest(), provider=provider), **args)
    if provider == "SBR":
        page.update(quotes=quotes, retrieved=quotes[0]["timestamp_captured"])
    else:
        page.update(rows=quotes, retrieved_utc=CAPTURE)
    (folder/"report.json").write_text(json.dumps(dict(pages=[page])))


def test_signed_spreads_totals_and_push_mass(tmp_path):
    save(tmp_path, [price(), price(market="ATS", home_line_or_total=-10),
                    price(market="TOTAL", home_line_or_total=48, american={"over": -125, "under": 110})])
    forecast = game()
    before = forecast["scores"].copy()
    report = review(tmp_path, [forecast])
    json.dumps(report, allow_nan=False)
    assert report["summary"]["compared"] == 3
    ml, ats, total = report["rows"]
    assert ml["no_vig"]["home"] == pytest.approx(.6/(.6+100/225))
    assert ml["gap_pp"]["away"] == pytest.approx(-ml["gap_pp"]["home"])
    assert ats["counts"] == {"home": 1, "away": 1}
    assert ats["model"]["home"] == .5 and ats["push"] == .5
    assert total["counts"] == {"under": 1, "over": 2}
    assert total["push"] == .25 and total["model"]["over"] == pytest.approx(2/3)
    assert ml["model"]["home"] == .7 and ml["method"] == "NATIVE_WINNER"
    assert all(x["forecast_sha256"] == "a"*64 and x["source_sha256"] == sha256(b"static").hexdigest()
               and x["price_time"] is None and x["captured_at"] == CAPTURE for x in report["rows"])
    assert np.array_equal(before, forecast["scores"])
    assert report["action_authority"] is report["forecast_input"] is report["selection"] is False


@pytest.mark.parametrize("league", ["CFB", "CBB", "MLB", "NFL", "NHL", "NBA", "WNBA", "MLS"])
def test_league_specific_ml(tmp_path, league):
    p = {"home": -150, "away": 125}
    if league == "MLS":
        p["draw"] = 250
    save(tmp_path, [price(league=league, home="Alpha", away="Beta", american=p)], league=league)
    arr = [[3, 1], [1, 2], [1, 1]] if league in ("NFL", "MLS") else [[3, 1], [1, 2]]
    g = game(league=league, home="Alpha", away="Beta", scores=np.array(arr))
    row = review(tmp_path, [g])["rows"][0]
    assert sum(row["no_vig"].values()) == pytest.approx(1)
    if league == "MLS":
        assert row["model"]["draw"] == pytest.approx(1/3) and row["push"] == 0
    elif league == "NFL":
        assert row["model"]["home"] == .5 and row["push"] == pytest.approx(1/3)
    else:
        assert row["model"]["home"] == .7
    g["scores"] = None
    result = review(tmp_path, [g])["rows"][0]
    assert ("gap_pp" in result) == (league not in ("MLS", "NFL"))


@pytest.mark.parametrize("candidate", [
    game(home="Washington State"), game(league="NBA"), game(away="Arizona"),
    game(start=CUTOFF), game(away="Washington", home="Arizona State")
])
def test_never_join_by_clock_or_ambiguous_identity(tmp_path, candidate):
    save(tmp_path, [price()])
    assert not review(tmp_path, [candidate])["rows"]
    assert not review(tmp_path, [game(), game(event_id="b")])["rows"]
    assert same_team("CFB", "Miami (OH) RedHawks", "Miami OH")
    assert not same_team("CFB", "Miami", "Miami (OH)")


@pytest.mark.parametrize("cutoff", [None, "naive", "2026-09-22T22:00:00", START, LATE])
def test_unavailable_cutoff_retains_price_only(tmp_path, cutoff):
    save(tmp_path, [price()])
    row = review(tmp_path, [game(cutoff=cutoff)])["rows"][0]
    assert row["reason"] == "NO_PREGAME_CUTOFF" and row["no_vig"] and "gap_pp" not in row


def test_unusable_heads_raw_evidence_and_malformed_prices(tmp_path):
    save(tmp_path, [price(period="1H"), price(market="ATS", home_line_or_total=2.25),
                    price(market="ATS", home_line_or_total=-7), price(american={"home": 110})])
    rows = review(tmp_path, [game(scores=None)])["rows"]
    assert [x["reason"] for x in rows] == ["NO_PERIOD_LAW", "UNSUPPORTED_LINE",
                                          "NO_RETAINED_MODEL_LAW", "INCOMPLETE_PRICE_SET"]
    assert all("gap_pp" not in x for x in rows)
    (tmp_path/"books"/"page").write_bytes(b"tampered")
    with pytest.raises(ValueError, match="SOURCE_HASH_MISMATCH"):
        review(tmp_path, [game()])


def test_post_start_and_late_capture_labels(tmp_path):
    save(tmp_path, [price(timestamp_captured=LATE), price(timestamp_captured=LATE,
                                                           kind="PRESTART_RETRIEVAL_ONLY")])
    opening, latest = review(tmp_path, [game()])["rows"]
    assert opening["timing"] == "POST_START_RETRIEVAL" and opening["status"] == "DIAGNOSTIC"
    assert latest["reason"] == "STARTED_OR_UNKNOWN" and "gap_pp" not in latest
    save(tmp_path, [price(timestamp_captured=CUTOFF, kind="PRESTART_RETRIEVAL_ONLY")])
    assert review(tmp_path, [game(cutoff=CAPTURE)])["rows"][0]["timing"] == "AFTER_CUTOFF"


def test_sportsline_witness_no_averaging_and_alias_guard(tmp_path):
    save(tmp_path, [price()])
    raw = json.dumps([dict(__typename="CompetitionDTOTeam", id=str(i), league="NCAAF",
                           location=loc, nickName=nick) for i, loc, nick in [
                               (1, "Washington", "Huskies"), (2, "Arizona State", "Sun Devils")]],
                     separators=(",", ":")).encode()
    q = dict(book="mgm", home_id=1, away_id=2, event_id="99", period="FG", kind="REPORTED_OPEN",
             start=START, market="moneyline", american={"home": -160, "away": 130}, lines={})
    save(tmp_path, [q], "SportsLine", raw)
    result = review(tmp_path, [game()])
    assert len(result["conflicts"]) == 1 and result["conflicts"][0]["operator"] == "betmgm"
    first, second = result["rows"]
    assert first["conflict"] and second["conflict"] and first["gap_pp"] != second["gap_pp"]
    save(tmp_path, [dict(q, home_id=8)], "SportsLine", raw)
    assert review(tmp_path, [game()])["summary"]["compared"] == 1


def test_display_rows_stay_held(tmp_path):
    q = dict(book="Circa", home="Washington Huskies", away="Arizona ST Sun Devils",
             event_id="20260922CFB00237", period="FG", kind="RAW_DISPLAY_ONLY",
             clock_label="▶ 7:40 PM ET ET OPEN", opening_display={"ml": "+150"})
    save(tmp_path, [q], "VSiN")
    row = review(tmp_path, [game()])["rows"][0]
    assert row["reason"] == "DISPLAY_START_MISMATCH" and "gap_pp" not in row


def test_one_sided_opening_display_is_a_warning_only(tmp_path):
    save(tmp_path, [price(market="ATS", home_line_or_total=-3.5)])
    q = dict(book="BetMGM", home="Washington Huskies", away="Arizona ST Sun Devils",
             event_id="20260922CFB00237", period="FG", kind="RAW_DISPLAY_ONLY",
             clock_label="▶ 7:00 PM ET ET OPEN", opening_display={"spread": "+4.5 -110"})
    save(tmp_path, [q], "VSiN")
    r = review(tmp_path, [game()])
    assert r["summary"]["compared"] == 1 and r["summary"]["conflicts"] == 0
    assert r["summary"]["compared_by_provider"] == {"SBR": 1}
    assert r["display_discrepancies"][0]["witnesses"][0]["line"] == -3.5
    assert r["rows"][1]["reason"] == "UNDATED_DISPLAY_ONLY"


@pytest.mark.parametrize("scores", [np.empty((0, 2)), [[30, 30]], [[32.5, 11]], [[-1, 8]],
                                    [[float("nan"), 9]], [[3, 1, 1]]])
def test_bad_scores_cannot_create_comparison(tmp_path, scores):
    save(tmp_path, [price(market="ATS", home_line_or_total=-5)])
    r = review(tmp_path, [game(scores=scores)])
    assert not r["summary"]["compared"] and "gap_pp" not in r["rows"][0]


def test_standard_library_vsin_parser_keeps_cells_and_period_separate():
    from datetime import date
    from scripts.capture_specialist_boards import vsin

    html = b"""<table>
        <thead><tr><th colspan="3" class="sp-book-group"><a>Circa</a></th></tr></thead>
        <tbody class="sp-tbody-fg">
        <tr class="sp-row-open"><td><button class="sp-detail-btn"
          onclick="openGameDetail('20260922CFB00123')">&#9654;</button>7:00 PM ET</td>
          <td><span>+4.5</span><span>-110</span></td><td>+175</td><td>49</td></tr>
        <tr><td class="sp-cell-game-road">Road &amp; Co.</td><td>+5.5</td><td>-</td><td>47 o -105</td></tr>
        <tr><td class="sp-cell-game-home">Home</td><td>-5.5</td><td>-200</td><td>47 u -110</td></tr>
        </tbody></table>"""
    day = date(2026, 9, 22)
    row, = vsin(html, "CFB", day)["rows"]
    assert row["period"] == "FG" and row["book"] == "Circa"
    assert row["clock_label"] == "▶ 7:00 PM ET"
    assert row["opening_display"]["spread"] == "+4.5 -110"
    assert row["away"] == "Road & Co." and row["away_display"]["ml"] is None
    assert vsin(html.replace(b"tbody-fg", b"tbody-1h"), "CFB", day)["rows"][0]["period"] == "1H"
    assert vsin(html, "CFB", date(2026, 9, 23))["holds"] == {"OTHER_DATE": 1}
    with pytest.raises(ValueError, match="SIDE"):
        vsin(html.replace(b"game-road", b"game-home"), "CFB", day)
    with pytest.raises(ValueError, match="TABLE_WIDTH"):
        vsin(html.replace(b"<td>+175</td>", b""), "CFB", day)
    with pytest.raises(ValueError, match="BOOK_HEADER"):
        vsin(html.replace(b'colspan="3"', b'colspan="2"'), "CFB", day)
    with pytest.raises(ValueError, match="DUPLICATE_EVENT"):
        vsin(html + html, "CFB", day)


@pytest.mark.parametrize("provider,expected", [
    ("VegasInsider","https://schema.org/EventScheduled"), ("BettingPros","scheduled")])
def test_current_exact_book_pair_reaches_review_only_with_verified_time_and_status(tmp_path, provider, expected):
    q = dict(event_id=41, home="Washington Huskies", away="Arizona State Sun Devils",
             book="DraftKings", period="FG", start=START, timestamp_captured=CAPTURE, quote_time=None,
             kind="PRESTART_RETRIEVAL_ONLY", provider_status=expected, market="spread",
             lines={"home":-9.5, "away":9.5}, american={"home":-108, "away":-112})
    for patch, reason in [({},None), ({"provider_status":"closed"}, "STARTED_OR_UNKNOWN"),
                          ({"timestamp_captured":LATE}, "CAPTURE_CLOCK_MISMATCH"),
                          ({"lines":{"home":-9.5,"away":9}}, "UNPAIRED_LINE")]:
        save(tmp_path,[q|patch],provider)
        row, = review(tmp_path,[game()])["rows"]
        assert row.get("reason") == reason
        assert ("gap_pp" in row) == (reason is None)
        if not reason:
            assert row["timing"] == "CAPTURED_BY_CUTOFF" and row["price_time"] is None
            assert row["line"] == -9.5 and row["operator"] == "draftkings"


def test_southeastern_louisiana_and_reversed_pair(tmp_path):
    assert same_team("CBB","SE Louisiana Lions","Southeastern Louisiana Lions")
    assert not same_team("CBB","SE Louisiana Lions","Louisiana Ragin' Cajuns")
    save(tmp_path, [price(home="Arizona State",away="Washington")])
    result = review(tmp_path, [game()])
    assert not result["rows"] and result["holds"]["SBR_REVERSED_ORIENTATION"] == 1
