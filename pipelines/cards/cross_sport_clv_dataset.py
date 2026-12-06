"""Append CLV evidence to each canonical row; no synthetic rows or live actions.

Optional evidence JSON: schema sports.cross_sport_clv_evidence.v1, files
(relative paths to raw SHA256s), records keyed by source_sha256/source_index.
Only code-reviewed envelope bytes may attest operator identity, last executable
quote, pre-start selection/anchor, model/settlement terms and extraction from
the retained sources. Both entry sides independently pass the existing H2 gate.
The caller cannot enroll a bundle. Final scores are not required for CLV.
"""
import csv
from collections import defaultdict
from hashlib import sha256
import json
from pathlib import Path

from models.common import discrete_research as D
from pipelines.cards.cross_sport_dataset import PACIFIC, _read, _require, _prob
from pipelines.cards.forecast_review import BINARY_SETTLEMENT, cbb_products, score_contract
from pipelines.cards.rolling_rows import quote_labels_compatible
from scripts.card_cutoff_evidence import RECEIPT_PATH, admitted_snapshots
from scripts.card_market_directions import _validate_snapshot

SCHEMA = "sports.cross_sport_clv_evidence.v1"
REVIEWED_CLV_EVIDENCE = frozenset()
BASIS = "AUTHENTICATED_SAME_BOOK_EXACT_CONTRACT_NO_VIG"
CLOSE_CLASSES = {"OPERATOR_TRUE_CLOSE", "PUBLISHER_REPORTED_CLOSE", "CONSENSUS_RESEARCH",
                 "PRESTART_PROXY", "MISSING"}
OPPOSITE = {"HOME":"AWAY", "AWAY":"HOME", "OVER":"UNDER", "UNDER":"OVER"}
MARKET = {"moneyline":"moneyline", "spread":"margin", "total":"total"}
NULLS = ("clv_basis", "contract_id", "p_open", "p_close", "clv_model_p_decisive",
         "clv_model_minus_cutoff_no_vig", "clv_close_minus_cutoff_no_vig",
         "clv_entry_vs_close_price_ratio", "clv_conditional_value_at_close",
         "clv_unsigned_push_mass", "clv_naive_even_probability", "clv_naive_market_probability",
         "clv_naive_open_to_close_delta", "clv_quote_open_pair","clv_quote_close_pair",
         "clv_open_observed","clv_open_retrieved","clv_close_observed","clv_close_retrieved",
         "clv_close_file_sha256","clv_entry_file_sha256","clv_selection_file_sha256",
         "clv_receipt_sha256", "clv_season")


def _eid(sport,event):
    return str(event).removeprefix(sport.upper()+":")


def _dec(a):
    _require(type(a) is int and abs(a)>=100, "INVALID_AMERICAN_ODDS")
    return 1+ (a/100 if a>0 else 100/(-a))


def _pair(qs, parent, sport, product, side, line, settle, policy, cutoff, book, close):
    _require(isinstance(qs,list) and len(qs)==2, "EXACTLY_TWO_PRICES_REQUIRED")
    pair={}
    for q in qs:
        if close:
            # A retrospective operator archive may be retrieved after start.
            # It is not a pregame quote capture: require a real pre-start
            # provider observation clock and independent terminal-quote review.
            _require(q.get("kind")=="contract" and q["home"]==parent["home_team"]
                     and q["away"]==parent["away_team"] and D.stamp(q["event_start"])==
                     D.stamp(parent["start_time_utc"]), "CLOSE_FIXTURE_BINDING")
            D.source_hash(q["source_sha256"])
        else:
            _validate_snapshot(q,parent,sport.lower())
        s=q["side"]
        _require(s in (side,OPPOSITE[side]) and s not in pair, "CONTRACT_SIDE_MISMATCH")
        opposite = -line if product=="margin" and s!=side else line
        _require(q["product"]==product and q["settlement"]==settle and q["line"]==opposite
                 and q["provider"]==book and q.get("tie_policy")==policy, "LINE_BOOK_OR_RULE_MISMATCH")
        _require(q.get("observed") and q.get("clock_basis")!="RETRIEVAL_ONLY","PROVIDER_CLOCK_REQUIRED")
        obs,ret=map(D.stamp,(q["observed"],q["retrieved"]))
        if close:
            _require(quote_labels_compatible(q, "RETROSPECTIVE_CLOSE") and cutoff < obs <= ret
                     and obs < D.stamp(parent["start_time_utc"]), "TRUE_CLOSE_CLOCK_OR_VINTAGE")
        else:
            _require(quote_labels_compatible(q, "SAME_CUTOFF") and obs==cutoff==ret,"NOT_AT_CUTOFF")
        _dec(q["american_odds"])
        pair[s]=q
    a,b=pair[side],pair[OPPOSITE[side]]
    _require(all(a[k]==b[k] for k in ("provider","observed","retrieved","source_sha256")),
             "UNPAIRED_QUOTE_SIDES")
    implied=1/_dec(a["american_odds"])
    return pair, implied/(implied+1/_dec(b["american_odds"]))


