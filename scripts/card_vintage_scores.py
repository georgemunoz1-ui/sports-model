"""Paired binary scores of exact contracts, partitioned by information vintage."""
from collections import Counter, defaultdict
from statistics import mean

from models.common import discrete_research as D
from pipelines.cards.rolling_rows import digest_quote, paired_price, quote_labels_compatible
from scripts.card_market_directions import _validate_snapshot


def summary(rows, closes, score, final_statuses):
    # The caller verifies the closing archive against its independently supplied hash.
    groups = defaultdict(list)
    for record in closes:
        groups[record["event_id"]].append(record["snapshot"])
    buckets = {}
    seen = set()
    for r in rows:
        if r.get("phase") != "pregame" or r.get("contract_scenario") is True:
            continue
        base = (r["league"], r["market"], r["model"], r.get("scope"), r.get("cohort"), r.get("settlement"),
                r["side"], (r.get("price") or {}).get("provider"))
        for lane in ("SAME_CUTOFF", "RETROSPECTIVE_CLOSE"):
            key = (*base, lane)
            b = buckets.setdefault(key, dict(exclusions=Counter(), scores=[], pushes=0, eligible=0))
            # Multiple original price observations cannot multiply a closing result.
            ident = (key, r["event"], r["start"], r.get("native_cutoff"), r["line"], r.get("forecast_sha256"))
            if ident in seen:
                continue
            try:
                def check(ok, reason):
                    if not ok:
                        raise ValueError(reason)
                b["eligible"] += 1
                orig = r.get("original_quote") or {}
                D.source_hash(r["forecast_sha256"])
                D.source_hash(r["result_sha256"])
                start, cutoff, writer, review = map(D.stamp, (r["start"],r.get("native_cutoff"),
                                                           r.get("native_writer"),r.get("contract_review_writer")))
                check(cutoff <= writer <= review < start, "unverified pregame probability or writer")
                check(r.get("final_status") in final_statuses and D.stamp(r.get("result_observed")) > start,
                      "unverified final")
                product = {"spread":"margin"}.get(r["market"],r["market"])
                side = r["side"].upper()
                source = r.get("quote_group", []) if lane == "SAME_CUTOFF" else groups.get(r["event"], [])
                fixture = dict(home_team=r["home"],away_team=r["away"],start_time_utc=r["start"])
                candidates = {}
                for q in source:
                    if (q.get("product") != product or q.get("provider") != base[-1] or q.get("settlement") != r["settlement"]
                            or not q.get("observed") or q.get("home") != fixture["home_team"]
                            or q.get("away") != fixture["away_team"] or D.stamp(q["event_start"]) != start):
                        continue
                    _validate_snapshot(q, fixture, r["league"].lower())
                    obs, retrieved = map(D.stamp,(q["observed"],q["retrieved"]))
                    if not quote_labels_compatible(q, lane):
                        continue
                    if not obs <= retrieved < start or q.get("clock_basis") == "RETRIEVAL_ONLY":
                        continue
                    if lane == "SAME_CUTOFF":
                        if obs != cutoff or retrieved > cutoff:
                            continue
                    elif obs < cutoff:
                        continue
                    if q.get("tie_policy") != orig.get("tie_policy"):
                        continue
                    qkey = digest_quote(q)
                    check(qkey not in candidates or candidates[qkey] == q, "ambiguous quote")
                    candidates[qkey] = q
                if lane == "SAME_CUTOFF":
                    # A correctly labeled pair for the same event must not rescue a
                    # different original observation or an explicitly closing price.
                    check(quote_labels_compatible(orig, lane)
                          and orig.get("side") == side and orig.get("line") == r["line"]
                          and any(orig == candidate for candidate in candidates.values()),
                          "original quote is not the exact eligible cutoff observation")
                matches = [paired_price(q, candidates)["p"] for q in candidates.values()
                           if q["line"] == r["line"] and q["side"] == side]
                check(len(matches) == 1 and matches[0] is not None, "missing or ambiguous exact paired price")
                check(r["grade"] in {"W","P","L"}, "unsettled or unsupported outcome")
                # Only a matched observation consumes an identity. Unmatched vintages
                # remain separately visible in exclusions and cannot suppress a later match.
                seen.add(ident)
                if r["grade"] == "P":
                    b["pushes"] += 1
                else:
                    y = int(r["grade"] == "W")
                    b["scores"].append((*score(r["p"],y), *score(matches[0],y)))
            except (KeyError,TypeError,ValueError) as exc:
                b["exclusions"][str(exc)] += 1
    out = []
    for key, b in buckets.items():
        values=b["scores"]
        out.append(dict(zip(("league","market","model","scope","cohort","settlement","side","book","vintage"),key),
                        examined=b["eligible"], matched=len(values)+b["pushes"], decisive=len(values),
                        pushes=b["pushes"], exclusions=dict(b["exclusions"]),
                        **{name: mean(x[i] for x in values) if values else None for i,name in enumerate(
                            ("model_brier","model_log_loss","market_brier","market_log_loss"))}))
    return out
