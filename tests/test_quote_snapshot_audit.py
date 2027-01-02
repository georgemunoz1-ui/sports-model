import json
from datetime import datetime, timezone
from hashlib import sha256
import pytest

from pipelines.cards.quote_snapshot_audit import audit, observed_change
from scripts import capture_cross_sport_current_odds as C


def snap(root, monkeypatch, *, minute=0, line=-3, price=-110, book_clock=False,
         missing=False, quota=1, other=None, key="book"):
    monkeypatch.setenv("THE_ODDS_API_KEY","synthetic-test-no-provider")
    def clock(s):
        return datetime(2026,12,13,12,minute,s,tzinfo=timezone.utc)
    m = {"key":"spreads","outcomes":[dict(name="H",point=line,price=price)]}
    if not missing:
        m["outcomes"].append(dict(name="A",point=-line if other is None else other,price=-110))
    if not book_clock:
        m["last_update"] = clock(0).isoformat()
    game = dict(id="event",sport_key=C.SPORTS["NBA"],home_team="H",away_team="A",
                commence_time="2026-12-13T14:00:00Z",
                bookmakers=[dict(key=key,last_update=clock(0).isoformat(),markets=[m])])
    ticks = iter(map(clock,(1,2,3)))
    credits = {"x-requests-last":quota,"x-requests-used":3,"x-requests-remaining":4}
    C.capture("NBA","spreads",root,free_plan_confirmed=True,
              fetch=lambda *_:(200,credits,json.dumps([game]).encode()), clock=lambda:next(ticks))
    return dict(folder=root,receipt_sha256=sha256((root/"receipt.json").read_bytes()).hexdigest(),
                decision_utc=clock(4).isoformat(),max_age_seconds=60,max_credits=1)


def test_same_line_price_and_moving_handicap_separate(tmp_path, monkeypatch):
    a,b,c = (audit(**snap(tmp_path/str(i),monkeypatch,minute=i,**arg))[0]
             for i,arg in enumerate(({},{"price":-125},{"line":-3.5})))
    assert a["no_vig_decisive"] == .5 and a["overround"] == pytest.approx(1/21)
    assert not a["authenticated_entry"] and a["clv"] is None
    change=observed_change(a,b)
    assert change["line_change"] == 0 and change["same_line_implied_change"] > 0
    move=observed_change(b,c)
    assert move["line_change"] == -.5 and move["same_line_no_vig_change"] is None
    assert move["same_line_implied_change"] is None and move["movement_class"] == "unknown"
    with pytest.raises(ValueError,match="CLOCK_ORDER"):
        observed_change(b,a)
    with pytest.raises(ValueError,match="PAIR_IDENTITY"):
        observed_change(a,dict(b,bookmaker="x"))


@pytest.mark.parametrize("kw,reason", [({"missing":True},"PAIR_INCOMPLETE"),
    ({"book_clock":True},"MARKET_CLOCK"), ({"quota":2},"QUOTA_HOLD"),
    ({"other":-3},"LINE_PAIR"), ({"line":-3.25},"LINE_PAIR")])
def test_source_holds(tmp_path,monkeypatch,kw,reason):
    with pytest.raises(ValueError,match=reason):
        audit(**snap(tmp_path/"s",monkeypatch,**kw))


def test_clock_and_digest_holds(tmp_path,monkeypatch):
    a=snap(tmp_path/"s",monkeypatch)
    for kw,reason in [({"max_age_seconds":2},"EXPIRED"),({"decision_utc":"2026-12-13T12:00:01Z"},"CUTOFF"),
                      ({"receipt_sha256":"a"*64},"RECEIPT_DIGEST")]:
        with pytest.raises(ValueError,match=reason):
            audit(**{**a,**kw})
    (a["folder"]/"response.bin").write_bytes(b"[]")
    with pytest.raises(ValueError,match="RAW_DIGEST"):
        audit(**a)
