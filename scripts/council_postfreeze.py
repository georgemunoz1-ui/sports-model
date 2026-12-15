"""Read already sealed evidence after review. Never run a model or select a side.

The independent exporter authenticates the schedule, arms, quotes and their
common decision cutoff. An external pin protects that export against changes.
EPM is separate from all control and reviewer inputs. See docs/council-review.md.
"""
import argparse
import hashlib
from itertools import combinations
import json
from math import isfinite
from datetime import datetime, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

from scripts import epm_snapshot

PT = ZoneInfo("America/Los_Angeles")
PRODUCTS = ("ML", "ATS", "TOTAL")


def require(ok, name):
    if not ok:
        raise ValueError(name)


def utc(value):
    dt = datetime.fromisoformat(value.replace("Z", "+00:00"))
    require(dt.tzinfo is not None, "CLOCK")
    return dt.astimezone(timezone.utc)


def number(value):
    return type(value) in (float, int) and isfinite(value)


def point_direction(product, x):
    if x == 0:
        return "NEUTRAL"
    if product == "TOTAL":
        return "OVER" if x > 0 else "UNDER"
    return "HOME" if x > 0 else "AWAY"


def compare(rows):
    comparisons = []
    for a, b in combinations(rows, 2):
        if a["rules"] != b["rules"] or a["line"] != b["line"]:
            continue
        left, right = a["direction"], b["direction"]
        result = ("NEUTRAL" if "NEUTRAL" in (left, right) else
                  "SAME" if left == right else "SPLIT")
        p, q = a.get("wpl"), b.get("wpl")
        comparisons.append(dict(
            sources=[a["source"], b["source"]], result=result,
            basis=[a["basis"], b["basis"]],
            home_or_over_gap_pp=100*(p[0]-q[0]) if p and q else None,
            point_gap=(a["points"] - b["points"]
                       if "points" in a and "points" in b else None)))
    return comparisons


def observation(name, evidence, product, line, rules):
    """Only consume declared probabilities. A point estimate has no W/P/L."""
    require(evidence["line"] == line and evidence["rules"] == rules, "DIFFERENT_CONTRACT")
    out = dict(source=name, line=line, rules=rules)
    if "points" in evidence:
        x = evidence["points"]
        require(number(x) and product != "ML", "POINTS")
        delta = x + line if product == "ATS" else x - line
        out.update(points=x, point_direction=point_direction(product, delta),
                   rounding_sensitive=bool(evidence.get("rounded") and abs(delta) <= 1))
    if "wpl" in evidence:
        p = evidence["wpl"]
        require(isinstance(p, list) and len(p) == 3 and
                all(number(n) and 0 <= n <= 1 for n in p) and
                abs(sum(p)-1) <= 1e-9, "WPL")
        if product != "ML" and line % 1:
            require(p[1] == 0, "HALF_POINT_PUSH")
        out.update(wpl=p, direction=point_direction(product, p[0]-p[2]),
                   basis="PROBABILITY")
        if "points" in out:
            out["direction_conflict"] = out["point_direction"] != out["direction"]
    elif "points" in out:
        out.update(direction=out["point_direction"], basis="POINT_ONLY")
    else:
        raise ValueError("NO_ESTIMATE")
    return out


def benchmark(row, product, line):
    observation_data = dict(line=line, rules="NBA_FULL_GAME_OT")
    if product == "ML":
        p = row["home_p"]
        observation_data.update(wpl=[p, 0, 1-p])
    elif product == "ATS":
        observation_data.update(points=row["home_margin"])
    else:
        observation_data.update(points=row["total"], rounded=row["rounded_scores"])
    return observation("DUNKS_AND_THREES_EPM", observation_data, product, line,
                       "NBA_FULL_GAME_OT")