def _admit(row, rec, root, files, receipt_sha, book):
    sport=row["sport"].upper()
    for key in ("reasons","diagnostic_reasons"):
        holds=row.get(key) or []
        if isinstance(holds,str): holds=json.loads(holds)
        _require(not set(holds) & {"HELD_OR_UNSUPPORTED_NATIVE","SCHEDULE_HOLD","NATIVE_SCHEDULE_HOLD",
                                   "POST_START","LIVE_OR_POST_START"},"KNOWN_FROZEN_FIXTURE_HOLD")
    phase, model, market = rec["phase"],row["model"],row["market"]
    _require(sport.lower() in {*BINARY_SETTLEMENT,"nfl"} and market in MARKET, "UNSUPPORTED_TWO_WAY_MARKET")
    product = MARKET[market]
    _require(rec["sport"].upper()==sport and rec["market"]==market and rec["model"]==model
             and _eid(sport,rec["event_id"])==_eid(sport,row["event_id"]) and rec["slate"]==row["slate"]
             and phase=="pregame", "CANONICAL_EVENT_MODEL_MARKET_MISMATCH")
    refs=rec["evidence"]
    _require(sha256(_read(root,files,refs["origin"])).hexdigest()==row["source_sha256"],"ORIGIN_BYTES_MISMATCH")
    card=json.loads(_read(root,files,refs["card"]))
    cut,writer,start=map(D.stamp,(card["as_of_utc"],card["generated_at_utc"],rec["start"]))
    _require(cut<=writer<start and start.astimezone(PACIFIC).date().isoformat()==row["slate"]
             and card["card_date"]==row["slate"] and card["league"].upper()==sport, "NATIVE_PREGAME_IDENTITY")
    _require(not row.get("start") or D.stamp(row["start"])==start, "CANONICAL_START_MISMATCH")
    parents=[p for p in card["forecasts"] if p["event_id"]==rec["event_id"]]
    _require(len(parents)==1,"NATIVE_EVENT_PARENT_NOT_UNIQUE")
    parent=parents[0]
    _require(parent["forecast_status"]=="FORECAST_GENERATED" and not parent.get("schedule_hold")
             and parent.get("status")!="SCHEDULE_HOLD" and D.stamp(parent["start_time_utc"])==start,
             "NO_ELIGIBLE_FROZEN_PARENT")
    home,away=parent["home_team"],parent["away_team"]
    _require(home and away and home!=away and (home,away)==(rec["home"],rec["away"]) and
             all(not row.get(k) or row[k]==rec[k] for k in ("home","away")), "SIDE_ORIENTATION_MISMATCH")
    flags=[parent.get("market_input"),card.get("market_input"),(parent.get("diagnostics") or {}).get("market_input")]
    _require(any(v is False for v in flags) and all(v is None or v is False for v in flags),"MARKET_INPUT_UNVERIFIED")
    sel=json.loads(_read(root,files,refs["selection"]))
    checks={"event_id":rec["event_id"],"parent_row_sha256":D.digest(parent),"model":model,"product":product,
            "side":rec["side"],"line":rec["line"],"settlement":rec["settlement"],"book":rec["book"]}
    _require(all(sel[k]==v for k,v in checks.items()) and sel["selector"]=="FROZEN_MODEL_PREFERRED_V1"
             and writer<=D.stamp(sel["writer"])<start, "NO_BOUND_PRESTART_SELECTION")
    side,line,settle,provider=rec["side"],rec["line"],rec["settlement"],rec["book"]
    _require(book is None or book==provider,"OUTSIDE_DECLARED_BOOK")
    _require(side in (("OVER","UNDER") if product=="total" else ("HOME","AWAY")), "UNSUPPORTED_SIDE")
    _require((product=="moneyline" and line is None) or
             (product!="moneyline" and D.finite(line)*2==round(line*2) and (product!="total" or line>=0)),
             "UNSUPPORTED_SETTLEMENT_INCREMENT")
    _require(settle in (D.SETTLEMENTS["nfl"] if sport=="NFL" else [BINARY_SETTLEMENT[sport.lower()]]),
             "UNSUPPORTED_PERIOD_OR_SETTLEMENT")
    # Baseline moneyline exports may canonicalize HOME independently of the selected side.
    # A signed line on a spread/total row, however, is explicitly side-attached.
    if product!="moneyline":
        _require(str(row["side"]).upper()==side and
                 (not row.get("clv_raw_line_known") or float(row["clv_source_line"])==line),
                 "CANONICAL_SIGNED_SIDE_OR_LINE_MISMATCH")
    policy=rec.get("tie_policy")
    if sport=="NFL" and product=="moneyline" and settle=="FULL_GAME_OT_REGULAR":
        _require(policy=="REFUND" and parent.get("winner_probability_basis")=="CONDITIONAL_DECISIVE",
                 "TIE_REFUND_OR_MODEL_BASIS_UNVERIFIED")
    elif product!="moneyline":
        _require(policy=="REFUND","PUSH_TERMS_REQUIRED")
    else:
        _require(policy in (None,"REFUND"),"UNSUPPORTED_TIE_POLICY")
    quotes=rec["cutoff_quotes"]
    op,p_open=_pair(quotes,parent,sport,product,side,line,settle,policy,cut,provider,False)
    _require(op[side]["source_sha256"]==sha256(_read(root,files,refs["entry_source"])).hexdigest(),
             "ENTRY_SOURCE_MISMATCH")
    proofs=admitted_snapshots(root,files,rec["event_id"],D.digest(parent),card["as_of_utc"],
                              [{"snapshot":q} for q in quotes])
    _require(proofs=={D.digest(q) for q in quotes},"INDEPENDENT_ENTRY_ATTESTATIONS_REQUIRED")
    if product=="moneyline":
        _require(model==parent["model_id"],"NATIVE_WINNER_MODEL_MISMATCH")
        if sport=="CBB" and "p_home_win" in parent:
            p_home=_prob(parent["p_home_win"])
        else:
            _require(parent["model_winner"] in (home,away),"MODEL_SIDE_AMBIGUOUS")
            prob=_prob(parent["model_p"])
            p_home=prob if parent["model_winner"]==home else 1-prob
        p_model=p_home if side=="HOME" else 1-p_home
        push=None if sport=="NFL" and settle=="FULL_GAME_OT_REGULAR" else 0.
    else:
        review=json.loads(_read(root,files,refs["forecast_review"]))
        _require(review["phase"]=="pregame" and review["parent_card_sha256"]==D.digest(card)
                 and review["league"].upper()==sport and
                 writer<=D.stamp(review["created_at_utc"])<=D.stamp(sel["writer"]),"FROZEN_REVIEW_BINDING")
        candidates=[x for x in review["rows"] if x["event_id"]==rec["event_id"]]
        _require(len(candidates)==1 and candidates[0]["parent_row_sha256"]==D.digest(parent),"LAW_PARENT_BINDING")
        law=candidates[0]["products"][product]
        _require(law["model_id"]==model and law["product"]==product and law["league"]==sport.lower()
                 and law["settlement"]==settle,"NATIVE_PRODUCT_MODEL_MISMATCH")
        if sport=="CBB":
            _require(law==cbb_products(parent)[product],"FROZEN_CBB_DISTRIBUTION_MISMATCH")
        x,mass=law["support"],law["masses"]
        _require(len(x)==len(mass)>0 and all(type(i) is int for i in x) and len(set(x))==len(x)
                 and all(0<=D.finite(m)<=1 for m in mass) and abs(sum(mass)-1)<1e-8,"INVALID_DISCRETE_LAW")
        states=score_contract(law,op[side]); push=states["push"]
        _require(not states["half_win"] and not states["half_loss"] and states["win"]+states["loss"]>0,
                 "HALF_OR_NONDECISIVE_CONTRACT_UNSUPPORTED")
        p_model=states["win"]/(states["win"]+states["loss"])
    _require(p_model>.5,"SELECTOR_TIE_OR_NOT_MODEL_PREFERRED")
    _require(rec["close_class"]=="OPERATOR_TRUE_CLOSE","CLOSE_NOT_OPERATOR_AUTHENTICATED")
    cl,p_close=_pair(rec["closing_quotes"],parent,sport,product,side,line,settle,policy,cut,provider,True)
    _require(D.stamp(sel["writer"]) < D.stamp(cl[side]["observed"]), "SELECTION_NOT_FROZEN_BEFORE_CLOSE")
    close_sha=sha256(_read(root,files,refs["close_source"])).hexdigest()
    _require(cl[side]["source_sha256"]==close_sha,"CLOSE_SOURCE_MISMATCH")
    # The independent enrollment fixes the provenance of the operator terminal
    # quote, both side snapshots, event, terms, lines and publication clocks.
    entry_dec,close_dec=_dec(op[side]["american_odds"]),_dec(cl[side]["american_odds"])
    key=D.digest([sport,_eid(sport,rec["event_id"]),market,settle,provider,policy,side,line])
    pit = {}
    for feature, use in rec.get("pit_usage",{}).items():
        _require(feature in {"personnel","rest","venue","pace","weather","liquidity"} and
                 isinstance(use,dict),"UNKNOWN_FEATURE_TAXONOMY")
        state=use["status"]
        _require(state in {"CONSUMED","NOT_CONSUMED","UNKNOWN"},"UNVERIFIED_FEATURE_USAGE")
        if state=="CONSUMED":
            obj=parent["model_input_snapshot"]
            fields=use["field_path"]
            _require(isinstance(fields,list) and fields and all(isinstance(x,str) for x in fields),
                     "FEATURE_LINEAGE_PATH_REQUIRED")
            for keypart in fields: obj=obj[keypart]
            _require(obj is not None and D.digest(obj)==use["value_sha256"]
                     and D.stamp(use["observed"])<=cut, "FEATURE_CONSUMPTION_OR_CLOCK_MISMATCH")
        elif state=="NOT_CONSUMED":
            _require(feature in parent.get("explicitly_unconsumed_features",[]),"NO_NONCONSUMPTION_RECEIPT")
        pit["clv_pit_"+feature]=state
    return dict(**pit,clv_status="ADMITTED",clv_reasons=[],clv_basis=BASIS,contract_id=key,
                clv_close_source="OPERATOR_TRUE_CLOSE",clv_close_source_disposition="INDEPENDENTLY_VERIFIED",
                clv_selected_side=side,clv_selected_line=line,
                clv_reference_book=provider,clv_settlement=settle,clv_tie_push_policy=policy,
                clv_native_parent_sha256=D.digest(parent),clv_cutoff=card["as_of_utc"],clv_writer=card["generated_at_utc"],
                clv_open_observed=op[side]["observed"],clv_open_retrieved=op[side]["retrieved"],
                clv_close_observed=cl[side]["observed"],clv_close_retrieved=cl[side]["retrieved"],
                clv_entry_file_sha256=op[side]["source_sha256"],clv_close_file_sha256=close_sha,
                clv_selection_file_sha256=files[refs["selection"]],clv_receipt_sha256=receipt_sha,
                clv_cutoff_attestation_sha256=files[RECEIPT_PATH],
                clv_quote_open_pair={s:q["american_odds"] for s,q in op.items()},
                clv_quote_close_pair={s:q["american_odds"] for s,q in cl.items()},
                clv_reference_quote_quality="VERIFIED_SAME_CUTOFF",clv_season=rec.get("season"),p_open=p_open,p_close=p_close,clv_model_p_decisive=p_model,
                clv_model_minus_cutoff_no_vig=p_model-p_open,clv_close_minus_cutoff_no_vig=p_close-p_open,
                clv_entry_vs_close_price_ratio=entry_dec/close_dec-1,
                clv_conditional_value_at_close=entry_dec*p_close-1,clv_unsigned_push_mass=push,
                clv_economic_basis="CLOSING_NO_VIG_ASSUMED_FAIR_CONDITIONAL_ON_DECISIVE;NOT_REALIZED_RETURN",
                clv_naive_even_probability=.5,clv_naive_market_probability=p_open,clv_naive_open_to_close_delta=0.)


