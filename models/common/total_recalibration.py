"""League-specific total CDF calibration and a median-preserving CBB margin-width challenger."""
from collections import Counter
from dataclasses import dataclass
from datetime import datetime, timedelta
import hashlib
from typing import NamedTuple
from pathlib import Path

import numpy as np
import scipy
from scipy.optimize import minimize
from scipy.special import expit, logit

from models.common import discrete_research as D
from models.common import discrete_calibration as C


class Scope(NamedTuple):
    league: str
    model_id: str
    settlement: str
    product: str
    cohort: str
    format: str


@dataclass
class Forecast:
    scope: Scope
    event: str
    cutoff: datetime
    start: datetime
    forecast_at: datetime
    x: np.ndarray
    p: np.ndarray
    forecast_hash: str


@dataclass
class Game(Forecast):
    available: datetime
    observed: int
    result_hash: str
    final_status: str


def read_forecast(row):
    """Validate an exact, pregame score law independently of its eventual outcome."""
    if row.get("timing", "PRE_START") not in {"PRE_START", "PREGAME"}:
        raise ValueError("timing sensitivity excluded")
    dist = row.get("distribution", {})
    replay = dist.get("schema") == D.SCHEMA
    cohort = row.get("cohort", "ARCHIVED_FIXED_PARENT" if replay else None)
    if not isinstance(cohort, str) or not cohort or any(label in cohort.upper() for label in
            ("OUTSIDE_SCOPE", "TIMING_SENSITIVITY", "PROVISIONAL", "COMMUNITY_REPORTED")):
        raise ValueError("eligible named cohort required")
    if replay:
        x, p = D.validate(dist)
        prov = dist["provenance"]
        if prov.get("market_input") is not False or row.get("market_input", False) is not False:
            raise ValueError("market-blind forecast required")
        row = {**row, **{k: dist[k] for k in ("league", "settlement", "model_id", "product")},
               "event_id": prov["event_id"], "forecast_cutoff": prov["cutoff"],
               "forecast_sha256": dist["distribution_sha256"]}
        source_format = "DISCRETE_RESEARCH_REPLAY"
    else:
        if dist:
            law = {k: dist[k] for k in ("support", "masses")}
            if D.digest(law) != dist.get("distribution_sha256"):
                raise ValueError("native PMF hash mismatch")
            for k in ("league", "settlement", "model_id", "product"):
                if k in row and row[k] != dist[k]:
                    raise ValueError("native PMF scope mismatch")
            row = {**row, **dist}
        x, p = D.vector(row["support"]), D.vector(row["masses"])
        if row.get("market_input") is not False:
            raise ValueError("native forecast requires explicit market_input=false")
        source_format = "NATIVE_SCORE_LAW" if dist else "SUPPLIED_SCORE_LAW"
    product = row.get("product", "total")
    if product != "total" and not (product == "margin" and row["league"] == "cbb"):
        raise ValueError("only totals and signed CBB home margins are supported")
    if len(x) != len(p) or np.any(np.diff(x) <= 0) or np.any(x != x.astype(int)):
        raise ValueError("invalid integer support")
    if np.any(p <= 0) or not np.isclose(np.sum(p), 1., rtol=0, atol=1e-9):
        raise ValueError("invalid PMF masses")
    scope = Scope(*(D.identity(row[k], k) for k in ("league", "model_id", "settlement")), product, cohort, source_format)
    cutoff, start = D.stamp(row["forecast_cutoff"]), D.stamp(row["start_time_utc"])
    forecast_at = D.stamp(row.get("forecast_at_utc", row["forecast_cutoff"]))
    if not cutoff <= forecast_at < start:
        raise ValueError("invalid pregame forecast chronology")
    if product == "total" and np.any(x < 0):
        raise ValueError("negative total support")
    if product == "margin" and scope.settlement not in {"FULL_GAME_OT", "FULL_GAME_INCLUDING_OVERTIME"}:
        raise ValueError("CBB home margin requires full game including overtime")
    if product == "margin" and np.any(x == 0):
        raise ValueError("full game CBB margin cannot tie")
    return Forecast(scope, D.identity(row["event_id"], "event_id"), cutoff, start, forecast_at, x.astype(int),
                    p / p.sum(), D.source_hash(row["forecast_sha256"]))


