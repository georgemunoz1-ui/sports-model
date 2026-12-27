"""Shadow-only matchup experiment. Inputs are fixture identities and lagged finals.

No registration, pricing, staking or integration with the forecasting path.
The twelve-hour start embargo in the historical runner is an availability proxy.
"""
from collections import Counter
from dataclasses import dataclass
from datetime import datetime, timedelta
import math

import numpy as np

from research.shadow_council.lab_bridge import law

METHOD = "council.shadow.matchup_pace.v1"
SOURCE = {
    "NBA": ("possessions", "nba_stats_possessions"),
    "NHL": ("shots_on_goal", "nhl_linescore"),
    "FBS": ("offensive_plays", "espn_cfb_team_box"),
    "NFL": ("offensive_plays", "espn_nfl_team_box"),
}
CUP = "401909456"
ARMS = ("Lab", "mean", "pace", "variance", "pace_variance",
        "mean_pace", "mean_variance", "combined")


def require(ok, reason):
    if not ok:
        raise ValueError(reason)


@dataclass(frozen=True)
class Fixture:
    league: str
    event: str
    home: str
    away: str
    neutral: bool
    start: datetime
    week: int = 0

    def __post_init__(self):
        require(self.league in SOURCE and self.home != self.away, "identity")
        require(all(type(x) is str and x and x == x.strip() for x in
                    (self.home, self.away, self.event)), "ID")
        require(type(self.neutral) is bool and self.start.utcoffset() is not None,
                "venue or timezone")
        require(type(self.week) is int and (self.week > 0 if self.league in
                ("NFL", "FBS") else self.week == 0), "week")


@dataclass(frozen=True)
class Final:
    fixture: Fixture
    x: int
    y: int
    home_count: int
    away_count: int
    kind: str
    provider: str

    def __post_init__(self):
        require(type(self.fixture) is Fixture, "fixture")
        require((self.kind, self.provider) == SOURCE[self.fixture.league], "activity source")
        require(all(type(x) is int and x >= 0 for x in (self.x, self.y)), "score")
        require(self.x != self.y or self.fixture.league == "NFL", "unsupported tie")
        require(all(type(x) is int and 0 < x < 200 for x in
                    (self.home_count, self.away_count)), "activity")


def _ridge(x, y, penalty, test, loo=False):
    normal = x.T @ x + np.diag(penalty)
    coef = np.linalg.solve(normal, x.T @ y)
    estimate = float(test @ coef)
    if not loo:
        return estimate
    # Exact leave-one-out errors for fixed-penalty ridge on the past block.
    leverage = (x * np.linalg.solve(normal, x.T).T).sum(axis=1)
    require(np.max(leverage) < 1 - 1e-10, "influence")
    return estimate, (y - x @ coef) / (1 - leverage)


def _fit(rows, f):
    teams = sorted({t for r in rows for t in (r.fixture.home, r.fixture.away)})
    n, k = len(rows), len(teams)
    pos = {t: i for i, t in enumerate(teams)}
    home, away = np.zeros((2, n, k))
    for i, r in enumerate(rows):
        home[i, pos[r.fixture.home]] = away[i, pos[r.fixture.away]] = 1
    h, a = pos[f.home], pos[f.away]
    basis = np.eye(k)
    m = np.array([r.x - r.y for r in rows], float)
    t = np.array([r.x + r.y for r in rows], float)
    activity = np.array([(r.home_count + r.away_count) / 2 for r in rows])
    venue = np.array([float(not r.fixture.neutral) for r in rows])
    # Differential adjusts each team's net rating for its opponents and venue.
    margin = _ridge(np.c_[home - away, venue], m, [4] * k + [1],
                    np.r_[basis[h] - basis[a], float(not f.neutral)])
    # Sum design measures the two teams' contributions to combined scoring.
    pair = np.c_[home + away, np.ones(n)]
    target = np.r_[basis[h] + basis[a], 1.]
    base_penalty = [12] * k + [0]
    total, errors = _ridge(pair, t, base_penalty, target, loo=True)
    pace = _ridge(pair, activity, [6] * k + [0], target)
    center, scale = activity.mean(), activity.std()
    require(scale > 0 and pace > 0, "pace variation")
    paced = _ridge(np.c_[pair, (activity - center) / scale], t, base_penalty + [10],
                   np.r_[target, (pace - center) / scale])
    # Normalize squared errors to a common exposure before partial pooling.
    squares = errors ** 2 * center / activity
    pooled = squares.mean()
    local = []
    for j in (h, a):
        mask = pair[:, j] == 1
        local.append((16 * pooled + squares[mask].sum()) / (16 + mask.sum()))
    variance = float(np.mean(local) * pace / center)
    require(variance > 0 and np.isfinite([margin, total, paced, variance]).all(), "fit")
    return dict(net=margin, points=total, pace=pace, league_pace=float(center),
                pace_delta=paced - total, pooled_variance=float(pooled),
                predicted_variance=variance)