def _coverage(r, raw):
    """Source snapshot fields are attribution, not admission or guessed consumption."""
    cur=dict(r)
    cur.update(dict.fromkeys(NULLS))
    cur.update(clv_status="EXCLUDED",clv_reasons=["NO_REVIEWED_MATCHED_CLOSE_EVIDENCE"],
        clv_close_source="MISSING",clv_close_source_disposition="NO_MATCHED_EVIDENCE", clv_selected_side=None,clv_selected_line=None,clv_game_id=r.get("event_id"),
        clv_source_line=raw.get("line",r.get("line")),clv_raw_line_known="line" in raw or "line" in r,
        clv_source_model_probability=raw.get("p") if raw else None, clv_source_quote=raw.get("price") or None,
        clv_cutoff=r.get("cutoff") or r.get("diagnostic_cutoff") or raw.get("native_cutoff"),
        clv_writer=r.get("writer") or r.get("diagnostic_writer") or raw.get("native_writer"),
        clv_reference_book=r.get("book") or r.get("diagnostic_book") or None,
        clv_settlement=r.get("settlement") or r.get("diagnostic_settlement") or raw.get("settlement"),
        clv_tie_push_policy=None,clv_pit_personnel="UNKNOWN",clv_pit_rest="UNKNOWN",clv_pit_venue="UNKNOWN",
        clv_pit_pace="UNKNOWN",clv_pit_weather="UNKNOWN",clv_pit_liquidity="UNKNOWN",
        clv_naive_policies="FAIR_COIN_DECISIVE;SAME_CUTOFF_MARKET;NO_REPRICING",
        clv_population="ALL_SUPPLIED_SOURCE_ROWS",clv_no_vig_method="PROPORTIONAL_TWO_SIDED_DECISIVE")
    if r.get("diagnostic_forecast_ref"): cur["clv_native_parent_snapshot_ref"]=r["diagnostic_forecast_ref"]
    if raw.get("forecast_sha256"): cur["clv_source_forecast_sha256"]=raw["forecast_sha256"]
    if r.get("diagnostic_status")=="ADMITTED":
        cur["clv_reference_quote_quality"]="HISTORICAL_SNAPSHOT_ONLY"
    else:
        cur["clv_reference_quote_quality"]="UNVERIFIED"
    return cur


