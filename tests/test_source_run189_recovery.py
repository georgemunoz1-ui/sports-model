"""Hold-only CFB context and WNBA intake remain independent from model execution."""
import datetime as dt
import hashlib
import shutil

import pytest

from scripts import daily_card_workflow as d, daily_cfb_scope as scope
from scripts import recovery_intake as intake, rj005_archive as incident
from scripts import source_bowl_scope as bowl, source_wnba_inventory as w, source_wnba_recovery as league

DAY = "2026-12-23"
NOW = d.instant("2026-12-23T15:48:00Z")


def test_bowl_season_rollover_keeps_original_year():
    for day in ("2026-12-24", "2027-01-01", "2027-01-20"):
        assert scope.season(dt.date.fromisoformat(day)) == 2026
    assert scope.season(dt.date(2027, 9, 1)) == 2027


def test_prior_uses_only_available_regular_finals_and_checks_orientation():
    row = dict(season_type="regular", home_id=4, away_id=9, game_id=1,
               home_points=17.0, away_points=10.0, completed=True, start_date="2026-10-01T17:00Z")
    records = [row, dict(row, game_id=2, season_type="postseason", away_points=99.0)]
    assert bowl._priors(records, 9, NOW) == dict(game_ids=[1], games=1, points_for=10, points_allowed=17)
    for bad in (dict(away_points=float("nan")), dict(home_points=1.2),
                dict(start_date=NOW.isoformat()), dict(completed=False)):
        assert bowl._priors([{**row, **bad}], 9, NOW) is None


def test_bowl_readiness_requires_both_sources_and_carries_no_authority(tmp_path, monkeypatch):
    import pandas as pd
    row = dict(season=2026, game_id=7, home_id=4, away_id=9, home_team="A", away_team="B",
               start_date="2026-12-23T19:00Z", season_type="postseason", completed=False,
               home_division="fbs", away_division="fbs", week=1, neutral_site=True, venue_id=3,
               start_time_tbd=False, notes="Example Bowl")
    earlier = dict(row, game_id=6, season_type="regular", completed=True,
                   start_date="2026-09-23T19:00Z", home_points=10, away_points=7)
    status = dict(type=dict(name="STATUS_SCHEDULED", state="pre", completed=False))
    comp = dict(id="7", date=row["start_date"], dateValid=True, timeValid=True, status=status,
                neutralSite=True, venue=dict(id="3"),
                competitors=[dict(homeAway="home", id="4"), dict(homeAway="away", id="9")])
    rec = dict(retrieved_at_utc="2026-12-23T15:00Z", source_sha256="b"*64, event=dict(
        id="7", date=row["start_date"], season=dict(year=2026, type=3), competitions=[comp], status=status))
    path = tmp_path / "binary/cfb_current.parquet"
    path.parent.mkdir()
    path.write_bytes(b"test")
    monkeypatch.setattr(pd, "read_parquet", lambda _: pd.DataFrame([row, earlier]))
    monkeypatch.setattr(scope, "_context", lambda: {})
    monkeypatch.setattr(scope, "_bundle", lambda *args: ({}, NOW, NOW, {}))
    monkeypatch.setattr(d, "captured_schedule", lambda *args: ([], {"7": rec}))
    detail = bowl._slate([row, earlier], DAY, NOW)
    detail.update(source=dict(sha256=d.digest(path), retrieved_at_utc=rec["retrieved_at_utc"]))
    report = bowl._readiness(tmp_path, tmp_path, detail)
    assert report["events"][0]["status"] == "SCORING_PRIORS_ONLY"
    assert not report["numerical_model_use"] and not report["model_approval"]
    for bad in (dict(neutralSite=False), dict(venue=dict(id="5")), dict(timeValid=False),
                dict(date="2026-12-23T19:01Z"), dict(competitors=[dict(homeAway="home", id="9"),
                                                                  dict(homeAway="away", id="4")])):
        rec["event"]["competitions"] = [{**comp, **bad}]
        event = bowl._readiness(tmp_path, tmp_path, detail)["events"][0]
        assert event["status"] == "SCHEDULE_CONFLICT" and event["regular_season_priors"] is None
    path.write_bytes(b"changed")
    hold = dict(bowl_scope=detail, reason="MODEL_NOT_APPROVED")
    d.write(tmp_path / "bowl-hold.json", hold)
    result = bowl.retain_readiness(tmp_path, tmp_path, tmp_path, hold)
    assert result["status"] == "INPUTS_UNVERIFIED" and not result["scoring_priors_only"]
    assert d.read(tmp_path / "bowl-readiness.json")["gate"] == "MODEL_NOT_APPROVED"


