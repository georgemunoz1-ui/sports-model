"""Retrospective scoring on unchanged integer support. No ledger side effects."""
import math
import numpy as np

from research.council_lab.p0_matchup import ARMS, require


def valid_board(quote):
    if quote["status"] != "OK" or quote["orientation"] != "OK":
        return False
    h, a, s, r = [float(quote[k]) for k in
                  ("home_ml", "away_ml", "home_spread", "away_spread")]
    return (all(map(math.isfinite, (h, a, s, r))) and abs(h) >= 100 and abs(a) >= 100
            and s == -r and 2*s == round(2*s)
            and ((h == a and s == 0) or (h-a)*s > 0))


def distribution(g):
    h, a = (np.asarray(g[k]) for k in ("home", "away"))
    p = np.array([g["weights"][arm] for arm in ARMS])
    require(h.shape == a.shape == (p.shape[1],) and (p >= 0).all() and
            (np.abs(p.sum(axis=1) - 1) < 1e-9).all(), "mass")
    return h - a, h + a, p


def ladder(support, p, result):
    """Discrete CRPS via E|X-y| minus half E|X-X'|, including both tails."""
    order = np.argsort(support)
    v, w = support[order], p[:, order]
    return w @ np.abs(v-result) - (w * (2*w.cumsum(axis=1)-w-1)) @ v


def contract(dist, final, market, line):
    require(market in ("ML", "ATS", "OU"), "market")
    require((line is None if market == "ML" else
             type(line) in (float, int) and math.isfinite(line)
             and 2*line == round(2*line) and (market != "OU" or line > 0)), "line")
    m, t, mass = dist
    x, y = final
    v = t - line if market == "OU" else m + (line or 0)
    value = x + y - line if market == "OU" else x - y + (line or 0)
    win = mass[:, v > 0].sum(axis=1)
    loss = mass[:, v < 0].sum(axis=1)
    require(((win + loss) > 0).all(), "no decisive mass")
    return (None if value == 0 else int(value > 0),
            win / (win + loss), mass[:, v == 0].sum(axis=1))


def losses(y, p):
    require(np.isin(y, (0, 1)).all() and ((p >= 0) & (p <= 1)).all(), "probability")
    return ((p - y)**2, -np.log(np.maximum(np.where(y, p, 1-p), 1e-6)),
            np.where(p == .5, .5, (p > .5) == y))


def intervals(brier, ll, weeks):
    blocks, idx = np.unique(weeks, return_inverse=True)
    require(len(blocks) >= 2, "insufficient weeks")
    matrix = (np.arange(len(blocks))[:, None] == idx.ravel()).astype(float)
    rng = np.random.default_rng(20261226)
    draws = rng.multinomial(len(blocks), np.full(len(blocks), 1/len(blocks)), 10000)
    bs = draws @ (matrix @ brier)
    diff = draws @ (matrix @ (ll - ll[:, :1])) / (draws @ matrix.sum(axis=1))[:, None]
    return (np.quantile(100*(1 - bs/bs[:, :1]), [.025, .975], axis=0),
            np.quantile(diff, .95, axis=0))
