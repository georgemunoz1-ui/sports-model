"""Research only. Market comparisons follow frozen inference."""
from collections import defaultdict
from math import isclose, floor
from statistics import stdev, mean
from .live_margin import finite, ingest, valid_line, SPORT_MARGIN_SD, SPORT_GAME_MIN


def compare(away_p, dk_novig, away_implied, home_implied, spread):
    if ingest(away_implied, home_implied, spread) != "OK":
        return "CONFLICT_UNRESOLVED"
    if not finite(away_p, dk_novig) or not (0 < away_p < 1 and 0 < dk_novig < 1):
        return "CONFLICT_UNRESOLVED"
    if ingest(dk_novig, 1-dk_novig, spread) != "OK":
        return "CONFLICT_UNRESOLVED"
    # Owner-chosen screening threshold, not an empirical quantile.
    gap = abs(away_p-dk_novig)
    return "FIT_QUARANTINE" if gap >= .12 or isclose(gap,.12,abs_tol=1e-15,rel_tol=0) else "OK"


def _identifier(v):
    return isinstance(v, str) and bool(v.strip()) and v == v.strip()


def audit_nfl(row):
    """Audit identity separately from confirmation, availability and model use."""
    d = row['diagnostics']
    event = d['event']
    teams = [row['away_team'],row['home_team']]
    if (any(event[k] != row[k] or not _identifier(row[k])
            for k in ('event_id','away_team','home_team')) or len(set(teams)) != 2):
        raise ValueError("Event mismatch")
    personnel = d['audit']['recovered_model']['context_admission']['personnel']
    state = personnel['state']
    q = state['quarterbacks']
    if not isinstance(q, dict) or any(not isinstance(v, dict) for v in q.values()):
        raise ValueError("Malformed QB records")
    linked = (set(q) == set(teams)
              and all(_identifier(q[t].get('id')) and q[t].get('team_id', t) == t
                      for t in teams)
              and len({q[t]['id'] for t in teams}) == 2)
    s = row['model_input_snapshot']
    base, qb = row['base_home_probability'], row['qb_home_probability']
    if (not finite(base, qb, s['qb_unknown_count'], s['epa_matchup_edge'], s['qb_quality_diff'])
            or not (0 <= base <= 1 and 0 <= qb <= 1)
            or s['qb_unknown_count'] not in (0, 1, 2)):
        raise ValueError("Malformed probabilities or features")
    return dict(event_id=row['event_id'], teams_linked=linked,
                confirmations={t:v.get('confirmation') for t,v in q.items()},
                injury_report=state['report_status'], inactives=state['final_inactives'],
                adjustment=personnel['numeric_adjustment'], qb_unknown=s['qb_unknown_count'],
                epa=s['epa_matchup_edge'], qb_quality=s['qb_quality_diff'],
                home_logit=d['contribution_trace']['home_win'],
                away_delta_pp=100*(base-qb))


def shrink_epa(value, effective_plays, league_mean, prior_plays):
    """Fit prior strength on earlier dates only. Apply separately to offense and defense."""
    if not finite(value,effective_plays,league_mean,prior_plays) or effective_plays<0 or prior_plays<=0:
        raise ValueError("Invalid exposure")
    return league_mean+(value-league_mean)*effective_plays/(effective_plays+prior_plays)


def joint_settlement(team_scores, spread, total):
    """Same-arm final score pairs only. ML tie = push. No winner-only reconstruction."""
    if not valid_line(spread) or not valid_line(total) or total < 0:
        raise ValueError("Invalid lines")
    counts = {k:[0,0,0] for k in ('away_ml','away_ats','over')}
    n = 0
    for away,home in team_scores:
        if not finite(away,home) or min(away,home)<0:
            raise ValueError("Invalid score")
        a,h = floor(away+.5),floor(home+.5)
        for key,value in zip(counts,(a-h,a-h+spread,a+h-total)):
            counts[key][0 if value>0 else 1 if value==0 else 2] += 1
        n += 1
    if not n:
        raise ValueError("No paired draws")
    return {k:tuple(x/n for x in v) for k,v in counts.items()}


def residual_audit(rows):
    """One signed regulation residual per event, separately by league."""
    groups = defaultdict(list)
    seen = set()
    for r in rows:
        if not _identifier(r['league']) or not _identifier(r['event_id']):
            raise ValueError("Missing residual identity")
        league = r['league'].upper().replace('_', '-')
        key = league,r['event_id']
        if ((league not in SPORT_GAME_MIN and league != 'MLB') or key in seen
                or r['pregame'] is not True or r['period'] != 'REG'):
            raise ValueError("Duplicate or incompatible residual")
        seen.add(key)
        if not finite(r['actual_margin'],r['native_margin']) or r['actual_margin'] % 1:
            raise ValueError("Missing margin")
        groups[key[0]].append(r['actual_margin']-r['native_margin'])
    return {k:dict(n=len(v),bias=mean(v),sd=stdev(v) if len(v)>1 else None,
                   reference=SPORT_MARGIN_SD.get(k)) for k,v in groups.items()}


def pace_ot_audit(rows, first_date):
    """Fresh CBB matched observations. Stratify errors by forecast pace and realized OT."""
    from datetime import date
    groups = defaultdict(list)
    seen = set()
    start = date.fromisoformat(first_date)
    for r in rows:
        if date.fromisoformat(r['date']) < start:
            continue
        if (r['league']!='CBB' or r['pregame'] is not True or not _identifier(r['event_id'])
                or r['event_id'] in seen):
            raise ValueError("Unmatched CBB record")
        seen.add(r['event_id'])
        if (not finite(r['pace'],r['actual_total'],r['native_total'],r['challenger_total'])
                or min(r['pace'],r['actual_total'],r['native_total'],r['challenger_total']) <= 0
                or r['actual_total'] % 1):
            raise ValueError("Missing pace or total")
        if type(r['ot']) is not bool:
            raise ValueError("Missing OT flag")
        # Descriptive strata only. Realized OT must never enter the predictions.
        key = (floor(r['pace']/5)*5, r['ot'])
        groups[key].append((abs(r['actual_total']-r['challenger_total'])
                            -abs(r['actual_total']-r['native_total'])))
    return {k:dict(n=len(v),delta_mae=mean(v)) for k,v in groups.items()}
