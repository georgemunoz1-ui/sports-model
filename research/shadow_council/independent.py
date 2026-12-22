"""Disjoint prior-season challenger and extra within-track college football schedules."""
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone, date, timedelta
import numpy as np
from scripts import slate_draws as source, slate_sources as live
from .models import distribution, require

PRIOR = 'previous_season.robust_pairs.v1'


def collect(folder, league, season, teams, excluded):
    """Never fetch odds, standings, current outcomes or forecasts as features."""
    with ThreadPoolExecutor(6) as pool:
        data = list(pool.map(lambda t:source.fetch(folder,league,t,season), sorted(teams)))
    cutoff = datetime.now(timezone.utc)
    scores, receipts = {}, {}
    for team,(obj,receipt) in zip(sorted(teams),data,strict=True):
        receipts[team] = receipt
        if obj is None:
            continue
        for k,row in source.clean(obj,receipt,season,excluded,cutoff).items():
            require(scores.setdefault(k,row)==row, 'conflicting history')
    meta = dict(season=season,cutoff=cutoff.isoformat(),sources=receipts,
                sha256=source.sha(source.packed(scores)),finals=len(scores))
    source.record(folder/'records'/f'{league}.json',dict(**meta,scores=scores))
    return scores,meta


def inputs(out, lg, group, h, members, provenance, excluded):
    season = provenance['season']
    teams = {t for g in group for t in (g['hid'],g['aid'])}
    if lg=='CBB':
        teams &= members
    if lg in ('FBS','FCS'):
        # Sparse bowl and playoff slates often contain few returning opponents.
        others = sorted({t for row in h.values() for t in row[:2]}-teams)[:40]
        extra,provenance['opponents'] = collect(out/'additional',lg,season,others,excluded)
        for k,row in extra.items():
            require(tuple(h.setdefault(k,row))==tuple(row), 'conflicting team schedule')
    prior,provenance['prior'] = previous(out/'prior',lg,season-1,teams,excluded)
    require(not prior.keys() & h.keys(), 'seasons overlap')
    return prior


def prior_model(history,home,away,neutral,league):
    """Estimate robust team margins and tempo from previous regular season only."""
    pairs, by_team, venues = [],{home:[],away:[]},[]
    for h,a,x,y,n,_ in history.values():
        if x==y and league not in ('NFL','MLS'):
            continue
        pairs.append((x,y))
        if not n:
            venues.append(x-y)
        if h in by_team:
            by_team[h].append((x-y,x+y,0 if n else 1))
        if a in by_team:
            by_team[a].append((y-x,x+y,0 if n else -1))
    require(len(pairs)>=24 and all(len(v)>=6 for v in by_team.values()),'short prior season')
    advantage = np.median(venues) if venues else 0.
    pool = np.asarray(pairs)
    center = np.median(pool.sum(axis=1))

    def strength(t):
        margin,total,site = np.asarray(by_team[t]).T
        shrink = len(total)/(len(total)+8)
        return shrink*np.median(margin-advantage*site),shrink*(np.median(total)-center)

    hm,ht = strength(home)
    am,at = strength(away)
    margin = hm-am+(0 if neutral else advantage)
    total = center+(ht+at)/2
    target = np.array([(total+margin)/2,(total-margin)/2])
    shift = target-pool.mean(axis=0)
    # Fractional shifts use a mixture of adjacent translations on the integer grid.
    base = np.floor(shift)
    ph,pa = shift-base
    scores, weights = [],[]
    for i,u in enumerate((1-ph,ph)):
        for j,v in enumerate((1-pa,pa)):
            if u*v>0:
                scores.extend(np.maximum(0,pool+base+[i,j]))
                weights.extend([u*v]*len(pool))
    return distribution(*np.asarray(scores).T,weights,league)


def windows(lg,season):
    """Fixed prior-season calendar sample. Scoreboard accepts one day per request."""
    if lg=='NFL':
        start,end,days=date(season,9,1),date(season+1,1,10),{3,6,0}
    elif lg in ('FBS','FCS'):
        start,end,days=date(season,8,15),date(season,12,7),{4,5}
    elif lg in ('MLB','WNBA','MLS'):
        start,end,days=date(season,6,1),date(season,7,31),set(range(7))
    else:
        start,end,days=date(season,1,1),date(season,2,28),set(range(7))
    while start<=end:
        if start.weekday() in days:
            yield start.strftime('%Y%m%d')
        start+=timedelta(days=1)


def previous_score(e,src,season,teams,excluded):
    if (str(e['id']) in excluded or e['season']['year']!=season or e['season']['type']!=2
            or e['status']['type']['completed'] is not True or
            e['status']['type']['name'] not in ('STATUS_FINAL','STATUS_FULL_TIME')
            or live.instant(e['date'])>=live.instant(src['captured'])):
        return None
    if src['league']=='MLS' and e['status'].get('period')!=2:
        return None
    c=e['competitions'][0]
    sides={side['homeAway']:side for side in c['competitors']}
    h,a=[str(sides[t]['team']['id']) for t in ('home','away')]
    if not teams.intersection((h,a)):
        return None
    require(h!=a and h.isdecimal() and a.isdecimal() and type(c['neutralSite']) is bool,'prior identities')
    scores=[str(sides[t]['score']) for t in ('home','away')]
    require(all(v.isdecimal() and int(v)<1000 for v in scores),'prior scores')
    return (h,a,*map(int,scores),c['neutralSite'],e['date'])


def previous(folder,lg,season,teams,excluded):
    (folder/'raw').mkdir(parents=True,exist_ok=True)
    scores, receipts = {},[]
    with ThreadPoolExecutor(5) as pool:
        jobs=[(lg,period,folder) for period in windows(lg,season)]
        for src,events in pool.map(live.pull,jobs):
            receipts.append(src)
            if src['status']!='ok':
                continue
            for event in events:
                require(abs((live.instant(event['date']).date()-
                        datetime.strptime(src['date'],'%Y%m%d').date()).days)<=1, 'wrong scoreboard date')
                row=previous_score(event,src,season,teams,excluded)
                if row is not None:
                    require(scores.setdefault(str(event['id']),row)==row,'prior results conflict')
    meta=dict(season=season,cutoff=datetime.now(timezone.utc).isoformat(),sources=receipts,
              sha256=source.sha(source.packed(scores)),finals=len(scores),
              missing_windows=[r['date'] for r in receipts if r['status']!='ok'])
    source.record(folder/'records'/f'{lg}.json',dict(**meta,scores=scores))
    return scores,meta
