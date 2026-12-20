"""Regulation-only random walk with drift. Diagnostic, never a selection input.

No OT or shootout settlement, including terminal pushes. The continuous
win proxy splits terminal ties equally. NHL's discrete goal difference is
poorly approximated by a normal. Its 1.8 and CBB's constant 10.5 are
provisional. Check signed residuals by league and CBB spread band.
"""
import math
from statistics import NormalDist

SPORT_GAME_MIN = dict(NFL=60, NBA=48, NHL=60, CBB=40, CFB=60, WNBA=40, MLS=90)
SPORT_GAME_MIN.update({"CFB-FBS": 60, "CFB-FCS": 60})
SPORT_MARGIN_SD = dict(NFL=13.5, NBA=11.5, NHL=1.8, CBB=10.5)
phi = NormalDist().cdf


def finite(*values):
    return all(type(v) in (int, float) and math.isfinite(v) for v in values)


def settlement(mu, sd, target):
    """Away above minus spread or over above total. Fair odds exclude pushes."""
    if not finite(mu, sd, target) or sd < 0 or (2*target) % 1:
        raise ValueError("Invalid distribution or line")
    if not sd:
        w, p, l = float(mu > target), float(mu == target), float(mu < target)
    else:
        offset = .5 if target == int(target) else 0
        w = phi((mu-target-offset)/sd)
        l = phi((target-offset-mu)/sd)
        p = max(0., 1-(w+l)) if offset else 0.
    return dict(wpl=(w,p,l), fair_no_push=w/(w+l) if w+l else None,
                fair_decimal=(w+l)/w if w else None)


def compute_live_margin_rw(league, current_margin_away, away_pregame_spread,
                           minutes_remaining=None, line_away=None, *,
                           full_game_sd=None, outs_remaining=None):
    """Regulation only. OT/SO excluded from every push, even at zero."""
    league = league.upper().replace('_','-')
    if league == 'MLB' and minutes_remaining is None and type(outs_remaining) is int:
        left, length = outs_remaining, 54
    elif league in SPORT_GAME_MIN and outs_remaining is None:
        left, length = minutes_remaining, SPORT_GAME_MIN[league]
    else:
        raise ValueError("Unknown league or incorrect clock units")
    scale = SPORT_MARGIN_SD.get(league) if full_game_sd is None else full_game_sd
    if not finite(left, scale, current_margin_away, away_pregame_spread) or scale <= 0:
        raise ValueError("Explicit positive league SD and valid inputs required")
    f = min(1., max(0., left / length))
    mu = current_margin_away - away_pregame_spread*f
    sd = scale*math.sqrt(f)
    proxy = phi(mu/sd) if sd else (1. if mu>0 else .5 if mu==0 else 0.)
    result = dict(league=league, f=f, expected_final_margin_away=mu,
                  fair_away_spread=round(-2*mu)/2, sd_remaining=sd,
                  away_win_prob=proxy, status="LIVE_HOLD", regulation_only=True)
    if line_away is not None:
        result.update(line_away=line_away, **settlement(mu, sd, -line_away))
    return result


def reconcile(result, market_spread, market_p):
    if not finite(market_spread, market_p) or not 0 < market_p < 1:
        raise ValueError("Invalid quote")
    f = result['f']
    gap = 100*(market_p-result['away_win_prob'])
    return dict(market_minus_model_pp=gap, investigate=abs(gap)>2,
                implied_minus_file_margin=(-market_spread-result['expected_final_margin_away'])/f if f else None)


def ingest(away, home, spread):
    """Same source, period, cutoff and event. Inputs are implied probabilities."""
    if not finite(away, home, spread) or not (0<away<1 and 0<home<1):
        return "CONFLICT_UNRESOLVED"
    if (away-home)*spread < 0 or (away == home and spread == 0):
        return "OK"
    return "CONFLICT_UNRESOLVED"
