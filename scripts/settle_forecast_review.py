"""Grade a retained research board at its original lines using supplied final-score receipts."""

import argparse
from collections import Counter
from itertools import accumulate
import hashlib
import json
import math
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from harness.totals_estimand import crps_discrete
from models.common import discrete_research as D
from scripts.rolling_external_review import GRADEABLE_FINAL_STATUSES, scores


from pipelines.cards.forecast_review import BINARY_SETTLEMENT


def distribution_grade(law, actual):
    """Distribution-only scores. PIT endpoints retain the mass at a discrete outcome."""
    pmf = Counter()
    for value, mass in zip(law["support"], law["masses"]):
        pmf[value] += mass
    support = sorted(pmf)
    cdf = list(accumulate(pmf[v] for v in support))
    low, high = (next(v for v, c in zip(support, cdf) if c >= q) for q in (.05, .95))
    return dict(
        crps=crps_discrete(pmf, actual),
        pit_lower=min(1.0, math.fsum(p for v, p in pmf.items() if v < actual)),
        pit_upper=min(1.0, math.fsum(p for v, p in pmf.items() if v <= actual)),
        interval90_lower=low,
        interval90_upper=high,
        interval90_hit=low <= actual <= high,
    )


def result_provenance(final):
    return dict(
        final_status=final.get("final_status", "UNSPECIFIED_LEGACY"),
        result_observed=final["observed"],
        result_receipt_sha256=D.digest(final),
    )


