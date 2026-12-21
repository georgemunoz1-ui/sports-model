"""One-shot, read-only acquisition of an operator's executable two-way quote.

Only reviewed, no-cost, retention-permitted HTTPS origins belong in SOURCES.
A source is scoped to an exact track, product, settlement and operator terms
digest. No aggregator or current ESPN source presently establishes this
contract. An empty registry makes no outbound calls. No caller URL, retry,
credentials, inferred expiry, closing claim, wager or evidence enrollment.

The authenticated writer must pin the plan before acquisition and the returned
receipt digest before settlement. Local hashes alone do not establish provenance.
"""
from dataclasses import dataclass
from datetime import datetime, timezone
from hashlib import sha256
import http.client
import json
from pathlib import Path
import re
from urllib.parse import urlencode

from .candidate import encode
from .empirical import TRACKS
from .select_pick import instant, valid_line


@dataclass(frozen=True)
class Source:
    host: str
    path: str
    book: str
    terms_sha256: str
    max_age_seconds: int


# Key: (immutable source revision, track, product, settlement).
SOURCES = {}
LIMIT = 256 * 1024
MARKETS = {"moneyline": "ML", "margin": "ATS", "total": "TOTAL"}
FIELDS = frozenset(("league event_id model_id model_version forecast_sha256 provider_event_id "
                    "home away event_start product side line settlement frozen_at cutoff source_id").split())
EXTRA = frozenset(("day","run","attempt","sha"))


def _check(ok, code):
    if not ok:
        raise ValueError(code)


def _unique(pairs):
    obj = dict(pairs)
    _check(len(obj) == len(pairs), "DUPLICATE_JSON_KEY")
    return obj


def _load(raw):
    obj = json.loads(raw, object_pairs_hook=_unique)
    _check(isinstance(obj,dict), "NOT_AN_OBJECT")
    encode(obj)  # reject non-finite values throughout, including unused fields
    return obj


def _identity(v):
    return isinstance(v,str) and 0 < len(v) <= 256 and v == v.strip() and v.isprintable()


def _digest(v):
    return isinstance(v,str) and re.fullmatch("[a-f0-9]{64}",v)


def _resolve(p, pin, source_id):
    _check(isinstance(p,dict) and FIELDS <= p.keys() <= FIELDS | EXTRA
           and sha256(encode(p)).hexdigest() == pin, "PLAN_BINDING")
    _check(all(_identity(p[k]) for k in FIELDS-{"line"})
           and p["league"] in TRACKS and p["source_id"] == source_id
           and p["away"] != p["home"] and _digest(p["forecast_sha256"]), "PLAN_IDENTITY")
    kind = p["product"]
    _check(kind in MARKETS and valid_line(MARKETS[kind],p["line"])
           and p["side"] in (("OVER","UNDER") if kind == "total" else ("HOME","AWAY")),
           "PLAN_MARKET")
    _check(instant(p["frozen_at"]) < instant(p["cutoff"]) < instant(p["event_start"]), "PLAN_CLOCK")
    source = SOURCES.get((source_id,p["league"],kind,p["settlement"]))
    _check(source is not None, "NO_REVIEWED_EXECUTABLE_SOURCE")
    _check(re.fullmatch("[a-z0-9.-]+",source.host) and re.fullmatch("/[A-Za-z0-9/_-]+",source.path)
           and _identity(source.book) and _digest(source.terms_sha256)
           and type(source.max_age_seconds) is int and source.max_age_seconds > 0, "INVALID_SOURCE")
    params = {k:p[k] for k in ("league","provider_event_id","product","settlement","side","line")
              if p[k] is not None}
    return source, source.path + "?" + urlencode(params)


def _utc():
    return datetime.now(timezone.utc).isoformat()


def _request(source, path):
    conn = http.client.HTTPSConnection(source.host, timeout=10)
    try:
        conn.request("GET",path,headers={"Accept":"application/json","Cache-Control":"no-cache"})
        response = conn.getresponse()
        _check(response.status == 200, "HTTP_" + str(response.status))
        _check(response.getheader("Content-Type","").split(";")[0].strip().lower()=="application/json",
               "INVALID_MEDIA_TYPE")
        raw = response.read(LIMIT+1)
        _check(0 < len(raw) <= LIMIT, "INVALID_RESPONSE_SIZE")
        return raw
    finally:
        conn.close()


