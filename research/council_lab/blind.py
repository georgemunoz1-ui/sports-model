"""Market-blind, conditional non-push calibration for shadow research.

One state per league, market, model version and consistent side orientation.
The caller supplies prior resolved events in chronological order and must
freeze the entire current slate before observing its outcomes. Event IDs
detect duplicates, but cannot establish point-in-time eligibility.
"""
from functools import lru_cache
from math import exp, fsum, isfinite, log, log1p
from numbers import Real

MODEL_ID = "council.blind.switch.v1"
# Prior mass, logit slope, intercept, probability of a fair-coin outcome.
_MAPS = (
    (.560, 1., 0., 0.),     # unchanged
    (.100, .55, 0., 0.),    # too confident
    (.075, 1.5, 0., 0.),    # too cautious
    (.045, 0., 0., 0.),     # no signal
    (.045, 1., 0., .20),    # unpredictable upsets
    (.065, .9, .45, 0.),    # orientation bias
    (.065, .9, -.45, 0.),
    (.045, 1.6, 0., .16),   # sharp near center, noisy in tails
)
_PRIOR = tuple(row[0] for row in _MAPS)
_HAZARD, _POWER, _EPS = 1 / 48, .7, 1e-6


@lru_cache(maxsize=8192)
def _maps(p):
    z = log(p) - log1p(-p)
    return tuple(noise / 2 + (1 - noise) / (1 + exp(-a*z - b))
                 for _, a, b, noise in _MAPS)


class Switch:
    """Fixed-share mixture. Repeated predict calls do not change the state."""

    def __init__(self):
        self._seen = set()
        self._weights = _PRIOR

    def _input(self, row):
        key, p = row["event_id"], row["p"]
        if key is None or not str(key).strip() or str(key) in self._seen:
            raise ValueError("Missing or reused event_id")
        if isinstance(p, bool) or not isinstance(p, Real) or not isfinite(p) or not 0 <= p <= 1:
            raise ValueError("Expected a finite probability in [0,1]")
        return str(key), min(1 - _EPS, max(_EPS, float(p)))

    def predict(self, current):
        _, p = self._input(current)
        if not self._seen:
            return p
        return fsum(w*q for w, q in zip(self._weights, _maps(p)))

    def observe(self, row):
        key, p = self._input(row)
        y = row["y"]
        if y not in (0, 1):
            raise ValueError("Exclude pushes and unresolved events")
        # Fractional likelihood update, then share mass for a regime change.
        scores = [w * (q if y else 1 - q)**_POWER
                  for w, q in zip(self._weights, _maps(p))]
        total = fsum(scores)
        self._weights = tuple((1 - _HAZARD)*s/total + _HAZARD*prior
                              for s, prior in zip(scores, _PRIOR))
        self._seen.add(key)


def predict(history, current):
    """Return the specified side's win probability conditional on no push."""
    state = Switch()
    for row in history:
        state.observe(row)
    return state.predict(current)
