"""Isolated NBA candidate. Exact arithmetic on supplied support, no fitting or draws."""
from collections import Counter
from dataclasses import dataclass
from datetime import date, datetime, timezone
from fractions import Fraction as Q
from numbers import Integral
from typing import NamedTuple
from zoneinfo import ZoneInfo

PT = ZoneInfo("America/Los_Angeles")
WINDOWS = (5, 10, 15)


def _check(condition, reason):
    if not condition:
        raise ValueError(reason)


def _instant(s):
    dt = datetime.fromisoformat(s)
    _check(dt.utcoffset() is not None, "ambiguous timestamp")
    return dt.astimezone(timezone.utc)


@dataclass(frozen=True)
class TeamHistory:
    """Inputs from an independently verified regular-season team schedule adapter.

    finals contains all authenticated completed games observed in this capture.
    Both sequences use (start_with_offset, event_id) in the original team context.
    retained is the actual ordered input to the original support builder.
    """
    team_id: str
    captured: str
    finals: tuple[tuple[str, str], ...]
    retained: tuple[tuple[str, str], ...]


def history_changes(histories, *, home, away, slate, tip, cutoff):
    """Report differences for both teams, including windows shorter than the limit."""
    start, stop, day = _instant(tip), _instant(cutoff), date.fromisoformat(slate)
    _check(start.astimezone(PT).date() == day and stop < start, "slate or cutoff")
    home_history, away_history = histories
    _check(home and away and home != away and
           (home_history.team_id, away_history.team_id) == (home, away), "team binding")
    changes = {}
    for hist in (home_history, away_history):
        captured = _instant(hist.captured)
        _check(captured <= stop, "late capture")

        def normalize(rows):
            parsed = [(_instant(at), key) for at, key in rows]
            _check(all(isinstance(key, str) and key.strip() and at < captured
                       for at, key in parsed), "invalid identity or future final")
            _check(len({key for _, key in parsed}) == len(parsed), "duplicate event")
            return parsed

        current = sorted(row for row in normalize(hist.finals)
                         if row[0].astimezone(PT).date() < day)
        retained = normalize(hist.retained)
        _check(len(current) >= 5 and 5 <= len(retained) <= 15,
               "insufficient or malformed history")
        changed = tuple(n for n in WINDOWS if current[-n:] != retained[-n:])
        if changed:
            changes[hist.team_id] = changed
    return changes


class Split(NamedTuple):
    less: Q
    equal: Q
    greater: Q


def _integer(x):
    _check(isinstance(x, Integral) and not isinstance(x, bool), "integer required")
    return int(x)


def _ratio(x):
    _check(type(x) is Q and 0 < x < 1, "explicit Fraction strictly between 0 and 1")
    return x


def _left(x, q):
    """Sum of q**abs(i) over all integer i <= x, before normalization."""
    return q**(-x) / (1-q) if x < 0 else (1+q-q**(x+1)) / (1-q)


@dataclass(frozen=True)
class _Kernel:
    margin: int
    low: int
    r: Q
    s: Q

    @property
    def zm(self):
        # Remove the tie atom from the two-sided geometric series.
        return (1+self.r)/(1-self.r) - self.r**abs(self.margin)

    @property
    def zl(self):
        # Remove the whole negative tail from the lower score.
        return (1+self.s-self.s**(self.low+1))/(1-self.s)

    def pair(self, m, low):
        return (self.r**abs(m-self.margin) * self.s**abs(low-self.low)
                / (self.zm*self.zl))

    def margin_cdf(self, x):
        before = _left(x-self.margin, self.r)
        return (before - (self.r**abs(self.margin) if x >= 0 else 0)) / self.zm

    def total_cdf(self, x):
        # For a given lower score k, total <= x iff |M| <= x-2k.
        # A nonzero margin requires at least one point beyond 2k.
        mass = Q()
        for k in range((x+1)//2):
            bound = x-2*k
            mass += self.s**abs(k-self.low) * (
                self.margin_cdf(bound) - self.margin_cdf(-bound-1))
        return mass/self.zl


class _Law:
    """One mixture for all products. Build with candidate() after the lineage check."""

    def __init__(self, pairs, r, s):
        counts = Counter()
        for home, away in pairs:
            h, a = _integer(home), _integer(away)
            _check(h >= 0 and a >= 0 and h != a, "invalid final pair")
            counts[_Kernel(h-a, min(h, a), r, s)] += 1
        n = sum(counts.values())
        _check(n > 0, "empty support")
        self._terms = tuple((k, Q(count, n)) for k, count in counts.items())

    def _mix(self, fn):
        return sum((w * fn(k) for k, w in self._terms), Q())

    def score_mass(self, home, away):
        h, a = _integer(home), _integer(away)
        if min(h, a) < 0 or h == a:
            return Q()
        return self._mix(lambda k: k.pair(h-a, min(h, a)))

    def _split(self, cdf, cut):
        _check(type(cut) in (int, Q), "integer or exact rational threshold required")
        x = cut // 1
        at = self._mix(lambda k: cdf(k, x))
        below = self._mix(lambda k: cdf(k, x-1)) if cut == x else at
        return Split(below, at-below, 1-at)

    def margin(self, cut):
        """Partition the home-minus-away margin at an exact threshold."""
        return self._split(_Kernel.margin_cdf, cut)

    def total(self, cut):
        return self._split(_Kernel.total_cdf, cut)

    @property
    def home_win(self):
        return self.margin(0).greater

    @property
    def mean_margin(self):
        return self._mix(lambda k: k.margin*(1+k.r)/(1-k.r)/k.zm)

    @property
    def mean_total(self):
        def expected(k):
            d, l, r, s = abs(k.margin), k.low, k.r, k.s
            gap = (d*(1+r)/(1-r) + 2*r**(d+1)/(1-r)**2)/k.zm
            low = (l*(1+s)/(1-s) + s**(l+1)/(1-s)**2)/k.zl
            return 2*low + gap
        return self._mix(expected)


def candidate(pairs, histories, *, home, away, slate, tip, cutoff, margin_ratio, low_ratio):
    """Pure mathematical prototype. A mismatched window blocks the entire fixture."""
    changes = history_changes(histories, home=home, away=away,
                              slate=slate, tip=tip, cutoff=cutoff)
    _check(not changes, f"HOLD for changed team windows {changes}")
    return _Law(pairs, _ratio(margin_ratio), _ratio(low_ratio))
