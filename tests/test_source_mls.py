"""Synthetic, offline MLS fixtures using the public league feed's field names."""
import json
import pytest

from scripts import source_mls as mls


def fixtures():
    # Two conferences, each club hosting the next seven in its ring.
    items = []
    for i in range(30):
        for distance in range(1, 8):
            opponent = 15 * (i // 15) + (i + distance) % 15
            first = not items
            fields = dict(seasonSportecId=mls.SEASON, competitionSportecId=mls.REGULAR,
                          matchType="Regular", leagueMatchTitle="2027 MLS Sprint Season",
                          sportecId=f"MLS-MAT-{len(items)+1:06d}", homeClubSportecId=f"MLS-CLU-{i+1:06d}",
                          awayClubSportecId=f"MLS-CLU-{opponent+1:06d}", isTimeTBD=False,
                          matchDateTime="2027-02-20T01:00:00Z" if first else "2027-02-21T01:00:00Z")
            items.append(dict(entityCode="match", slug="a-vs-b-02-19-2027" if first else "a-vs-b-02-20-2027",
                              fields=fields))
    return items


def feed(monkeypatch, items):
    calls = []

    def download(url):
        offset = 100 * len(calls)
        assert url == mls.URL + str(offset)
        calls.append(url)
        return json.dumps(dict(meta=dict(apiVersion="2.0"), items=items[offset:offset + 100])).encode()

    monkeypatch.setattr(mls, "_download", download)
    return calls


@pytest.mark.parametrize("day", ["2026-12-22", "2027-02-18", "2027-05-09", "2027-07-01"])
def test_scope_never_fetches(monkeypatch, tmp_path, day):
    calls = feed(monkeypatch, [])
    report = mls.acquire(day, tmp_path)
    assert report["status"] == "OUT_OF_SCOPE" and report["schedule_complete"] is None
    assert report == mls.verify(day, tmp_path)
    assert not report["events"] and not calls


def test_pacific_day_excludes_other_competitions_and_replays(monkeypatch, tmp_path):
    others = [dict(fields=dict(seasonSportecId=mls.SEASON, competitionSportecId="MLS-COM-000002")),
              dict(fields=dict(seasonSportecId="MLS-SEA-0001KA", competitionSportecId=mls.REGULAR))]
    calls = feed(monkeypatch, others + fixtures())
    day = "2027-02-19"
    report = mls.acquire(day, tmp_path)
    assert report["status"] == "PARSED" and report["forecast_input"] is False
    assert report["action_authority"] is False
    event, = report["events"]
    assert event == dict(away="MLS-CLU-000002", home="MLS-CLU-000001", provider_id="MLS-MAT-000001",
                         start_utc="2027-02-20T01:00:00+00:00", url=calls[0], sha256=report["pages"][0]["sha256"])
    assert report == mls.verify(day, tmp_path)
    assert len(calls) == 3
    with pytest.raises(FileExistsError):
        mls.acquire(day, tmp_path)
    folder = tmp_path / "mls-schedule"
    with (folder / "page-0.json").open("ab") as f:
        f.write(b" ")
    with pytest.raises(ValueError, match="MLS_REPLAY"):
        mls.verify(day, tmp_path)


def test_tbd_placeholder_never_a_timed_event(monkeypatch, tmp_path):
    rows = fixtures()
    rows[0]["fields"]["isTimeTBD"] = True
    feed(monkeypatch, rows)
    report = mls.acquire("2027-02-19", tmp_path)
    assert report["status"] == "TIME_UNCONFIRMED"
    assert not report["events"] and report["held"][0]["start_utc"] is None


@pytest.mark.parametrize("change", [
    {"isTimeTBD": 0}, {"matchDateTime": "2027-02-20T01:00:00"},
    {"matchDateTime": "2027-02-21T01:00:00Z"}, {"sportecId": "MLS-MAT-000002"},
    {"awayClubSportecId": "MLS-CLU-000001"}, {"homeClubSportecId": "MLS-CLU-000999"},
    {"matchType": "Cup"},
])
def test_invalid_source_rejected_without_partial_results(monkeypatch, tmp_path, change):
    rows = fixtures()
    rows[0]["fields"].update(change)
    feed(monkeypatch, rows)
    report = mls.acquire("2027-02-19", tmp_path)
    assert report["status"] == "FAILED" and not report["events"]


def test_partial_schedule_and_fetch_limits(monkeypatch, tmp_path):
    calls = feed(monkeypatch, fixtures()[:-1])
    report = mls.acquire("2027-02-19", tmp_path)
    assert report["status"] == "FAILED" and not report["events"] and len(calls) == mls.MAX_PAGES
    monkeypatch.setattr(mls, "_download", lambda _: b"x" * (mls.MAX_BYTES + 1))
    report = mls.acquire("2027-02-19", tmp_path / "large")
    assert report["error"] == "MLS_RESPONSE_LIMIT" and not report["events"]
