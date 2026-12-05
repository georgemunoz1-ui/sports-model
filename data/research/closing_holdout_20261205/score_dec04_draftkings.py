"""Retrospective paired comparison at the decision-time and ESPN-published DraftKings lines."""

import argparse
from collections import Counter
from datetime import datetime
import gzip
import hashlib
import json
import math
from pathlib import Path
from statistics import mean
import sys

import numpy as np

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[2]
sys.path.insert(0, str(ROOT))
from pipelines.cards.forecast_review import scoreboard_context, score_contract
from verify_espn_closes import verify
from research.ats_calibration import _apply
from scripts.rolling_external_review import scores

PRIOR = HERE.parent / "score_recalibration_20261204"
SIDES = {"margin": ("HOME", "AWAY"), "total": ("OVER", "UNDER")}
LAW = "FULL_GAME_INCLUDING_OVERTIME"


def sha(data):
    return hashlib.sha256(data).hexdigest()


def instant(text):
    value = datetime.fromisoformat(text.replace("Z", "+00:00"))
    if value.utcoffset() is None:
        raise ValueError("timezone missing")
    return value


def implied(odds):
    if type(odds) not in (int, float) or not math.isfinite(odds) or abs(odds) < 100:
        raise ValueError("invalid American odds")
    return 100 / (100 + odds) if odds > 0 else odds / (odds - 100)


def pair_index(rows):
    indexed = {r["event_id"]: r for r in rows}
    if len(indexed) != len(rows):
        raise ValueError("duplicate event")
    return indexed


def pair_quote(product, lines, odds):
    a, b = lines
    if type(a) not in (int, float) or not math.isfinite(a) or not float(a * 2).is_integer():
        raise ValueError("integer or half line required")
    if (product == "margin" and a != -b) or (product == "total" and (a != b or a <= 0)):
        raise ValueError("opposing lines mismatch")
    x, y = map(implied, odds)
    return dict(line=a, side_odds=odds[0], opposite_odds=odds[1], no_vig_decisive=x / (x + y))


def selection(p):
    return "tie" if abs(p - 0.5) < 1e-12 else "side" if p > 0.5 else "opposite"


def score_stage(law, quote, slope, benchmark="draftkings_no_vig"):
    product = law["product"]
    model = dict(law, league="cbb")
    mass = score_contract(model, dict(side=SIDES[product][0], line=quote["line"], settlement=LAW))
    p = {s: mass[s] for s in ("win", "push", "loss")}
    difference = law["observed"] + quote["line"] if product == "margin" else law["observed"] - quote["line"]
    outcome = "win" if difference > 0 else "loss" if difference < 0 else "push"
    estimates = {
        "raw": p["win"] / (p["win"] + p["loss"]),
        benchmark: quote["no_vig_decisive"],
        "coin": 0.5,
    }
    result = {**quote, "side_outcome": outcome, "raw_wpl": p}
    if product == "margin":
        loss, push, win = _apply(np.array([[p["loss"], p["push"], p["win"]]]), slope)[0]
        result["challenger_wpl"] = dict(win=float(win), push=float(push), loss=float(loss))
        estimates["challenger"] = float(win / (win + loss))
    result["conditional_on_decisive"] = estimates
    return result


def summary(rows, stage):
    graded = [r[stage] for r in rows]
    decisive = [r for r in graded if r["side_outcome"] != "push"]
    summary = dict(
        n=len(rows),
        pushes=len(graded) - len(decisive),
        decisive_n=len(decisive),
        side_outcomes=dict(Counter(r["side_outcome"] for r in graded)),
        scores={},
    )
    if not decisive:
        return summary
    for key in decisive[0]["conditional_on_decisive"]:
        pairs = [(r["conditional_on_decisive"][key], r["side_outcome"] == "win") for r in decisive]
        values = [scores(p, y) for p, y in pairs]
        summary["scores"][key] = dict(
            brier=mean(v[0] for v in values),
            log_loss=mean(v[1] for v in values),
            preferred_correct=sum(selection(p) != "tie" and (p > 0.5) == y for p, y in pairs),
            abstentions=sum(selection(p) == "tie" for p, y in pairs),
        )
    return summary


