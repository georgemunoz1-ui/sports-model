"""Historical sporting outcomes and two displayed DraftKings offers; never H2 admission.

These specific retained archives have been inspected for source semantics. Only
their exact bytes are accepted; an arbitrary export with the same columns (or
a user-supplied digest) does not enroll itself. One home-oriented winner row
per frozen fixture. None of these three archived quote producers establishes
independent book terms; do not score its offers as matching native contracts.
"""
import csv
from collections import defaultdict
from datetime import datetime
from hashlib import sha256
import io
import json
from contextlib import ExitStack
from math import isclose, isfinite
from pathlib import Path
from zipfile import ZipFile
from zoneinfo import ZoneInfo

from pipelines.cards.forecast_review import BINARY_SETTLEMENT


NOV27 = "3beaa9d49cd263937d7bb21a5b955a984427a69e7ac1310cfdd56c0ae4b1ff62"
NOV30 = "a887236e0729b95b64f61a4fcce679f992f98f7aad61c1ab375272b47ea2f4c7"
DEC4 = "b0d0678892206c3c0deba2bf4248669427123569f4e1254541e648312ec9c264"
DEC4_FINALS = "55bee9d3e973c27810a2b82c83884e45d89d307d2ccbbf8b4a8c3ff6883a2570"
PINS = frozenset((NOV27, NOV30, DEC4, DEC4_FINALS))
COHORT = "historical-snapshot"
PT = ZoneInfo("America/Los_Angeles")


def _guard(ok, code):
    if not ok:
        raise ValueError(code)


def _hash(raw):
    return sha256(raw).hexdigest()


def _canon(obj):
    return _hash(json.dumps(obj, sort_keys=True, separators=(",", ":")).encode())


def _csv(z, name):
    return list(csv.DictReader(io.StringIO(z.read(name).decode("utf-8-sig"))))


def _groups(rows, *fields):
    groups = defaultdict(list)
    for r in rows:
        groups[tuple(r[k] for k in fields)].append(r)
    return groups


def _one(rows, reason):
    _guard(len(rows) == 1, reason)
    return rows[0]


def _clock(s):
    _guard(isinstance(s, str) and s, "CLOCK_MISSING")
    t = datetime.fromisoformat(s.replace("Z", "+00:00"))
    _guard(t.utcoffset() is not None, "CLOCK_WITHOUT_OFFSET")
    return t


def _number(n, reason):
    _guard(n is not None and n != "" and not isinstance(n, bool), reason)
    v = float(n)
    _guard(isfinite(v), reason)
    return v


def _implied(v):
    x = _number(v, "UNPRICED")
    _guard(abs(x) >= 100, "INVALID_AMERICAN_PRICE")
    return (-x / (100-x)) if x < 0 else (100 / (x+100))


# Source semantics, independently of outcome, team, model, or quoted side.
# Nov 30's probability_basis is a model field. Dec 4's retained snapshot
# settlement was assigned by forecast_review.scoreboard_context from the league.
DISPLAY_SCOPE = {
    NOV27: "Full-game price displayed; house rules explicitly unverified",
    NOV30: "Native probability basis only; no independent book settlement terms",
    DEC4: "Review assigned native league scope; no independent book settlement terms",
}
DISPLAY_COHORT = "SPORTING_WINNER_AND_DISPLAYED_PRICE_ONLY"
TERMS_REASON = "OPERATOR_MONEYLINE_SETTLEMENT_SCOPE_UNVERIFIED"


def _display_only(*, model_prob, price_fraction, outcome, model_scope, scope_note):
    # The two displayed offers can be normalized; without terms we cannot
    # call either one a probability of winning the model's precise contract.
    return dict(snapshot_comparison_status=DISPLAY_COHORT, displayed_price_scope=scope_note,
                displayed_price_pair_home_fraction=price_fraction, sporting_winner_p_home=model_prob,
                sporting_home_win=outcome, sporting_winner_brier=(model_prob-outcome)**2,
                sporting_model_scope=model_scope, diagnostic_status="EXCLUDED",
                diagnostic_reasons=[TERMS_REASON], diagnostic_p_model=None,
                diagnostic_p_market=None, diagnostic_outcome=None,
                diagnostic_delta_brier=None, diagnostic_settlement=None)


