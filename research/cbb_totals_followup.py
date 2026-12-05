"""Diagnose the exposed December 4 totals and freeze one location-only CBB challenger."""

import argparse
from collections import Counter
import gzip
import hashlib
import json
from pathlib import Path
from zoneinfo import ZoneInfo

import numpy as np
from scipy.stats import binomtest

from models.common import discrete_calibration, discrete_research as D, total_recalibration as totals


ARCHIVE = Path(__file__).resolve().parents[1] / "data/research/score_recalibration_20261204"
PROCEDURE = "cbb.total.integer_translation_crps.v1"
COVERAGE = (0.5, 0.8, 0.9)


def file_hash(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def code_hashes():
    return {p.name: file_hash(p) for p in map(Path, (
        __file__, totals.__file__, discrete_calibration.__file__, D.__file__))}


def archived_inputs():
    source = ARCHIVE / "cbb_replay_inputs.json.gz"
    expected = json.loads((ARCHIVE / "cbb_evidence.json").read_text())["derived_input_sha256"]
    if file_hash(source) != expected:
        raise ValueError("CBB_REPLAY_HASH_MISMATCH")
    return json.loads(gzip.decompress(source.read_bytes())), expected


def verify_parent(row):
    law = {key: row[key] for key in ("support", "masses")}
    if D.digest(law) != row["forecast_sha256"]:
        raise ValueError("CBB_PARENT_PMF_HASH_MISMATCH")
    if (row.get("league"), row.get("product"), row.get("settlement")) != (
        "cbb", "total", "FULL_GAME_INCLUDING_OVERTIME"
    ) or row.get("market_input") is not False:
        raise ValueError("CBB_FULL_GAME_MARKET_BLIND_TOTAL_REQUIRED")


def integer_shift(games):
    """For CRPS a translation changes E|X+s-y| alone. Each game carries equal weight."""
    residuals = np.concatenate([g.observed - g.x for g in games])
    masses = np.concatenate([g.p for g in games])
    order = np.argsort(residuals, kind="stable")
    cumulative = np.cumsum(masses[order])
    # The lower weighted median fixes the tie rule in advance.
    return int(residuals[order[np.searchsorted(cumulative, cumulative[-1] / 2)]])


def freeze(archive, archive_sha):
    rows = archive["total_training"] + archive["total_evaluation"]
    for row in rows:
        verify_parent(row)
    games = sorted((totals.read_game(r) for r in rows), key=lambda g: g.event)
    totals._check_group(games)
    if not totals.enough_history(games):
        raise ValueError("INSUFFICIENT_CBB_HISTORY")
    created = D.writer_clock()
    last_result = max(g.available for g in games)
    if last_result >= D.stamp(created):
        raise ValueError("FUTURE_TRAINING_RESULT")
    model = dict(schema=PROCEDURE, status="FROZEN_RESEARCH_CHALLENGER", scope=games[0].scope._asdict(),
                 created_at_utc=created, latest_training_result_available=last_result.isoformat(),
                 development_archive_sha256=archive_sha, training_sha256=totals._cohort_digest(games),
                 training_status_counts=dict(sorted(Counter(g.final_status for g in games).items())),
                 training_events=[g.event for g in games], training_n=len(games),
                 training_slates_pacific=sorted({g.start.astimezone(ZoneInfo("America/Los_Angeles")).date().isoformat()
                                                for g in games}), code_sha256=code_hashes(),
                 shift_points=integer_shift(games), action_authority=False, market_input=False)
    model["artifact_sha256"] = D.digest(model)
    return model


def predict(model, row):
    """Write a fresh unregistered challenger probability law on an eligible future fixture."""
    sealed = model.copy()
    expected = sealed.pop("artifact_sha256", None)
    if (sealed.get("schema") != PROCEDURE or D.digest(sealed) != expected
            or sealed.get("code_sha256") != code_hashes() or sealed.get("action_authority") is not False
            or sealed.get("market_input") is not False or type(sealed.get("shift_points")) is not int):
        raise ValueError("INVALID_FROZEN_CBB_CHALLENGER")
    verify_parent(row)
    if any(key in row for key in ("observed", "final_status", "result_source_sha256",
                                  "result_available_at", "result_available_at_utc", "raw_final_status")):
        raise ValueError("PREGAME_ROW_REQUIRED")
    if not row.get("forecast_at_utc"):
        raise ValueError("PARENT_WRITER_TIME_REQUIRED")
    forecast = totals.read_forecast(row)
    if forecast.scope._asdict() != model["scope"] or forecast.event in model["training_events"]:
        raise ValueError("INELIGIBLE_CBB_EVENT_OR_SCOPE")
    created = D.writer_clock()
    if not (D.stamp(model["created_at_utc"]) <= forecast.cutoff <= forecast.forecast_at
            <= D.stamp(created) < forecast.start):
        raise ValueError("CURRENT_PREGAME_FORECAST_REQUIRED")
    support = forecast.x + model["shift_points"]
    if support[0] <= 0:
        raise ValueError("UNSUPPORTED_CBB_FULL_GAME_TOTAL")
    out = dict(schema="sports.frozen_cbb_total_translation.v1", procedure=PROCEDURE,
               forecast_cutoff=forecast.cutoff.isoformat(), parent_forecast_at_utc=forecast.forecast_at.isoformat(),
               created_at_utc=created, start_time_utc=forecast.start.isoformat(), event_id=forecast.event,
               scope=model["scope"], parent_forecast_sha256=forecast.forecast_hash, artifact_sha256=expected,
               support=support.tolist(), masses=row["masses"], action_authority=False, market_input=False,
               status="UNREGISTERED_RESEARCH")
    out["distribution_sha256"] = D.digest(out)
    return out


def crps_integer(x, p, y):
    edges = np.unique(np.append(x, y))
    cdf = np.r_[0, np.cumsum(p)]
    left = edges[:-1]
    forecast = cdf[np.searchsorted(x, left, side="right")]
    return float(np.dot(np.diff(edges), (forecast - (y <= left)) ** 2))


def diagnose_law(games, probabilities):
    n = len(games)
    rows = []
    for game, p in zip(games, probabilities, strict=True):
        x, y = game.x, game.observed
        cdf = np.cumsum(p)
        intervals = {}
        for target in COVERAGE:
            a = (1 - target) / 2
            lo, hi = x[np.searchsorted(cdf, [a, 1 - a])]
            intervals[target] = (int(lo), int(hi), float(p[(x >= lo) & (x <= hi)].sum()))
        rows.append((y, crps_integer(x, p, y), float(x @ p - y), float(p[x < y].sum()),
                     min(1., float(p[x <= y].sum())), intervals))

    coverage = []
    for target in COVERAGE:
        low = sum(y < intervals[target][0] for y, *_, intervals in rows)
        high = sum(y > intervals[target][1] for y, *_, intervals in rows)
        hits = n - low - high
        ci = binomtest(hits, n).proportion_ci(method="wilson")
        coverage.append(dict(nominal=target, n=n, hits=hits, below=int(low), above=int(high),
                             observed=hits/n, wilson95_assuming_independent_games=[ci.low, ci.high],
                             mean_forecast_inclusive_mass=np.mean([r[-1][target][2] for r in rows]),
                             mean_width_points=np.mean([r[-1][target][1] - r[-1][target][0] for r in rows])))
    grid = np.linspace(0., 1., 11)
    pit = []
    for q in grid[1:-1]:
        # Fraction of the randomized discrete PIT event falling below each threshold.
        frac = [np.clip((q - lo) / (hi - lo), 0., 1.) if hi > lo else float(lo < q)
                for _, _, _, lo, hi, _ in rows]
        pit.append(dict(uniform_quantile=q, observed_cumulative_fraction=np.mean(frac)))
    return dict(n=n, crps=np.mean([r[1] for r in rows]), mean_minus_actual=np.mean([r[2] for r in rows]),
                central_intervals=coverage, pit_cdf=pit)


def archived_diagnostic(archive, archive_sha):
    previous = json.loads((ARCHIVE / "cbb_total.json").read_text())
    for row in archive["total_evaluation"]:
        verify_parent(row)
    games = sorted((totals.read_game(r) for r in archive["total_evaluation"]), key=lambda g: (g.start, g.event))
    if totals._cohort_digest(games) != previous["evaluation_sha256"]:
        raise ValueError("HELDOUT_ROWS_DO_NOT_MATCH_PRIOR_RECEIPT")
    parents = [g.p for g in games]
    prior_fit = [discrete_calibration.transformed_masses(p, previous["intercept"], previous["log_slope"])
                 for p in parents]
    arms = {key: diagnose_law(games, pmfs) for key, pmfs in (("baseline", parents), ("challenger", prior_fit))}
    for key, report in arms.items():
        old = previous[key]
        if (not np.isclose(report["crps"], old["crps"], rtol=0, atol=1e-10)
                or not np.allclose([p["observed_cumulative_fraction"] for p in report["pit_cdf"]],
                                   np.cumsum(old["pit_decile_fractions"])[:-1], rtol=0, atol=1e-10)):
            raise ValueError("PRIOR_PIT_OR_CRPS_DID_NOT_REPRODUCE")
    return dict(schema="sports.cbb_total_calibration_review.v1", rows_sha256=previous["evaluation_sha256"],
                input_archive_sha256=archive_sha, prior_score_receipt_sha256=file_hash(ARCHIVE / "cbb_total.json"),
                code_sha256=code_hashes(), interpretation="Exposed December 4 diagnostic; one Pacific slate.",
                final_status=previous["evaluation_final_status"], action_authority=False, arms=arms,
                slate_clustered_intervals=None, cluster_interval_status="ONE_SLATE",
                discrete_pit="Uniformly distribute each realized outcome over its PIT tie interval.")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("diagnose").add_argument("--output", type=Path, required=True)
    commands.add_parser("freeze").add_argument("--output", type=Path, required=True)
    future = commands.add_parser("predict")
    for name in ("model", "pregame-row", "output"):
        future.add_argument("--" + name, type=Path, required=True)
    args = parser.parse_args()
    if args.command == "predict":
        result = predict(json.loads(args.model.read_text()), json.loads(args.pregame_row.read_text()))
    else:
        data, archive_sha = archived_inputs()
        result = freeze(data, archive_sha) if args.command == "freeze" else archived_diagnostic(data, archive_sha)
    with args.output.open("x") as handle:
        json.dump(result, handle, indent=2, allow_nan=False)
        handle.write("\n")


if __name__ == "__main__":
    main()