def entry_games(data, ats_rows, scope):
    raw = gzip.decompress(data)
    digest = sha(raw)
    board = json.loads(raw)["events"]
    events = {}
    for event in board:
        eid = "CBB:" + event["id"]
        if eid not in scope:
            continue
        if eid in events:
            raise ValueError("Duplicate pregame scoreboard event")
        ats = ats_rows[eid]
        if digest != ats["line_source_sha256"]:
            raise ValueError("Pregame scoreboard differs from original line capture")
        game = {"event_id": eid, "start_time_utc": ats["start_time_utc"]}
        competitors = event["competitions"][0]["competitors"]
        teams = {team["homeAway"]: team for team in competitors}
        for side in ("home", "away"):
            game[side + "_id"] = str(teams[side]["id"])
            game[side + "_team"] = teams[side]["team"]["displayName"]
        capture = {
            event["id"]: {
                "event": event,
                "source_sha256": digest,
                "retrieved_at_utc": ats["line_captured_at_utc"],
            }
        }
        contracts = scoreboard_context("cbb", capture, [game])["events"].get(eid, [])
        events[eid] = {
            "home": game["home_team"],
            "away": game["away_team"],
            "start": game["start_time_utc"],
            "team_ids": {s: game[s + "_id"] for s in ("home", "away")},
            "contracts": contracts,
        }
    if set(events) != scope:
        raise ValueError("Entry contract cohort mismatch")
    return events


