"""Read-only, bounded public Kalshi depth probe. Never an operator expiry.

Reference https://docs.kalshi.com/api-reference/market/get-market-orderbook
and https://docs.kalshi.com/api-reference/market/get-markets.
The book is a distinct observation from the market metadata. The point-in-time
counteroffers are cancelable. No provider guarantee of persistence, verified
sports settlement, pregame binding, authenticated close, or fees assumed.
"""
import argparse
from decimal import Decimal
from hashlib import sha256
import http.client
from pathlib import Path
import re
from urllib.parse import urlencode

from .paired_feed import _check, _identity, _load, _utc
from .candidate import encode
from .select_pick import instant

SPORTS = {"KXNFLGAME","KXNBAGAME","KXNHLGAME","KXMLBGAME","KXWNBAGAME","KXNCAAFGAME","KXNCAAMBGAME","KXMLSGAME"}
SERIES = {stem+suffix for stem in ("KXNFL","KXNBA","KXNHL","KXMLB","KXWNBA","KXNCAAF","KXNCAAMB","KXMLS")
          for suffix in ("GAME","SPREAD","TOTAL")}
SPORTS.update(SERIES)
HOST = "external-api.kalshi.com"
MARKETS = "/trade-api/v2/markets"
MAX_BYTES = 2 * 1024 * 1024


def _get(path, log):
    entry = dict(url="https://"+HOST+path, started=_utc())
    log.append(entry)
    conn = http.client.HTTPSConnection(HOST,timeout=10)
    try:
        conn.request("GET",path,headers={"Accept":"application/json","Cache-Control":"no-cache"})
        response = conn.getresponse()
        entry["status"] = response.status
        _check(response.status==200,"HTTP_"+str(response.status))
        _check(response.getheader("Content-Type","").split(";")[0].strip().lower()=="application/json",
               "INVALID_MEDIA_TYPE")
        raw = response.read(MAX_BYTES+1)
        entry["retrieved"] = _utc()
        _check(0<len(raw)<=MAX_BYTES,"RESPONSE_SIZE")
        entry["sha256"] = sha256(raw).hexdigest()
        _check(instant(entry["started"])<=instant(entry["retrieved"]),"CLOCK_REGRESSION")
        return _load(raw)
    finally:
        conn.close()


def _fixed(value):
    _check(isinstance(value,str) and re.fullmatch(r"[0-9]{1,15}(?:\.[0-9]{1,8})?",value),
           "INVALID_FIXED_POINT")
    return Decimal(value)


def _best(levels):
    _check(isinstance(levels,list) and levels,"MISSING_DEPTH")
    previous = Decimal(0)
    for level in levels:
        _check(isinstance(level,list) and len(level)==2,"INVALID_LEVEL")
        price,size = map(_fixed,level)
        _check(previous < price < 1 and size>0,"INVALID_LEVEL")
        previous = price
    return price,size


def complementary_asks(body):
    """Return derived YES/NO best asks and available quantity, before fees."""
    fp = body["orderbook_fp"]
    y,y_qty = _best(fp["yes_dollars"])
    n,n_qty = _best(fp["no_dollars"])
    _check(y+n<1,"LOCKED_OR_CROSSED")
    return {"yes":(str(1-n),str(n_qty)), "no":(str(1-y),str(y_qty))}


def _ticker(value):
    return _identity(value) and re.fullmatch(r"[A-Z0-9][A-Z0-9._-]{0,126}",value)


