"""Source adapter: reconstructed NBA point forecasts vs. published DraftKings closing lines.

Here a spread of -4 implies a market home-margin point of +4. The provider records
scheduled tip but no per-price observation clock. This adapter never grants CLV,
prospective forecast, winner probability, authenticated clock or betting credit.
"""
import argparse
from collections import defaultdict
import csv
from datetime import datetime
import gzip
from hashlib import sha256
import io
import json
import math
from pathlib import Path
from zipfile import ZipFile
from zoneinfo import ZoneInfo

ROOT = Path(__file__).resolve().parents[2]
CACHE = ROOT / "data/research/cross_sport/closing/nba_dk_close_bridge.csv"
COHORT = ROOT / "data/research/distribution_replay_20261007/nba"
ZIP_SHA = "d81536e42714482264d747b83d2be403d5ef49575b72a2ed4254b1b95cb7b147"
HISTORY_SHA = "aaf8331bd050aacdab857356bae95a7fa36785352df6fc52093c5006c6ca531d"
COHORT_SHA = {"margin":"62488c8c4f5dd575a080f63acff10ee1c839164cbe0a44bcfb5631e49c9ab15e",
              "total":"d355e3222c0628d37dc8d09dd5115865305a586e6e768626ab443d3cd7f96d67"}
CACHE_SHA = "0c510834b6ff3ae9a059b7d3a2064e034d7b2d5154595ffd3bc3a512dec6eb45"
PRICE_SOURCE = "https://odds-api.io/historical-odds-api"
LICENSE = "https://creativecommons.org/licenses/by/4.0/"
PRODUCTS = (("spread", "margin", "Spread", "price_home", "price_away"),
            ("total", "total", "Totals", "price_over", "price_under"))
COLUMNS = ("odds_api_event", "utc", "home", "away", "final_home", "final_away", "espn_event", "crosswalk",
           "spread", "spread_price_1", "spread_price_2", "total", "total_price_1", "total_price_2")


def _pin(path, digest):
    b = Path(path).read_bytes()
    if sha256(b).hexdigest() != digest:
        raise ValueError("UNREVIEWED_INPUT_DIGEST:"+str(Path(path).name))
    return b


def _check(condition, msg):
    if not condition:
        raise ValueError(msg)


def _timestamp(s):
    t = datetime.fromisoformat(s)
    _check(t.utcoffset() is not None, "NAIVE_TIME")
    return t


def build_bridge(odds_zip, history_json):
    """Build the committed minimal lookup from two independently digest-bound sources."""
    with ZipFile(io.BytesIO(_pin(odds_zip, ZIP_SHA))) as z:
        events = list(csv.DictReader(io.StringIO(z.read("events.csv").decode())))
        quotes = list(csv.DictReader(io.StringIO(z.read("closing_odds.csv").decode())))
    native = json.loads(_pin(history_json, HISTORY_SHA))
    by_sides = defaultdict(list)
    for row in native["score_history"]:
        by_sides[(row["home_team"], row["away_team"], _timestamp(row["start_time_utc"]))].append(row)
    dk = {}
    for q in quotes:
        if q["league"] != "NBA" or q["bookmaker"] != "DraftKings" or q["market"] not in ("Spread","Totals"):
            continue
        key = (q["event_id"],q["market"])
        _check(key not in dk,"DUPLICATE_CONTRACT")
        dk[key] = q
    out = io.StringIO()
    w = csv.DictWriter(out,fieldnames=COLUMNS,lineterminator="\n")
    w.writeheader()
    seen, matched = set(), set()
    for e in events:
        if e["league"] != "NBA":
            continue
        eid = e["event_id"]
        _check(eid not in seen, "DUPLICATE_PROVIDER_FIXTURE")
        seen.add(eid)
        h,a = e["home_team"],e["away_team"]
        pair = by_sides.get((h,a,_timestamp(e["kickoff_utc"])), [])
        row = dict(odds_api_event=eid,utc=e["kickoff_utc"],home=h,away=a,
                   final_home=e["home_score"],final_away=e["away_score"],
                   espn_event="",crosswalk="NO_UNIQUE_EXACT_TEAM_START")
        if len(pair)==1:
            v = pair[0]
            if not v["final"] or (float(v["home_score"]),float(v["away_score"])) != (int(e["home_score"]),int(e["away_score"])):
                row["crosswalk"] = "FINAL_SCORE_CONFLICT"
            else:
                _check(v["event_id"] not in matched, "AMBIGUOUS_NATIVE_FIXTURE")
                matched.add(v["event_id"])
                row.update(espn_event=v["event_id"],crosswalk="MATCHED")
        for product,_,label,s1,s2 in PRODUCTS:
            q=dk.get((eid,label))
            if q:
                _check(all(q[k] == e[k] for k in ("home_team","away_team","kickoff_utc","home_score","away_score")),
                       "PRICE_FIXTURE_DRIFT")
                _check(all(math.isfinite(float(q[k])) for k in ("line",s1,s2)) and min(float(q[s1]),float(q[s2]))>1,
                       "INVALID_PRICE_PAIR")
                row.update({product:q["line"],product+"_price_1":q[s1],product+"_price_2":q[s2]})
        w.writerow(row)
    return out.getvalue().encode()


