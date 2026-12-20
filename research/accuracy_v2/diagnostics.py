"""Research only. Market comparisons follow frozen inference."""
from collections import defaultdict
from math import isclose, floor
from statistics import stdev, mean
from .live_margin import finite, ingest, SPORT_MARGIN_SD


def compare(away_p, dk_novig, away_implied, home_implied, spread):
    if ingest(away_implied, home_implied, spread) != "OK":
        return "CONFLICT_UNRESOLVED"
    if not finite(away_p, dk_novig) or not (0 < away_p < 1 and 0 < dk_novig < 1):
        return "CONFLICT_UNRESOLVED"
    # Owner-chosen screening threshold, not an empirical quantile.
    gap = abs(away_p-dk_novig)
    return "FIT_QUARANTINE" if gap >= .12 or isclose(gap,.12,abs_tol=1e-15,rel_tol=0) else "OK"


def audit_nfl(row):
    d = row['diagnostics']
    event = d['event']
    teams = [row['away_team'],row['home_team']]
    if any(event[k]!=row[k] for k in ('event_id','away_team','home_team')):
        raise ValueError("Event mismatch")
    personnel = d['audit']['recovered_model']['context_admission']['personnel']
    state = personnel['state']
    q = state['quarterbacks']
    linked = (len(set(teams)) == 2 and set(q) == set(teams)
              and all(q[t].get('id') for t in teams)
              and len({q[t]['id'] for t in teams}) == 2)
    s = row['model_input_snapshot']
    return dict(event_id=row['event_id'], teams_linked=linked,
                confirmations={t:v.get('confirmation') for t,v in q.items()},
                injury_report=state['report_status'], inactives=state['final_inactives'],
                adjustment=personnel['numeric_adjustment'], qb_unknown=s['qb_unknown_count'],
                epa=s['epa_matchup_edge'], qb_quality=s['qb_quality_diff'],
                home_logit=d['contribution_trace']['home_win'],
                away_delta_pp=100*(row['base_home_probability']-row['qb_home_probability']))


def shrink_epa(value, effective_plays, league_mean, prior_plays):
    """Fit prior strength on earlier dates only. Apply separately to offense and defense."""
    if not finite(value,effective_plays,league_mean,prior_plays) or effective_plays<0 or prior_plays<=0:
        raise ValueError("Invalid exposure")
    return league_mean+(value-league_mean)*effective_plays/(effective_plays+prior_plays)


def joint_settlement(team_scores, spread, total):
    """Same-arm final score pairs only. ML tie = push. No winner-only reconstruction."""
    if not finite(spread,total) or (2*spread)%1 or (2*total)%1:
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
        key = r['league'],r['event_id']
        if key in seen or r['pregame'] is not True or r['period']!='REG':
            raise ValueError("Duplicate or incompatible residual")
        seen.add(key)
        if not finite(r['actual_margin'],r['native_margin']):
            raise ValueError("Missing margin")
        groups[key[0]].append(r['actual_margin']-r['native_margin'])
    return {k:dict(n=len(v),bias=mean(v),sd=stdev(v) if len(v)>1 else None,
                   reference=SPORT_MARGIN_SD.get(k)) for k,v in groups.items()}


def pace_ot_audit(rows, first_date):
    """Fresh CBB matched observations. Stratify errors by forecast pace and realized OT."""
    from datetime import date
    groups = defaultdict(list)
    seen = set()
    for r in rows:
        if date.fromisoformat(r['date']) < date.fromisoformat(first_date):
            continue
        if r['league']!='CBB' or r['pregame'] is not True or r['event_id'] in seen:
            raise ValueError("Unmatched CBB record")
        seen.add(r['event_id'])
        if not finite(r['pace'],r['actual_total'],r['native_total'],r['challenger_total']):
            raise ValueError("Missing pace or total")
        if type(r['ot']) is not bool:
            raise ValueError("Missing OT flag")
        # Descriptive strata only. Realized OT must never enter the predictions.
        key = (floor(r['pace']/5)*5, r['ot'])
        groups[key].append((abs(r['actual_total']-r['challenger_total'])
                            -abs(r['actual_total']-r['native_total'])))
    return {k:dict(n=len(v),delta_mae=mean(v)) for k,v in groups.items()}
