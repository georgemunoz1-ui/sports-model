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
