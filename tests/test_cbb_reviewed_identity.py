"""Offline identity checks. Only provider-field projections are in the regression fixture."""
import copy
import datetime as dt
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile


HERE = Path(__file__).resolve()
FIXTURE = HERE.parent / "fixtures" / "cbb_identity_20261207.json"
DAY = dt.date(2026, 12, 7)


def test_reviewed_pinned_collector(tmp_path):
    import pytest
    from scripts.cbb_identity_checkout import reviewed_identity_checkout, sha
    from scripts.daily_card_workflow import CBB_COMMIT

    if "CBB_PINNED_CHECKOUT" not in os.environ:
        pytest.skip("requires pinned CBB source checkout; required in Daily Card Generation CI")
    upstream = Path(os.environ["CBB_PINNED_CHECKOUT"])
    path = Path("scripts/capture_cbb_daily.py")
    original = sha(upstream / path)
    with reviewed_identity_checkout(upstream, tmp_path, CBB_COMMIT) as (checkout, provenance):
        assert provenance["base_collector_sha256"] == original
        assert provenance["effective_collector_sha256"] == sha(checkout / path) != original
        assert provenance["patch_sha256"] == sha(tmp_path / provenance["patch_file"])
        # Run within the effective checkout so capture and independent readback import
        # the same pinned module paths as the real CBB job.
        subprocess.run([sys.executable, str(HERE)], cwd=checkout, check=True)
    assert sha(upstream / path) == original


