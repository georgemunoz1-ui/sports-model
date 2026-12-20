"""Regulation-only random walk with drift. Diagnostic, never a selection input.

No OT or shootout settlement, including terminal pushes. The continuous
win proxy splits terminal ties equally. NHL's discrete goal difference is
poorly approximated by a normal. Its 1.8 and CBB's constant 10.5 are
provisional. Check signed residuals by league and CBB spread band.
"""
import math

SPORT_GAME_MIN = dict(NFL=60, NBA=48, NHL=60, CBB=40, CFB=60, WNBA=40, MLS=90)
SPORT_GAME_MIN.update({"CFB-FBS": 60, "CFB-FCS": 60})
SPORT_MARGIN_SD = dict(NFL=13.5, NBA=11.5, NHL=1.8, CBB=10.5)


def phi(z):
    # Avoid cancellation in the extreme lower tail.
    return 0.5 * math.erfc(-z / math.sqrt(2))


def finite(*values):
    try:
        return all(type(v) in (int, float) and math.isfinite(v) for v in values)
    except OverflowError:
        return False


def valid_line(value):
    return finite(value) and value % 0.5 == 0


def settlement(mu, sd, target):
    """Away above minus spread or over above total. Fair odds exclude pushes."""
    if not finite(mu, sd) or sd < 0 or not valid_line(target):
        raise ValueError("Invalid distribution or line")
    if not sd:
        if mu % 1:
            raise ValueError("Terminal score or margin must be integral")
        w, p, l = float(mu > target), float(mu == target), float(mu < target)
    else:
        offset = 0.5 if target == int(target) else 0
        w = phi((mu - target - offset) / sd)
        l = phi((target - offset - mu) / sd)
        if offset:
            # Difference of tail probabilities on the nearer side. Subtracting
            # w+l from one can erase small, representable integer push masses.
            d = abs(mu - target)
            p = max(0., phi((offset - d) / sd) - phi((-offset - d) / sd))
        else:
            p = 0.
    odds = (w + l) / w if w else None
    return dict(wpl=(w, p, l), fair_no_push=w/(w+l) if w+l else None,
                fair_decimal=odds if finite(odds) else None)


def compute_live_margin_rw(league, current_margin_away, away_pregame_spread,
                           minutes_remaining=None, line_away=None, *,
                           full_game_sd=None, outs_remaining=None):
    """Regulation only. OT/SO excluded from every push, even at zero.

    away_win_prob retains the continuous proxy for compatibility. Use the
    ordered regulation result for explicit away win, draw and home win mass.
    """
    if not isinstance(league, str):
        raise ValueError("Missing league")
    league = league.upper().replace('_', '-')
    if league == 'MLB' and minutes_remaining is None and type(outs_remaining) is int:
        left, length = outs_remaining, 54
        if not 0 <= left <= length:
            raise ValueError("Regulation outs must be between zero and 54")
    elif league in SPORT_GAME_MIN and outs_remaining is None:
        left, length = minutes_remaining, SPORT_GAME_MIN[league]
    else:
        raise ValueError("Unknown league or incorrect clock units")
    scale = SPORT_MARGIN_SD.get(league) if full_game_sd is None else full_game_sd
    if (not finite(left, scale, current_margin_away, away_pregame_spread)
            or scale <= 0 or current_margin_away % 1
            or (line_away is not None and not valid_line(line_away))):
        raise ValueError("Invalid SD, score, clock, forecast or line")
    f = min(1., max(0., left / length))
    mu = current_margin_away - away_pregame_spread*f
    sd = scale*math.sqrt(f)
    if not finite(mu, sd, -2*mu) or (f and not sd):
        raise ValueError("Unrepresentable live distribution")
    proxy = phi(mu/sd) if sd else (1. if mu > 0 else .5 if mu == 0 else 0.)
    result = dict(league=league, f=f, expected_final_margin_away=mu,
                  fair_away_spread=round(-2*mu)/2, sd_remaining=sd,
                  away_win_prob=proxy, status="LIVE_HOLD", regulation_only=True,
                  regulation_away_draw_home=settlement(mu, sd, 0)['wpl'],
                  clock_clamped=not 0 <= left <= length,
                  pregame_margin_away=-away_pregame_spread,
                  current_margin_away=current_margin_away,
                  sd_source="caller" if full_game_sd is not None else "provisional",
                  action=False, official_units=0.)
    if line_away is not None:
        result.update(line_away=line_away, **settlement(mu, sd, -line_away))
    return result


def reconcile(result, market_spread, market_p):
    """Two-way same-clock diagnostic. A spread is only a proxy for the mean."""
    if (not valid_line(market_spread) or not finite(market_p)
            or ingest(market_p, 1-market_p, market_spread) != 'OK'
            or result.get('status') != 'LIVE_HOLD' or result.get('regulation_only') is not True
            or result.get('league') == 'MLS' or result.get('clock_clamped')):
        raise ValueError("Invalid, incompatible or conflicting live quote")
    f = result['f']
    proxy = result['away_win_prob']
    if not finite(f, proxy) or not (0 <= f <= 1 and 0 <= proxy <= 1):
        raise ValueError("Invalid live result")
    gap = 100*(market_p-proxy)
    implied = (-market_spread-result['current_margin_away'])/f if f else None
    diff = implied-result['pregame_margin_away'] if f else None
    if f and not finite(implied, diff):
        raise ValueError("Unrepresentable implied margin")
    return dict(market_minus_model_pp=gap,
                investigate=abs(gap) > 2 and not math.isclose(abs(gap), 2, rel_tol=0, abs_tol=1e-12),
                implied_pregame_margin_away=implied, implied_minus_file_margin=diff,
                status='LIVE_HOLD', action=False, official_units=0.)


def ingest(away, home, spread):
    """Same source, period, cutoff and event. Inputs are implied probabilities."""
    if not finite(away, home) or not valid_line(spread) or not (0 < away < 1 and 0 < home < 1):
        return "CONFLICT_UNRESOLVED"
    if ((away > home and spread < 0) or (away < home and spread > 0)
            or (away == home and spread == 0)):
        return "OK"
    return "CONFLICT_UNRESOLVED"