def test_calendar_refuses_redirect_and_mismatched_hash(tmp_path):
    url = league.schedule_url(2026)
    digest = "a" * 64
    row = dict(league="wnba", kind="official_schedule", url=url, final_url=url + "&other=1",
               http_status=200, status="CAPTURED", parse_status="JSON_PARSED",
               requested_at_utc=NOW.isoformat(), retrieved_at_utc=NOW.isoformat(),
               raw_sha256=digest, raw_path="raw/" + digest + ".json")
    report = dict(sources=[row])
    with pytest.raises(ValueError, match="WNBA_OFFICIAL_RECEIPT"):
        w._calendar(tmp_path, report, NOW, NOW, 2026)
    row["final_url"] = url
    (tmp_path / "raw").mkdir()
    (tmp_path / row["raw_path"]).write_bytes(b"changed")
    with pytest.raises(ValueError, match="WNBA_OFFICIAL_DIGEST"):
        w._calendar(tmp_path, report, NOW, NOW, 2026)


def test_silent_empty_cannot_override_league_fixture(tmp_path, monkeypatch):
    monkeypatch.delenv("RJ005_CATALOG_SHA256", raising=False)
    monkeypatch.setattr(scope, "_context", lambda: {})
    monkeypatch.setattr(scope, "_bundle", lambda *args: ({}, NOW, NOW, {}))
    games = {"1022600001": dict(gameDateTimeUTC="2026-12-24T01:00:00Z")}
    monkeypatch.setattr(w, "_calendar", lambda *args: (games, {}))
    with pytest.raises(ValueError, match="WNBA_OFFICIAL_PROVIDER_SCHEDULE_CONFLICT"):
        w.retain(tmp_path, tmp_path, DAY, tmp_path, [], clock=NOW)
    saved = d.read(tmp_path / "wnba-inventory.json")
    assert saved["official_starts"] == {"1022600001": "2026-12-24T01:00:00Z"}
    assert len(saved["rolling_obligations"]) == 6 and saved["credited_units"] == 0
    games.clear()
    verified = w.retain(tmp_path, tmp_path, DAY, tmp_path / "again", [], clock=NOW)
    assert verified["status"] == "OFFICIAL_AND_PROVIDER_EMPTY"
    assert verified["original_incident"]["status"] == "UNVERIFIED"


@pytest.mark.skipif(not shutil.which("pdfinfo") or not shutil.which("pdftotext"), reason="requires Poppler")
def test_original_pdf_does_not_replace_rolling_obligations(tmp_path):
    # Synthetic intake mapping tests the CMS parser only. No files enter the registry.
    base = d.ROOT / incident.BASE
    data = intake.read_pinned(base / "manifest.json", incident.INDEX)
    teams = dict(CHI="Chicago Sky", CON="Connecticut Sun", PDX="Portland Fire",
                 DAL="Dallas Wings", WAS="Washington Mystics", PHX="Phoenix Mercury")
    members = {ab: dict(teamId=i, teamTricode=ab, teamCity=name.split()[0],
                        teamName=name.split()[1]) for i, (ab, name) in enumerate(teams.items(), 1)}
    games, rows = {}, {}
    for i, row in enumerate(data["slots"]):
        name = row["document"]
        doc = data["documents"][name]
        raw = (base / name).read_bytes()
        slot = intake.SLOTS[i]
        (tmp_path / (slot + ".report")).write_bytes(raw)
        away, home = row["matchup"].split("@")
        games[row["event_id"]] = dict(gameId=row["event_id"], gameDateTimeUTC=row["tip_utc"],
                                        awayTeam=members[away], homeTeam=members[home])
        rows[slot] = dict(url=doc["url"], event_id=row["event_id"], team_id=str(members[row["team"]]["teamId"]),
                          start_utc=row["tip_utc"], published_utc=doc["pdf_creation_utc"],
                          captured_utc=doc["retrieved_utc"], report_sha256=doc["sha256"],
                          section_bytes=[i, i+1], section_sha256=hashlib.sha256(raw[i:i+1]).hexdigest())
    catalog = tmp_path / "catalog.json"
    d.write(catalog, dict(schema="rj005.catalog.v1", slots=rows))
    results = intake.inspect_wnba(catalog, d.digest(catalog), tmp_path, NOW, games=games)
    assert list(results.values()).count("ARCHIVE_ONLY") == 5
    assert "BLOCKED OFFICIAL_SECTION_TEAM_OMITTED" in results.values()
    assert w._original(games)["credited_units"] == 0
