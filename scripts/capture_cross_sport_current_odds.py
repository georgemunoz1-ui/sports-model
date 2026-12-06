#!/usr/bin/env python3
"""Capture one current Odds API sport/market/US-region response; never enroll a quote.

Manual use only. Uses the existing THE_ODDS_API_KEY from the environment, which
the operator must provision on the free plan. No signup, polling, retries,
historical odds, evaluations, or closing-price certification. Documentation:
https://the-odds-api.com/liveapi/guides/v4/
"""
import argparse
from collections import Counter
from datetime import datetime, timezone
from hashlib import sha256
import http.client
import json
import math
import os
from pathlib import Path
from urllib.parse import urlencode, quote, quote_plus

HOST = "api.the-odds-api.com"
SPORTS = {"NFL": "americanfootball_nfl", "CFB": "americanfootball_ncaaf",
          "NBA": "basketball_nba", "WNBA": "basketball_wnba", "CBB": "basketball_ncaab",
          "NHL": "icehockey_nhl", "MLB": "baseball_mlb", "MLS": "soccer_usa_mls"}
MARKETS = ("h2h", "spreads", "totals")
MAX_BYTES = 4 * 1024 * 1024


def utc():
    return datetime.now(timezone.utc)


def instant(s):
    if not isinstance(s, str):
        return None
    try:
        t = datetime.fromisoformat(s.replace("Z", "+00:00"))
        return t.astimezone(timezone.utc) if t.utcoffset() is not None else None
    except (ValueError, OverflowError):
        return None


def request(path, public_params, key):
    """One TLS GET to a fixed host: http.client does not follow redirects."""
    conn = http.client.HTTPSConnection(HOST, timeout=15)
    try:
        conn.request("GET", path + "?" + urlencode({**public_params, "apiKey": key}),
                     headers={"Accept": "application/json", "User-Agent": "sports-model-research/1"})
        r = conn.getresponse()
        quota = {k: int(v) for k in ("x-requests-remaining", "x-requests-used", "x-requests-last")
                 if (v := r.getheader(k)) and v.isascii() and v.isdigit() and len(v) <= 12}
        return r.status, quota, r.read(MAX_BYTES+1)
    finally:
        conn.close()


def review(payload, sport_key, market, retrieved):
    """Retain provider identities only, without binding model, cutoff or actual start."""
    if not isinstance(payload, list):
        raise ValueError("INVALID_ENVELOPE")
    rows, holds = [], Counter()
    ids = Counter(ev.get("id") for ev in payload if isinstance(ev, dict) and isinstance(ev.get("id"), str))
    for ev in payload:
        if not isinstance(ev, dict):
            holds["INVALID_EVENT"] += 1
            continue
        eid, home, away = (ev.get(k) for k in ("id", "home_team", "away_team"))
        start = instant(ev.get("commence_time"))
        if (ev.get("sport_key") != sport_key or not all(isinstance(s, str) and s.strip() for s in
                (eid, home, away)) or home == away or not start or ids[eid] != 1):
            holds["INVALID_OR_AMBIGUOUS_EVENT"] += 1
            continue
        if retrieved >= start:
            holds["AT_OR_AFTER_PROVIDER_START"] += 1
            continue
        books = ev.get("bookmakers")
        if not isinstance(books, list) or not books:
            holds["BOOKMAKERS_UNAVAILABLE"] += 1
            continue
        keys = Counter(b.get("key") for b in books if isinstance(b, dict) and isinstance(b.get("key"), str))
        for book in books:
            if not isinstance(book, dict) or not isinstance(book.get("key"), str) or not book["key"].strip() or keys[book["key"]] != 1:
                holds["INVALID_OR_AMBIGUOUS_BOOK"] += 1
                continue
            markets = book.get("markets")
            chosen = [m for m in markets if isinstance(m, dict) and m.get("key") == market] if isinstance(markets, list) else []
            if len(chosen) != 1:
                holds["REQUESTED_MARKET_MISSING_OR_AMBIGUOUS"] += 1
                continue
            m = chosen[0]
            clock_source = "market.last_update" if "last_update" in m else "bookmaker.last_update"
            updated = instant(m.get("last_update") if "last_update" in m else book.get("last_update"))
            if not updated or updated > retrieved or updated >= start:
                holds["SOURCE_UPDATE_MISSING_INVALID_OR_FUTURE"] += 1
                continue
            offers = m.get("outcomes")
            if not isinstance(offers, list) or not offers:
                holds["OUTCOMES_UNAVAILABLE"] += 1
                continue
            sides = Counter(o.get("name") for o in offers if isinstance(o, dict) and isinstance(o.get("name"), str))
            allowed = {"Over", "Under"} if market == "totals" else {home, away}
            if market == "h2h" and sport_key == SPORTS["MLS"]:
                allowed.add("Draw")
            for o in offers:
                if not isinstance(o, dict) or not isinstance(o.get("name"), str) or o["name"] not in allowed or sides[o["name"]] != 1:
                    holds["INVALID_OR_AMBIGUOUS_SIDE"] += 1
                    continue
                odds, line = o.get("price"), o.get("point")
                if (type(odds) is not int or abs(odds) < 100 or
                    (market != "h2h" and (type(line) not in (float, int) or not math.isfinite(line))) or
                    (market == "h2h" and line is not None)):
                    holds["INVALID_PRICE_OR_LINE"] += 1
                    continue
                rows.append(dict(provider_event_id=eid, provider_scheduled_start=start.isoformat(), home=home,
                                 away=away, bookmaker=book["key"], market=market, side=o["name"], line=line,
                                 american_odds=odds, source_update_at=updated.isoformat(), update_field=clock_source))
    return rows, dict(holds)


