"""Grade one frozen CBB slate against reconciled finals and independently verified closing contracts."""
import argparse
from collections import Counter
from datetime import date, datetime, timezone
import gzip
import hashlib
import json
from pathlib import Path
import sys
from urllib.parse import urlsplit
from zoneinfo import ZoneInfo

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from models.common import discrete_research as D
from research import ats_calibration as ats, cbb_totals_followup as total_fit
from scripts import capture_cbb_closing_benchmark as closes

HERE = ROOT / "data/research/closing_holdout_20261205"
PACIFIC = ZoneInfo("America/Los_Angeles")
SETTLEMENT = closes.SETTLEMENT


def pinned(path, sha):
    D.source_hash(sha)
    raw = path.read_bytes()
    if hashlib.sha256(raw).hexdigest() != sha:
        raise ValueError(f"Digest mismatch: {path.name}")
    return json.loads(gzip.decompress(raw) if path.suffix == ".gz" else raw)


def indexed(rows, key):
    items = {r[key]: r for r in rows}
    if len(items) != len(rows):
        raise ValueError(f"Duplicate {key}")
    return items


def checked_model(model, schema):
    body = dict(model)
    digest = body.pop("artifact_sha256")
    if D.digest(body) != digest or body["schema"] != schema or body["action_authority"] is not False:
        raise ValueError("Calibrator identity mismatch")


def vector(law):
    x, p = D.vector(law["support"]), D.vector(law["masses"])
    if (len(x) != len(p) or np.any(x != np.rint(x)) or np.any(np.diff(x) <= 0) or np.any(p < 0)
            or not np.isclose(p.sum(), 1., rtol=0, atol=1e-8)):
        raise ValueError("Invalid frozen score law")
    return x, p / p.sum()


def validate_panel(panel, protocol, ats_model, total_model):
    day = date.fromisoformat(panel["date"])
    if not date.fromisoformat(protocol["first_slate"]) <= day <= date.fromisoformat(protocol["last_slate"]):
        raise ValueError("Slate outside frozen window")
    if (protocol["action_authority"] is not False or panel["schema"] != "sports.cbb.forward_pregame_panel.v1"
            or panel["market_input"] is not False or panel["action_authority"] is not False
            or panel["canonical_registration"] is not False or panel["settlement"] != SETTLEMENT):
        raise ValueError("Invalid panel scope")
    checked_model(ats_model, "sports.exact_line_ats_calibrator.research.v1")
    checked_model(total_model, total_fit.PROCEDURE)
    if (ats_model["procedure_sha256"] != protocol["ats"]["procedure_sha256"]
            or ats_model["code_sha256"] != ats._code_hash() or ats_model["temperature_slope"] not in ats.PARAMETERS
            or (ats_model["sport"], ats_model["cohort"], ats_model["model_id"], ats_model["settlement"])
            != ("cbb", panel["cohort"], panel["model_id"], SETTLEMENT)
            or total_model["artifact_sha256"] != panel["total_calibrator_artifact_sha256"]
            or total_model["code_sha256"] != total_fit.code_hashes() or total_model["market_input"] is not False
            or total_model["scope"] != dict(league="cbb", model_id=panel["model_id"], settlement=SETTLEMENT,
                                           product="total", cohort=panel["cohort"], format="SUPPLIED_SCORE_LAW")):
        raise ValueError("Frozen model scope or code mismatch")
    rows = indexed(panel["rows"], "event_id")
    games = {k: r for k, r in rows.items() if r["status"] == "FORECAST_GENERATED"}
    if not games:
        raise ValueError("Frozen panel has no eligible forecasts")
    v = panel["verification"]
    if (panel["scheduled"] != len(rows) or panel["eligible"] != len(games) or v["status"] != "PASS"
            or v["card_sha256"] != panel["native_card_sha256"] or v["forecasts_replayed"] != len(games)
            or v["frozen_rows"] != len(rows)):
        raise ValueError("Unverified native cohort")
    trained = set(ats_model["training_events"]) | set(total_model["training_events"])
    issued = D.stamp(panel["created_at_utc"])
    if issued > datetime.now(timezone.utc):
        raise ValueError("Panel has future writer clock")
    for r in games.values():
        eid = r["event_id"]
        cutoff, frozen, start = map(D.stamp, (r["forecast_cutoff"], r["forecast_at_utc"], r["start_time_utc"]))
        child = r["challenger_total"]
        if (eid in trained or start.astimezone(PACIFIC).date() != day
                or not D.stamp(protocol["frozen_at_utc"]) <= cutoff <= frozen <= D.stamp(child["created_at_utc"]) <= issued < start
                or not D.stamp(ats_model["fit_cutoff_utc"]) <= D.stamp(ats_model["created_at_utc"]) <= frozen
                or not D.stamp(total_model["latest_training_result_available"]) < D.stamp(total_model["created_at_utc"]) <= cutoff
                or frozen != D.stamp(panel["forecast_at_utc"]) or cutoff != D.stamp(panel["forecast_cutoff"])
                or r["settlement"] != SETTLEMENT or r["model_id"] != panel["model_id"]):
            raise ValueError("Ineligible event, clock or training overlap")
        for key in ("distribution_input_sha256", "native_row_sha256"):
            D.source_hash(r[key])
        primary = r["distributions"]["total"]
        shifted = dict(child)
        if (shifted.pop("distribution_sha256") != D.digest(shifted)
                or child["schema"] != "sports.frozen_cbb_total_translation.v1" or child["procedure"] != total_fit.PROCEDURE
                or child["scope"] != total_model["scope"] or child["artifact_sha256"] != total_model["artifact_sha256"]
                or child["event_id"] != eid or D.stamp(child["start_time_utc"]) != start
                or D.stamp(child["forecast_cutoff"]) != cutoff or D.stamp(child["parent_forecast_at_utc"]) != frozen
                or child["market_input"] is not False or child["action_authority"] is not False
                or child["parent_forecast_sha256"] != D.digest(primary) or child["masses"] != primary["masses"]
                or child["support"] != [k + total_model["shift_points"] for k in primary["support"]]):
            raise ValueError("Frozen total law mismatch")
        mx, _ = vector(r["distributions"]["margin"])
        tx, _ = vector(primary)
        if 0 in mx or tx[0] <= 0 or child["support"][0] <= 0:
            raise ValueError("Impossible full-game support")
    return games


