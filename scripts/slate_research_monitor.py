"""Outcome-blind enrollment at card assembly and later readback of the same contracts."""
from collections import Counter
from datetime import datetime
from hashlib import sha256
import json
import math
from statistics import mean, median

from scripts.postgame_law_diagnostics import selected_snapshot, summarize

# First full Pacific slate after this follow-up. December 6 remains discovery data.
FIRST_SLATE = "2026-12-08"
POLICY = "research.preissued.cbb_underdog70.nfl_gap5.v1"
GAP_THRESHOLD = 5.0


def stamp(s):
    t = datetime.fromisoformat(s.replace("Z", "+00:00"))
    if t.utcoffset() is None:
        raise ValueError("MONITOR_TIMEZONE_REQUIRED")
    return t


def digest(d):
    return sha256(json.dumps(d, sort_keys=True, separators=(",", ":"), allow_nan=False).encode()).hexdigest()


def mean_or_none(values):
    return mean(values) if values else None


def gap_summary(rows):
    gaps = [r["law_minus_qb"] for r in rows if r.get("law_minus_qb") is not None]
    flags = sum(abs(x) >= GAP_THRESHOLD for x in gaps)
    bands = {"below_2": 0, "2_to_below_5": 0, "5_to_below_10": 0, "10_or_more": 0}
    for gap in map(abs, gaps):
        bucket = "below_2" if gap < 2 else "2_to_below_5" if gap < GAP_THRESHOLD else "5_to_below_10" if gap < 10 else "10_or_more"
        bands[bucket] += 1
    return {"absolute_gap_counts_points": bands, "issued_nfl_rows": len(rows), "comparable": len(gaps), "unmeasured": len(rows) - len(gaps),
            "flags": flags, "fire_rate_among_comparable": flags / len(gaps) if gaps else None,
            "mean_signed_gap": mean_or_none(gaps), "median_absolute_gap": median(map(abs, gaps)) if gaps else None,
            "min_gap": min(gaps, default=None), "max_gap": max(gaps, default=None)}