def rescope_reviewed_parent(row):
    """Reclassify only records from the pinned v1 table on read; never rewrite it."""
    if row.get("diagnostic_status") != "ADMITTED" or row.get("source_sha256") not in DISPLAY_SCOPE:
        return row
    return {**row, **_display_only(model_prob=row["diagnostic_p_model"],
                                   price_fraction=row["diagnostic_p_market"],
                                   outcome=row["diagnostic_outcome"], model_scope=row["diagnostic_settlement"],
                                   scope_note=DISPLAY_SCOPE[row["source_sha256"]])}


def _evaluate(r, *, p, home_odds, away_odds, scores, cutoff, writer, retrieval,
              book, parent, quote_hash, model_scope, scope_note, market_ref=None):
    # Both retained NFL model heads explicitly condition on no tie, but the book
    # refund rule was never captured. A decisive final does not cure that gap.
    _guard(r["sport"] != "NFL", "NFL_TIE_REFUND_TERMS_UNVERIFIED")
    _guard(r["sport"].lower() in BINARY_SETTLEMENT, "BINARY_SCOPE_UNSUPPORTED")
    _guard(model_scope == BINARY_SETTLEMENT[r["sport"].lower()], "MODEL_OUTCOME_SCOPE_MISMATCH")
    _guard(r["model"] and parent and quote_hash and len(parent) == len(quote_hash) == 64,
           "MODEL_OR_LINEAGE_UNBOUND")
    _guard(book and book.lower().replace(" ", "") == "draftkings", "NOT_REFERENCE_BOOK")
    start, c, w, q = map(_clock, (r["start"], cutoff, writer, retrieval))
    _guard(c <= w < start and q < start, "NOT_VERIFIED_PREGAME")
    _guard(start.astimezone(PT).date().isoformat() == r["slate"], "WRONG_PACIFIC_SLATE")
    h, a = (_number(x, "FINAL_SCORES_MISSING") for x in scores)
    _guard(h >= 0 and a >= 0 and h.is_integer() and a.is_integer(), "INVALID_FINAL")
    _guard(h != a, "PUSH_OR_TIED_FINAL_EXCLUDED_FROM_BINARY_LOSSES")
    prob = _number(p, "FORECAST_MISSING")
    _guard(0 <= prob <= 1, "MODEL_PROBABILITY_RANGE")
    hi, ai = _implied(home_odds), _implied(away_odds)
    ref = hi/(hi+ai)
    if market_ref is not None:
        _guard(isclose(ref, float(market_ref), abs_tol=1e-8), "RETAINED_PAIR_MISMATCH")
    y = int(h > a)
    return dict(**_display_only(model_prob=prob, price_fraction=ref, outcome=y,
                                model_scope=model_scope, scope_note=scope_note),
                diagnostic_book="DraftKings", diagnostic_home_odds=float(home_odds),
                diagnostic_away_odds=float(away_odds),
                diagnostic_cutoff=cutoff, diagnostic_writer=writer, diagnostic_quote_retrieval=retrieval,
                diagnostic_quote_vintage="PRE_START_SNAPSHOT_NOT_AUTHENTICATED_AT_CUTOFF",
                diagnostic_forecast_ref=parent, diagnostic_quote_ref=quote_hash)


def _row(sport, event, model, date, start, home, away, source, index):
    sport = sport.upper()
    event = str(event)
    return dict(status="EXCLUDED", reasons=["ARCHIVED_SNAPSHOT_NOT_INDEPENDENTLY_AUTHENTICATED_AT_CUTOFF"],
                source="RETAINED_HISTORICAL_SNAPSHOT", source_sha256=source, source_index=index, sport=sport,
                event_id=event if event.startswith(sport+":") else sport+":"+event,
                model=model or None, market="moneyline", side="home", slate=date,
                home=home, away=away, start=start,
                p_model=None, p_market=None, outcome=None, delta_brier=None)