def enrich_clv_table(rows, paths=(), *, book=None):
    """Return copies in input order. A reviewed evidence join never replaces baseline data."""
    bundles=defaultdict(list); originals={}
    for path in sorted(set(map(Path,paths)),key=str):
        if path.suffix.lower()!=".json": continue
        data=path.read_bytes(); identity=sha256(data).hexdigest(); obj=json.loads(data)
        if not isinstance(obj,dict): continue
        if obj.get("schema")==SCHEMA:
            for rec in obj["records"]:
                bundles[(rec["source_sha256"],int(rec["source_index"]))].append(
                    (identity,rec,path.parent.resolve(),obj["files"]))
        elif isinstance(obj.get("rows"),list):
            for i,r in enumerate(obj["rows"]):
                if isinstance(r,dict): originals[identity,i]=r
    out=[]; groups=defaultdict(list)
    for row in rows:
        ref=(row["source_sha256"],int(row["source_index"]))
        r=_coverage(row, originals.get(ref,{})); out.append(r)
        claims=bundles.get(ref,[])
        if not claims: continue
        reviewed={identity:(rec,root,files) for identity,rec,root,files in claims if identity in REVIEWED_CLV_EVIDENCE}
        # Distinct or duplicated reviewed records for one canonical row may not silently overwrite.
        if not reviewed:
            r["clv_close_source_disposition"]="UNREVIEWED_SOURCE_CLAIM"
            r["clv_reasons"]=["CLV_EVIDENCE_NOT_INDEPENDENTLY_ENROLLED"]; continue
        if sum(identity in REVIEWED_CLV_EVIDENCE for identity,*_ in claims)!=1:
            r["clv_reasons"]=["AMBIGUOUS_REVIEWED_CLOSE_BINDINGS"]; continue
        identity,(rec,root,files)=next(iter(reviewed.items()))
        quality=rec.get("close_class")
        r["clv_close_source_disposition"]="REVIEWED_SOURCE_CLASS;CONTRACT_ADMISSION_UNVERIFIED"
        if quality=="OPERATOR_TRUE_CLOSE":
            r["clv_close_source"]="OPERATOR_CLOSE_CLAIM_UNVERIFIED_FOR_CONTRACT"
        if quality in CLOSE_CLASSES and quality!="OPERATOR_TRUE_CLOSE":
            r["clv_close_source"]=quality
            r["clv_reasons"]=["CLOSE_NOT_OPERATOR_AUTHENTICATED"]; continue
        try:
            values=_admit(r,rec,root,files,identity,book)
        except (ValueError, KeyError, OSError, TypeError, AttributeError, IndexError, OverflowError) as e:
            r["clv_reasons"]=[str(e)]; continue
        r.update(values)
        groups[r["sport"].upper(),_eid(r["sport"],r["event_id"]),r["model"],r["market"]].append(r)
    for candidates in groups.values():
        # A predeclared single selection per model/fixture/market: quarantine
        # incompatible contract or snapshot vintages, retain exact mirror/retry.
        signatures={(r["contract_id"],r["clv_native_parent_sha256"],r["clv_entry_file_sha256"],
                     r["clv_close_file_sha256"],r["clv_selection_file_sha256"]) for r in candidates}
        if len(signatures)>1:
            for r in candidates:
                r.update(clv_status="EXCLUDED",clv_reasons=["AMBIGUOUS_EVENT_MARKET_SELECTION"])
        else:
            for r in sorted(candidates,key=lambda r:(r["source_sha256"],int(r["source_index"])))[1:]:
                r.update(clv_status="DUPLICATE",clv_reasons=["DUPLICATE_FROZEN_CONTRACT"])
    return out


def build_clv_table(paths, *, book=None):
    """Convenience adapter; use enrich_clv_table for an already verified canonical artifact."""
    from pipelines.cards.cross_sport_dataset import build_table
    paths=list(map(Path,paths)); rows=[]
    for path in paths:
        if path.suffix.lower()==".csv":
            with path.open(newline="",encoding="utf-8") as stream: rows.extend(csv.DictReader(stream))
        elif path.suffix.lower()==".json":
            content=json.loads(path.read_bytes())
            if not isinstance(content,dict) or content.get("schema")!=SCHEMA:
                rows.extend(build_table([path],book=book))
    return enrich_clv_table(rows,paths,book=book)
