"""Synthetic clock and evidence controls. No live requests or projections."""
import json
import sys

import pytest

from models.common.discrete_research import stamp
from models.current import availability as native
from scripts import capture_availability_reports as capture
from scripts import nba_official_availability as nba

NOW = "2026-12-23T17:20:00Z"
EVENT = dict(event_id="NBA:1", away_team="Chicago Bulls", home_team="Miami Heat",
             away_id="2", home_id="3", start_time_utc="2026-12-24T00:30:00Z")
PDF = nba.BASE + "Injury-Report_2026-12-23_12_15PM.pdf"
TEXT = """Injury Report: 12/23/26 12:15 PM
12/23/2026   07:30 (ET)   CHI@MIA   Chicago Bulls   Person, One   Questionable    Test
Page 1 of 2
Injury Report: 12/23/26 12:15 PM
                      Miami Heat   NO INJURIES TO REPORT
             HOU@PHI  Houston Rockets   Person, Two   Out
                      Philadelphia 76ers              NOT YET SUBMITTED
Page 2 of 2
"""


def sources(root):
    def receipt(url, raw, at):
        return dict(url=url, status=200, retrieved_utc=at, response=native.put(root, raw))
    index = f'<a href="{PDF}"></a><a href="{PDF.replace("15PM","30PM")}"></a>'
    return {"index": receipt(nba.INDEX, index.encode(), "2026-12-23T17:19:10Z"),
            "report": receipt(PDF, b"%PDF-canary", "2026-12-23T17:19:11Z")}


def stub_pdf(monkeypatch, text=TEXT, created="2026-12-23T12:15:03-05"):
    def output(command, input, timeout):
        assert input == b"%PDF-canary" and timeout > 0
        return (text if command[0] == "pdftotext" else "CreationDate: " + created).encode()
    monkeypatch.setattr(nba.subprocess, "check_output", output)


def test_two_verified_sections_distinct_from_empty_or_unsubmitted():
    games = nba.sections(TEXT)
    result = nba.match(EVENT, games, stamp(NOW), stamp(NOW))
    assert result["status"] == "BOTH_TEAM_SECTIONS"
    assert result["away"]["observed_designations"] == {"Questionable": 1}
    assert result["home"]["status"] == "EXPLICIT_NO_INJURIES"
    for line, expected in [("  ", "UNRESOLVED_SECTION"), ("NOT YET SUBMITTED", "NOT_SUBMITTED")]:
        changed = nba.sections(TEXT.replace("NO INJURIES TO REPORT", line))
        r = nba.match(EVENT, changed, stamp(NOW), stamp(NOW))
        assert r["status"] == "INCOMPLETE_TEAM_SECTIONS" and r["home"]["status"] == expected
    partial = nba.sections(TEXT.replace("Questionable    Test", "Out    Test\n Person, Three   Unresolved"))
    assert nba.match(EVENT, partial, stamp(NOW), stamp(NOW))["away"]["status"] == "UNRESOLVED_SECTION"
    changed = nba.sections(TEXT.replace("Miami Heat", ""))
    assert nba.match(EVENT, changed, stamp(NOW), stamp(NOW))["home"] == {"status": "TEAM_OMITTED"}


@pytest.mark.parametrize("replacement", [
    ("12/23/2026", "12/24/2026"), ("07:30 (ET)", "06:30 (ET)"), ("CHI@MIA", "MIA@CHI")])
def test_exact_date_clock_side_required(replacement):
    games = nba.sections(TEXT.replace(*replacement))
    assert nba.match(EVENT, games, stamp(NOW), stamp(NOW))["status"] == "UNMATCHED_GAME"


