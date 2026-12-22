"""Score-only challenger. One prior, competition and final-score convention per input.

Callers supply point-in-time results available by cutoff with canonical IDs.
Completion time cannot establish when a result or its correction was first seen.
The history window and competition/venue eligibility are upstream decisions.
"""
from collections import Counter, defaultdict
from datetime import datetime, timezone
from math import exp, fsum, log1p, sqrt
from numbers import Integral

METHOD = "council.score_only.opponent_residual.v1"
_LEAGUES = ("NFL", "CFB-FBS", "CFB-FCS", "CBB", "NBA", "WNBA", "NHL", "MLB", "MLS")


def _time(value):
    if not isinstance(value, str):
        raise ValueError("ISO timestamp required")
    dt = datetime.fromisoformat(value.replace("Z", "+00:00"))
    if dt.utcoffset() is None:
        raise ValueError("Timezone required")
    return dt.astimezone(timezone.utc)


def _team(name):
    if not isinstance(name, str) or not name.strip() or name != name.strip():
        raise ValueError("Canonical team string required")
    return name


def _prior(league, history, cutoff):
    rows, seen = [], set()
    for row in history:
        if _time(row.get("completed_at")) >= cutoff:
            continue
        if row.get("league", league) != league:
            raise ValueError("Mixed competition histories")
        key = row.get("event_id")
        if key is None or not str(key).strip() or str(key) in seen:
            raise ValueError("Missing or duplicate event")
        seen.add(str(key))
        h, a = _team(row.get("home")), _team(row.get("away"))
        if h == a:
            raise ValueError("Self-match")
        x, y = row.get("home_score"), row.get("away_score")
        if any(isinstance(v, bool) or not isinstance(v, Integral) or v < 0 for v in (x, y)):
            raise ValueError("Final scores must be non-negative integers")
        rows.append((str(key), h, a, int(x), int(y)))
    rows.sort()
    return [r[1:] for r in rows]


def _adjust(rows, counts, home_mean, away_mean):
    """Penalized least squares on venue-centered scoring and points allowed."""
    scored, allowed, opp = Counter(), Counter(), defaultdict(Counter)
    # Penalty is the square root of the typical number of games per team.
    # No historical coefficients, team effects or scales cross league boundaries.
    penalty = sqrt(2 * len(rows) / len(counts))
    for h, a, x, y in rows:
        scored[h] += x - home_mean
        scored[a] += y - away_mean
        allowed[h] += y - away_mean
        allowed[a] += x - home_mean
        opp[h][a] += 1
        opp[a][h] += 1
    def update(values, other):
        return {team: (values[team] - fsum(w * other[o] for o, w in opp[team].items()))
                / (counts[team] + penalty) for team in counts}
    defense = dict.fromkeys(counts, 0.)
    for _ in range(80):
        attack = update(scored, defense)
        new = update(allowed, attack)
        delta = max(abs(new[t] - defense[t]) for t in defense)
        defense = new
        if delta < 1e-8:
            break
    return attack, defense


def forecast(league, home, away, history, cutoff):
    """Return full weighted support [home, away, mass] including observed ties.

    A ratio of fitted residual to unconditional densities tilts the empirical
    score pairs. Margin and total have separate within-league dispersion.
    Blending raw variance back into residual variance limits in-sample optimism.
    No unseen scores are synthesized. There may be no support at extreme lines.
    """
    if league not in _LEAGUES or _team(home) == _team(away):
        raise ValueError("Unsupported competition or self-match")
    rows = _prior(league, history, _time(cutoff))
    n = len(rows)
    counts = Counter(t for h, a, _, _ in rows for t in (h, a))
    depth = min(counts[home], counts[away])
    if n < 24 or depth < 3:
        raise ValueError("Need 24 earlier results and 3 per target team")
    hm, am = (fsum(r[j] for r in rows) / n for j in (2, 3))
    attack, defense = _adjust(rows, counts, hm, am)

    def centers(h, a):
        return hm + attack[h] + defense[a], am + attack[a] + defense[h]

    ph, pa = centers(home, away)
    prior = Counter((x, y) for _, _, x, y in rows)
    cap = log1p(sqrt(depth))
    terms = []
    for sign in (-1, 1):
        mu = hm + sign*am
        target = ph + sign*pa
        raw = fsum((x + sign*y - mu)**2 for _, _, x, y in rows) / n
        if raw <= 0:
            raise ValueError("Insufficient margin or total variation")
        residual = fsum(((x-u) + sign*(y-v))**2 for h, a, x, y in rows
                        for u, v in [centers(h, a)]) / n
        terms.append((sign, mu, target, raw, (raw + residual) / 2))

    pairs = []
    for (x, y), count in sorted(prior.items()):
        log_ratio = .5 * fsum((x + s*y - mu)**2 / raw - (x + s*y - target)**2 / var
                              for s, mu, target, raw, var in terms)
        pairs.append([x, y, count * exp(max(-cap, min(cap, log_ratio)))])
    mass = fsum(pair[2] for pair in pairs)
    for pair in pairs:
        pair[2] /= mass
    return dict(method=METHOD, n=n, pairs=pairs, team_counts=[counts[home], counts[away]],
                attack=[attack[home], attack[away]], allowed=[defense[home], defense[away]],
                empirical_variances=[list(term[3:]) for term in terms])
