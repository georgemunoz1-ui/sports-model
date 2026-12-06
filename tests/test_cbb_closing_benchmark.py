import hashlib
import json

import pytest

from scripts import capture_cbb_closing_benchmark as closes


START = "2020-12-05T03:00:00Z"
SCOPE = {"events": [dict(event_id="CBB:1", home="Home", away="Away", start_time_utc=START)]}


def make_event():
    odds = {}
    for market, (a, b, field, _) in closes.MARKETS.items():
        for key, opposing, sign in ((a, b, 1), (b, a, -1)):
            point = sign * -3.5 if market == "spread" else 150.5
            books = {}
            for name, left, right in (("fanduel", -120, 100), ("draftkings", -110, -105),
                                      ("betmgm", -120, 100), ("consensus", -120, 100)):
                books[name] = dict(closeOdds=str(left if sign == 1 else right), odds="-345",
                                   **{"close"+field: point + (sign if market == "spread" else 1) * (name == "betmgm"),
                                      "open"+field: point + (sign if market == "spread" else 1)})
            odds[key] = dict(oddID=key, opposingOddID=opposing, byBookmaker=books)
    return dict(eventID="provider-1", type="match", leagueID="NCAAB", sportID="BASKETBALL",
                status=dict(finalized=True, cancelled=False, startsAt=START),
                teams={s: {"names": {"long": s.title()}} for s in ("home", "away")}, odds=odds)


def run(tmp_path, monkeypatch, payloads):
    monkeypatch.setenv("SPORTSGAMEODDS_API_KEY", "fixture-key")
    incoming = iter(payloads)
    observed = []
    def synthetic(params, key):
        assert key == "fixture-key"
        observed.append(dict(params))
        return json.dumps(next(incoming)).encode()
    monkeypatch.setattr(closes, "capture_page", synthetic)
    board = tmp_path / "board.json"
    board.write_text(json.dumps(SCOPE))
    directory = tmp_path / "capture"
    result = closes.capture(board, directory)
    return result, observed, board, directory


def sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def test_provider_designated_pair_and_signed_line_consensus(tmp_path, monkeypatch):
    rows = [dict(success=True, data=[], nextCursor="next"), dict(success=True, data=[make_event()])]
    result, calls, board, directory = run(tmp_path, monkeypatch, rows)
    assert result["covered_event_markets"] == 2 and calls[1]["cursor"] == "next"
    assert calls[0]["includeOpenCloseOdds"] == calls[0]["finalized"] == "true"
    for c, point in zip(result["consensus"], [-3.5, 150.5]):
        assert c["line"] == point and c["n_books"] == 2
        assert c["p_no_vig_decisive"] == pytest.approx((.54545454545 / (0.54545454545 + .5) +
                                     (110 / 210) / (110 / 210 + 105 / 205)) / 2)
        assert c["response_sha256"] == sha(directory / "response-002.json")
        assert c["period"] == "game" and c["settlement"] == closes.SETTLEMENT
        assert {b["book"] for b in c["books"]} == {"draftkings", "fanduel"}
        assert all(b["closing_minus_opening_line"] == -1 for b in c["books"])
    pinned = sha(directory / "benchmark.json")
    assert closes.verify_capture(board, directory, expected_sha256=pinned)["consensus"] == result["consensus"]
    with pytest.raises(ValueError, match="unrecognized"):
        closes.verify_capture(board, directory, expected_sha256="0"*64)
    (directory / "response-002.json").write_text("{}")
    with pytest.raises(ValueError, match="raw response"):
        closes.verify_capture(board, directory, expected_sha256=pinned)


def test_refuses_current_one_sided_and_mismatched_markets(tmp_path, monkeypatch):
    event = make_event()
    left, right, _, _ = closes.MARKETS["spread"]
    event["odds"][left]["byBookmaker"]["fanduel"].pop("closeOdds")
    event["odds"][right]["byBookmaker"]["draftkings"]["closeSpread"] = -3.5
    left, _, _, _ = closes.MARKETS["total"]
    event["odds"][left]["opposingOddID"] = "points-all-1h-ou-under"
    result, _, _, _ = run(tmp_path, monkeypatch, [dict(success=True, data=[event])])
    assert result["consensus"] == []
    assert result["coverage"][0]["excluded_book_pairs"]["MISSING_OR_INVALID_TWO_SIDED_CLOSE"] == 2
    assert result["coverage"][1]["excluded_book_pairs"] == {"MISSING_OR_MISMATCHED_MARKET_PAIR": 1}


@pytest.mark.parametrize("defect", ["ambiguous", "different_start", "different_home", "live", "cancelled"])
def test_rejects_unresolved_fixture_and_final_status(tmp_path, monkeypatch, defect):
    e = make_event()
    data = [e]
    if defect == "ambiguous":
        data.append(dict(e, eventID="second"))
    elif defect == "different_start":
        e["status"]["startsAt"] = "2020-12-05T03:15:00Z"
    elif defect == "different_home":
        e["teams"]["home"]["names"]["long"] = "Away"
    elif defect == "live":
        e["status"]["finalized"] = False
    else:
        e["status"]["cancelled"] = True
    result, _, _, _ = run(tmp_path, monkeypatch, [dict(success=True, data=data)])
    assert result["consensus"] == []


def test_incomplete_page_cannot_contribute_partial_consensus(tmp_path, monkeypatch):
    rows = [dict(success=True, nextCursor="repeated", data=[make_event()]),
            dict(success=True, nextCursor="repeated", data=[])]
    result, _, _, _ = run(tmp_path, monkeypatch, rows)
    assert result["consensus"] == [] and "pagination" in result["acquisition_failure"]


def test_missing_configuration_has_complete_target_denominator(tmp_path, monkeypatch):
    monkeypatch.delenv("SPORTSGAMEODDS_API_KEY", raising=False)
    board, directory = tmp_path / "board.json", tmp_path / "capture"
    board.write_text(json.dumps(SCOPE))
    result = closes.capture(board, directory)
    report = closes.verify_capture(board, directory, expected_sha256=sha(directory / "benchmark.json"))
    assert len(result["coverage"]) == 2 and len(report["consensus"]) == 0
    assert all(r["reason"] == "SPORTSGAMEODDS_API_KEY_UNCONFIGURED" for r in report["coverage"])
    with pytest.raises(FileExistsError):
        closes.capture(board, directory)