def _nov27(z):
    grades = _groups(_csv(z, "result27/November-27-Game-Grades.csv"), "event_id")
    card = json.loads(z.read("frozen/November-27-Early-Pregame-Card.json"))
    for i,f in enumerate(card["rows"]):
        r = _row(f["league"], f["event_id"], f.get("model"), card["metadata"]["slate"],
                 f["start_pt"], f["home"], f["away"], NOV27, i)
        def evaluate():
            _guard(str(f.get("status")).startswith("DIAGNOSTIC"), "HELD_OR_UNSUPPORTED_NATIVE")
            g = _one(grades[(r["event_id"],)], "FINAL_ID_NOT_UNIQUE")
            _guard(g["final_verified"] == g["score_by_team_corroborated"] == "True"
                   and g["strict_exclusion_detail"] in ("", "FINAL_RECONCILED"), "FINAL_OR_IDENTITY_HOLD")
            _guard((g["home"], g["away"], g["league"], g["model"]) ==
                   (r["home"], r["away"], r["sport"], r["model"])
                   and _clock(g["start_pt"]) == _clock(r["start"])
                   and _clock(g["forecast_writer"]) == _clock(f["writer"]), "FROZEN_IDENTITY_MISMATCH")
            q = f.get("quotes") or {}
            _guard(q.get("scope") == "full-game displayed on event summary; house rules unverified"
                   and q.get("ml_draw") is None, "FULL_GAME_TWO_WAY_SCOPE_UNBOUND")
            _guard(q.get("identity_ok") is True and q["event_id"] == r["event_id"] and
                   _clock(q["start_utc"]) == _clock(r["start"]) and q["source_sha256"] == g["quote_hash"],
                   "QUOTE_IDENTITY_UNVERIFIED")
            _guard((g["home_final"],g["away_final"]) == (g["home_team_score"],g["away_team_score"]),
                   "CORROBORATING_SCORES_DISAGREE")
            return _evaluate(r, p=f["p_home"], home_odds=q["ml_home"], away_odds=q["ml_away"],
                             scores=(g["home_final"],g["away_final"]), cutoff=f["cutoff"], writer=f["writer"],
                             retrieval=q["retrieved_at_utc"], book=q["book"], parent=g["original_parent_hash"],
                             quote_hash=q["source_sha256"], model_scope=BINARY_SETTLEMENT.get(r["sport"].lower()),
                             scope_note=DISPLAY_SCOPE[NOV27],
                             market_ref=q["markets"]["ml"]["home"]["no_vig"])
        yield _checked(r, evaluate)


def _pair(rows, key):
    frozen = {s:_one([x for x in rows if x[key].upper() == s], "PRICE_PAIR_MISSING_OR_AMBIGUOUS")
              for s in ("HOME","AWAY")}
    return frozen["HOME"], frozen["AWAY"]


def _nov30(z):
    final = _groups(_csv(z, "tables/fixture-results.csv"), "league", "event_id")
    quotes = _groups([q for q in _csv(z, "frozen/tables/exact-line-markets.csv")
                      if q["market"].lower() == "moneyline"], "league", "event_id")
    for i,f in enumerate(_csv(z, "frozen/2026-11-30-Regenerated-Card.csv")):
        r = _row(f["league"], f["event_id"], f["moneyline_model_id"], "2026-11-30",
                 f["start_utc"], f["home"], f["away"], NOV30, i)
        def evaluate():
            _guard(f["moneyline_model_id"], "HELD_OR_UNSUPPORTED_NATIVE")
            key = f["league"], f["event_id"]
            g = _one(final[key], "FINAL_ID_NOT_UNIQUE")
            _guard(g["result_status"] == "FINAL" and (f["home"],f["away"],f["forecast_sha256"]) ==
                   (g["home"],g["away"],g["forecast_sha256"]), "FINAL_OR_FROZEN_IDENTITY_MISMATCH")
            box = z.read(f'raw/box-{f["event_id"]}-{g["box_sha256"][:12]}.json')
            _guard(_hash(box) == g["box_sha256"], "FINAL_BOX_DIGEST_MISMATCH")
            comp = json.loads(box)["header"]["competitions"][0]
            scores = _espn_final(comp, r, f["event_id"])
            _guard(tuple(map(float,scores)) == (float(g["final_home"]),float(g["final_away"])),
                   "CORROBORATING_SCORES_DISAGREE")
            h,a = _pair(quotes[key], "side")
            _guard(h["selection"] == r["home"] and a["selection"] == r["away"] and
                   h["model_id"] == a["model_id"] == r["model"] and
                   all(h[k] == a[k] for k in ("book","quote_digest","quote_observed_utc","model_freeze_utc",
                                              "quote_source","probability_basis")), "PAIR_IDENTITY_MISMATCH")
            _guard(h["quote_digest"] and a["american_odds"] and h["american_odds"], "UNPRICED")
            _guard(h["probability_basis"].upper() in ("FULL GAME INCLUDING OVERTIME", "FULL_GAME_INCLUDING_OVERTIME")
                   or r["sport"] == "NFL", "FULL_GAME_SCOPE_UNBOUND")
            return _evaluate(r, p=h["model_decisive"], home_odds=h["american_odds"], away_odds=a["american_odds"],
                             scores=scores, cutoff=f["input_cutoff_utc"], writer=h["model_freeze_utc"],
                             retrieval=h["quote_observed_utc"], book=h["book"], parent=g["forecast_sha256"],
                             quote_hash=h["quote_digest"], model_scope=BINARY_SETTLEMENT.get(r["sport"].lower()),
                             scope_note=DISPLAY_SCOPE[NOV30],
                             market_ref=h["observed_pair_normalized"])
        yield _checked(r, evaluate)