def capture(sport, market, output, *, free_plan_confirmed=False, fetch=request, clock=utc):
    sport_key = SPORTS[sport]
    if market not in MARKETS:
        raise ValueError("UNSUPPORTED_MARKET")
    path = f"/v4/sports/{sport_key}/odds"
    params = {"regions": "us", "markets": market, "oddsFormat": "american", "dateFormat": "iso"}
    output = Path(output)
    output.mkdir(mode=0o700, parents=True, exist_ok=False)
    key = os.environ.get("THE_ODDS_API_KEY", "").strip()
    started = clock()
    r = dict(schema="sports.current_odds_capture.v1", sport=sport, market=market,
             source_url=f"https://{HOST}{path}?{urlencode(params)}", request_started_at=started.isoformat(),
             retrieved_at=None, response_sha256=None, raw_file=None, http_status=None, quota={},
             free_plan_attested_by_caller=free_plan_confirmed is True, request_attempts=0, holds={}, quotes=[], supplied_event_count=None,
             evidence_class="CURRENT_SNAPSHOT_ONLY", exact_cutoff_verified=False, close_verified=False,
             limitation="Provider scheduled start and update clocks only. A last retained pre-start price is a proxy unless a closing source independently verifies it.")
    if not key:
        r["status"] = "THE_ODDS_API_KEY_UNCONFIGURED"
    elif free_plan_confirmed is not True:
        r["status"] = "FREE_PLAN_NOT_CONFIRMED"
    else:
        r["request_attempts"] = 1
        try:
            status, quota, raw = fetch(path, params, key)
            retrieved = clock()  # after full body read; never use request time to admit a quote
            r.update(http_status=status, quota=quota, retrieved_at=retrieved.isoformat())
            if len(raw) > MAX_BYTES:
                r["status"] = "RESPONSE_TOO_LARGE"
            else:
                r["response_sha256"] = sha256(raw).hexdigest()
                # Error providers/proxies can echo a request URL. Never retain it if it includes the key.
                if any(v.encode() in raw for v in (key, quote(key, safe=""), quote_plus(key, safe=""))):
                    r["status"] = "SENSITIVE_RESPONSE_WITHHELD"
                else:
                    with (output/"response.bin").open("xb") as f:
                        f.write(raw)
                    r["raw_file"] = "response.bin"
                    if status != 200:
                        r["status"] = "HTTP_ERROR"
                    elif retrieved < started:
                        r["status"] = "CLOCK_ORDER_INVALID"
                    else:
                        payload = json.loads(raw)
                        r["quotes"], r["holds"] = review(payload, sport_key, market, retrieved)
                        r["supplied_event_count"] = len(payload)
                        r["status"] = ("CAPTURED_WITH_HOLDS" if r["holds"] else
                                       "CAPTURED" if r["quotes"] else "NO_PROVIDER_OFFERS")
        except (http.client.HTTPException, OSError, ValueError, OverflowError) as exc:
            # Exception messages can contain a credentialed URL, so retain only the class.
            r.update(status="ACQUISITION_OR_PARSE_FAILED", failure_class=type(exc).__name__)
    r["finished_at"] = clock().isoformat()
    with (output/"receipt.json").open("x") as f:
        json.dump(r, f, sort_keys=True, indent=2, allow_nan=False)
        f.write("\n")
    return r


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--sport", choices=sorted(SPORTS), required=True)
    p.add_argument("--market", choices=MARKETS, default="h2h")
    p.add_argument("--free-plan-confirmed", action="store_true", help="Attest this key uses a free plan; otherwise no request")
    p.add_argument("--output", required=True, type=Path, help="New capture directory; never reused")
    a = p.parse_args()
    r = capture(a.sport, a.market, a.output, free_plan_confirmed=a.free_plan_confirmed)
    print(json.dumps({"status": r["status"], "quotes": len(r["quotes"]), "requests": r["request_attempts"]}))
    return 0 if r["status"] in {"CAPTURED", "NO_PROVIDER_OFFERS"} else 2


if __name__ == "__main__":
    raise SystemExit(main())