def grade(report, finals):
    if (
        report["schema"] != "sports.cross_league_forecast_review.v1"
        or report["action_authority"] is not False
        or finals["league"].lower() != report["league"]
    ):
        raise ValueError("REPORT_IDENTITY")
    observed = {}
    exclusions = []
    seen = set()
    event_ids = {row["event_id"] for row in report["rows"]}
    for f in finals["results"]:
        key = f["event_id"], f["settlement"]
        if key in seen:
            raise ValueError("DUPLICATE_RESULT")
        seen.add(key)
        if "final_status" in f and f["final_status"] not in GRADEABLE_FINAL_STATUSES:
            if f["event_id"] in event_ids:
                exclusions.append(dict(
                    event_id=f["event_id"],
                    settlement=f["settlement"],
                    reason="FINAL_PROVENANCE_INELIGIBLE",
                    final_status=f["final_status"],
                    source_sha256=f.get("source_sha256"),
                    result_receipt_sha256=D.digest(f),
                ))
            continue
        observed[key] = f
    contracts = []
    points = []
    winners = []
    scenarios = []
    for row in report["rows"]:
        eid = row["event_id"]
        live = report["phase"] == "live"
        if not live and D.stamp(report["created_at_utc"]) >= D.stamp(row["start"]):
            exclusions.append(dict(event_id=eid, reason="LIVE_OR_POST_START"))
            continue
        if "scenarios" in row:
            for variant in row["scenarios"]:
                result = variant["result"]
                product_laws = result.get("products", {})
                hp = result.get("home_win_probability", result.get("sim_p"))
                child = dict(
                    row,
                    products=product_laws,
                    contracts=variant.get("contracts", []),
                    model_id=result["model_id"],
                    native_winner=row["home"],
                    native_probability=hp,
                )
                child.pop("scenarios")
                child["live_variant"] = live
                child["point_forecasts"] = {
                    k: result["projected_" + k]
                    for k in ("margin", "total")
                    if "projected_" + k in result and k not in product_laws
                }
                scored = grade(dict(report, rows=[child]), finals)
                scenarios.append(
                    dict(
                        event_id=eid,
                        source_sha256=variant["source_sha256"],
                        model=result["model_id"],
                        grades=scored,
                    )
                )

        def eligible(f):
            return valid(f, row) and (
                not live
                or (
                    f.get("ended_at") is not None
                    and D.stamp(row["start"])
                    <= D.stamp(report["created_at_utc"])
                    < D.stamp(f["ended_at"])
                    <= D.stamp(f["observed"])
                )
            )

        if row.get("winner_1x2") and not live:
            f = observed.get((eid, "REGULATION_90_STOPPAGE"))
            if eligible(f):
                outcome = (
                    "HOME"
                    if f["home_score"] > f["away_score"]
                    else "AWAY" if f["away_score"] > f["home_score"] else "DRAW"
                )
                law = row["winner_1x2"]
                winners.append(
                    dict(
                        event_id=eid,
                        model=row["model_id"],
                        outcome=outcome,
                        multiclass_brier=sum(
                            (p - int(k == outcome)) ** 2 for k, p in law.items()
                        ),
                        log_loss=scores(law[outcome], 1)[1],
                        result_sha256=f["source_sha256"],
                        **result_provenance(f),
                    )
                )
        winner_final = observed.get((eid, BINARY_SETTLEMENT.get(report["league"])))
        if (
            (not live or "scenarios" not in row and row.get("live_variant"))
            and row.get("native_probability") is not None
            and eligible(winner_final)
        ):
            chosen = row.get("native_winner")
            if chosen in (row["home"], row["away"]):
                margin = winner_final["home_score"] - winner_final["away_score"]
                if not margin:
                    raise ValueError("TIED_FINAL_FOR_BINARY_MONEYLINE")
                y = int((margin > 0) == (chosen == row["home"]))
                brier, loss = scores(row["native_probability"], y)
                winners.append(
                    dict(
                        event_id=eid,
                        model=row["model_id"],
                        team=chosen,
                        outcome=y,
                        brier=brier,
                        log_loss=loss,
                        result_sha256=winner_final["source_sha256"],
                        **result_provenance(winner_final),
                    )
                )
        for product, value in row.get("point_forecasts", {}).items():
            if eligible(winner_final):
                h, a = winner_final["home_score"], winner_final["away_score"]
                actual = h - a if product == "margin" else h + a
                error = D.finite(value) - actual
                points.append(
                    dict(
                        event_id=eid,
                        model=row["model_id"],
                        product=product,
                        forecast_mean=value,
                        actual=actual,
                        error=error,
                        absolute_error=abs(error),
                        source_sha256=winner_final["source_sha256"],
                        **result_provenance(winner_final),
                    )
                )
        for product, law in row["products"].items():
            key = (eid, law["settlement"])
            f = observed.get(key)
            if not eligible(f):
                if f is not None or key not in seen:
                    exclusions.append(dict(event_id=eid, product=product, reason="NO_MATCHED_FINAL"))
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
                    **distribution_grade(law, actual),
                    source_sha256=f["source_sha256"],
                    **result_provenance(f),
                )
            )
        for c in row["contracts"]:
            q = c["snapshot"]
            product = q["product"]
            key = (eid, q["settlement"])
            f = observed.get(key)
            if not eligible(f):
                if f is not None or key not in seen:
                    exclusions.append(dict(event_id=eid, product=product, reason="NO_MATCHED_FINAL"))
                continue
            margin = f["home_score"] - f["away_score"]
            total = f["home_score"] + f["away_score"]
            side = q["side"]
            if product == "moneyline" and report["league"] == "mls":
                realized = "HOME" if margin > 0 else "AWAY" if margin < 0 else "DRAW"
                outcome = "win" if side == realized else "loss"
            elif product == "moneyline":
                signed = margin if side == "HOME" else -margin
                if not signed:
                    raise ValueError("TIED_FINAL_FOR_BINARY_MONEYLINE")
                outcome = "win" if signed > 0 else "loss"
            elif report["league"] == "cbb":
                signed = (
                    (margin if side == "HOME" else -margin) + q["line"]
                    if product == "margin"
                    else (total - q["line"]) * (1 if side == "OVER" else -1)
                )
                outcome = "win" if signed > 0 else "loss" if signed < 0 else "push"
            else:
                outcome = D.outcome(
                    margin if product == "margin" else total,
                    league=report["league"],
                    product=product,
                    settlement=q["settlement"],
                    line=-q["line"] if side == "AWAY" else q["line"],
                    side=side,
                )
            probs = c["probabilities"]
            brier = log_loss = None
            if outcome in ("win", "loss") and not (
                probs.get("half_win") or probs.get("half_loss")
            ):
                decisive = probs["win"] + probs["loss"]
                if decisive > 0:
                    brier, log_loss = scores(
                        probs["win"] / decisive, int(outcome == "win")
                    )
            if outcome not in D.STATES:
                raise ValueError("UNSUPPORTED_SETTLEMENT_OUTCOME")
            classsum = sum(
                (probs.get(label, 0.0) - int(label == outcome)) ** 2 for label in D.STATES
            )
            direction = None
            if product in {"margin", "total"} and not (probs.get("half_win") or probs.get("half_loss")):
                advantage = probs["win"] - probs["loss"]
                if abs(advantage) < 1e-12:
                    direction = "TIE_NO_DIRECTION"
                else:
                    direction = "PREFERS_THIS_SIDE" if advantage > 0 else "PREFERS_OPPOSITE_SIDE"
            contracts.append(
                dict(
                    event_id=eid,
                    model=(
                        row["model_id"]
                        if product == "moneyline"
                        else row["products"][product]["model_id"]
                    ),
                    snapshot=q,
                    grade=outcome,
                    half_classsum_brier=classsum / 2,
                    direction_status=direction,
                    probabilities=probs,
                    decisive_brier=brier,
                    decisive_log_loss=log_loss,
                    result_sha256=f["source_sha256"],
                    **result_provenance(f),
                )
            )
    return dict(
        scope="unregistered research diagnostics",
        phase=report["phase"],
        league=report["league"],
        contracts=contracts,
        point_errors=points,
        winner_grades=winners,
        scenarios=scenarios,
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
        and D.stamp(final["observed"]) > D.stamp(row["start"])
    )


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    for key in ("report", "finals", "output"):
        parser.add_argument(key, type=Path)
    args = parser.parse_args()
    frozen = args.report.read_bytes()
    results = args.finals.read_bytes()
    from pipelines.cards.rolling_rows import export

    report, finals = json.loads(frozen), json.loads(results)
    out = grade(report, finals)
    out["rows"] = export(report, out, finals)
    out.update(
        report_sha256=hashlib.sha256(frozen).hexdigest(),
        finals_sha256=hashlib.sha256(results).hexdigest(),
    )
    with args.output.open("x") as f:
        json.dump(out, f, indent=2, allow_nan=False)
