"""Diagnostic hierarchical margin replay for NFL two-way, full-game markets.

Inputs are archived observations. Digests bind rows to a replay, never attest to
source authenticity. No registry writes, acceptance decisions or betting API.
"""
from dataclasses import asdict, dataclass
from datetime import datetime, timezone
import hashlib
import json
import math
import re
from statistics import NormalDist
from typing import Iterable, Optional

import numpy as np


def _require(ok, message):
    if not ok:
        raise ValueError(message)


def _number(x):
    return type(x) in (int, float) and math.isfinite(x)


def _time(t):
    _require(isinstance(t, datetime) and t.utcoffset() is not None, "timezone required")
    return t.astimezone(timezone.utc)


def _text(s):
    return isinstance(s, str) and s.strip() == s and bool(s)


def _digest(s):
    _require(_text(s) and re.fullmatch("[0-9a-f]{64}", s), "invalid source SHA256")


def _hash(rows):
    body = json.dumps(rows, sort_keys=True, separators=(",", ":"), allow_nan=False,
                      default=lambda t: _time(t).isoformat())
    return hashlib.sha256(body.encode()).hexdigest()


@dataclass(frozen=True)
class Game:
    """Canonical full-game final scores including overtime. settled_at is first known final."""
    event_id: str
    home: str
    away: str
    start: datetime
    settled_at: datetime
    home_score: int
    away_score: int
    source_sha256: str
    neutral: bool
    league: str = "NFL"

    def __post_init__(self):
        _require(self.league == "NFL" and all(map(_text, (self.event_id, self.home, self.away)))
                 and self.home != self.away and type(self.neutral) is bool, "fixture identity")
        _require(_time(self.settled_at) > _time(self.start), "invalid settlement clock")
        _require(all(type(s) is int and s >= 0 for s in (self.home_score, self.away_score)),
                 "need individual integer final scores")
        _digest(self.source_sha256)


@dataclass(frozen=True)
class Benchmark:
    """Both prices in decimal odds, always home then away.

    ML line is zero. ATS uses signed home handicap. Two-way refunds only.
    Incumbent probabilities are unconditional win and push masses.
    """
    event_id: str
    home: str
    away: str
    start: datetime
    issued_at: datetime
    observed_at: datetime
    market: str
    home_spread: float
    home_decimal: float
    away_decimal: float
    incumbent_home_win: float
    incumbent_push: float
    incumbent_id: str
    book: str
    quote_sha256: str
    forecast_sha256: str
    settlement: str
    neutral: bool
    league: str = "NFL"

    def __post_init__(self):
        _require(self.league == "NFL" and type(self.neutral) is bool
                 and self.home != self.away and all(map(
            _text, (self.event_id, self.home, self.away, self.incumbent_id, self.book))),
            "benchmark identity")
        _require(self.settlement == "FULL_GAME_OT_PUSH_REFUND", "unsupported settlement")
        _require(_time(self.observed_at) < _time(self.issued_at) < _time(self.start),
                 "quote must precede pregame issue")
        _require(self.market in ("ML", "ATS") and _number(self.home_spread)
                 and self.home_spread % 0.5 == 0
                 and (self.market != "ML" or self.home_spread == 0), "market/line")
        _require(all(_number(x) and x > 1 for x in (self.home_decimal, self.away_decimal)),
                 "requires both decimal odds")
        w, p = self.incumbent_home_win, self.incumbent_push
        _require(_number(w) and _number(p) and 0 <= p < 1 and 0 <= w <= 1 - p
                 and (self.home_spread % 1 == 0 or p == 0), "incumbent settlement mass")
        _digest(self.quote_sha256)
        _digest(self.forecast_sha256)


@dataclass(frozen=True)
class Settlement:
    home_win: float
    push: float
    away_win: float

    def conditional_home(self):
        mass = self.home_win + self.away_win
        _require(mass > 0 and math.isfinite(mass), "undefined conditional probability")
        return self.home_win / mass


@dataclass(frozen=True)
class Pricing:
    ml: Settlement
    ats: Settlement


def price_margin(mean: float, sd: float, home_spread: float, *,
                 integer_scores: bool = True) -> Pricing:
    """Rounded Gaussian for integer margins. Continuous mode is an analytic check."""
    _require(all(map(_number, (mean, sd, home_spread))) and sd > 0
             and home_spread % 0.5 == 0 and type(integer_scores) is bool, "pricing inputs")
    cdf = NormalDist().cdf

    def at(line):
        # An integer cut has half-unit boundaries on either side of its push bin.
        radius = 0.5 if integer_scores and line % 1 == 0 else 0.0
        win = cdf((mean + line - radius) / sd)
        loss = cdf((-mean - line - radius) / sd)
        return Settlement(win, max(0.0, 1 - win - loss) if radius else 0.0, loss)

    return Pricing(at(0.0), at(home_spread))