def _quote(p, source, raw, started, retrieved, decision):
    body = _load(raw)
    keys = ("league","provider_event_id","home","away","event_start","product","settlement")
    _check(body.get("schema") == "operator.two_way.v1" and body.get("book") == source.book
           and all(body.get(k)==p[k] for k in keys)
           and body.get("terms_sha256")==source.terms_sha256
           and body.get("push_policy")=="REFUND" and body.get("phase")=="PREGAME"
           and _identity(body.get("quote_version")), "OPERATOR_CONTRACT")
    obs, expiry = instant(body["observed"]), instant(body["expires_at"])
    cutoff, start = instant(p["cutoff"]), instant(p["event_start"])
    _check(instant(p["frozen_at"]) <= instant(started) <= instant(retrieved) <= decision <= cutoff
            < start and decision < expiry and instant(p["frozen_at"]) <= obs <= instant(retrieved)
           and (decision-obs).total_seconds() <= source.max_age_seconds, "OFFER_CLOCK")
    offers = body["offers"]
    _check(isinstance(offers,list) and len(offers)==2, "NOT_TWO_WAY")
    sides = {"OVER","UNDER"} if p["product"]=="total" else {"HOME","AWAY"}
    prices = {}
    for item in offers:
        _check(isinstance(item,dict) and set(item)=={"side","line","status","american_odds"}
               and item["status"]=="EXECUTABLE" and item["side"] in sides
               and item["side"] not in prices and type(item["american_odds"]) is int
               and abs(item["american_odds"]) >= 100, "INVALID_OFFER")
        expected = -p["line"] if p["product"]=="margin" and item["side"]!=p["side"] else p["line"]
        _check(valid_line(MARKETS[p["product"]],item["line"]) and item["line"]==expected,
               "NONCOMPLEMENTARY_LINE")
        prices[item["side"]] = item["american_odds"]
    opposite, = sides-{p["side"]}
    return dict({k:p[k] for k in (*keys,"line","side","source_id")}, provider=source.book,
                american_odds=prices[p["side"]],opposite_american_odds=prices[opposite],
                quote_version=body["quote_version"],terms_sha256=source.terms_sha256,
                source_sha256=sha256(raw).hexdigest(),observed=body["observed"],retrieved=retrieved,
                expires_at=body["expires_at"],clock_basis="OPERATOR_EXECUTABLE_WINDOW",
                executable=True)


def _write(path, raw):
    with path.open("xb") as f:
        f.write(raw)


def _receipt(source,path,pin,started,retrieved,quote):
    return dict(schema="paired_feed.v1",plan_sha256=pin,source_url="https://"+source.host+path,
                started=started,retrieved=retrieved,quote=quote,request_attempts=1,
                action_authority=False,official_units=0,market_overlay=False,close_verified=False)


def acquire(root, plan, plan_pin, source_id):
    """Return digest of the immutable receipt. No retries for a consumed plan."""
    source,path = _resolve(plan,plan_pin,source_id)
    folder = Path(root)/"paired_feed"/plan_pin
    folder.mkdir(mode=0o700,parents=True,exist_ok=False)
    _write(folder/"plan.json",encode(plan))
    started = _utc()
    try:
        _check(instant(plan["frozen_at"]) <= instant(started) < instant(plan["cutoff"]), "OUTSIDE_WINDOW")
        raw = _request(source,path)
        retrieved = _utc()  # after the last byte, never the request time
        _write(folder/"response.bin",raw)
        quote = _quote(plan,source,raw,started,retrieved,instant(retrieved))
        payload = encode(_receipt(source,path,plan_pin,started,retrieved,quote))
        _write(folder/"receipt.json",payload)
        return sha256(payload).hexdigest()
    except (http.client.HTTPException,OSError,ValueError,KeyError,TypeError,OverflowError) as exc:
        code = str(exc) if type(exc) is ValueError and re.fullmatch("[A-Z_0-9]+",str(exc)) else type(exc).__name__
        _write(folder/"hold.json",encode(dict(status="HOLD",reason=code,plan_sha256=plan_pin,
                                             action_authority=False,official_units=0)))
        raise ValueError(code) from None


def readback(root, plan, plan_pin, source_id, receipt_sha256, decision_at_utc):
    """Reparse original bytes and replay all bindings at the registry writer clock."""
    source,path = _resolve(plan,plan_pin,source_id)
    folder = Path(root)/"paired_feed"/plan_pin
    _check(not (folder/"hold.json").exists() and (folder/"plan.json").read_bytes()==encode(plan),
           "HELD_OR_CHANGED_PLAN")
    payload = (folder/"receipt.json").read_bytes()
    _check(sha256(payload).hexdigest()==receipt_sha256, "RECEIPT_PIN")
    r = _load(payload)
    raw = (folder/"response.bin").read_bytes()
    _check(0<len(raw)<=LIMIT and sha256(raw).hexdigest()==r["quote"]["source_sha256"], "RAW_PIN")
    quote = _quote(plan,source,raw,r["started"],r["retrieved"],instant(decision_at_utc))
    _check(payload==encode(_receipt(source,path,plan_pin,r["started"],r["retrieved"],quote)), "QUOTE_REPLAY")
    return quote
