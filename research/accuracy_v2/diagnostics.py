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


def _fixed(probs,outcomes,bins):
    from .murphy_psl import breakdown, check
    pairs = list(zip(probs,outcomes,strict=True))
    if not pairs or type(bins) is not int or bins<2:
        raise ValueError("Missing sample or too few bins")
    for p,y in pairs:
        check(p,y)
    return breakdown(pairs,[min(bins-1,int(p*bins)) for p,_ in pairs])


def resolution_star(probs,outcomes,bins=10):
    return _fixed(probs,outcomes,bins)["resolution_penalized"]


def conditional_resolution(rows,strata,prob_key="model_prob",outcome_key="outcome",
                           market_key=None,bins=8,min_n=20,dir_eps=.02):
    """Legacy 'indep' fields describe marginal disagreement. No conditioning claim."""
    rows = list(rows)
    if not rows:
        return {"__all__":{}}
    if not finite(dir_eps) or not 0<=dir_eps<1 or type(min_n) is not int or min_n<1:
        raise ValueError("Invalid cutoffs")

    def stats(group):
        y = [r[outcome_key] for r in group]
        p = [r[prob_key] for r in group]
        native = _fixed(p,y,bins)
        out = dict(n=len(y),bins=bins,small_n=len(y)<min_n,native=native,
                   unc=native["uncertainty"],res_star=native["resolution_penalized"])
        if market_key is None:
            return out
        if any(r.get(market_key) is None for r in group):
            return dict(out,market_status="UNPAIRED")
        m = [r[market_key] for r in group]
        market = _fixed(m,y,bins)
        delta = [a-b for a,b in zip(p,m)]
        raw = resolution_star([(d+1)/2 for d in delta],y,bins)
        plus = [v for v,d in zip(y,delta) if d>dir_eps]
        minus = [v for v,d in zip(y,delta) if d < -dir_eps]
        diff = mean(plus)-mean(minus) if plus and minus else None
        sign = None if diff is None else int(diff>0)-int(diff<0)
        return dict(out,market=market,market_res=market["resolution_penalized"],
                    delta_res=out["res_star"]-market["resolution_penalized"],
                    market_indep_res=raw,market_indep_dir_gap=diff,market_indep_dir=sign,
                    n_positive=len(plus),n_negative=len(minus),
                    signed_market_indep_res=None if sign is None else sign*max(0.,raw),
                    market_residual_alignment=mean(d*(v-b) for d,v,b in zip(delta,y,m)))
    surface = {"__all__":stats(rows)}
    for label,fn in strata.items():
        groups = defaultdict(list)
        for row in rows:
            level = fn(row)
            groups["MISSING" if level is None else level].append(row)
        surface[label] = {k:stats(g) for k,g in groups.items()}
    return surface