def report(packet, epm_inputs=None, *, now=None):
    now = now or datetime.now(timezone.utc)
    cutoff, frozen = map(utc, (packet["cutoff_utc"], packet["frozen_utc"]))
    require(cutoff <= frozen <= now and packet["schema"] == "council.frozen.v1",
            "FREEZE")
    events = packet["events"]
    ids = {(r["league"], r["event_id"]) for r in events}
    require(len(ids) == len(events), "DUPLICATE_EVENT")
    epm, rejected = {}, {}
    for evidence in epm_inputs or []:
        # Per-source isolation. Validate the whole signed object before dealing
        # with missing or already tipped games. Never copy EPM into an arm.
        try:
            rows = epm_snapshot.verify(**evidence, now=now)
            require(all(("NBA", r["event_id"]) in ids for r in rows), "EPM_SCOPE")
        except (ValueError, TypeError, KeyError, AttributeError) as exc:
            rejected[str(len(rejected))] = type(exc).__name__ + ": " + str(exc)
            continue
        for row in rows:
            eid = row["event_id"]
            epm[eid] = row if eid not in epm else None
    output = []
    for event in events:
        league, eid = event["league"], event["event_id"]
        tip = utc(event["start_utc"])
        require(tip.astimezone(PT).date().isoformat() == packet["date_pt"], "WRONG_SLATE")
        start_ok = event["status"] == "SCHEDULED" and now < tip
        item = {k: event[k] for k in ("league", "event_id", "home", "away", "start_utc")}
        item["products"] = {}
        ep = epm.get(eid) if league == "NBA" else None
        if league == "NBA":
            if not start_ok:
                reason = "NOT_PREGAME"
            elif ep is None:
                reason = "DUPLICATE_EPM" if eid in epm else "NO_VERIFIED_EPM"
            elif ((ep["home"], ep["away"], utc(ep["start_utc"])) !=
                  (item["home"], item["away"], tip)):
                reason = "IDENTITY"
            elif utc(ep["captured_utc"]) > cutoff:
                reason = "AFTER_CUTOFF"
            else:
                reason = None
            item["epm_status"] = reason or "DIAGNOSTIC"
            if reason:
                ep = None
            else:
                item["epm_receipt"] = ep
        for product in PRODUCTS:
            opinions, holds = [], []
            contract = event["contracts"].get(product)
            if not start_ok:
                holds.append("NOT_PREGAME")
            elif not contract:
                holds.append("CONTRACT_UNAVAILABLE")
            else:
                line, rules = contract["line"], contract["rules"]
                allowed = ((line is None) if product == "ML" else
                           (number(line) and line*2 % 1 == 0 and
                            (product != "TOTAL" or line > 0)))
                require(allowed and isinstance(rules, str) and rules, "LINE_OR_RULES")
                require(utc(contract["observed_utc"]) <= cutoff, "FUTURE_CONTRACT")
                for name, arm in event["arms"].items():
                    try:
                        require(name and name != "DUNKS_AND_THREES_EPM", "RESERVED_SOURCE")
                        require(utc(arm["issued_utc"]) <= cutoff, "AFTER_CUTOFF")
                        require(arm["event_id"] == eid and arm["league"] == league and
                                (arm["home"], arm["away"], utc(arm["start_utc"])) ==
                                (item["home"], item["away"], tip), "IDENTITY")
                        value = arm["products"].get(product)
                        require(value is not None, "NOT_SUPPLIED")
                        opinions.append(observation(name, value, product, line, rules))
                    except (ValueError, KeyError, TypeError, AttributeError) as exc:
                        holds.append(name + ":" + str(exc))
                if ep and rules == "NBA_FULL_GAME_OT":
                    opinions.append(benchmark(ep, product, line))
                elif ep:
                    holds.append("EPM_CONTRACT_MISMATCH")
            pairs = compare(opinions)
            item["products"][product] = dict(
                contract=contract, sources=opinions, holds=holds,
                evidence="DIAGNOSTIC" if opinions else "HOLD",
                comparisons=pairs, disagreement=(
                    "UNAVAILABLE" if not pairs else
                    "SPLIT" if any(p["result"] == "SPLIT" for p in pairs) else
                    "NEUTRAL" if any(p["result"] == "NEUTRAL" for p in pairs) else "SAME"))
        output.append(item)
    return dict(date_pt=packet["date_pt"], cutoff_utc=packet["cutoff_utc"],
                frozen_utc=packet["frozen_utc"], observed_utc=now.isoformat(),
                events=output, epm_rejections=rejected, action_authority=False,
                qualification="NO_PICK", official_units=0, market_overlay=False,
                production_card=False, registration_eligible=False)


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("packet", type=Path)
    p.add_argument("--sha256", required=True)
    p.add_argument("--output", required=True, type=Path)
    p.add_argument("--epm", type=Path, action="append", default=[],
                   help="private descriptor with trusted source/transcript pins")
    args = p.parse_args()
    raw = args.packet.read_bytes()
    require(hashlib.sha256(raw).hexdigest() == args.sha256, "REVIEW_PIN")
    doc = json.loads(raw, object_pairs_hook=epm_snapshot._unique)
    evidence = []
    for path in args.epm:
        cfg = json.loads(path.read_bytes(), object_pairs_hook=epm_snapshot._unique)
        def read(key):
            return (path.parent / cfg[key]).read_bytes()
        evidence.append(dict(snapshot=json.loads(read("snapshot"), object_pairs_hook=epm_snapshot._unique),
                             source=read("source"), expected_sha256=cfg["source_sha256"],
                             expected_transcript_sha256=cfg.get("transcript_sha256"),
                             schedule=json.loads(read("schedule"), object_pairs_hook=epm_snapshot._unique)))
    result = report(doc, evidence)
    result["review_sha256"] = args.sha256
    data = json.dumps(result, sort_keys=True, allow_nan=False, indent=2)
    with args.output.open("x", encoding="utf-8") as stream:
        stream.write(data + "\n")


if __name__ == "__main__":
    main()
