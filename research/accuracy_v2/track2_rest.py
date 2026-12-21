"""Locked v1.1 arithmetic only. Not an input to any native score or writer."""
from decimal import Decimal
from .select_pick import logit, sigmoid

BETA = (.04289928164609686, -.00021705911628457019, -.2888267987570281,
        -.07267670926985051, .012292303609454686, -.05143219938869426,
        .549578117731066, .3727538785094602)


def _short(days):
    if days == "OPENER":
        return 0
    if type(days) is not int or days < 1:
        raise ValueError("UNKNOWN_REST")
    return int(days < 7)


def compare(native, market, home_days, away_days):
    """Full precision away ML decimal strings. Caller verifies the paired inputs."""
    if type(native) is not str or type(market) is not str:
        raise ValueError("EXPECTED_DECIMAL_STRINGS")
    p, q = Decimal(native), Decimal(market)
    if not all(x.is_finite() and 0 < x < 1 for x in (p,q)):
        raise ValueError("PROBABILITY_DOMAIN")
    gap = abs(p-q)
    if not Decimal(".04") <= gap < Decimal(".12"):
        raise ValueError("OUTSIDE_DISCOVERY_SCOPE")
    h, a = _short(home_days), _short(away_days)
    m = logit(float(q))
    d = logit(float(p))-m
    x = (1, m, d, m*d, h, a, h*d, a*d)
    return dict(native=native, market=market,
                residual=sigmoid(m+sum(b*v for b,v in zip(BETA,x,strict=True))),
                reverse=sigmoid(m-.30*d), high_neither=gap >= Decimal(".09") and not (h or a),
                action_authority=False, publication_eligible=False, official_units=0,
                market_input=True, market_overlay=False, prospective_credit=0, selection="NO_PICK")