def confirmed_final(f, game, as_of):
    """A SHA-pinned native v2 grade already verified ESPN summary + two scoreboard payloads."""
    if f.get("status") != "FINAL":
        return False
    if f.get("final_status") not in (None, "official", "OFFICIAL", "FINAL_RECONCILED"):
        return False
    rec = f["reconciliation"]
    start = D.stamp(game["start_time_utc"])
    h, a = f["home_score"], f["away_score"]
    hashes = [D.source_hash(x) for x in (f["result_sha256"], rec["ncaa_scoreboard_sha256"], rec["espn_scoreboard_sha256"])]
    return (rec["status"] == "FINAL_RECONCILED" and rec["espn_status"] == "STATUS_FINAL" and rec["ncaa_status"] == "F"
            and rec["tip_accepted"] is True and not set(rec["issues"]) - {"QUOTE_SOURCE_UNAVAILABLE"}
            and rec["event_id"] == game["event_id"] and D.stamp(rec["start_time_utc"]) == start
            and rec["ncaa_contest_id"] == game["schedule_reconciliation"]["ncaa_contest_id"]
            and (rec["home_id"], rec["away_id"]) == (game["home_id"], game["away_id"])
            and type(h) is int and type(a) is int and min(h, a) >= 0 and h != a
            and [h, a] == [rec["espn_home_score"], rec["espn_away_score"]]
            == [rec["ncaa_home_score"], rec["ncaa_away_score"]] == [rec["home_score"], rec["away_score"]]
            and start < D.stamp(f["result_retrieved_at_utc"]) <= as_of
            and len(set(hashes)) == 3 and urlsplit(f["source"]).hostname == "site.api.espn.com"
            and urlsplit(rec["espn_scoreboard_url"]).hostname == "site.api.espn.com"
            and urlsplit(rec["ncaa_scoreboard_url"]).hostname == "sdataprod.ncaa.com")


