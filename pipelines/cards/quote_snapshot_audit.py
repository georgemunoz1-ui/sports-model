"""Offline feed diagnostics only. Never fetch, enroll, estimate CLV, or blend forecasts."""
from collections import defaultdict
from hashlib import sha256
import json
from pathlib import Path

from pipelines.cards.cross_sport_clv_dataset import _dec
from scripts import capture_cross_sport_current_odds as capture


def require(ok, reason):
    if not ok:
        raise ValueError(reason)


def paired_prices(first, second):
    """Proportional de-vig conditional on a decisive outcome, first side oriented."""
    first_p, second_p = 1 / _dec(first), 1 / _dec(second)
    return {"overround": first_p + second_p - 1,
            "no_vig_decisive": first_p / (first_p + second_p)}


def audit(folder, receipt_sha256, *, decision_utc, max_age_seconds, max_credits):
    """Read one frozen collector response. Limits are explicit caller inputs.

    This screen cannot certify rights, operator identity, terms, actual start or
    execution. It makes no request, including when quota information is absent.
    """
    folder = Path(folder)
    receipt = (folder / "receipt.json").read_bytes()
    require(sha256(receipt).hexdigest() == receipt_sha256, "RECEIPT_DIGEST")
    r = json.loads(receipt)
    require(r["schema"] == "sports.current_odds_capture.v1" and
            r["status"] == "CAPTURED" and r["http_status"] == 200 and
            r["request_attempts"] == 1 and r["free_plan_attested_by_caller"] is True and
            r["evidence_class"] == "CURRENT_SNAPSHOT_ONLY" and r["raw_file"] == "response.bin"
            and r["exact_cutoff_verified"] is False and r["close_verified"] is False, "SOURCE_HOLD")
    sport, market = r["sport"], r["market"]
    require(sport in capture.SPORTS and market in capture.MARKETS, "SCOPE")
    require((sport,market) != ("MLS","h2h"), "THREE_WAY_UNSUPPORTED")
    require(r["source_url"] == f"https://{capture.HOST}/v4/sports/{capture.SPORTS[sport]}/odds"
            f"?regions=us&markets={market}&oddsFormat=american&dateFormat=iso", "SOURCE_URL")
    require(type(max_credits) is int and max_credits > 0 and
            type(max_age_seconds) is int and max_age_seconds > 0, "LIMITS")
    last, remaining, used = (r["quota"].get("x-requests-"+k) for k in ("last","remaining","used"))
    require(all(type(v) is int for v in (last, remaining, used)) and
            0 < last <= max_credits and remaining > 0 and used >= last, "QUOTA_HOLD")
    begin, retrieved, end, decision = map(capture.instant, (r["request_started_at"],
        r["retrieved_at"],r["finished_at"],decision_utc))
    require(all((begin,retrieved,end,decision)) and begin <= retrieved <= end <= decision, "CUTOFF")
    raw = (folder / "response.bin").read_bytes()
    require(len(raw) <= capture.MAX_BYTES and sha256(raw).hexdigest() == r["response_sha256"], "RAW_DIGEST")
    payload = json.loads(raw)
    quotes, holds = capture.review(payload, capture.SPORTS[sport], market, retrieved)
    require(not holds and not r["holds"] and quotes and quotes == r["quotes"] and
            len(payload) == r["supplied_event_count"], "RAW_REPLAY")
    groups = defaultdict(list)
    for q in quotes:
        groups[(q["provider_event_id"],q["bookmaker"])].append(q)
    pairs = []
    for (eid, book), group in sorted(groups.items()):
        q = group[0]
        names = ("Over","Under") if market == "totals" else (q["home"],q["away"])
        sides = {x["side"]:x for x in group}
        require(len(group) == 2 and set(sides) == set(names), "PAIR_INCOMPLETE")
        a,b = (sides[name] for name in names)
        require(a["update_field"] == b["update_field"] == "market.last_update" and
                a["source_update_at"] == b["source_update_at"], "MARKET_CLOCK")
        require(decision < capture.instant(a["provider_scheduled_start"]) and
                0 <= (decision - capture.instant(a["source_update_at"])).total_seconds() <= max_age_seconds,
                "EXPIRED_OR_STARTED")
        if market != "h2h":
            line = a["line"]
            require(line * 2 == round(line * 2) and
                    (line == -b["line"] if market == "spreads" else line == b["line"] > 0), "LINE_PAIR")
        pairs.append({**a, "opposite_odds": b["american_odds"], "league":sport,
                      "receipt_sha256":receipt_sha256, "source_sha256":r["response_sha256"],
                      "decision_utc":decision.isoformat(), "retrieved_at":r["retrieved_at"],
                      "action_authority":False, "official_units":0, "clv":None,
                      "authenticated_entry":False, "authenticated_close":False,
                      **paired_prices(a["american_odds"], b["american_odds"])})
    return pairs


def observed_change(first, second):
    """Compare audited snapshots without inferring an opener, close or cause."""
    keys = ("league","market","bookmaker","provider_event_id","provider_scheduled_start","home","away","side")
    require(all(first[k] == second[k] for k in keys), "PAIR_IDENTITY")
    elapsed = (capture.instant(second["source_update_at"]) -
               capture.instant(first["source_update_at"])).total_seconds()
    require(elapsed > 0 and capture.instant(first["retrieved_at"]) < capture.instant(second["retrieved_at"])
            and capture.instant(first["decision_utc"]) <= capture.instant(second["decision_utc"]), "CLOCK_ORDER")
    delta = None if first["market"] == "h2h" else second["line"] - first["line"]
    same = delta in (None,0)
    return {"first_sha256":first["receipt_sha256"], "second_sha256":second["receipt_sha256"],
            "line_change":delta, "points_per_hour":None if delta is None else delta * 3600 / elapsed,
            "same_line_implied_change":1/_dec(second["american_odds"])-1/_dec(first["american_odds"]) if same else None,
            "same_line_no_vig_change":second["no_vig_decisive"]-first["no_vig_decisive"] if same else None,
            "movement_class":"unknown", "movement_confidence":"low", "clv":None, "action_authority":False}
