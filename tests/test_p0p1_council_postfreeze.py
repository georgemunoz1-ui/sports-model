"""Synthetic readback only. No live models or paid services."""
import hashlib
import json
from datetime import datetime, timezone

import pytest

from scripts.council_postfreeze import report
from scripts.daily_research_board import render

NOW = datetime(2025, 1, 5, 20, tzinfo=timezone.utc)
TIP = "2025-01-06T01:00:00Z"
OBS = "2025-01-05T19:10:00Z"
RULES = "NBA_FULL_GAME_OT"


def inputs():
    fixture = dict(event_id="901", home="CLE", away="SA", league="NBA", start_utc=TIP)
    contracts = {p: dict(line=line, rules=RULES, observed_utc=OBS)
                 for p, line in [("ML", None), ("ATS", 7.5), ("TOTAL", 235.5)]}
    values = {k: dict(line=c["line"], rules=RULES, wpl=[.4, 0, .6])
              for k, c in contracts.items()}
    values["TOTAL"]["points"] = 237
    arm = dict(fixture, issued_utc=OBS, products=values)
    event = dict(fixture, status="SCHEDULED", contracts=contracts, arms={"history": arm})
    packet = dict(schema="council.frozen.v1", cutoff_utc="2025-01-05T19:30:00Z",
                  date_pt="2025-01-05", frozen_utc="2025-01-05T19:40:00Z", events=[event])
    game = dict(fixture, home_p=.38, home_margin=-7.2, rounded_scores=True,
                away_score=122, home_score=114)
    snap = dict(schema="nba.epm.external.v1", date_pt=packet["date_pt"],
                source_url="https://dunksandthrees.com/games?date=2025-01-05",
                captured_utc=OBS, published_utc=OBS, games=[game])
    raw = json.dumps(snap).encode()
    c = dict(id="901", date=TIP, status={"type": {"state": "pre"}},
             competitors=[dict(homeAway=k, team={"abbreviation": fixture[k]})
                          for k in ("home", "away")])
    schedule = dict(leagues=[dict(slug="nba")], events=[dict(c, competitions=[c])])
    return packet, dict(snapshot=snap, source=raw,
                        expected_sha256=hashlib.sha256(raw).hexdigest(), schedule=schedule)


def test_no_rounding_flip_or_fabricated_probability():
    packet, source = inputs()
    frozen = json.dumps(packet)
    out = report(packet, [source], now=NOW)
    assert json.dumps(packet) == frozen
    assert not out["action_authority"] and out["official_units"] == 0
    products = out["events"][0]["products"]
    assert products["ML"]["disagreement"] == "SAME"
    assert products["ML"]["comparisons"][0]["home_or_over_gap_pp"] == pytest.approx(2)
    assert products["ATS"]["disagreement"] == "SPLIT"
    assert products["ATS"]["sources"][1]["direction"] == "HOME"
    assert products["TOTAL"]["sources"][0]["direction_conflict"]
    assert products["TOTAL"]["sources"][1]["rounding_sensitive"]
    assert "wpl" not in products["ATS"]["sources"][1]
    assert "wpl" not in products["TOTAL"]["sources"][1]


def test_gap_or_duplicate_is_not_agreement():
    packet, source = inputs()
    for evidence in ([], [source, source], [dict(source, source=b"corrupt")]):
        row, = report(packet, evidence, now=NOW)["events"]
        assert row["epm_status"] != "DIAGNOSTIC"
        assert all(p["disagreement"] == "UNAVAILABLE" and len(p["sources"]) == 1
                   for p in row["products"].values())


def test_controls_cannot_be_backdated_or_reversed():
    for change in ({"issued_utc": "2025-01-05T19:35:00Z"}, {"away": "XYZ"}):
        packet, source = inputs()
        packet["events"][0]["arms"]["history"].update(change)
        row, = report(packet, [source], now=NOW)["events"]
        assert all(p["disagreement"] == "UNAVAILABLE" for p in row["products"].values())


@pytest.mark.parametrize("change", [{"line": 6.5}, {"rules": "REGULATION"},
                                    {"wpl": [.30,.1,.60]}])
def test_different_or_impossible_contract(change):
    packet, source = inputs()
    packet["events"][0]["arms"]["history"]["products"]["ATS"].update(change)
    row, = report(packet, [source], now=NOW)["events"]
    assert row["products"]["ATS"]["disagreement"] == "UNAVAILABLE"
    assert row["products"]["ML"]["disagreement"] == "SAME"


def test_every_scope_preserved():
    packet, source = inputs()
    for league in ("NBA", "NHL", "MLS", "CFB", "CBB", "MLB", "WNBA", "NFL"):
        packet["events"].append(dict(packet["events"][0], league=league, event_id="900",
                                     arms={}, contracts={}))
    out = report(packet, [source], now=NOW)
    assert len(out["events"]) == 9
    for row in out["events"][1:]:
        assert len(row["products"]) == 3
        assert all(p["evidence"] == "HOLD" for p in row["products"].values())
    packet["events"].append(packet["events"][0])
    with pytest.raises(ValueError, match="DUPLICATE_EVENT"):
        report(packet, now=NOW)


def test_unverified_census_never_implies_consensus():
    row = dict(event_id="NBA:1", home="H", away="A", reason="MISSING_FIT")
    text = "\n".join(render(dict(stages={"nba": {"fixture_rows":[row]}})))
    assert "ATS | Total | Disagreement" in text
    assert "EPM pending" in text and "UNAVAILABLE" in text and "MISSING_FIT" in text
