"""Product accountability after the finalizer verifies the original stage bytes.

No run-start manifest or independent all-league census is supplied here. The
receipt can establish a missing observed product but cannot certify delivery.
"""
import math
from zoneinfo import ZoneInfo

from models.common import discrete_research as D


PACIFIC = ZoneInfo("America/Los_Angeles")


def _finite(x):
    return type(x) in (float, int) and math.isfinite(x)


def _pregame(cutoff, writer, start):
    try:
        return D.stamp(cutoff) <= D.stamp(writer) < D.stamp(start)
    except (TypeError, ValueError):
        return False


def _law(league, product, law, row, cutoff):
    if not isinstance(law, dict):
        return "MISSING_LAW"
    try:
        if law["league"] != league or law["product"] != product or not law["model_id"]:
            raise ValueError("LAW_SCOPE")
        if league == "cbb":
            native = row["distributions"][product]
            expected = dict(native, league="cbb", product=product, settlement=row["settlement"],
                            model_id=row["model_id"], distribution_sha256=D.digest(native))
            if row["settlement"] != "FULL_GAME_INCLUDING_OVERTIME" or law != expected:
                raise ValueError("CBB_NATIVE_LAW_BINDING")
            support, masses = law["support"], law["masses"]
            if (not isinstance(support,list) or not isinstance(masses,list) or not support
                    or len(support)!=len(masses) or any(type(v) is not int for v in support)
                    or support != sorted(set(support)) or any(not _finite(p) or p<0 for p in masses)
                    or (product == "total" and min(support)<0)
                    or not math.isclose(sum(masses),1,rel_tol=0,abs_tol=1e-10)
                    or any(v == 0 and p > 0 for v,p in zip(support,masses))):
                raise ValueError("CBB_ILLEGAL_FINAL_SUPPORT")
            return "NATIVE_LAW"
        D.validate(law)
        provenance = law["provenance"]
        if (provenance.get("event_id") != row["event_id"] or D.stamp(provenance["cutoff"]) != D.stamp(cutoff)
                or not provenance.get("parent_model_id") or provenance.get("market_input") is not False):
            raise ValueError("CHILD_PARENT_OR_CLOCK")
        D.source_hash(provenance.get("parent_forecast_sha256"))
        return "SEPARATE_RESEARCH_LAW"   # a fitted child never fills the native slot by inference
    except (ValueError, KeyError, TypeError, OverflowError) as e:
        return "INVALID_OR_UNBOUND_LAW:" + str(e)