def read_game(row):
    forecast = read_forecast(row)
    replay = forecast.scope.format == "DISCRETE_RESEARCH_REPLAY"
    status = row.get("final_status", "legacy_archive" if replay else None)
    raw_status = row.get("raw_final_status", status)
    accepted_statuses = {"official": {"official", "FINAL_RECONCILED"},
                         "diagnostic": {"STATUS_FINAL", "FINAL_PUBLIC_DIAGNOSTIC"},
                         "FINAL_PUBLIC_DIAGNOSTIC": {"FINAL_PUBLIC_DIAGNOSTIC"}}
    if replay:
        accepted_statuses["legacy_archive"] = {"legacy_archive"}
    if raw_status not in accepted_statuses.get(status, set()):
        raise ValueError("unsupported or unavailable final status")
    available = D.stamp(row["result_available_at"])
    if forecast.start >= available:
        raise ValueError("result time must be after event start")
    observed = D.finite(row["observed"])
    product = forecast.scope.product
    if not observed.is_integer() or (product == "total" and observed < 0) or (product == "margin" and observed == 0):
        raise ValueError("invalid final outcome")
    return Game(**vars(forecast), available=available, observed=int(observed),
                result_hash=D.source_hash(row["result_source_sha256"]), final_status=raw_status)


def _check_group(games):
    if not games or len({g.scope for g in games}) != 1:
        raise ValueError("one nonempty league, settlement and parent model required")
    if len({g.event for g in games}) != len(games):
        raise ValueError("duplicate event in cohort")


def enough_history(games):
    return len(games) >= 30 and max(g.start for g in games) - min(g.start for g in games) >= timedelta(days=7)


def fit(games):
    """Minimize integrated squared CDF error (CRPS), including off-support outcomes."""
    _check_group(games)
    if not enough_history(games):
        raise ValueError("need 30 earlier games spanning at least seven days")
    logits, widths, targets = [], [], []
    for game in games:
        spans = np.diff(game.x)
        # On [x_i, x_i+1) the fraction above y determines the outcome CDF's mean.
        # Contributions below/above the support are constant in the parameters.
        logits.append(logit(np.clip(np.cumsum(game.p)[:-1], 1e-15, 1 - 1e-15)))
        widths.append(spans)
        targets.append(np.clip(game.x[1:] - game.observed, 0, spans) / spans)
    z, w, target = map(np.concatenate, (logits, widths, targets))
    if not len(z):
        raise ValueError("no adjustable probability mass")

    def objective(parameters):
        shift, log_scale = parameters
        v = np.exp(log_scale) * z
        cdf = expit(shift + v)
        errors = cdf - target
        gradient = 2 * w * errors * cdf * (1 - cdf)
        return np.sum(w * errors ** 2) / len(games), np.array([np.sum(gradient), np.sum(gradient * v)]) / len(games)

    shift_bounds = (0., 0.) if games[0].scope.product == "margin" else (-3., 3.)
    result = minimize(objective, [0., 0.], method="L-BFGS-B", jac=True, bounds=[shift_bounds, (-2, 2)])
    if not result.success or not np.isfinite(result.x).all():
        raise ValueError("CDF optimization failed")
    return tuple(float(v) for v in result.x)


def _scores(game, p):
    x, y = game.x, game.observed
    cdf = np.cumsum(p)
    cdf[-1] = 1.
    lo, hi = x[np.searchsorted(cdf, [.05, .95])]
    # Fractional histogram of a randomized discrete PIT, integrated over the tie
    # interval exactly. This handles discrete NHL scores without Monte Carlo noise.
    left = float(p[x < y].sum())
    right = min(1., left + float(p[x == y].sum()))
    bins = np.linspace(0, 1, 11)
    if right > left:
        pit = np.maximum(0, np.minimum(right, bins[1:]) - np.maximum(left, bins[:-1])) / (right - left)
    else:
        pit = np.zeros(10)
        pit[min(np.searchsorted(bins, left, side="right") - 1, 9)] = 1.
    crps = np.dot(p, np.abs(x - y)) - np.dot(p, x * (cdf - p) - (np.cumsum(x * p) - x * p))
    residual = (x @ p) - y
    return np.r_[crps, residual, abs(residual), lo <= y <= hi, hi - lo, pit]