def check_matcher():
    sys.path.insert(0, str(Path.cwd()))
    from scripts import capture_cbb_daily as collector
    from scripts.cbb_reconciliation_gate import load_evidence, target_gate

    # December 15 pretip provider fields. UTRGV/Dayton (401911192, 6651239)
    # is a direct match. Middle Tennessee/Auburn (401920802, 6654617)
    # is reversed and must remain held without NCAA neutral-venue proof.
    def team(number, location):
        return {"id": number, "location": location}

    def event_pair(home, away, neutral):
        return {"competitions": [{"neutralSite": neutral, "competitors": [
            {"id": t["id"], "homeAway": side, "team": t}
            for t, side in ((home, "home"), (away, "away"))]}]}

    utrgv = team("292", "UT Rio Grande Valley")
    visiting = dict(isHome=False, nameShort="UTRGV", seoname="utrgv")
    direct = event_pair(team("2168", "Dayton"), utrgv, False)
    pairing = {"teams": [dict(isHome=True, nameShort="Dayton", seoname="dayton"), visiting]}
    assert collector.candidate_orientation(direct, pairing) == "DIRECT"
    assert collector.match_ncaa(direct, pairing)
    assert not collector.same_team(utrgv, dict(visiting, seoname="other"))
    assert not collector.same_team(utrgv, dict(visiting, nameShort="Other"))
    assert not collector.same_team(team("999999", "Other"), visiting)
    neutral = event_pair(team("2", "Auburn"), team("2393", "Middle Tennessee"), True)
    reversed_pair = {"teams": [dict(isHome=True, nameShort="Middle Tenn.", seoname="middle-tenn"),
                               dict(isHome=False, nameShort="Auburn", seoname="auburn")]}
    assert collector.candidate_orientation(neutral, reversed_pair) == "REVERSED"
    assert not collector.match_ncaa(neutral, reversed_pair)

    # 401919854/6652381 and 401922057/6654203 remain outside the D1 pair
    # scope. Identity coverage must not confer division membership.
    for number, location, host_id, host, short, seo in [
        ("2517", "Regis College", "284", "Stonehill", "Regis (MA)", "regis-ma"),
        ("495", "Bluefield", "2515", "Radford", "Bluefield Univ.", "bluefield-col"),
    ]:
        visitor = team(number, location)
        pair = event_pair(team(host_id, host), visitor, False)
        official = dict(isHome=False, nameShort=short, seoname=seo)
        game = {"teams": [dict(isHome=True, nameShort=host, seoname=host.lower()), official]}
        assert collector.match_ncaa(pair, game)
        assert not collector.same_team(visitor, dict(official, seoname="other"))
        assert not collector.same_team(visitor, dict(official, nameShort="other"))
        assert not collector.same_team(team("999999", "Other"), official)
        for entry in pair["competitions"][0]["competitors"]:
            entry["team"]["displayName"] = entry["team"]["location"]
        pair.update(id="1", date="2026-12-15T16:00Z", season={"type": 2})
        pair["competitions"][0].update(id="1", date=pair["date"], status={"type": {
            "name": "STATUS_SCHEDULED", "state": "pre", "completed": False}})
        assert collector.normalize(pair, {host_id})["both_d1"] is False

    fixture = json.loads(FIXTURE.read_text())
    event, contest = fixture["espn_event"], fixture["ncaa_contest"]

    def capture(events, contests, destination):
        # Reproduce the scorer's source API shapes, with synthetic receipt times
        # and digests for these field projections. The fixture links the full captures.
        def source(folder, url):
            if url.startswith(collector.STANDINGS):
                ids = {str(n) for n in range(300)} | {"357", "2443"}
                body = {"season": {"year": 2027}, "children": [{"standings": {
                    "entries": [{"team": {"id": n}} for n in sorted(ids)]}}]}
            elif url.startswith(collector.ESPN + "scoreboard"):
                body = {"events": events}
            elif url.startswith(collector.ESPN + "summary"):
                eid = url.rsplit("=", 1)[1]
                body = {"header": next(e for e in events if e["id"] == eid), "pickcenter": []}
            else:
                assert url in (collector.ncaa_url(DAY), collector.ncaa_url(DAY + dt.timedelta(days=1)))
                body = {"data": {"contests": contests}}
            raw = json.dumps(body, sort_keys=True).encode()
            digest = hashlib.sha256(raw).hexdigest()
            name = f"raw/{digest}.json"
            collector.write_once(folder / name, raw)
            return raw, {"url": url, "file": name, "sha256": digest, "retrieved_at_utc": "2026-12-07T10:31:00Z"}
        return collector.daily(DAY, destination, get=source)

    alias = collector.REVIEWED_NCAA_ALIASES.pop("357")
    try:
        assert collector.candidate_orientation(event, contest) is None
    finally:
        collector.REVIEWED_NCAA_ALIASES["357"] = alias
    assert collector.candidate_orientation(event, contest) == "DIRECT"
    away = next(x["team"] for x in event["competitions"][0]["competitors"] if x["homeAway"] == "away")
    rival = next(x for x in contest["teams"] if not x["isHome"])
    assert not collector.same_team({**away, "id": "2443"}, rival)
    assert not collector.same_team(away, {**rival, "nameShort": "unreviewed"})
    assert not collector.same_team(away, {**rival, "seoname": "unreviewed"})

    from unittest.mock import patch
    clock = "2026-12-07T10:32:00+00:00"
    with tempfile.TemporaryDirectory() as tmp, patch.object(collector, "utc", return_value=clock):
        root = Path(tmp)
        proof = capture([event], [contest], root / "joined")
        assert proof["status"] == "RECONCILED", proof
        row = proof["events"][0]
        assert (row["ncaa_contest_id"], row["candidate_contest_ids"], row["tip_policy"]) == (6652941, [6652941], "EXACT")
        manifest = (root / "joined" / "manifest.json").read_bytes()
        evidence = load_evidence(root / "joined", hashlib.sha256(manifest).hexdigest(), DAY, dt.datetime.fromisoformat(clock))
        target = {"id": "401925052", "h": "2443", "a": "357", "neutral": False, "utc": event["date"]}
        assert target_gate(target, evidence, dt.datetime.fromisoformat(clock))[0] is None

        duplicate = copy.deepcopy(event)
        duplicate["id"] = duplicate["competitions"][0]["id"] = "999999999"
        rows = capture([event, duplicate], [contest], root / "duplicate-espn")["events"]
        assert len(rows) == 2 and all(r["identity_hold_reason"] == "NCAA_CONTEST_CLAIMED_BY_MULTIPLE_ESPN_EVENTS" for r in rows)
        for label, contests, code in (
            ("absent", [], "NO_NCAA_TEAM_PAIR_MATCH"),
            ("many", [contest, {**contest, "contestId": 9999999}], "MULTIPLE_NCAA_CONTEST_CANDIDATES"),
            ("reversed", [{**contest, "teams": [{**t, "isHome": not t["isHome"]} for t in contest["teams"]]}],
             "AMBIGUOUS_OR_UNVERIFIED_TEAM_ORIENTATION"),
        ):
            row = capture([event], contests, root / label)["events"][0]
            assert row["identity_hold_reason"] == code and row["ncaa_contest_id"] is None
            if label == "reversed":
                proof = row["orientation_review"]
                assert proof["candidate_orientation"] == "REVERSED"
                assert proof["candidate_contest_id"] == 6652941
                assert proof["ncaa_neutral_site"] is None
                assert proof["ncaa_venue_supplied"] is False
                assert len(proof["scoreboard_sha256"]) == 64
            else:
                assert "orientation_review" not in row
        changed = {**contest, "startTimeEpoch": contest["startTimeEpoch"] + 1800}
        assert capture([event], [changed], root / "changed-tip")["events"][0]["status"] == "TIP_RECONCILIATION_REQUIRED"


if __name__ == "__main__":
    check_matcher()