def _espn_final(comp, r, raw_id):
    _guard(comp["id"] == raw_id and comp["status"]["type"]["completed"] is True and
           comp["status"]["type"]["name"] == "STATUS_FINAL", "NOT_MATCHED_FINAL")
    sides = _groups(comp["competitors"], "homeAway")
    h,a = [_one(sides[(s,)], "FINAL_SIDE_UNBOUND") for s in ("home","away")]
    # Exact provider IDs and named, designated sides; never use substring/fuzzy matches.
    def names(side):
        return {side["team"].get(k) for k in ("displayName", "shortDisplayName", "location")} - {None, ""}
    _guard(r["home"] in names(h) - names(a) and r["away"] in names(a) - names(h),
           "FINAL_ORIENTATION_UNBOUND")
    def value(x):
        v = x["score"]
        return v["displayValue"] if isinstance(v,dict) else v
    return value(h),value(a)


def _dec4(z, finals):
    reviews, events = {}, {}
    for i,f in enumerate(json.loads(z.read("board.json"))):
        league = f["league"]
        r = _row(league,f["event_id"],f["model_id"],"2026-12-04",f["start_utc"],
                 f["home"],f["away"],DEC4,i)
        r["diagnostic_final_source_sha256"] = DEC4_FINALS if finals is not None else None
        def evaluate():
            _guard(f["verified_pregame"] is True and f["forecast_review"], "HELD_OR_UNSUPPORTED_NATIVE")
            _guard(finals is not None, "MATCHED_FINAL_ARCHIVE_REQUIRED")
            if league not in reviews:
                parent = json.loads(z.read(f'native/{league}/'+("card.json" if league == "cbb" else "diagnostic_card.json")))
                review = json.loads(z.read(f["forecast_review"]))
                # The CBB review has slate=null; its hashed parent carries the date.
                _guard(review["parent_card_sha256"] == _canon(parent)
                       and parent.get("card_date", parent.get("date")) == r["slate"]
                       and review["slate"] in (r["slate"], None),
                       "UNBOUND_FORECAST_REVIEW")
                reviews[league] = parent, _groups(review["rows"],"event_id"), _groups(parent["forecasts"],"event_id")
                events[league] = _groups(json.loads(finals.read("raw/20261204"+league.upper()+".json"))["events"],"id")
            parent, review, native = reviews[league]
            b = _one(review[(r["event_id"],)], "MISSING_NATIVE_REVIEW")
            n = _one(native[(r["event_id"],)], "MISSING_NATIVE_ROW")
            _guard(b["parent_row_sha256"] == _canon(n) and b["timing"] == "PRE_START" and
                   (b["home"],b["away"],b["model_id"]) == (r["home"],r["away"],r["model"])
                   and _clock(b["start"]) == _clock(r["start"]), "NATIVE_IDENTITY_MISMATCH")
            id_ = r["event_id"].split(":",1)[1]
            final = _one(events[league][(id_,)], "FINAL_ID_NOT_UNIQUE")
            scores = _espn_final(_one(final["competitions"], "FINAL_COMPETITION_AMBIGUOUS"), r, id_)
            contracts = [dict(x["snapshot"], probabilities=x["probabilities"]) for x in b["contracts"]
                         if x.get("snapshot",{}).get("product") == "moneyline"]
            h,a = _pair(contracts, "side")
            _guard(all(h[k] == a[k] for k in ("provider","source_sha256","retrieved","event_start",
                                              "settlement","away","home","line")) and h["line"] is None and
                   h["away"] == r["away"] and h["home"] == r["home"] and
                   _clock(h["event_start"]) == _clock(r["start"]), "PAIR_IDENTITY_MISMATCH")
            _guard(h["probabilities"]["push"] == a["probabilities"]["push"] == 0 and
                   isclose(h["probabilities"]["win"]+a["probabilities"]["win"],1),
                   "BINARY_WINNER_COMPLEMENT_MISMATCH")
            home_p = f["winner_probability"] if f["winner"] == r["home"] else 1-f["winner_probability"]
            _guard(f["winner"] in (r["home"],r["away"]) and isclose(home_p,h["probabilities"]["win"]),
                   "WINNER_HEAD_MISMATCH")
            return _evaluate(r,p=home_p,home_odds=h["american_odds"],away_odds=a["american_odds"],
                             scores=scores,cutoff=parent["as_of_utc"],writer=parent["generated_at_utc"],
                             retrieval=h["retrieved"],book=h["provider"],parent=b["parent_row_sha256"],
                             quote_hash=h["source_sha256"],model_scope=h["settlement"],scope_note=DISPLAY_SCOPE[DEC4])
        yield _checked(r,evaluate)