def _summary(metrics):
    m = np.mean(metrics, axis=0)
    return {"games": len(metrics), "crps": float(m[0]), "mean_minus_actual": float(m[1]),
            "mae": float(m[2]), "coverage90": float(m[3]), "mean_width90": float(m[4]),
            "pit_decile_fractions": m[5:].tolist(), "pit_total_variation_from_uniform": float(np.abs(m[5:] - .1).sum() / 2)}


def _cohort_digest(games):
    return D.digest(sorted((g.scope, g.final_status, g.event, g.forecast_hash, g.result_hash, g.observed, g.cutoff.isoformat(),
                            g.forecast_at.isoformat(), g.start.isoformat(), g.available.isoformat(), D.digest([g.x.tolist(), g.p.tolist()]))
                           for g in games))


def evaluate(training, evaluation):
    """Publish paired later-slate scores. Never qualify or select a model from this run."""
    _check_group(evaluation)
    if len({g.final_status for g in evaluation}) != 1:
        raise ValueError("final evidence classes cannot share a scoring denominator")
    evaluation = sorted(evaluation, key=lambda g: (g.start, g.event))
    training = sorted(training, key=lambda g: (g.start, g.event))
    baseline = np.array([_scores(g, g.p) for g in evaluation])
    scope = evaluation[0].scope
    report = {"schema": "sports.score_cdf_challenger.v1", "league": scope.league, "model_id": scope.model_id,
              "evaluation_final_status": evaluation[0].final_status,
              "product": scope.product, "cohort": scope.cohort, "source_format": scope.format,
              "settlement": scope.settlement, "baseline": _summary(baseline), "training_games": len(training),
              "evaluation_sha256": _cohort_digest(evaluation), "earliest_test_cutoff": min(g.cutoff for g in evaluation).isoformat(),
              "code_sha256": hashlib.sha256(Path(__file__).read_bytes()).hexdigest(),
              "status": "DIAGNOSTIC", "action_authority": False, "challenger": None}
    if not training:
        return {**report, "fit_status": "INSUFFICIENT_EARLIER_HISTORY"}
    _check_group(training)
    if training[0].scope != scope:
        raise ValueError("training and evaluation require the same cohort, model, product, settlement and PMF format")
    if {g.event for g in training}.intersection(g.event for g in evaluation):
        raise ValueError("training and evaluation share an event")
    report["training_final_status_counts"] = dict(sorted(Counter(g.final_status for g in training).items()))
    if max(g.available for g in training) >= min(g.cutoff for g in evaluation):
        raise ValueError("training result unavailable before first holdout forecast")
    report.update(training_sha256=_cohort_digest(training),
                  last_training_result_available=max(g.available for g in training).isoformat())
    if not enough_history(training):
        return {**report, "fit_status": "INSUFFICIENT_EARLIER_HISTORY"}
    shift, log_scale = fit(training)
    calibrated = np.array([_scores(g, C.transformed_masses(g.p, shift, log_scale)) for g in evaluation])
    report.update(fit_status="EVALUATED_ON_LATER_GAMES", intercept=shift, log_slope=log_scale,
                  challenger=_summary(calibrated), crps_delta=float(np.mean(calibrated[:, 0] - baseline[:, 0])))
    week_blocks = {}
    for game, diff in zip(evaluation, calibrated[:, 0] - baseline[:, 0]):
        week_blocks.setdefault(game.start.strftime("%G-%V"), []).append(float(diff))
    report["holdout_weeks"] = len(week_blocks)
    report["crps_delta_week_bootstrap_95"] = None
    if len(week_blocks) >= 2:
        blocks = list(week_blocks.values())
        picks = np.random.default_rng(20261204).integers(len(blocks), size=(2000, len(blocks)))
        deltas = np.array([np.sum(b) for b in blocks])[picks].sum(axis=1) / np.array([len(b) for b in blocks])[picks].sum(axis=1)
        report["crps_delta_week_bootstrap_95"] = np.quantile(deltas, [.025, .975]).tolist()
    return report


