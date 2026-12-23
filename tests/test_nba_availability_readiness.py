"""Offline controls for NBA team membership, provenance, and source readiness."""
import json
import shutil

import pytest

from models.current import availability as native
from scripts import nba_availability_readiness as audit
from scripts import nba_official_availability as nba
from scripts.prepare_rosters import write_once
from tests.test_nba_official_availability import EVENT, NOW, TEXT, sources, stub_pdf


def roster():
    rows = []
    for num, (code, club) in enumerate(audit.NBA.items(), start=1):
        city, name = club.rsplit(" ", 1)
        rows.append(dict(PLAYER_FIRST_NAME="One", PLAYER_LAST_NAME="Pérson",
                         TEAM_CITY=city, TEAM_NAME=name, PERSON_ID=num, TEAM_ABBREVIATION=code,
                         TEAM_ID=audit.TEAM_IDS[code], TO_YEAR="2026", ROSTER_STATUS=1,
                         HISTORIC=False, IS_DEFUNCT=0))
    return rows


def html(rows):
    data = json.dumps({"props": {"pageProps": {"players": rows}}})
    return ('<script id="__NEXT_DATA__">' + data + '</script>').encode()


def event_summary(root, state="pre"):
    game = dict(date=EVENT["start_time_utc"], status={"type": {"state": state}},
                competitors=[{"homeAway": s, "team": dict(id=EVENT[s+"_id"], displayName=EVENT[s+"_team"])}
                             for s in audit.SIDES])
    body = {"header": dict(id="1", league={"abbreviation": "NBA"}, competitions=[game])}
    url = "https://site.api.espn.com/apis/site/v2/sports/basketball/nba/summary?event=1"
    return native.put(root, dict(url=url, final_url=url, http_status=200, response=native.put(root, body),
                                 retrieved_at_utc="2026-12-23T17:18:00Z"))


def fixture(root, monkeypatch, *, rows=None, state="pre", text=TEXT):
    stub_pdf(monkeypatch, text=text)
    item = dict(event=EVENT, team_report=event_summary(root, state), hold={"reason": "AVAILABILITY_STALE"})
    bundle = dict(league="nba", evaluated_utc=NOW, events={"NBA:1": item})
    packet = sources(root)
    packet["roster"] = dict(url=audit.PLAYERS, status=200, retrieved_utc=NOW,
                            response=native.put(root, html(roster() if rows is None else rows)))
    return bundle, packet


def test_same_attempt_official_roster_identity_bound_and_distinct(tmp_path, monkeypatch):
    bundle, packet = fixture(tmp_path, monkeypatch)
    bundle["official_availability"] = nba.retain(tmp_path, bundle, packet)
    write_once(tmp_path / "bundle.json", bundle)
    result = nba.replay(tmp_path)
    identity = result["official"]["identity"]
    assert identity["active_players"] == 30 and identity["coverage"] == {"BOTH_TEAM_IDENTITIES_VERIFIED": 1}
    assert not identity["accepted_by_native_fit"] and not identity["numerical_use"]
    assert identity["events"]["NBA:1"]["away"]["players"] == [
        {"nba_player_id": 5, "match": "ACCENT_NORMALIZED", "designation": "Questionable"}]
    assert identity["events"]["NBA:1"]["home"]["section"] == "EXPLICIT_NO_INJURIES"
    assert result["native_clocks"]["NBA:1"]["source_hold"]["reason"] == "AVAILABILITY_STALE"
    (tmp_path / packet["roster"]["response"]["path"]).write_bytes(html([]))
    with pytest.raises(ValueError, match="NBA_AVAILABILITY_REPLAY"):
        nba.replay(tmp_path)


@pytest.mark.parametrize("change,reason", [
    ({"HISTORIC": True}, "NBA_ROSTER_SEASON_OR_STATUS"),
    ({"TO_YEAR": "2025"}, "NBA_ROSTER_SEASON_OR_STATUS"),
    ({"TEAM_ID": 1610612765}, "NBA_ROSTER_TEAM"),
    ({"PERSON_ID": 2}, "NBA_ROSTER_DUPLICATE_ID"),
    ({"ROSTER_STATUS": None}, "NBA_ROSTER_TEAM_CENSUS"),
])
def test_season_membership_and_id_namespace(change, reason):
    rows = roster()
    rows[0].update(change)
    with pytest.raises(ValueError, match=reason):
        audit.index_players(html(rows), 2026)


@pytest.mark.parametrize("fault", ["after", "old", "wrong_url", "outage"])
def test_no_borrowed_or_missing_roster(tmp_path, monkeypatch, fault):
    bundle, packet = fixture(tmp_path, monkeypatch)
    if fault == "outage":
        def fetch(_root, url):
            if url == audit.PLAYERS:
                raise TimeoutError("roster")
            return packet["index" if url == nba.INDEX else "report"]
        monkeypatch.setattr(nba, "fetch", fetch)
        packet = nba.acquire(tmp_path)
    elif fault == "wrong_url":
        packet["roster"]["url"] += "/other"
    else:
        packet["roster"]["retrieved_utc"] = "2026-12-23T17:20:01Z" if fault == "after" else "2026-12-23T17:19:10Z"
    report = nba.audit(tmp_path, bundle, packet)["official"]
    assert report["coverage"] == {"BOTH_TEAM_SECTIONS": 1}
    assert report["identity"]["status"] == ("ROSTER_UNAVAILABLE" if fault == "outage" else "ROSTER_HOLD")