def market_point(market, line):
    """Convert the exact home handicap to an implied home margin; totals retain their sign."""
    if market not in ("spread","total") or not math.isfinite(line):
        raise ValueError("UNSUPPORTED_POINT_CONTRACT")
    return -line if market == "spread" else line


def nba_close_point_rows(*, cache=CACHE):
    base=list(csv.DictReader(io.StringIO(_pin(cache,CACHE_SHA).decode())))
    model_rows = {}
    for prod, digest in COHORT_SHA.items():
        src = json.loads(gzip.decompress(_pin(COHORT/(prod+"_cohort.json.gz"),digest)))["evaluation"]
        keyed = {r["event_id"]:r for r in src}
        _check(len(keyed)==len(src), "DUPLICATE_NATIVE_PARENT")
        model_rows[prod]=keyed
    out=[]
    for r in base:
        t = _timestamp(r["utc"]);h,a = int(r["final_home"]),int(r["final_away"])
        for product,prod,label,s1,s2 in PRODUCTS:
            m=model_rows[prod].get(r["espn_event"])
            reason=r["crosswalk"] if r["crosswalk"] != "MATCHED" else None
            actual=h-a if product=="spread" else h+a
            native=None
            if not reason:
                if not m:reason="NO_MATCHED_MODEL"
                elif not (_timestamp(m["start_time_utc"])==t and m["observed"]==actual and m["settlement"]=="FULL_GAME_OT"
                          and m["historical_availability_proven"] is False and m["market_input"] is False
                          and math.isfinite(m["predicted_mean"])):
                    reason="MODEL_BINDING_FAILED"
                else:native=m["predicted_mean"]
            price_pair=r[product] != ""
            line=float(r[product]) if price_pair else None
            market_projection=market_point(product,line) if price_pair else None
            odd1=float(r[product+"_price_1"]) if price_pair else None
            odd2=float(r[product+"_price_2"]) if price_pair else None
            close_ref=odd2/(odd1+odd2) if price_pair else None
            if reason is None and not price_pair:reason="NO_BOOK_LINE_AND_PRICES"
            out.append(dict(sport="NBA",league="NBA",season="2025-26",slate=t.astimezone(ZoneInfo("America/Los_Angeles")).date().isoformat(),
                            event_id=r["espn_event"] or "OddsAPI-NBA:"+r["odds_api_event"],provider_event_id=r["odds_api_event"],
                            home=r["home"],away=r["away"],start=r["utc"],market=product,model=m["parent_model_id"] if native is not None else None,
                            forecast_sha256=m["forecast_sha256"] if native is not None else None,
                            settlement="FULL_GAME_OT",source=PRICE_SOURCE,source_sha256=ZIP_SHA,
                            source_cohort_sha256=COHORT_SHA[prod],book="DraftKings",
                            information_set="RETROSPECTIVE_RECONSTRUCTION",native_historical_pit_proven=False,
                            simulated_cutoff=m["forecast_cutoff"] if native is not None else None,cutoff_ts=None,writer_ts=None,
                            close_quote_clock=None,close_source="published_book_close" if price_pair else "missing",
                            line_at_close=line,line_at_cutoff=None,price_side_1=s1,price_side_2=s2,
                            side="home" if product=="spread" else "over",price_probability_basis="TWO_WAY_CONDITIONAL_ON_NO_PUSH",
                            close_price_1_decimal=odd1,close_price_2_decimal=odd2,
                            actual=actual,model_point=native,market_implied_point=market_projection,
                            final_margin=h-a,final_total=h+a,push_flag=(actual==market_projection) if price_pair else None,
                            p_model=None,p_novig_cutoff=None,p_novig_close=close_ref,clv_prob_points=None,
                            model_absolute_error=abs(native-actual) if reason is None else None,
                            market_absolute_error=abs(market_projection-actual) if reason is None else None,
                            close_point_error_status="ADMITTED_DIAGNOSTIC_ONLY" if reason is None else reason))
    return out


if __name__=="__main__":
    p=argparse.ArgumentParser(description="Rebuild the provider-to-ESPN closing-line bridge from exact raw sources")
    p.add_argument("odds_zip",type=Path);p.add_argument("history_json",type=Path);p.add_argument("--output",type=Path,required=True)
    opts=p.parse_args()
    b=build_bridge(opts.odds_zip,opts.history_json)
    _check(sha256(b).hexdigest()==CACHE_SHA, "REPLAY_DIGEST_MISMATCH")
    with opts.output.open("xb") as fp:fp.write(b)
