"""Synthetic historical fixtures, never live odds."""
import datetime as dt
from hashlib import sha256
import json

import pytest

from scripts import source_mls_secondary as mls

DAY = "2026-12-23"


@pytest.fixture
def archive(monkeypatch):
    def row(day, kick, h, a):
        return [day.strftime("%d/%m/%Y"), kick, h, a, "1.9", "3.1", "4.2"]

    # 17 home and 17 away per club. One game has an ambiguous UK wall time.
    teams = ["Vancouver Whitecaps", "New England Revolution"] + [f"C{i}" for i in range(2, 30)]
    rows = []
    for club in range(30):
        for game in range(17):
            # Allocate each team its own matchday within each round.
            day = mls.BEGIN + dt.timedelta(days=game * 3 + club % 2)
            if club == 0 and game == 0:
                day = dt.date(2026, 10, 25)
            rows.append(row(day, "01:30" if day.month == 10 else "19:00", teams[club], teams[(club+game*2+1)%30]))
    for i in range(27):
        rows.append(row(mls.DECISION + dt.timedelta(days=i+1), "20:00", "C3", "C2"))
    rows.append(row(dt.date(2026, 12, 19), "02:00", "Vancouver Whitecaps", "New England Revolution"))
    monkeypatch.setattr(mls, "PROJECTION", sha256(json.dumps(sorted(rows)).encode()).hexdigest())
    monkeypatch.setattr(mls, "_now", lambda: dt.datetime(2026, 12, 23, tzinfo=mls.UTC))
    header = "Country,League,Season,Date,Time,Home,Away,B365CH,B365CD,B365CA\n"
    text = header + "".join("USA,MLS,2026," + ",".join(r) + "\n" for r in rows)
    pages = {url: " ".join(markers).encode() for url, markers in mls.SOURCES.values()}
    pages[mls.SOURCES["USA.csv"][0]] = text.encode()
    monkeypatch.setattr(mls, "_download", pages.__getitem__)
    return pages


@pytest.mark.parametrize("day", [DAY, "2027-02-18"])
def test_between_seasons_stays_separate(day, archive, tmp_path):
    report = mls.acquire(day, tmp_path)
    assert report["status"] == "BETWEEN_SEASONS" and report["events"] == []
    assert report["regular_games"] == 510 and report["playoff_games"] == 28
    assert report["closing_triplets"] == 538 and report["quote_time_utc"] is None
    assert report["ambiguous_clocks"] == 1 and report["schedule_complete"] is None
    assert not any(report[k] for k in ("forecast_input", "action_authority", "live_eligible"))
    assert {s["url"] for s in report["sources"]} == set(archive)
    archive.clear()
    assert mls.verify(day, tmp_path) == report
    with pytest.raises(FileExistsError):
        mls.acquire(day, tmp_path)


def test_historical_pt_only_and_unrelated_season_ignored(archive, tmp_path):
    archive[mls.SOURCES["USA.csv"][0]] += b"USA,MLS,2027,19/12/2026,02:00,Other,Other,2,3,4\n"
    report = mls.acquire("2026-12-18", tmp_path)
    assert report["status"] == "HISTORICAL_ONLY"
    event, = report["events"]
    assert event["estimated_utc"] == "2026-12-19T02:00:00+00:00"
    assert event["decimal"] == dict(home=1.9, draw=3.1, away=4.2)
    assert report["diagnostic_only"] and not report["live_eligible"]


def test_repeated_hour_held(archive, tmp_path):
    event, = mls.acquire("2026-10-24", tmp_path)["events"]
    assert event["estimated_utc"] is None and event["ambiguous_clock"]


@pytest.mark.parametrize("day", ["2026-02-20", "2027-02-19", "2028-02-21"])
def test_outside_registered_scope_never_fetches(day, monkeypatch, tmp_path):
    monkeypatch.setattr(mls, "_download", lambda url: pytest.fail(url))
    report = mls.acquire(day, tmp_path)
    assert report == mls.verify(day, tmp_path)
    assert report["status"] == "OUT_OF_SCOPE" and not report["sources"]


@pytest.mark.parametrize("before,after", [
    (b"B365CD", b"B365CA"), (b"3.1", b"NaN"), (b"1.9", b"1"),
    (b"4.2", b"4.1"), (b"C3,C2,", b"C3,C3,"), (b"USA,MLS", b"USA,CUP"),
    (b"02:00", b"02:01"), (b"2026,", b"2025,"),
])
def test_unreviewed_or_corrupt_rows_rejected(archive, tmp_path, before, after):
    key = mls.SOURCES["USA.csv"][0]
    archive[key] = archive[key].replace(before, after, 1)
    report = mls.acquire(DAY, tmp_path)
    assert report["status"] == "FAILED" and not report["events"]
    assert "closing_triplets" not in report
    with pytest.raises(ValueError):
        mls.verify(DAY, tmp_path)