def enroll(day, board, read_review):
    cache = {}
    nfl, cbb = [], []
    for r in board:
        league, event = r["league"].lower(), r["event_id"]
        if not r["verified_pregame"] or league not in ("nfl", "cbb"):
            continue
        path = r.get("forecast_review")
        if path and path not in cache:
            doc = read_review(path)
            indexed = {row["event_id"]: row for row in doc["rows"]}
            if len(indexed) != len(doc["rows"]):
                raise ValueError("DUPLICATE_MONITORED_EVENT")
            cache[path] = indexed, doc.get("parent_writer_utc")
        by_event, issued = cache.get(path, ({}, None))
        parent = by_event.get(event, {})
        if parent and (parent["home"], parent["away"]) != (r["home"], r["away"]):
            raise ValueError("MONITOR_FIXTURE_MISMATCH")
        if league == "nfl":
            refs = r.get("nfl_contract_receipts") or []
            if isinstance(refs, str):
                refs = json.loads(refs)
            locations = [x["total_location_check"] for x in refs if x.get("product") == "total" and x.get("total_location_check")]
            if parent.get("total_location_check"):
                locations.append(parent["total_location_check"])
            if any(x != locations[0] for x in locations):
                raise ValueError("INCONSISTENT_NFL_TOTAL_LOCATION")
            observation = locations[0] if locations else None
            row = {"event": event, "start": r["start_utc"], "law_minus_qb": None}
            if observation:
                if not issued or stamp(issued) >= stamp(r["start_utc"]):
                    raise ValueError("NFL_GAP_ISSUANCE_UNVERIFIED")
                gap = observation["law_mean_points"] - observation["qb_direct_points"]
                if (not math.isfinite(gap) or gap != observation["law_minus_qb_points"]
                        or observation["review_at_absolute_points"] != GAP_THRESHOLD
                        or (observation["status"] == "REVIEW") != (abs(gap) >= GAP_THRESHOLD)):
                    raise ValueError("NFL_MONITOR_GAP_MISMATCH")
                row.update(law_minus_qb=gap, qb_direct=observation["qb_direct_points"],
                           law_mean=observation["law_mean_points"])
            nfl.append(row)
            continue
        exact = r.get("exact_contracts") or []
        if isinstance(exact, str):
            exact = json.loads(exact)
        picks = [c for c in exact if c["snapshot"]["product"] == "margin" and selected_snapshot(r, "margin", c)]
        item = {"event": event, "start": r["start_utc"], "issued": issued, "status": "NO_SELECTED_CONTRACT"}
        if len(picks) > 1:
            item["status"] = "AMBIGUOUS_SELECTED_CONTRACT"
        elif picks:
            c, law = picks[0], parent.get("products", {}).get("margin")
            q = c["snapshot"]
            if c not in parent.get("contracts", []):
                raise ValueError("ENROLLMENT_QUOTE_PARENT_MISMATCH")
            if not law or not issued or stamp(issued) >= stamp(r["start_utc"]):
                item["status"] = "ISSUANCE_OR_LAW_UNVERIFIED"
            else:
                if (q["home"], q["away"], q["settlement"], stamp(q["event_start"])) != (
                        r["home"], r["away"], law["settlement"], stamp(r["start_utc"])):
                    raise ValueError("COHORT_SETTLEMENT_MISMATCH")
                p = c["probabilities"]["win"]
                inside = q["line"] > 0 and p >= 0.70
                item.update(status="MEMBER" if inside else "OUTSIDE_COHORT", p_win=p, line=q["line"],
                            side=q["side"].lower(), settlement=q["settlement"], model=law["model_id"],
                            law_digest=digest({"support":law["support"], "masses":law["masses"]}),
                            quote_digest=digest(q), retrieved=q.get("retrieved"))
        cbb.append(item)
    return {"policy": POLICY, "date": day, "first_confirmation_slate": FIRST_SLATE,
            "nfl": nfl, "nfl_gap_summary": gap_summary(nfl), "cbb": cbb,
            "cbb_dispositions": dict(Counter(r["status"] for r in cbb)), "action_authority": False}


def prospective_cbb(enrollment, diagnostics, archived_at):
    eligibility = []
    graded = []
    issued_rows = {row["event"]: row for row in diagnostics["fixture_contracts"]
                   if row["source"] == "hosted" and row["product"] == "margin" and row["league"] == "CBB"}
    for r in enrollment["cbb"]:
        if r["status"] != "MEMBER":
            continue
        if enrollment["date"] < FIRST_SLATE:
            status = "DISCOVERY_OR_TRANSITION_SLATE"
        elif (not archived_at or not r["retrieved"] or not
              max(stamp(r["issued"]), stamp(r["retrieved"])) <= stamp(archived_at) < stamp(r["start"])):
            status = "NO_PREGAME_HOSTED_ARCHIVE"
        else:
            result = issued_rows.get(r["event"])
            if not result:
                status = "MISSING_DIAGNOSTIC_CONTRACT"
            else:
                if any(result[k] != r[k] for k in ("p_win", "line", "side", "settlement", "model")):
                    raise ValueError("ENROLLED_PRODUCT_CHANGED")
                if result.get("law") != r["law_digest"] or result.get("quote_digest") != r["quote_digest"]:
                    raise ValueError("ENROLLED_LAW_OR_QUOTE_CHANGED")
                graded.append(result)
                status = result["status"]
        eligibility.append({"event": r["event"], "status": status})
    return {"policy": POLICY, "slate": enrollment["date"], "hosted_archive_created_at": archived_at,
            "issued_cbb_count": len(enrollment["cbb"]), "members_before_time_checks": len(eligibility),
            "dispositions": eligibility, "prospective_diagnostics": summarize(graded)}