def probe(*, series=None, ticker=None, day_code=None, event=None):
    """One page, then one orderbook, no fallback ticker or price selection."""
    log = []
    result = dict(schema="kalshi.public_depth.v1",requests=log,series=series,ticker=ticker,
                  status="HOLD",two_sided=False,certified_calibration_eligible=False,
                  executable=False,expires_at=None,quote_observed_at=None,
                  clock_basis="RETRIEVAL_ONLY",pregame_verified=False,
                  sportsbook_terms_verified=False,close_verified=False,clv=None,
                  selection="NO_PICK",action_authority=False,official_units=0,
                  market_overlay=False,publication_eligible=False)
    try:
        _check((series is None) != (ticker is None) and _ticker(series or ticker),"INVALID_SCOPE")
        scope = series or ticker.split("-")[0]
        _check(scope in SPORTS,"SPORTS_ONLY")
        if ticker:
            market = _get(MARKETS+"/"+ticker,log)["market"]
            _check(market["ticker"]==ticker,"MARKET_IDENTITY")
        else:
            if event is not None:
                _check(_ticker(event) and event.startswith(series+"-"),"INVALID_EVENT")
                result["expected_event"] = event
                query = urlencode(dict(event_ticker=event))
            else:
                query = urlencode(dict(series_ticker=series,status="open",limit=100,mve_filter="exclude"))
            page = _get(MARKETS+"?"+query,log)
            markets = page["markets"]
            _check(isinstance(markets,list),"MARKET_LIST")
            result.update(first_page_count=len(markets),more_pages=bool(page.get("cursor")))
            active = [m for m in markets if m["status"]=="active" and m["market_type"]=="binary"
                      and m["event_ticker"].startswith(series+"-")]
            if event is not None:
                active = [m for m in active if m["event_ticker"]==event]
            if day_code:
                active = [m for m in active if m["event_ticker"].startswith(series+"-"+day_code)]
                result["date_code_matches_on_page"] = len(active)
            _check(active,"NO_ACTIVE_BINARY_MARKET_ON_PAGE")
            _check(len({m["ticker"] for m in active})==len(active),"DUPLICATE_TICKER")
            market = min(active,key=lambda m:m["ticker"])
            ticker = result["ticker"] = market["ticker"]
        _check(not market.get("mve_collection_ticker") and not market.get("mve_selected_legs")
               and market["event_ticker"].startswith(scope+"-"),"MULTILEG_OR_WRONG_SERIES")
        _check(_ticker(ticker) and _ticker(market["event_ticker"])
               and ticker.startswith(market["event_ticker"]+"-"),"MARKET_IDENTITY")
        _check(market["status"]=="active" and market["market_type"]=="binary","INACTIVE_MARKET")
        start,end = instant(market["open_time"]),instant(market["close_time"])
        _check(start<=instant(log[0]["retrieved"])<end,"MARKET_CLOSED")
        rules = [market.get("rules_primary"),market.get("rules_secondary")]
        result.update(event_ticker=market["event_ticker"],market_close_time=market["close_time"],
                      rules_present=isinstance(rules[0],str) and bool(rules[0].strip()),
                      rules_sha256=sha256(encode(rules)).hexdigest())
        book = _get(MARKETS+"/"+ticker+"/orderbook?depth=1",log)
        _check(instant(log[0]["retrieved"])<=instant(log[1]["started"])
               <=instant(log[1]["retrieved"])<end,"MARKET_WINDOW")
        asks = complementary_asks(book)
        result.update(two_sided=True,derived_pair_sha256=sha256(encode(asks)).hexdigest(),
                      both_sides_at_least_one=all(Decimal(q)>=1 for _,q in asks.values()),
                      reason="DEPTH_ONLY_NO_OPERATOR_QUOTE_EXPIRY")
    except (KeyError,ValueError,TypeError,AttributeError,OSError,OverflowError,http.client.HTTPException) as exc:
        result["reason"] = str(exc) if type(exc) is ValueError and re.fullmatch("[A-Z0-9_]+",str(exc)) else type(exc).__name__
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    group = parser.add_mutually_exclusive_group(required=True)
    group.add_argument("--ticker")
    group.add_argument("--series")
    parser.add_argument("--output",required=True,type=Path)
    args = parser.parse_args()
    with args.output.open("xb") as out:
        result = probe(series=args.series,ticker=args.ticker)
        out.write(encode(result)+b"\n")
    print("KALSHI_PROBE",result["status"],result["reason"],len(result["requests"]))


if __name__=="__main__":
    main()