@pytest.mark.parametrize("file", list(mls.SOURCES))
def test_evidence_required(archive, tmp_path, file):
    archive[mls.SOURCES[file][0]] = b"unverified HTML"
    assert mls.acquire(DAY, tmp_path)["status"] == "FAILED"


def test_rail_failure(archive, tmp_path, monkeypatch):
    def timeout(url):
        raise TimeoutError("unavailable")
    monkeypatch.setattr(mls, "_download", timeout)
    result = mls.acquire(DAY, tmp_path)
    assert result["status"] == "FAILED" and result["sources"] == []


@pytest.mark.parametrize("tamper", ["raw", "clock", "eligibility", "missing"])
def test_replay_rejects_tamper(archive, tmp_path, tamper):
    report = mls.acquire(DAY, tmp_path)
    folder = tmp_path / "mls-secondary"
    if tamper == "raw":
        with (folder / "cup.html").open("ab") as out:
            out.write(b" ")
    elif tamper == "clock":
        report["sources"][0]["retrieved_utc"] = "2026-11-01T00:00:00+00:00"
    elif tamper == "eligibility":
        report["live_eligible"] = True
    else:
        report["sources"].pop()
    (folder / "report.json").write_text(json.dumps(report))
    with pytest.raises(ValueError):
        mls.verify(DAY, tmp_path)


def test_asa_timeout_is_separate_from_official_calendar_and_retains_failure(archive, tmp_path, monkeypatch):
    import gzip
    from scripts import source_absence_ledger as ledger, source_workflow as sw

    def timeout(*args, **kwargs):
        raise TimeoutError("The read operation timed out")

    monkeypatch.setattr(sw.schedules, "urlopen", timeout)
    scan = tmp_path / "schedule-scan"
    sw.acquire_schedules(DAY, scan, {"MLS"})
    row, = sw.check_stage(scan, DAY, "schedule")["sources"]
    assert row["status"] == row["previous_attempts"][0]["status"] == "FAILED"
    assert "previous_attempts" not in row["previous_attempts"][0]
    (tmp_path/"raw").mkdir()
    feeds = []
    for date in ("20261223", "20261224"):
        raw = b'{"events":[]}'
        (tmp_path/"raw"/f"MLS_{date}.json.gz").write_bytes(gzip.compress(raw))
        url = f"https://site.api.espn.com/apis/site/v2/sports/soccer/usa.1/scoreboard?dates={date}&limit=500"
        feeds.append(dict(league="MLS", status="ok", n=0, url=url, date=date,
                          captured=DAY+"T12:00:00Z", sha256_raw=sha256(raw).hexdigest()))
    census = dict(day=DAY, counts=dict(MLS=0), sources=feeds)
    def check():
        return ledger._empty_scope(DAY, tmp_path, "MLS", row, census)
    assert check()["absence_class"] == "PIPELINE_FAILURE"
    mls.acquire(DAY, tmp_path)
    result = check()
    assert result["absence_class"] == "OUT_OF_SCOPE" and result["reason_code"] == "BETWEEN_SEASONS"
    assert result["schedule"]["status"] == "FAILED" and not result["schedule"]["live_eligible"]
    assert result["schedule"]["closing_triplets"] == 538
    with monkeypatch.context() as patch:
        patch.setitem(feeds[1], "url", feeds[0]["url"])
        assert check()["absence_class"] == "PIPELINE_FAILURE"
    with monkeypatch.context() as patch:
        patch.setitem(row, "error", "MLS_SEASON_MISMATCH")
        assert check()["absence_class"] == "PIPELINE_FAILURE"
    (tmp_path/"mls-secondary/cup.html").write_text("stale")
    assert check()["absence_class"] == "PIPELINE_FAILURE"


@pytest.mark.parametrize("error", ["The read operation timed out", "HTTP Error 503: unavailable",
                                   "HTTP Error 403: forbidden", "HTTP Error 429: rate limit", "REDIRECT_REVIEW"])
def test_asa_retry_is_bounded_and_preserves_attempt(tmp_path, monkeypatch, error):
    from scripts import source_workflow as sw
    attempts = []
    def capture(directory, date, league, url):
        attempts.append(url)
        row = dict(league=league,date_et=str(date),url=url)
        if len(attempts) == 1:
            return dict(row, status="FAILED", error=error)
        return dict(row, status="NO_MATCHED_FIXTURES")
    monkeypatch.setattr(sw.schedules, "capture", capture)
    sw.acquire_schedules(DAY, tmp_path, {"MLS"})
    row, = sw.check_stage(tmp_path,DAY,"schedule")["sources"]
    if "timed out" in error or "503" in error:
        assert len(attempts) == 2 and len(set(attempts)) == 1
        assert row["status"] == "NO_MATCHED_FIXTURES" and row["previous_attempts"][0]["error"] == error
    else:
        assert len(attempts) == 1 and row["status"] == "FAILED"
