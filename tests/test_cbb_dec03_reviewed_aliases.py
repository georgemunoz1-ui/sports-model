"""Reproduce the two December 3 holds from pregame ESPN and NCAA identity fields."""
import copy
import json
from pathlib import Path
from unittest.mock import patch

import pytest

from scripts import capture_cbb_daily as collector


EVIDENCE = json.loads((Path(__file__).parent / "fixtures/cbb_reviewed_aliases_20261203.json").read_bytes())
ROWS = EVIDENCE["rows"]


@pytest.mark.parametrize("row", ROWS, ids=[r["event_id"] for r in ROWS])
def test_only_the_reviewed_identity_resolves_the_original_hold(row):
    event, contest = row["espn_event"], row["ncaa_contest"]
    team = collector.sides(event["competitions"][0])["away"]["team"]
    official = next(t for t in contest["teams"] if not t["isHome"])
    assert team["id"] == row["team_id"]
    assert (official["nameShort"], official["seoname"]) == tuple(row["alias"])
    with patch.dict(collector.REVIEWED_NCAA_ALIASES):
        del collector.REVIEWED_NCAA_ALIASES[team["id"]]
        assert collector.candidate_orientation(event, contest) is None
    assert collector.candidate_orientation(event, contest) == "DIRECT"
    result = collector.reconcile_event(event, EVIDENCE["espn_source"], contest, EVIDENCE["ncaa_source"])
    assert (result["status"], result["event_id"], result["ncaa_contest_id"]) == (
        "PENDING", row["event_id"], contest["contestId"])
    assert (result["tip_policy"], result["tip_delta_seconds"]) == ("EXACT", 0)
    assert not collector.same_team(dict(team, id="unreviewed"), official)
    for key in ("nameShort", "seoname"):
        assert not collector.same_team(team, dict(official, **{key: "unreviewed"}))


def test_both_matches_must_have_one_independent_claim():
    events = {r["espn_event"]["id"]: (None, r["espn_event"], EVIDENCE["espn_source"]) for r in ROWS}
    contests = {r["ncaa_contest"]["contestId"]: (r["ncaa_contest"], EVIDENCE["ncaa_source"]) for r in ROWS}
    matches, claims = collector.candidate_claims(events, contests)
    for row in ROWS:
        contest_id = row["ncaa_contest"]["contestId"]
        assert matches[row["espn_event"]["id"]] == [contest_id]
        assert claims[contest_id] == 1

    duplicate = copy.deepcopy(ROWS[0]["espn_event"])
    duplicate["id"] = duplicate["competitions"][0]["id"] = "synthetic-distinct-id"
    events[duplicate["id"]] = (None, duplicate, EVIDENCE["espn_source"])
    _, claims = collector.candidate_claims(events, contests)
    assert claims[ROWS[0]["ncaa_contest"]["contestId"]] == 2
    assert claims[ROWS[1]["ncaa_contest"]["contestId"]] == 1