def choose_closes(consensus):
    chosen = {}
    for offer in consensus:
        key = (offer["event_id"], offer["market"])
        if key not in chosen or (-offer["n_books"], offer["line"]) < (-chosen[key]["n_books"], chosen[key]["line"]):
            chosen[key] = offer
    return chosen


def total_score(law, y):
    x, p = vector(law)
    cdf, intervals = np.cumsum(p), {}
    for level in (50, 80, 90):
        alpha = (1 - level/100) / 2
        lo, hi = (int(z) for z in x[np.searchsorted(cdf, [alpha, 1-alpha])])
        intervals[str(level)] = dict(lower=lo, upper=hi, hit=lo <= y <= hi, width=hi-lo)
    bias = float(x @ p - y)
    return dict(crps=total_fit.crps_integer(x, p, y), bias=bias, absolute_error=abs(bias),
                pit_lower=float(np.clip(p[x < y].sum(), 0, 1)), pit_upper=float(np.clip(p[x <= y].sum(), 0, 1)),
                central_intervals=intervals)


def settlement_mass(law, line, market):
    x, p = vector(law)
    x = x + line if market == "spread" else x - line
    return np.array([p[x < 0].sum(), p[x == 0].sum(), p[x > 0].sum()])


def decisive_scores(p, result):
    out = dict(p_decisive=p, brier=None, log_loss=None)
    if result != "push" and p is not None:
        y = int(result == "win")
        observed_p = p if y else 1 - p
        out.update(brier=(p-y)**2, log_loss=float(-np.log(observed_p)) if observed_p > 0 else None,
                   zero_probability_outcome=observed_p == 0)
    return out


def arm_score(masses, result):
    loss, push, win = map(float, masses)
    decisive = win + loss
    return dict(win=win, push=push, loss=loss, **decisive_scores(win / decisive if decisive else None, result))


def contract(game, offer, final, model):
    market, line = offer["market"], offer["line"]
    spread = market == "spread"
    h, a = final["home_score"], final["away_score"]
    settlement = h-a+line if spread else h+a-line
    result = "win" if settlement > 0 else "loss" if settlement < 0 else "push"
    law = game["distributions"]["margin" if spread else "total"]
    raw = settlement_mass(law, line, market)
    shifted = (ats._apply(raw[None, :], model["temperature_slope"])[0] if spread
               else settlement_mass(game["challenger_total"], line, market))
    return dict(event_id=game["event_id"], market=market, side=offer["side"], line=line, outcome=result,
                n_books=offer["n_books"], books=[b["book"] for b in offer["books"]],
                response_sha256=offer["response_sha256"], result_sha256=final["result_sha256"],
                raw=arm_score(raw, result), challenger=arm_score(shifted, result),
                neutral=decisive_scores(.5, result), market_benchmark=decisive_scores(offer["p_no_vig_decisive"], result))


