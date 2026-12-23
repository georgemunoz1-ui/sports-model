"""Single orientation and timing boundary for Track D diagnostic inputs."""
from dataclasses import dataclass
from datetime import datetime
from hashlib import sha256
from math import isclose, isfinite
from statistics import fmean, NormalDist

from .controls import _Diagnostic, Contract, _check_contract, _utc, _text


def require(condition, reason):
    if not condition:
        raise ValueError(reason)


def time(value):
    return _utc(datetime.fromisoformat(value.replace("Z", "+00:00")))


def number(value):
    require(type(value) in (int, float, str), "numeric value required")
    x = float(value)
    require(isfinite(x), "nonfinite")
    return x


def implied(price):
    price = number(price)
    require(abs(price) >= 100, "invalid American price")
    return 100 / (100 + price) if price > 0 else price / (price - 100)


@dataclass(frozen=True, slots=True)
class Paired(_Diagnostic):
    contract: Contract
    p: float
    q: float

    @property
    def gap(self):
        return self.p - self.q


def align(model, p, called, price, opposite, saved):
    """Return a same-side binary comparison, conditional on no refund.

    Both ATS lines use the signed HOME handicap. 'price' belongs to the
    explicit called side. Price pairs must be from the same market snapshot.
    """
    for c in (model, called):
        _check_contract(c)
        if c.line is not None:
            require(c.line % .5 == 0, "unsupported split line")
    require((model.league, model.event_id, model.product, model.line, model.settlement_id) ==
            (called.league, called.event_id, called.product, called.line, called.settlement_id),
            "different contracts")
    p = number(p)
    a, b = implied(price), implied(opposite)
    q = a / (a + b)
    require(0 <= p <= 1 and 0 < q < 1 and isclose(q, number(saved), rel_tol=0, abs_tol=1e-10),
            "inconsistent probabilities")
    return Paired(model, p, q if model.side == called.side else 1 - q)


def archive_row(r):
    """Dec 20 PR207 export. Strictly archival, no certification inference."""
    side, line = r['call'].split()
    strike = number(line)
    require(r['matched'] == 'True' and strike == number(r['bridge_last_line'])
            and strike % 1 == .5 and _text(r['book']), "missing or unsupported totals")
    require(time(r['capture']) < time(r['forecast']) < time(r['start']), "quote chronology")
    def spec(s):
        return Contract(r['id'], r['league'], 'TOTAL', s, strike, 'PR207_FULL_GAME')
    pair = align(spec('OVER'), r['bridge_latest_over'], spec(side.upper()),
                 r['price'], r['opposite'], r['saved_no_vig'])
    actual = number(r['actual'])
    require(actual >= 0 and actual.is_integer(), 'integer final required')
    y = int(actual > strike)
    over = pair.contract.side == side.upper()
    require(r['result'] == ('W' if bool(y) == over else 'L'), 'outcome orientation')
    for key, expected in [('model_p', pair.p if over else 1 - pair.p),
                          ('saved_market_brier', (pair.q - y)**2),
                          ('model_brier', (pair.p - y)**2)]:
        require(abs(number(r[key]) - expected) < 1e-10, key)
    return pair, y


def replay(rows):
    """Cross-event permutation invariant. No OU, Hedge or e-process on these rows."""
    data = {}
    for row in rows:
        key = row['id']
        require(key not in data, 'duplicate event')
        data[key] = archive_row(row)
    require(data, 'no comparisons')
    comparisons = [data[k] for k in sorted(data)]
    return dict(n=len(data), gap_pp=100*fmean(v.gap for v, _ in comparisons),
                model_brier=fmean((v.p - y)**2 for v, y in comparisons),
                market_brier=fmean((v.q - y)**2 for v, y in comparisons))


@dataclass(frozen=True, slots=True)
class Surface(_Diagnostic):
    label: str
    separation: float
    mean_gap: float | None
    sd_gap: float | None


def surface(ml, ats, scores, *, ml_key, ats_key):
    """Two-threshold normal sensitivity only. No skew, tails or pricing authority.

    Keys are (book, run, capture time, issue, start, model_id). Only decisive
    basketball finals and half-point spreads are supported. Scores are H,A,mass.
    """
    require(type(ml) is Paired and type(ats) is Paired and ml_key == ats_key, 'source mismatch')
    book, run, capture, issue, start, model_id = ml_key
    require(all(_text(x) for x in (book, run, model_id)) and
            _utc(capture) < _utc(issue) < _utc(start), 'surface chronology')
    a, b = ml.contract, ats.contract
    for c in (a, b):
        _check_contract(c)
    require(a.event_id == b.event_id and a.league == b.league and a.league in ('NBA', 'CBB')
            and a.settlement_id == b.settlement_id == 'FULL_GAME_OT'
            and a.product == 'ML' and b.product == 'ATS' and a.side == b.side == 'HOME'
            and b.line % 1 == .5, 'incompatible markets')
    masses = []
    for h, v, w in scores:
        require(type(h) is int and type(v) is int and min(h, v) >= 0 and h != v
                and number(w) > 0, 'invalid decisive score mass')
        masses.append((h-v, float(w)))
    mass = sum(w for _, w in masses)
    require(mass > 0 and isfinite(mass), 'empty or invalid mass')
    for x, line in [(ml, 0), (ats, b.line)]:
        require(abs(sum(w for d,w in masses if d+line > 0)/mass-x.p) < 1e-9,
                'distribution or orientation mismatch')
        require(.005 < x.q < .995, 'extreme quote')
    z = NormalDist().inv_cdf
    gap = z(ats.q)-z(ml.q)
    if abs(gap) < .05 or not .5 < b.line/gap <= 60:
        return Surface('UNSTABLE', abs(gap), None, None)
    sd = b.line/gap
    mean = sum(d*w for d,w in masses)/mass
    dm = mean-sd*z(ml.q)
    ds = (sum(w*(d-mean)**2 for d,w in masses)/mass)**.5-sd
    require(isfinite(dm) and isfinite(ds), 'invalid moments')
    label = ('MEAN_DISAGREEMENT' if abs(dm) >= 4 else
             'WIDTH_REVIEW' if abs(ds) >= 3 and abs(dm) <= 2.5 else
             'MIXED_RESIDUAL' if abs(ds) >= 3 else 'REMAINDER')
    return Surface(label, abs(gap), dm, ds)


def receipt_window(*, source, received, sealed, issued, start, max_age_seconds,
                   payload, expected_digest):
    """Necessary conditions only. Captures spanning the issue wall are rejected.

    sealed is the completion time of the immutable write, not request start.
    No caller can certify a live price via this offline integrity check.
    """
    clocks = list(map(_utc, (source, received, sealed, issued, start)))
    require(clocks == sorted(clocks) and clocks[2] < clocks[3] < clocks[4], 'clock race')
    require(0 < number(max_age_seconds) and
            (clocks[3]-clocks[0]).total_seconds() <= float(max_age_seconds), 'stale')
    require(type(payload) is bytes and payload and sha256(payload).hexdigest() == expected_digest,
            'payload mismatch')
    return 'UNAUTHENTICATED'