@dataclass(frozen=True)
class Score:
    benchmark: Benchmark
    train_count: int
    last_training_settlement: datetime
    input_sha256: str
    settlement_sha256: str
    prediction: Settlement
    outcome: str
    challenger_brier: Optional[float]
    incumbent_brier: Optional[float]
    market_brier: Optional[float]


def _predict(train, target, prior_sd, noise_sd, home_sd):
    # Zero-centred team priors anchor the common shift. A final independent
    # coefficient represents home advantage. X theta = home - visitor + HFA.
    teams = {t: i for i, t in enumerate(sorted({t for g in train for t in (g.home, g.away)}))}
    _require(target.home in teams and target.away in teams, "no settled history for team")

    def design(g):
        x = np.zeros(len(teams) + 1)
        x[teams[g.home]], x[teams[g.away]], x[-1] = 1, -1, int(not g.neutral)
        return x

    X = np.stack([design(g) for g in train])
    y = np.array([g.home_score - g.away_score for g in train], dtype=float)
    x = design(target)
    precision = np.diag([prior_sd ** -2] * len(teams) + [home_sd ** -2])
    precision += X.T @ X / noise_sd**2
    posterior, cov_x = np.linalg.solve(
        precision, np.column_stack((X.T @ y / noise_sd**2, x))
    ).T
    # x' Cov(theta) x retains all fitted team and home-effect covariances.
    return float(x @ posterior), math.sqrt(noise_sd**2 + float(x @ cov_x))


def walk_forward(history: Iterable[Game], evaluation: Iterable[Game],
                 benchmarks: Iterable[Benchmark], *, prior_sd: float,
                 noise_sd: float, home_sd: float) -> tuple:
    """Evaluate one frozen two-product cohort with externally fixed hyperparameters.

    History expands strictly by settlement clock. No evaluation label can
    enter any fit. A missing product blocks this paired analysis. Ties/pushes
    are retained with no binary score for any comparator.
    """
    scales = (prior_sd, noise_sd, home_sd)
    _require(all(_number(s) and s > 0 for s in scales), "positive predeclared scales required")
    history, evaluation, benchmarks = tuple(history), tuple(evaluation), tuple(benchmarks)
    games = history + evaluation
    _require(history and evaluation and all(type(g) is Game for g in games),
             "disjoint game-level training and evaluation records required")
    _require(len({g.event_id for g in games}) == len(games) == len({
        (_time(g.start), frozenset((g.home, g.away))) for g in games
    }), "duplicate fixture or train/test overlap")
    holdout = {g.event_id: g for g in evaluation}
    _require(all(type(b) is Benchmark for b in benchmarks), "invalid benchmark")
    required = {(key, market) for key in holdout for market in ("ML", "ATS")}
    _require(len(benchmarks) == len(required) and
             {(b.event_id, b.market) for b in benchmarks} == required,
             "one ML and one ATS benchmark required per held-out event")
    _require(len({(b.event_id, _time(b.issued_at)) for b in benchmarks}) == len(holdout),
             "paired products must share one forecast cutoff")
    ordered = sorted(history, key=lambda g: (_time(g.settled_at), g.event_id))
    scores = []
    for b in sorted(benchmarks, key=lambda r: (_time(r.issued_at), r.event_id, r.market)):
        g = holdout[b.event_id]
        _require((g.home, g.away, _time(g.start), g.neutral) ==
                 (b.home, b.away, _time(b.start), b.neutral),
                 "event contract mismatch")
        train = [r for r in ordered if _time(r.settled_at) < _time(b.issued_at)]
        _require(train, "no prior settled games")
        mean, sd = _predict(train, b, *scales)
        prices = price_margin(mean, sd, b.home_spread)
        pred = prices.ml if b.market == "ML" else prices.ats
        digest = _hash(["NFL-rounded-normal-v1", scales, [asdict(r) for r in train],
                        asdict(b), g.neutral])
        adjusted = g.home_score - g.away_score + b.home_spread
        outcome = "HOME" if adjusted > 0 else "AWAY" if adjusted < 0 else "REFUND"
        implied = 1 / b.home_decimal
        probabilities = (pred.conditional_home(), b.incumbent_home_win / (1 - b.incumbent_push),
                         implied / (implied + 1 / b.away_decimal))
        losses = [None if adjusted == 0 else (p - int(adjusted > 0))**2 for p in probabilities]
        scores.append(Score(b, len(train), train[-1].settled_at, digest,
                            _hash(asdict(g)), pred, outcome, *losses))
    return tuple(scores)