def assess(league, day, card, stage, reviews, panels):
    """Consume parent-bound event_reviews and the same #155 panels as the board."""
    rows = card["forecasts"]
    declared = card.get("scheduled", card.get("scheduled_game_count"))
    valid_count = type(declared) is int and declared >= len(rows)
    unrepresented = declared-len(rows) if valid_count else None
    verified = set(stage.get("verified_event_ids",[]))
    panel = {p["event"]:p for p in panels}
    card_day = card.get("date",card.get("card_date"))
    cutoff,writer = card.get("as_of_utc"),card.get("generated_at_utc")
    events=[]
    for f in rows:
        eid=f["event_id"]
        p=panel.get(eid,{})
        rr=reviews.get(eid,{})
        home, away = f.get("home_team"), f.get("away_team")
        try:
            slate_matches = D.stamp(f.get("start_time_utc")).astimezone(PACIFIC).date().isoformat() == day
        except (TypeError, ValueError, OverflowError):
            slate_matches = False
        fixture_bound = (isinstance(eid, str) and eid.startswith(league.upper()+":") and bool(eid.split(":", 1)[1].strip())
                         and all(isinstance(x, str) and x.strip() for x in (home,away)) and home != away and slate_matches)
        ok=(fixture_bound and card.get("league","").lower()==league and card_day==day and eid in verified
            and f.get("forecast_status")=="FORECAST_GENERATED" and bool(f.get("model_id"))
            and _pregame(cutoff,writer,f.get("start_time_utc"))
            and (not f.get("pregame_cutoff_utc") or _pregame(cutoff,writer,f["pregame_cutoff_utc"])))
        probability=f.get("p_home_win") if league=="cbb" else f.get("model_p")
        winner=ok and _finite(probability) and 0 <= probability <= 1
        sides = [f.get("home_team"),f.get("away_team")]
        if league!="cbb":
            sides=[f.get("home_team"),f.get("away_team")] + (["Draw"] if league=="mls" else [])
            winner=winner and all(sides) and len(set(sides))==len(sides) and f.get("model_winner") in sides
        if league=="mls":
            diag = f.get("diagnostics") or {}
            mass = diag.get("analytic_probabilities")
            ordered = [f.get("away_team"),"Draw",f.get("home_team")]
            winner = bool(winner and diag.get("outcome_order")==["away","draw","home"]
                          and isinstance(mass,list) and len(mass)==3 and all(_finite(x) and 0<=x<=1 for x in mass)
                          and math.isclose(sum(mass),1.,abs_tol=1e-10,rel_tol=0)
                          and math.isclose(mass[ordered.index(f["model_winner"])],probability,rel_tol=0,abs_tol=1e-10))
        identity = {"event_id":eid, "model_id":f.get("model_id"), "native_reason":f.get("reason"),
                    "reported_scope_exclusion":league=="cbb" and f.get("forecast_status")=="UNAVAILABLE" and f.get("reason")=="OUTSIDE_VERIFIED_D1_PAIR",
                    "winner":bool(winner),"products":{}}
        # Caller validated the card, forecast parent hash, event, orientation and
        # start. Require the review writer and status also to be pregame.
        rr_pre=(ok and rr.get("status")==f.get("forecast_status") and rr.get("timing")=="PRE_START"
                and rr.get("model_id")==f.get("model_id")
                and _pregame(writer,rr.get("_review_writer"),f.get("start_time_utc")))
        for k in ("margin","total"):
            law=rr.get("products",{}).get(k) if rr_pre else None
            tag=_law(league,k,law,f,cutoff) if rr_pre else "NO_BOUND_PREGAME_REVIEW"
            point = (p.get("point_estimates") or {}).get("home_margin" if k=="margin" else "total")
            if not p and ok:  # Older aggregates did not retain the #155 panel.
                point=f.get(("home_margin" if league=="cbb" else "projected_margin") if k=="margin"
                            else ("total" if league=="cbb" else "projected_total"))
            point_valid=bool(ok and _finite(point) and (k!="total" or point>=0))
            identity["products"][k]=dict(native_point=point_valid,law_status=tag,
                                        law_model_id=law.get("model_id") if isinstance(law,dict) else None,
                                        law_parent_model_id=(law.get("provenance") or {}).get("parent_model_id") if isinstance(law,dict) else None,
                                        native_complete=bool(point_valid and tag=="NATIVE_LAW"))
        pair=p.get("status")=="VERIFIED_SCORE_DRAWS" and ok
        identity["verified_score_pairs"] = p["count"] if pair else None
        identity["retained_review_contract_rows"]=(len(rr.get("contracts",[])) if rr_pre else None)
        identity["cutoff_panel_contracts"]=(sum(len(v["contracts"]) for v in p["products"].values()) if pair else None)
        identity["missing_products"]=([] if winner else ["winner"])+[k for k,v in identity["products"].items() if not v["native_complete"]]
        events.append(identity)
    completed={"winner":sum(r["winner"] for r in events), **{
        k:sum(r["products"][k]["native_complete"] for r in events) for k in ("margin","total")}}
    return dict(status="OBSERVED_NATIVE_CARD",raw_native_rows=len(rows),
                observed_native_points={k:sum(r["products"][k]["native_point"] for r in events) for k in ("margin","total")},
                observed_native_laws={k:sum(r["products"][k]["law_status"]=="NATIVE_LAW" for r in events) for k in ("margin","total")},
                separate_research_laws={k:sum(r["products"][k]["law_status"]=="SEPARATE_RESEARCH_LAW" for r in events) for k in ("margin","total")},
                verified_score_pair_events=sum(r["verified_score_pairs"] is not None for r in events) if panels else None,
                verified_score_pairs=sum(r["verified_score_pairs"] or 0 for r in events) if panels else None,
                native_declared_scheduled=declared if type(declared) is int else None,
                full_required_census=None,unrepresented_required_slots=unrepresented,
                reported_scope_exclusions=sum(r["reported_scope_exclusion"] for r in events),
                independent_exclusions_verified_here=0, complete_observed_products=completed,
                missing_from_declared_products={k:(declared-v if valid_count else None) for k,v in completed.items()},
                incomplete_observed=any(r["missing_products"] for r in events) or bool(unrepresented)
                                    or (declared is not None and not valid_count),
                rows=events)


def receipt(day, run_id, attempt, stages, details, leagues, failed_jobs, download_ok):
    result={}
    for lg in leagues:
        stage=stages.get(lg,{})
        result[lg]=dict(details.get(lg,dict(status="NO_VERIFIED_CARD",raw_native_rows=None,
                                            full_required_census=None,complete_observed_products=None,
                                            missing_from_declared_products=None,rows=[])),
                        stage_status=stage.get("status"),stage_scope=stage.get("scope"),
                        retained_provider_census=stage.get("provider_card_census"),
                        stage_manifest_sha256=stage.get("stage_manifest_sha256"),
                        native_card_sha256=stage.get("card_sha256"))
    deficits=any(v.get("incomplete_observed") for v in result.values())
    return dict(schema="sports.daily_card_product_coverage.v1",slate=day,run_id=run_id,attempt=attempt,
                leagues=result,known_missing_observed_products=deficits,
                delivery_status="DELIVERY_INCOMPLETE" if deficits or failed_jobs or not download_ok else "DELIVERY_NOT_VERIFIED",
                full_slate_certified=False,manifest_qualified_complete=False,action_authority=False,
                scope="Observed native cards only. No unverified scope exclusion reduces the denominator. Separate research laws, score pairs and price evaluations do not fill missing native products.")
