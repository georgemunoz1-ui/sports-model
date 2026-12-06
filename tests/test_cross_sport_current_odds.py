from datetime import datetime, timezone
from hashlib import sha256
import json
import pytest

from scripts import capture_cross_sport_current_odds as C

KEY = "fixture-private-key-never-log"
D = "2026-12-05T"


def at(time):
    return datetime.fromisoformat(D+time+"+00:00")


def event(start="18:00:00", last="16:55:00"):
    return {"id":"provider-11","sport_key":C.SPORTS["MLB"],"home_team":"H","away_team":"A",
            "commence_time":D+start+"Z", "bookmakers":[{"key":"book","last_update":D+last+"Z",
            "markets":[{"key":"h2h","outcomes":[{"name":"A","price":-120},{"name":"H","price":110}]}]}]}


def test_one_current_get_keeps_source_and_both_clocks_without_promoting_price(tmp_path,monkeypatch):
    monkeypatch.setenv("THE_ODDS_API_KEY", KEY)
    raw=json.dumps([event()]).encode()
    dest=tmp_path/"capture"
    def fetch(path,params,key):
        assert path=="/v4/sports/baseball_mlb/odds" and params=={
            "regions":"us","markets":"h2h","oddsFormat":"american","dateFormat":"iso"}
        assert key==KEY
        return 200, {"x-requests-last":1}, raw
    times=iter([at("16:59:59"),at("17:00:00"),at("17:00:01")])
    r=C.capture("MLB","h2h",dest,free_plan_confirmed=True,fetch=fetch,clock=lambda: next(times))
    assert r["request_attempts"]==1 and r["status"]=="CAPTURED" and r["http_status"]==200
    assert r["request_started_at"]<r["retrieved_at"]<r["finished_at"] and len(r["quotes"])==2
    assert r["quotes"][0]["source_update_at"]<r["retrieved_at"]
    assert not r["close_verified"] and not r["exact_cutoff_verified"]
    assert (dest/"response.bin").read_bytes()==raw and r["response_sha256"]==sha256(raw).hexdigest()
    assert KEY not in (dest/"receipt.json").read_text()
    with pytest.raises(FileExistsError):
        C.capture("MLB","h2h",dest,free_plan_confirmed=True,fetch=lambda *_: pytest.fail("reused directory allowed a GET"))


def test_missing_key_never_contacts_provider(tmp_path,monkeypatch):
    monkeypatch.delenv("THE_ODDS_API_KEY",raising=False)
    r=C.capture("NHL","spreads",tmp_path/"capture",free_plan_confirmed=True,fetch=lambda *_:pytest.fail("read without credential"))
    assert r["status"]=="THE_ODDS_API_KEY_UNCONFIGURED" and r["request_attempts"]==0
    assert not r["quotes"] and r["raw_file"] is None


def test_arrival_at_start_and_bad_provider_clocks_cannot_enter_quotes():
    one=event(start="17:00:00")
    two=event(last="17:00:01"); two["id"]="two"
    three=event(); three["id"]="three"
    three["bookmakers"][0]["markets"][0]["last_update"]=None
    rows,holds=C.review([one,two,three],C.SPORTS["MLB"],"h2h",at("17:00:00"))
    assert not rows and holds=={"AT_OR_AFTER_PROVIDER_START":1,"SOURCE_UPDATE_MISSING_INVALID_OR_FUTURE":2}


def test_ambiguous_identities_do_not_create_replicated_quotes():
    rows,holds=C.review([event(),event()],C.SPORTS["MLB"],"h2h",at("17:00:00"))
    assert not rows and holds["INVALID_OR_AMBIGUOUS_EVENT"]==2
    e=event(); e["bookmakers"][0]["markets"][0]["outcomes"]=[{"name":"A","price":1}]
    assert C.review([e],C.SPORTS["MLB"],"h2h",at("17:00:00"))==([],{"INVALID_PRICE_OR_LINE":1})


def test_http_rate_limit_and_key_echo_are_not_empty_coverage(tmp_path,monkeypatch):
    monkeypatch.setenv("THE_ODDS_API_KEY", KEY)
    for code,body,status in [(429,b'{"message":"quota limit"}',"HTTP_ERROR"),
                             (401,KEY.encode(),"SENSITIVE_RESPONSE_WITHHELD"),(200,b'[]',"NO_PROVIDER_OFFERS")]:
        dest=tmp_path/str(code)
        r=C.capture("NBA","totals",dest,free_plan_confirmed=True,fetch=lambda *_:(code,{},body))
        assert r["status"]==status and r["http_status"]==code and r["quotes"]==[]
        assert r["response_sha256"]==sha256(body).hexdigest()
        assert all(KEY.encode() not in f.read_bytes() for f in dest.iterdir())


def test_credentialed_exception_is_redacted(tmp_path,monkeypatch):
    monkeypatch.setenv("THE_ODDS_API_KEY", KEY)
    def fail(*args): raise OSError("GET?apiKey="+KEY)
    r=C.capture("CFB","totals",tmp_path/"test",free_plan_confirmed=True,fetch=fail)
    assert r['status']=='ACQUISITION_OR_PARSE_FAILED' and r['failure_class']=='OSError'
    assert KEY not in (tmp_path/"test"/"receipt.json").read_text()


def test_configured_key_without_attested_free_plan_blocks_network(tmp_path,monkeypatch):
    monkeypatch.setenv("THE_ODDS_API_KEY", KEY)
    r=C.capture("CFB","h2h",tmp_path/"capture",fetch=lambda *_:pytest.fail("unconfirmed plan"))
    assert r["status"]=="FREE_PLAN_NOT_CONFIRMED" and r["request_attempts"]==0
