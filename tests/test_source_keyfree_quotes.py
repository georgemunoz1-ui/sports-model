"""Synthetic clocks and pages only. Never network, forecast or enroll."""
from copy import deepcopy
import gzip
from hashlib import sha256
import json

import pytest

from scripts import source_keyfree_quotes as feed

DAY = "2026-12-23"
START = DAY + "T22:00:00Z"
T1 = DAY + "T20:00:00Z"
T2 = DAY + "T21:00:00Z"


def quote(when=T1, **kwargs):
    return {**dict(league="NBA", provider_event_id=4, provider_status="6",
                   scheduled_start=START, home="Home Team", away="Away Team",
                   sportsbook="Book A", period="FG", timestamp_captured=when,
                   timestamp_source=None, market="TOTAL", home_line_or_total=207.5,
                   kind="PRESTART_RETRIEVAL_ONLY", american={"over": -110, "under": -110}), **kwargs}


def snapshot(root, when, quotes):
    root.mkdir()
    src = dict(league="NBA", date="20261223", status="ok", n=1, captured=when,
               file="raw/NBA_20261223.json.gz")
    event = dict(id=111, date=START, status={"type": dict(name="STATUS_SCHEDULED", state="pre")},
                 competitions=[dict(neutralSite=False, competitors=[
                     dict(homeAway="home", team=dict(id=1, displayName="Home Team")),
                     dict(homeAway="away", team=dict(id=2, displayName="Away Team"))])])
    raw = json.dumps(dict(events=[event])).encode()
    (root / "raw").mkdir()
    (root / src["file"]).write_bytes(gzip.compress(raw))
    src["sha256_raw"] = sha256(raw).hexdigest()
    slate = [feed.slate_sources.extract(event, src, feed.dt.date.fromisoformat(DAY))]
    missing = [dict(league=l, date=d, status="failed") for l in feed.slate_sources.SLUGS
               for d in ("20261223", "20261224") if (l, d) != ("NBA", "20261223")]
    feed.sw.write(root / "sources.json", dict(day=DAY, sources=[src, *missing], errors=[], complete_sources=False))
    feed.sw.write(root / "slate.json", slate)
    feed.sw.write(root / "card.json", dict(day=DAY, built=when, authority=False, games=slate, run="12",
                                         run_attempt="1", revision="a" * 40, trigger="schedule"))
    scan = root / ("book-scan-" + DAY)
    (scan / "books").mkdir(parents=True)
    feed.sw.write(scan / "scan.json", {})
    (scan / "books/page").write_bytes(b"example")
    page = dict(league="NBA", status="PARSED", url="https://example.invalid", file="page",
                sha256=sha256(b"example").hexdigest(), retrieved=when, quotes=quotes)
    feed.sw.write(scan / "books/report.json", dict(pages=[page]))
    return root


@pytest.fixture
def passes(tmp_path, monkeypatch):
    # Stub the existing full-inventory scanner only. Exercise real schedule
    # extraction, event matching, page hashes, clock checks and price math.
    monkeypatch.setattr(feed.sw, "verify_boards", lambda day, path: None)
    def make(a, b):
        return snapshot(tmp_path / "a", T1, a), snapshot(tmp_path / "b", T2, b)
    return make


def test_over_under_cannot_flip_or_create_qualification(passes, tmp_path):
    a, b = passes([quote()], [quote(T2, american={"over": -150, "under": 150})])
    out = tmp_path / "export"
    s = feed.export(a, b, out)
    assert s["authority"] is s["forecast_input"] is s["close_verified"] is False
    assert s["clv"] is None and s["qualified"] == s["units"] == 0
    assert s["cells"] == 3 and s["paired_cells"] == 1 and s["full_events"] == 0
    assert s["initial"]["schedule_complete"] is False
    assert s["source_timestamps"] == 0
    with (out / "prices.csv").open() as f:
        over, under = list(feed.csv.DictReader(f))
    assert over["side"] == "over" and float(over["delta_pp"]) == pytest.approx(10)
    assert under["side"] == "under" and float(under["delta_pp"]) == pytest.approx(-10)
    assert under["refresh_price_time"] == "" and under["refresh_captured_at"] == T2
    assert feed.export(a, b, out, verify=True) == s
    with pytest.raises(FileExistsError):
        feed.export(a, b, out)
    (out / "prices.csv").write_text("forged")
    with pytest.raises(ValueError, match="KEYFREE_REPLAY_MISMATCH"):
        feed.export(a, b, out, verify=True)