@pytest.mark.parametrize("fault,hold", [
    ("accent_collision", "PLAYER_ID_HOLD"), ("another_team", "PLAYER_ID_HOLD"),
    ("duplicate_row", "PLAYER_ID_HOLD"), ("post", "EVENT_HOLD"),
    ("missing_team", "INCOMPLETE_TEAM_SECTIONS"), ("broken_name", "INCOMPLETE_TEAM_SECTIONS"),
])
def test_no_ambiguous_or_incomplete_identity(tmp_path, monkeypatch, fault, hold):
    rows = roster()
    text = TEXT
    if fault == "accent_collision":
        rows.append(dict(rows[4], PERSON_ID=999, PLAYER_LAST_NAME="Person"))
    elif fault == "another_team":
        rows[4]["PLAYER_LAST_NAME"] = "Different"
    elif fault == "duplicate_row":
        text = TEXT.replace("Page 1 of 2", "  Person, One   Out\nPage 1 of 2")
    elif fault == "missing_team":
        text = TEXT.replace("NO INJURIES TO REPORT", "NOT YET SUBMITTED")
    elif fault == "broken_name":
        text = TEXT.replace("Page 1 of 2", "  Another Name   Out\nPage 1 of 2")
    bundle, packet = fixture(tmp_path, monkeypatch, rows=rows, state="post" if fault == "post" else "pre", text=text)
    result = nba.audit(tmp_path, bundle, packet)["official"]["identity"]
    assert result["coverage"] == {hold: 1}


def test_history_deduplicates_only_identical_attempts_and_checks_manifest(tmp_path):
    root = tmp_path / "stage"
    receipt = dict(schema="sports.daily_card_stage.v1", stage="nba", run_id=100, run_attempt=1,
                   code_sha="a"*40, date="2026-12-23", started_at_utc="2026-12-23T17:15:00Z",
                   finished_at_utc="2026-12-23T17:22:00Z", source_bundle="availability/bundle.json",
                   action_authority=False, official_units=0, qualification="NO_PICK",
                   producer=dict(commit="a"*40, execution="github_actions", trigger="schedule", run_id=100, run_attempt=1))
    bundle = dict(league="nba", evaluated_utc=NOW, events={"NBA:1": dict(event=EVENT)})
    package = dict(league="nba", events=[dict(EVENT, slate_date=receipt["date"])])
    write_once(root / "stage_receipt.json", receipt)
    write_once(root / "availability/bundle.json", bundle)
    write_once(root / "packages/nba/package.json", package)
    write_once(root / "stage_manifest.json", {str(p.relative_to(root)): audit.stage.digest(p)
                                               for p in root.rglob("*.json")})
    other = tmp_path / "copy"
    shutil.copytree(root, other)
    result = audit.native_history([root, other])
    assert result["distinct_games"] == 1 and result["native_source_passed"] == 0
    assert result["by_trigger"]["schedule"] == {"AVAILABILITY_MISSING": 1}
    assert result["training_eligible_upper_bound"] == 0 and not result["fit_executed"]
    (other / "availability/bundle.json").write_text("{}")
    with pytest.raises(ValueError, match="MEMBER_DIGEST"):
        audit.native_history([root, other])


def test_hosted_roster_matches_stage_attempt_and_clock(tmp_path, monkeypatch):
    root = tmp_path / "availability"
    root.mkdir()
    monkeypatch.setenv("GITHUB_ACTIONS", "true")
    monkeypatch.setenv("GITHUB_RUN_ID", "100")
    monkeypatch.setenv("GITHUB_RUN_ATTEMPT", "2")
    monkeypatch.setenv("GITHUB_SHA", "a" * 40)
    meta = audit.producer()
    receipt = dict(schema="sports.daily_card_stage.v1", stage="nba", run_id=100, run_attempt=2,
                   code_sha="a"*40, date="2026-12-23", started_at_utc="2026-12-23T17:15:00Z",
                   finished_at_utc="2026-12-23T17:22:00Z", source_bundle="availability/bundle.json",
                   action_authority=False, official_units=0, qualification="NO_PICK", producer=meta)
    write_once(tmp_path / "stage_receipt.json", receipt)
    write_once(tmp_path / "stage_manifest.json", {"stage_receipt.json": audit.stage.digest(tmp_path / "stage_receipt.json")})
    saved = dict(cutoff_utc=NOW, sources={"roster": {"producer": meta}, "index": {"retrieved_utc": NOW}})
    audit.verify_stage(root, saved)
    meta["run_attempt"] = "1"
    with pytest.raises(ValueError, match="STAGE_IDENTITY"):
        audit.verify_stage(root, saved)
    meta["run_attempt"] = "2"
    saved["sources"]["index"]["retrieved_utc"] = "2026-12-23T17:14:59Z"
    with pytest.raises(ValueError, match="NBA_ROSTER_STAGE"):
        audit.verify_stage(root, saved)