def compare(folder=HERE, prior=PRIOR):
    proof = json.loads((prior / "cbb_evidence.json").read_text())
    packed = (prior / "cbb_replay_inputs.json.gz").read_bytes()
    if sha(packed) != proof["derived_input_sha256"]:
        raise ValueError("frozen holdout inputs changed")
    inputs = json.loads(gzip.decompress(packed))
    close_file = folder / "espn_draftkings_closes.json"
    raw_close_receipt = verify(folder, prior / "cbb_replay_inputs.json.gz")
    closes = json.loads(close_file.read_text())
    if closes["schema"] != "espn.published_draftkings_closes.diagnostic.v1":
        raise ValueError("Unexpected close provenance")
    scope = set(pair_index(inputs["margin_evaluation"]))
    entry_file = folder / "dec04_pregame_espn_scoreboard.json.gz"
    all_ats = pair_index(inputs["ats_input"]["rows"])
    games = entry_games(entry_file.read_bytes(), all_ats, scope)
    close_rows = pair_index(closes["events"])
    if set(close_rows) != scope:
        raise ValueError("close capture did not enumerate the frozen population")
    result = {
        "scope": "RETROSPECTIVE_SINGLE_BOOK_PUBLISHED_CLOSE",
        "action_authority": False,
        "final_status": "FINAL_PUBLIC_DIAGNOSTIC",
        "multibook_verified": False,
        "entry_source": "ESPN pregame capture, Draft Kings",
        "close_source": "ESPN Core postgame retrieval, explicitly provider-labeled close",
        "benchmark": "Multiplicative no-vig on both prices at the same line, conditional on decisive settlement.",
        "test_date": "2026-12-04",
        "holdout_slates": 1,
        "cbb_inputs_sha256": sha(packed),
        "native_archive_sha256": proof["archives"]["dec04"]["sha256"],
        "compressed_entry_scoreboard_sha256": sha(entry_file.read_bytes()),
        "raw_close_verification": raw_close_receipt,
        "closing_operator_timestamp_available": False,
        "market_settlement_rules": "Full-game including OT assumed for comparison. Operator contract rules unconfirmed.",
        "close_capture_sha256": sha(close_file.read_bytes()),
        "calibrator_procedure_sha256": proof["ats"]["application_check"]["procedure_sha256"],
        "calibration_slope_parameter": proof["ats"]["temperature_slope"],
        "products": {},
    }
    for product, sides in SIDES.items():
        laws = pair_index(inputs[product + "_evaluation"])
        if set(laws) != scope:
            raise ValueError("forecast cohort mismatch")
        matched = []
        excluded = []
        for eid in sorted(scope):
            law, g, market = laws[eid], games[eid], close_rows[eid]
            start = instant(law["start_time_utc"])
            if (
                law["raw_final_status"] != "FINAL_PUBLIC_DIAGNOSTIC"
                or law["market_input"] is not False
                or law["settlement"] != LAW
                or instant(market["start_time_utc"]) != start
                or instant(g["start"]) != start
                or instant(law["forecast_at_utc"]) >= start
                or market["team_ids"] != g["team_ids"]
            ):
                raise ValueError("invalid game / settlement / final join: " + eid)
            quotes = [q for q in g["contracts"] if q["product"] == product]
            by_side = {q["side"]: q for q in quotes}
            if len(quotes) != 2 or set(by_side) != set(sides):
                excluded.append(dict(event_id=eid, reason="incomplete entry pair"))
                continue
            a, b = [by_side[side] for side in sides]
            if any(
                q["provider"] != "Draft Kings"
                or q["settlement"] != LAW
                or instant(q["event_start"]) != start
                or instant(q["retrieved"]) >= start
                for q in (a, b)
            ) or any(a[k] != b[k] for k in ("source_sha256", "retrieved")):
                raise ValueError("invalid entry pairing: " + eid)
            keys = (
                (("home_spread", "away_spread"), ("home_spread_odds", "away_spread_odds"))
                if product == "margin"
                else (("total", "total"), ("over_odds", "under_odds"))
            )
            lines, odds = [[market[k] for k in fields] for fields in keys]
            if (
                market["provider_id"] != "100"
                or market["provider"] != "Draft Kings"
                or any(q is None for q in lines + odds)
            ):
                excluded.append(dict(event_id=eid, reason="unavailable published closing pair"))
                continue
            entry = pair_quote(product, (a["line"], b["line"]), (a["american_odds"], b["american_odds"]))
            close = pair_quote(product, lines, odds)
            entry_grade = score_stage(law, entry, result["calibration_slope_parameter"])
            if product == "margin":
                saved = all_ats[eid]
                expected = (saved["p_home_win"], saved["p_push"], saved["p_home_loss"])
                recount = tuple(entry_grade["raw_wpl"][side] for side in ("win", "push", "loss"))
                if saved["home_spread"] != entry["line"] or not np.allclose(
                    expected, recount, atol=1e-9, rtol=0
                ):
                    raise ValueError("Original entry contract and probability-law recount disagree: " + eid)
            matched.append(
                dict(
                    event_id=eid,
                    home=g["home"],
                    away=g["away"],
                    actual=law["observed"],
                    law_sha256=law["forecast_sha256"],
                    entry_source_sha256=a["source_sha256"],
                    entry_retrieved_utc=a["retrieved"],
                    close_source_sha256=market["source_sha256"],
                    close_retrieved_utc=market["fetched_at_utc"],
                    entry=entry_grade,
                    close=score_stage(law, close, result["calibration_slope_parameter"]),
                )
            )
        movement = Counter()
        for row in matched:
            entry, close = row["entry"], row["close"]
            movement["line_changed"] += entry["line"] != close["line"]
            movement["settlement_changed"] += entry["side_outcome"] != close["side_outcome"]
            for name in entry["conditional_on_decisive"]:
                if name != "coin":
                    movement[name + "_preference_changed"] += selection(
                        entry["conditional_on_decisive"][name]
                    ) != selection(close["conditional_on_decisive"][name])
        result["products"][product] = dict(
            subject=sides[0],
            entry=summary(matched, "entry"),
            close=summary(matched, "close"),
            movement=dict(movement),
            rows=matched,
            exclusions=excluded,
        )
    return result


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--evidence-dir", type=Path, default=HERE)
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()
    result = compare(args.evidence_dir)
    body = json.dumps(result, indent=2, allow_nan=False) + "\n"
    if args.output:
        with args.output.open("x") as output:
            output.write(body)
    else:
        print(body, end="")
