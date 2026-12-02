"""Grade a retained research board at its original lines using supplied final-score receipts."""

import argparse
import hashlib
import json
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from models.common import discrete_research as D
from scripts.rolling_external_review import scores


def grade(report, finals):
    if (
        report["schema"] != "sports.cross_league_forecast_review.v1"
        or report["action_authority"] is not False
        or finals["league"].lower() != report["league"]
    ):
        raise ValueError("REPORT_IDENTITY")
    observed = {}
    for f in finals["results"]:
        key = f["event_id"], f["settlement"]
        if key in observed:
            raise ValueError("DUPLICATE_RESULT")
        observed[key] = f
    contracts = []
    points = []
    exclusions = []
    for row in report["rows"]:
        eid = row["event_id"]
        if report["phase"] != "pregame" or D.stamp(report["created_at_utc"]) >= D.stamp(
            row["start"]
        ):
            exclusions.append(dict(event_id=eid, reason="LIVE_OR_POST_START"))
            continue
        for product, law in row["products"].items():
            f = observed.get((eid, law["settlement"]))
            if not valid(f, row):
                exclusions.append(
                    dict(event_id=eid, product=product, reason="NO_MATCHED_FINAL")
                )
                continue
            actual = (
                f["home_score"] - f["away_score"]
                if product == "margin"
                else f["home_score"] + f["away_score"]
            )
            point = sum(n * p for n, p in zip(law["support"], law["masses"]))
            points.append(
                dict(
                    event_id=eid,
                    model=law["model_id"],
                    product=product,
                    forecast_mean=point,
                    actual=actual,
                    error=point - actual,
                    absolute_error=abs(point - actual),
                    source_sha256=f["source_sha256"],
                )
            )
        for c in row["contracts"]:
            q = c["snapshot"]
            product = q["product"]
            f = observed.get((eid, q["settlement"]))
            if not valid(f, row):
                exclusions.append(
                    dict(event_id=eid, product=product, reason="NO_MATCHED_FINAL")
                )
                continue
            margin = f["home_score"] - f["away_score"]
            total = f["home_score"] + f["away_score"]
            side = q["side"]
            if product == "moneyline":
                signed = margin if side == "HOME" else -margin
                if not signed:
                    raise ValueError("TIED_FINAL_FOR_BINARY_MONEYLINE")
                grade = "win" if signed > 0 else "loss"
            elif report["league"] == "cbb":
                signed = (
                    (margin if side == "HOME" else -margin) + q["line"]
                    if product == "margin"
                    else (total - q["line"]) * (1 if side == "OVER" else -1)
                )
                grade = "win" if signed > 0 else "loss" if signed < 0 else "push"
            else:
                grade = D.outcome(
                    margin if product == "margin" else total,
                    league=report["league"],
                    product=product,
                    settlement=q["settlement"],
                    line=-q["line"] if side == "AWAY" else q["line"],
                    side=side,
                )
            probs = c["probabilities"]
            brier = log_loss = None
            if grade in ("win", "loss") and not (
                probs.get("half_win") or probs.get("half_loss")
            ):
                decisive = probs["win"] + probs["loss"]
                if decisive > 0:
                    brier, log_loss = scores(
                        probs["win"] / decisive, int(grade == "win")
                    )
            contracts.append(
                dict(
                    event_id=eid,
                    model=(
                        row["model_id"]
                        if product == "moneyline"
                        else row["products"][product]["model_id"]
                    ),
                    snapshot=q,
                    grade=grade,
                    probabilities=probs,
                    decisive_brier=brier,
                    decisive_log_loss=log_loss,
                    result_sha256=f["source_sha256"],
                )
            )
    return dict(
        scope="unregistered research diagnostics",
        phase=report["phase"],
        league=report["league"],
        contracts=contracts,
        point_errors=points,
        exclusions=exclusions,
        action_authority=False,
    )


def valid(final, row):
    if not final or final.get("status") != "FINAL":
        return False
    D.source_hash(final["source_sha256"])
    if not all(
        type(final[k]) is int and final[k] >= 0 for k in ("home_score", "away_score")
    ):
        raise ValueError("INVALID_FINAL_SCORE")
    return (
        final["home"] == row["home"]
        and final["away"] == row["away"]
        and D.stamp(final["start"]) == D.stamp(row["start"])
        and D.stamp(final["observed"]) >= D.stamp(row["start"])
    )


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    for key in ("report", "finals", "output"):
        parser.add_argument(key, type=Path)
    args = parser.parse_args()
    frozen = args.report.read_bytes()
    results = args.finals.read_bytes()
    out = grade(json.loads(frozen), json.loads(results))
    out.update(
        report_sha256=hashlib.sha256(frozen).hexdigest(),
        finals_sha256=hashlib.sha256(results).hexdigest(),
    )
    with args.output.open("x") as f:
        json.dump(out, f, indent=2, allow_nan=False)