def test_official_clocks_and_receipts(tmp_path, monkeypatch):
    items = {"NBA:1": {"event": EVENT}}
    packet = sources(tmp_path)
    stub_pdf(monkeypatch)
    result = nba.official(tmp_path, packet, stamp(NOW), items)
    assert result["coverage"] == {"BOTH_TEAM_SECTIONS": 1}
    assert not result["publication_time_verified"]
    with pytest.raises(ValueError, match="NBA_CAPTURE_CLOCK"):
        nba.official(tmp_path, packet, stamp("2026-12-23T17:19:10Z"), items)
    with pytest.raises(ValueError, match="DOCUMENT_CLOCK_MISMATCH"):
        stub_pdf(monkeypatch, created="2026-12-23T12:14:59-05")
        nba.official(tmp_path, packet, stamp(NOW), items)
    with pytest.raises(ValueError, match="INCOMPLETE_PDF"):
        stub_pdf(monkeypatch, text=TEXT.replace("Page 2 of 2", ""))
        nba.official(tmp_path, packet, stamp(NOW), items)
    with pytest.raises(ValueError, match="NBA_LINK_MISMATCH"):
        packet["report"]["url"] = PDF.replace("15PM", "00PM")
        nba.official(tmp_path, packet, stamp(NOW), items)
    with pytest.raises(ValueError, match="NO_PUBLISHED_LINK"):
        nba.latest(f'<a href="https://example.org/?url={PDF}">'.encode(), stamp(NOW))
    with pytest.raises(ValueError, match="INVALID_GAME_SECTION"):
        nba.sections(TEXT + TEXT)


def test_tip_expiry_and_elapsed():
    games = nba.sections(TEXT)
    assert nba.match(EVENT, games, stamp("2026-12-23T00:29:59Z"), stamp(NOW))["status"] == "REPORT_EXPIRES_BEFORE_TIP"
    assert nba.match(EVENT, games, stamp(NOW), stamp(EVENT["start_time_utc"]))["status"] == "POST_START"


def test_native_age_census_does_not_reset_stale_designations(tmp_path):
    dates = ["2026-12-22T17:19:59Z", "2026-12-22T17:20:00Z", "2026-12-23T00:30:00Z",
             "2026-12-23T17:19:59Z", None]
    body = {"injuries": [{"team": {"id": "2"}, "injuries": [{"date": v} for v in dates]},
                         {"team": {"id": "3"}, "injuries": []}]}
    meta = {"response": native.put(tmp_path, body), "retrieved_at_utc": "2026-12-23T17:19:58Z"}
    item = dict(event=EVENT, team_report=native.put(tmp_path, meta), hold={"reason": "AVAILABILITY_STALE"})
    result = nba.native_clocks(tmp_path, item, stamp(NOW))
    assert result["capture_current"] and result["capture_age_seconds"] == 2
    assert result["source_hold"] == item["hold"]
    assert result["home"] == {"status": "EMPTY_UNKNOWN", "clock_counts": {}}
    assert result["away"]["clock_counts"] == dict(expired_at_cutoff=1, expires_before_tip=1, current_at_tip=1,
                                                  after_retrieval=1, undated=1)


@pytest.mark.parametrize("outage", [False, True])
def test_capture_and_replay_preserves_original_hold_and_fit_gate(tmp_path, monkeypatch, outage):
    root = tmp_path / "availability"
    day = "2026-12-23"
    pkg = {"league": "nba", "covered_dates": [day], "events": [dict(EVENT, slate_date=day)]}
    path = tmp_path / "package.json"
    path.write_text(json.dumps(pkg))
    stub_pdf(monkeypatch)
    monkeypatch.setattr(sys, "argv", ["capture", "--package", str(path), "--output", str(root), "--date", day])
    monkeypatch.setattr(capture, "writer_clock", lambda: NOW)
    monkeypatch.setattr(capture, "collect", lambda *a: {"NBA:1": {"event": EVENT, "hold": {"reason": "AVAILABILITY_STALE"}}})
    if outage:
        def unavailable(*args):
            raise TimeoutError("timeout")
        monkeypatch.setattr(nba, "fetch", unavailable)
    else:
        monkeypatch.setattr(nba, "acquire", sources)
    assert capture.main() == 1
    saved = nba.replay(root)
    assert not saved["numerical_use"] and not saved["fit_supplied"] and not saved["action_authority"]
    assert saved["official"]["status"] == ("ACQUISITION_FAILED" if outage else "PARSED")
    bundle = json.loads((root / "bundle.json").read_bytes())
    holds = capture.preflight_holds(bundle, pkg["events"], day, "nba", False)
    assert holds[0]["reason"] == "AVAILABILITY_FIT_UNENROLLED"
    assert holds[0]["source_hold"]["reason"] == "AVAILABILITY_STALE"
    if not outage:
        (root / saved["sources"]["report"]["response"]["path"]).write_bytes(b"wrong")
        with pytest.raises(ValueError, match="NBA_AVAILABILITY_REPLAY"):
            nba.replay(root)