def _tilt(base, features, target):
    """KL projection with soft moment constraints to handle sparse score pairs."""
    lam = np.zeros(3)
    log_p = np.log(base)

    def evaluate(b):
        values = log_p + features @ b
        peak = values.max()
        weights = np.exp(values - peak)
        objective = peak + math.log(weights.sum()) + .075 * (b @ b) - target @ b
        return objective, weights / weights.sum()

    for _ in range(45):
        value, p = evaluate(lam)
        means = p @ features
        grad = means - target + .15 * lam
        if np.max(np.abs(grad)) < 1e-7:
            require((p > 0).all() and np.isfinite(p).all(), "support")
            return p
        centered = features - means
        hessian = (centered.T * p) @ centered + .15 * np.eye(3)
        step = np.linalg.solve(hessian, grad)
        for half in range(32):
            proposal = lam - step * (0.5 ** half)
            if evaluate(proposal)[0] <= value - 1e-4 * (0.5 ** half) * (grad @ step):
                lam = proposal
                break
        else:
            raise ValueError("line search")
    raise ValueError("tilt convergence")


def reweight(pairs, fit):
    x, y, p = np.asarray(pairs, dtype=float).T
    require((p > 0).all() and abs(p.sum() - 1) < 1e-9, "baseline mass")
    m, t = x - y, x + y
    mm, mt = p @ m, p @ t
    sm, st = np.sqrt([p @ (m - mm)**2, p @ (t - mt)**2])
    require(min(sm, st) > 0, "degenerate baseline")
    zm, zt = (m - mm) / sm, (t - mt) / st
    features = np.c_[zm, zt, (zt**2 - 1) / math.sqrt(2)]
    ratio = float(np.clip(fit["predicted_variance"] / st**2, .65, 1.5))
    result = {"Lab": p}
    for arm in ARMS[1:]:
        mean, pace, var = (arm == "combined" or k in arm.split("_")
                           for k in ("mean", "pace", "variance"))
        dm = (fit["net"] - mm) / sm if mean else 0.
        dt = ((fit["points"] - mt if mean else 0.) +
              (fit["pace_delta"] if pace else 0.)) / st
        ds = ((ratio if var else 1.) - 1 + dt**2) / math.sqrt(2)
        result[arm] = _tilt(p, features, np.array([dm, dt, ds]))
    return dict(home=x.astype(int).tolist(), away=y.astype(int).tolist(),
                weights={key: val.tolist() for key, val in result.items()},
                fit={**fit, "variance_ratio_target": ratio})


def predict(f, prior, cutoff):
    """Predict a single retrospective fixture. The caller sets its block cutoff."""
    require(type(f) is Fixture and f.event != CUP and cutoff.utcoffset() is not None
            and cutoff <= f.start, "target")
    rows = sorted(prior, key=lambda r: r.fixture.event)
    ids = set()
    for row in rows:
        require(type(row) is Final, "closed history schema")
        g = row.fixture
        require(g.league == f.league and g.event not in ids and g.event not in (CUP, f.event), "history ID")
        require(g.start + timedelta(hours=12) < cutoff and
                (not f.week or g.week < f.week), "history embargo")
        ids.add(g.event)
    counts = Counter(t for r in rows for t in (r.fixture.home, r.fixture.away))
    require(len(rows) >= 24 and min(counts[f.home], counts[f.away]) >= 3, "warmup")
    history = {r.fixture.event: [r.fixture.home, r.fixture.away, r.x, r.y,
                                r.fixture.neutral, r.fixture.start.isoformat()] for r in rows}
    proxy = max(r.fixture.start for r in rows) + timedelta(hours=12)
    pairs, _ = law(history, dict(league=f.league, hid=f.home, aid=f.away, neutral=f.neutral),
                   proxy.isoformat(), cutoff.isoformat())
    return reweight(pairs, _fit(rows, f))