def build_card_calibrator(report, training):
    """Export only a fitted challenger in the card reader's existing CDF contract."""
    if report["fit_status"] != "EVALUATED_ON_LATER_GAMES" or _cohort_digest(training) != report["training_sha256"]:
        raise ValueError("a fitted, source-matched training cohort is required")
    if report["code_sha256"] != hashlib.sha256(Path(__file__).read_bytes()).hexdigest():
        raise ValueError("calibration fitter code changed")
    model = {"schema": "sports.discrete_cdf_calibration.research.v1", "league": report["league"],
             "product": report["product"], "settlement": report["settlement"], "reference_model_id": report["model_id"],
             "fit_as_of_utc": report["earliest_test_cutoff"], "created_at_utc": D.writer_clock(),
             "intercept": report["intercept"], "log_slope": report["log_slope"],
             "code_sha256": hashlib.sha256(Path(C.__file__).read_bytes()).hexdigest(),
             "fitter_code_sha256": report["code_sha256"], "training_sha256": report["training_sha256"],
             "training_event_ids": sorted(g.event for g in training), "training_n": len(training),
             "objective": "EXACT_DISCRETE_CRPS", "optimizer_bounds": [[0, 0] if report["product"] == "margin" else [-3, 3], [-2, 2]],
             "cohort": report["cohort"], "source_format": report["source_format"],
             "numpy_version": np.__version__, "scipy_version": scipy.__version__,
             "status": "FITTED_RESEARCH_NOT_VALIDATED", "action_authority": False}
    model["model_id"] = report["model_id"] + "." + report["product"] + ".cdf_crps." + D.digest(model)[:16]
    model["artifact_sha256"] = D.digest(model)
    return model


def apply_forecast(row, model):
    """Issue a separate research PMF from a frozen parent law, without requiring an outcome."""
    forecast = read_forecast(row)
    material = dict(model)
    expected = material.pop("artifact_sha256", None)
    if model.get("schema") != "sports.discrete_cdf_calibration.research.v1" or D.digest(material) != expected:
        raise ValueError("calibrator hash mismatch")
    if (model.get("fitter_code_sha256") != hashlib.sha256(Path(__file__).read_bytes()).hexdigest()
            or model.get("code_sha256") != hashlib.sha256(Path(C.__file__).read_bytes()).hexdigest()
            or model.get("action_authority") is not False):
        raise ValueError("unverified calibration artifact")
    scope = forecast.scope
    if (scope.league, scope.model_id, scope.settlement, scope.product, scope.cohort, scope.format) != (
            model["league"], model["reference_model_id"], model["settlement"], model["product"],
            model["cohort"], model["source_format"]):
        raise ValueError("forecast and fitted calibration scope mismatch")
    if (forecast.event in model["training_event_ids"] or D.stamp(model["fit_as_of_utc"]) > forecast.cutoff):
        raise ValueError("calibration chronology or event reuse")
    masses = C.transformed_masses(forecast.p, model["intercept"], model["log_slope"])
    keep = masses > 0
    output = {"league": scope.league, "product": scope.product, "settlement": scope.settlement,
              "event_id": forecast.event, "forecast_cutoff": forecast.cutoff.isoformat(), "cohort": scope.cohort,
              "support": forecast.x[keep].tolist(), "masses": masses[keep].tolist(),
              "model_id": model["model_id"], "parent_forecast_sha256": forecast.forecast_hash,
              "calibration_artifact_sha256": expected, "action_authority": False,
              "calibrator_existed_at_forecast_cutoff": D.stamp(model["created_at_utc"]) <= forecast.cutoff,
              "status": "DIAGNOSTIC", "prospective_grade_eligible": False}
    output["distribution_sha256"] = D.digest(output)
    return output
