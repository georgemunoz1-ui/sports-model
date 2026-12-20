"""Separate, unregistered QB OOF challenger. Never change the native winner.

One prior-season QB residual pair per game, in [home, away] order. The
existing exact kernel centers the pairs, rounds each team score and weights
the win / tie / loss strata. The full-game target already includes overtime.
No additional OT, random draws, total correction, or cross-arm residuals.
"""
import math
from models.common.discrete_research import digest, stamp, source_hash
from models.nfl.contextual.joint_distribution import kernel, summary, contract
from scripts.daily_nfl_recovery import MODEL_ID, MODEL_SHA256
from .diagnostics import compare
from .quarantine import model_moments, decompose_quarantine_gap
from .live_margin import finite
from .select_pick import devig_power

MODEL = 'nfl.qb_oof_joint.full_game_ot.v1.shadow'
POOL_SHA = '9f1fdd0e7f0fbec6ac2ed6e0f70150e299ef753bdf352f5f46c89bda13ef8b4d'
PRODUCTS = {'moneyline': ('MONEYLINE', 'HOME', 'AWAY'),
            'margin': ('SPREAD', 'HOME', 'AWAY'), 'total': ('TOTAL', 'OVER', 'UNDER')}


def require(condition, reason):
    if not condition:
        raise ValueError(reason)


def qb_pool():
    from .empirical import nfl_rows, PINS, OOF
    require(PINS[OOF] == POOL_SHA, 'QB_OOF_PIN')
    rows = nfl_rows()
    require(len(rows) == len({r['game_id'] for r in rows}) == 1871, 'QB_OOF_CENSUS')
    residuals = []
    ties = 0
    for row in rows:
        require(row['arm'] == 'qb' and 2019 <= row['season'] <= 2025, 'QB_OOF_ARM_OR_DATE')
        m, t = row['home_margin'], row['total_points']
        dm, dt = m-row['pred_margin'], t-row['pred_total']
        require(finite(m, t, dm, dt) and abs(m) <= t and (m+t)%2 == (t-m)%2 == 0,
                'QB_OOF_SCORE_LATTICE')
        residuals.append(((dt+dm)/2, (dt-dm)/2))
        ties += m == 0
    return residuals, (ties+.5)/(len(rows)+1)


def validate_parent(row, event, cutoff):
    d = row['diagnostics']
    for source in (row, d['event']):
        require(all(source[k] == event[k] for k in ('event_id', 'away_team', 'home_team'))
                and stamp(source['start_time_utc']) == stamp(event['start_time_utc']), 'QB_EVENT')
    year, week, away, home = event['event_id'].split('_')
    require(int(year) > 2025 and int(week) == event['week'] and 1 <= int(week) <= 18
            and (away, home) == (event['away_team'], event['home_team']) and away != home
            and stamp(d['cutoff_utc']) == stamp(cutoff) < stamp(event['start_time_utc']), 'QB_SCOPE')
    require(row['model_id'] == d['model_id'] == MODEL_ID and d['selected_arm'] == 'qb'
            and d['mode'] == 'research_pregame' and d['market_input'] is False
            and d['research_only'] is True and d['action_authority'] is False
            and d['model_artifact_sha256'] == row['model_state_config_hash'] == MODEL_SHA256
            and d['features'] == row['model_input_snapshot']
            and digest(d['features']) == row['input_snapshot_hash']
            and d['prediction'] == d['arms']['qb']['prediction'], 'QB_PARENT_BINDING')
    source_hash(d['identity'])
    p = d['prediction']
    require(finite(p['home_win'],p['home_margin'],p['total_points'])
            and 0 < p['home_win'] < 1 and abs(p['home_margin']) <= p['total_points'] <= 300,
            'QB_INVALID_HEADS')
    return p


def paired_quotes(quotes, event, cutoff, p_home):
    dk = [q for q in quotes if q['provider'].strip().casefold() == 'draftkings']
    expected = {(k,side) for k,(_,a,b) in PRODUCTS.items() for side in (a,b)}
    pairs = {(q['product'],q['side']):q for q in dk}
    require(len(dk) == len(expected) and pairs.keys() == expected, 'DK_EXACT_SIX_SIDES_REQUIRED')
    require(len({(q['provider_event_id'], q['retrieved'], q['source_sha256']) for q in dk}) == 1,
            'DK_MIXED_SOURCE')
    for q in dk:
        source_hash(q['source_sha256'])
        require(q['kind'] == 'contract' and q['settlement'] == 'FULL_GAME_OT_REGULAR'
                and q['home'] == event['home_team'] and q['away'] == event['away_team']
                and stamp(q['event_start']) == stamp(event['start_time_utc'])
                and stamp(q['retrieved']) <= stamp(cutoff) < stamp(q['event_start'])
                and q['clock_basis'] == 'RETRIEVAL_ONLY' and q['observed'] is None
                and type(q['american_odds']) is int and abs(q['american_odds']) >= 100, 'DK_TERMS')
        line = q['line']
        require((line is None if q['product']=='moneyline' else finite(line) and line%.5 == 0),
                'DK_LINE')
    away_line = pairs['margin','AWAY']['line']
    require(away_line == -pairs['margin','HOME']['line']
            and pairs['total','UNDER']['line'] == pairs['total','OVER']['line'] >= 0, 'DK_LINE_PAIR')
    decimals = _ml_decimals(pairs)
    fair = devig_power(decimals)[0]
    flag = compare(1-p_home, fair, 1/decimals[0], 1/decimals[1], away_line)
    require(flag != 'CONFLICT_UNRESOLVED', flag)
    return pairs, dict(flag=flag, dk_away_power=fair, model_away_decisive=1-p_home,
                       gap_pp=100*(1-p_home-fair), review_threshold_pp=12)


def _ml_decimals(pairs):
    decimals = []
    for side in ('AWAY', 'HOME'):
        odds = pairs['moneyline',side]['american_odds']
        decimals.append(1 + (odds/100 if odds>0 else -100/odds))
    return decimals


def settle(prediction, pool, pairs):
    residuals, tie = pool
    scores, weights = kernel(prediction['home_margin'], prediction['total_points'],
                             prediction['home_win'], residuals, tie)
    law = summary(scores, weights)
    require(math.isclose(law['p_home_win_conditional_non_tie'],prediction['home_win'],
                         rel_tol=0,abs_tol=1e-12), 'QB_ML_DRIFT')
    mu, sd = model_moments(scores[:,1]-scores[:,0],weights)
    bridge = decompose_quarantine_gap(mu,sd,-pairs["margin","AWAY"]["line"],
                                       1-prediction["home_win"],devig_power(_ml_decimals(pairs))[0])
    markets = {}
    for product,(market,a,b) in PRODUCTS.items():
        sides = {}
        for side in (a,b):
            line = pairs[product,side]['line']
            p = contract(scores,weights,market,side,line,tie_policy='REFUND')
            sides[side] = dict(line=line,win=p['win'],push=p['push_or_refund'],loss=p['loss'])
            require(math.isclose(p['win']+p['push_or_refund']+p['loss'],1,rel_tol=0,abs_tol=1e-12),
                    'QB_SETTLEMENT_MASS')
        markets[product] = sides
    return dict(markets=markets, joint=law, quarantine_gap=bridge, tie_rate=tie, residual_count=len(residuals),
                residual_sha256=digest(residuals), settlement='FULL_GAME_OT_REGULAR',
                push_policy='STAKE_REFUNDED', tie_prior='JEFFREYS_QB_OOF_2019_2025')