def score(panel, protocol, ats_model, total_model, board, capture, finals):
    games = validate_panel(panel, protocol, ats_model, total_model)
    scoped = indexed(closes.validate_board(board), "event_id")
    if set(games) != set(scoped):
        raise ValueError("Closing board differs from eligible frozen panel")
    for eid, game in games.items():
        b = scoped[eid]
        if closes.game_key(b["home"], b["away"], b["start_time_utc"]) != closes.game_key(game["home_team"], game["away_team"], game["start_time_utc"]):
            raise ValueError("Closing board orientation or tip mismatch")
    chosen = choose_closes(capture["consensus"])
    statuses = {}
    as_of = None
    if finals is not None:
        if (finals["schema"] != "sports.cbb.grades.shadow.v2" or finals["date"] != panel["date"]
                or finals["frozen_parent_sha256"] != panel["native_card_sha256"]
                or finals["action_authority"] is not False or finals["coverage_sha256"] != finals["reconciliation"]["sha256"]
                or finals["reconciliation"]["date"] != panel["date"].replace("-", "")):
            raise ValueError("Wrong native final receipt")
        D.source_hash(finals["postgame_manifest_sha256"])
        D.source_hash(finals["coverage_sha256"])
        as_of = D.stamp(finals["created_at_utc"])
        if as_of > datetime.now(timezone.utc):
            raise ValueError("Future final receipt")
        statuses = indexed(finals["rows"], "event_id")
        if set(statuses) != {r["event_id"] for r in panel["rows"]}:
            raise ValueError("Native finals must account for original schedule")
    totals, contracts = [], []
    no_final = Counter()
    for eid, game in games.items():
        f = statuses.get(eid)
        try:
            confirmed = f is not None and confirmed_final(f, game, as_of)
        except (KeyError, TypeError, ValueError):
            confirmed = False
        if not confirmed:
            status = f.get("status") if f is not None else "NO_POSTGAME_RECEIPT"
            if not isinstance(status, str) or not status.strip():
                status = "MALFORMED_FINAL_RECEIPT"
            elif status == "FINAL":
                status = "UNVERIFIED_FINAL"
            no_final[status] += 1
            continue
        y = f["home_score"] + f["away_score"]
        totals.append(dict(event_id=eid, actual=y, raw=total_score(game["distributions"]["total"], y),
                           challenger=total_score(game["challenger_total"], y), matched_close=(eid, "total") in chosen,
                           result_sha256=f["result_sha256"]))
        for market in ("spread", "total"):
            if (eid, market) in chosen:
                contracts.append(contract(game, chosen[eid, market], f, ats_model))
    counts = dict(scheduled=panel["scheduled"], eligible=len(games), verified_finals=len(totals))
    for m in ("spread", "total"):
        mrows = [r for r in contracts if r["market"] == m]
        counts.update({m+"_close": sum(k[1] == m for k in chosen), m+"_graded": len(mrows),
                       m+"_decisive": sum(r["outcome"] != "push" for r in mrows)})
    subsets = {"all_official_finals": totals, "matched_total_close": [r for r in totals if r["matched_close"]]}
    summary = {key: {"n": len(group), **{a+"_crps": float(np.mean([r[a]["crps"] for r in group])) if group else None
                                         for a in ("raw", "challenger")}} for key, group in subsets.items()}
    return dict(schema="sports.cbb_frozen_closing_day.v1", date=panel["date"], action_authority=False,
                status="FINALIZED" if games and len(totals)==len(games) else "PARTIAL_FINALS" if totals else "AWAITING_FINALS",
                counts=counts, missing_finals=dict(no_final), panel_exclusions=panel["exclusions"],
                missing_closes=dict(Counter(r["reason"] for r in capture["coverage"] if r["reason"])),
                closing_capture_status=capture["status"], totals_summary=summary, totals=totals, contracts=contracts)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("protocol", "panel", "ats-model", "total-model", "board", "capture-dir", "output"):
        parser.add_argument("--"+name, type=Path, required=True)
    for name in ("protocol", "panel", "capture"):
        parser.add_argument("--"+name+"-sha256", required=True, help="Independently retained SHA-256 of the original file")
    parser.add_argument("--finals", type=Path, help="Trusted native sports.cbb.grades.shadow.v2 output")
    parser.add_argument("--finals-sha256")
    args = parser.parse_args()
    if bool(args.finals) != bool(args.finals_sha256):
        parser.error("--finals and --finals-sha256 must be supplied together")
    protocol = pinned(args.protocol, args.protocol_sha256)
    panel = pinned(args.panel, args.panel_sha256)
    pins = dict(protocol=args.protocol_sha256, panel=args.panel_sha256, ats_model=protocol["ats"]["file_sha256"],
                total_model=panel["total_calibrator_sha256"], close_capture=args.capture_sha256, finals=args.finals_sha256)
    models = [pinned(args.ats_model, pins["ats_model"]), pinned(args.total_model, pins["total_model"])]
    verified = closes.verify_capture(args.board, args.capture_dir, expected_sha256=pins["close_capture"])
    pins["close_board"] = verified["board_sha256"]
    board = pinned(args.board, pins["close_board"])
    if board.get("panel_sha256") != pins["panel"] or board.get("date") != panel["date"]:
        raise ValueError("Closing scope receipt is not bound to this frozen panel")
    result = score(panel, protocol, *models, board, verified, pinned(args.finals, args.finals_sha256) if args.finals else None)
    result["input_sha256"] = pins
    result["created_at_utc"] = D.writer_clock()
    with args.output.open("x") as f:
        json.dump(result, f, indent=2, allow_nan=False)
        f.write("\n")


if __name__ == "__main__":
    main()
