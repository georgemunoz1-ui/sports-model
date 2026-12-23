import pytest
from scripts import source_early_markets as early


@pytest.mark.parametrize("key", ["day","run","revision","trigger","run_attempt","authority","built"])
def test_no_cross_attempt_joins(key):
    card = dict(day="2026-12-23",run="51",revision="a"*40,run_attempt="1",trigger="schedule",
                authority=False,built="2026-12-23T13:00:00Z")
    early._identity(card,card,card["day"])
    changed = dict(card)
    changed[key] = "2026-12-23T15:00:00Z" if key=="built" else "other"
    with pytest.raises(ValueError):
        early._identity(changed,card,card["day"])


def test_only_verified_native_evidence_by_cutoff():
    keys = dict(event_id="1", model_id="id",forecast_sha256="a"*64,cutoff="cutoff")
    event = dict(keys,layer="dashboard",trusted=True,use="NATIVE_PAIRS")
    q = dict(keys,period="FG",league="CBB",status="DIAGNOSTIC",conflict=False,
             timing="CAPTURED_BY_CUTOFF",market="ML",provider="publisher",operator="book",kind="REPORTED_OPEN")
    rows = [q,dict(q,conflict=True),dict(q,period="1H"),dict(q,timing="AFTER_CUTOFF"),
            dict(q,forecast_sha256="b"*64),dict(q,status="HOLD")]
    report = {"dashboard":{"day":dict(rows=rows)}}
    audit = dict(leagues=dict(CBB=dict(events=[event])))
    assert early._count(report,audit)["CBB"]["compared"] == 1
    event["trusted"] = False
    assert early._count(report,audit)["CBB"]["compared"] == 0


def test_elapsed_requires_exact_earlier_game_and_refresh_start_evidence():
    q=dict(id="5",league="CBB",start="2026-12-23T20:00Z",captured="2026-12-23T19:20Z")
    a,b=dict(games=[q]),dict(games=[],built="2026-12-23T20:02Z")
    live=dict(q,excluded="STATUS_IN_PROGRESS")
    assert early._elapsed(a,b,[live])==[q]
    for expired in [[], [dict(live,start="2026-12-23T20:01Z")], [dict(live,excluded="STATUS_CANCELED")],
                    [dict(live,league="NFL")],[live,dict(live,excluded="STATUS_POSTPONED")]]:
        assert not early._elapsed(a,b,expired)
    assert not early._elapsed(a,dict(b,games=[q]),[live])
    assert not early._elapsed(a,dict(b,built="2026-12-23T19:30Z"),[live])