@pytest.mark.parametrize("bad", [dict(sportsbook="Book B"), dict(provider_event_id=8),
    dict(american={"over": -120}), dict(kind="REPORTED_OPEN"), dict(period="1H"),
    dict(home="Away Team", away="Home Team"), dict(timestamp_source=START),
    dict(provider_status="live"), dict(timestamp_captured=T1), dict(scheduled_start=T1)])
def test_missing_or_different_contract_never_fills_gap(passes, bad):
    s, _, books = feed.build(*passes([quote()], [quote(T2, **bad)]))
    assert s["paired_cells"] == 0 and list(feed._prices(books)) == []


def test_signed_lines_and_changed_spread(passes):
    def spread(t, line):
        return quote(t, market="ATS", home_line_or_total=line, american={"home": -105, "away": -115})
    s, _, books = feed.build(*passes([spread(T1, -2)], [spread(T2, -2.5)]))
    away, home = feed._prices(books)
    assert s["book_markets"] == {"LINE_CHANGED": 1} and s["paired_cells"] == 0
    assert away["side"] == "away" and away["initial_line"] == 2
    assert home["side"] == "home" and home["refresh_line"] == -2.5
    assert home["delta_pp"] is away["delta_pp"] is None


def test_syndication_and_conflict(passes):
    _, _, books = feed.build(*passes([quote()], [quote(T2)]))
    a, b = books[0]["observations"].values()
    other = dict(deepcopy(a[0]), provider="second")
    assert feed._pair(a, b)["status"] == "SAME_LINE"
    assert feed._pair(a + [other], b)["common_publishers"] == ["SBR"]
    assert feed._pair([other], b)["status"] == "SOURCE_CHANGED"
    assert feed._pair(a + a, b)["initial"] == "AMBIGUOUS_SOURCE"
    other["american"]["under"] = -115
    conflict = feed._pair(a + [other], b)
    assert conflict["initial"] == "DISAGREEMENT" and conflict["delta_pp"] is None
    with pytest.raises(ValueError, match="PASS_ORDER"):
        feed._pair(b, a)


@pytest.mark.parametrize("change", [dict(authority=True), dict(run_attempt="2"), dict(run="17"),
                                    dict(built=T1), dict(revision="b" * 40), dict(trigger="pull_request")])
def test_mixed_or_untrusted_runs(passes, change):
    a, b = passes([quote()], [quote(T2)])
    path = b / "card.json"
    path.write_text(json.dumps({**feed.sw.read(path), **change}))
    with pytest.raises(ValueError):
        feed.build(a, b)


@pytest.mark.parametrize("target", ["slate", "raw", "page", "clock"])
def test_raw_replay(passes, target):
    a, b = passes([quote()], [quote(T2)])
    if target == "slate":
        (a / "slate.json").write_text("[]")
    elif target == "raw":
        (b / "raw/NBA_20261223.json.gz").write_bytes(gzip.compress(b"changed"))
    elif target == "page":
        (b / ("book-scan-" + DAY) / "books/page").write_bytes(b"changed")
    else:
        p = b / ("book-scan-" + DAY) / "books/report.json"
        p.write_text(p.read_text().replace(T2, T1))
    with pytest.raises(ValueError):
        feed.build(a, b)