def _checked(row, evaluate):
    try:
        row.update(evaluate())
    except (ValueError, TypeError, KeyError) as e:
        reason = ("MISSING_FIELD:"+str(e.args[0])) if isinstance(e,KeyError) else str(e)
        row.update(diagnostic_status="EXCLUDED", diagnostic_reasons=[reason])
    row.update(diagnostic_cohort=COHORT)
    return row


def annotate_diagnostics(table, paths, *, book=None):
    """Append/annotate diagnostics without changing prior strict statuses or scores.

    Additional ZIPs must exactly match a pinned digest; duplicated downloads
    don't create observations. Unreviewed non-ZIP rows stay visible in table.
    """
    result = [dict(row) for row in table]
    with ExitStack() as stack:
        archives = {}
        for path in map(Path,paths):
            if path.suffix.lower() != ".zip":
                continue
            raw = path.read_bytes()
            digest = _hash(raw)
            _guard(digest in PINS, "UNREVIEWED_SNAPSHOT_ARCHIVE:"+path.name)
            if digest not in archives:
                archives[digest] = stack.enter_context(ZipFile(io.BytesIO(raw)))
        _guard(DEC4_FINALS not in archives or DEC4 in archives, "DEC4_AGGREGATE_REQUIRED")
        for digest, adapter in ((NOV27,_nov27),(NOV30,_nov30),(DEC4,_dec4)):
            if digest in archives:
                rows = (adapter(archives[digest],archives.get(DEC4_FINALS)) if digest == DEC4
                        else adapter(archives[digest]))
                result.extend(rows)
    seen = set()
    for row in result:
        if row.get("diagnostic_status") == "ADMITTED" or row.get("snapshot_comparison_status") == DISPLAY_COHORT:
            key = tuple(row[k] for k in ("slate","sport","event_id","model"))
            _guard(key not in seen, "DUPLICATE_DIAGNOSTIC_EVENT_MODEL")
            seen.add(key)
            if book and str(book).lower().replace(" ","") != "draftkings":
                row.update(diagnostic_status="EXCLUDED", diagnostic_reasons=["NOT_REQUESTED_BOOK"],
                           diagnostic_delta_brier=None, snapshot_comparison_status=None,
                           displayed_price_pair_home_fraction=None)
        else:
            row.setdefault("diagnostic_status","EXCLUDED")
            row.setdefault("diagnostic_reasons",["SOURCE_NOT_ENROLLED_IN_HISTORICAL_SNAPSHOT"])
    return result
