"""Separate shadow diagnostic for a listed host vs an unlisted visitor.

A roster omission does not establish the visitor's actual division. The visitor
gets no team-specific rating. No D1 admission, pooling with a native product,
or assumed market. Use the parent's previously replayed CBB score histories.
"""
from collections import Counter, defaultdict
from datetime import datetime, timezone
import gzip
import hashlib
import json
from math import exp, fsum
from statistics import median

MIXED = 'cbb.unlisted_visitor.analog.v1'
URL = ('https://site.api.espn.com/apis/site/v2/sports/basketball/'
       'mens-college-basketball/teams?limit=500&groups=50')


def _need(value, reason):
    if not value:
        raise ValueError('MIXED_' + reason)


def _clock(date):
    t = datetime.fromisoformat(date.replace('Z', '+00:00'))
    _need(t.utcoffset() is not None, 'ZONE')
    return t.astimezone(timezone.utc)


def _digest(obj):
    return hashlib.sha256(json.dumps(obj, sort_keys=True, separators=(',', ':'),
                                     allow_nan=False).encode()).hexdigest()


def _support(history, members, g, observed):
    h, a = g['hid'], g['aid']
    _need(g['league'] == 'CBB' and h in members and a not in members
          and g['neutral'] is False and g['id'] not in history, 'SCOPE')
    # Match host profiles using only games between listed opponents.
    performances = defaultdict(list)
    mixed = []
    visitor_games = 0
    for eid, (i,j,x,y,neutral,kick) in sorted(history.items()):
        _need(i!=j and type(neutral) is bool and _clock(kick)<observed and
              all(type(v) is int and 0 <= v < 1000 for v in (x,y)), 'FINAL')
        if x == y:
            continue
        if a in (i,j):
            visitor_games += 1
        if i in members and j in members:
            performances[i].append((x-y, x+y))
            performances[j].append((y-x, x+y))
        elif i in members and j not in members and not neutral and i!=h and j!=a:
            mixed.append((eid,i,x,y))
    _need(len(performances[h])>=3, 'HOST_DEPTH')
    usable = [r for r in mixed if len(performances[r[1]])>=3]
    counts = Counter(i for _,i,_,_ in usable)
    _need(len(usable)>=24 and len(counts)>=12, 'ANALOGUE_DEPTH')
    return performances, usable, counts, visitor_games


def _fit(history, members, g, observed):
    profiles, usable, counts, visitor_games = _support(history, members, g, observed)
    # Robust profile shrinkage to the typical comparable host. Equal prior mass
    # per host, regardless of the number of mixed games on its schedule.
    hosts = sorted(counts)
    target = g['hid']
    distances = dict.fromkeys(hosts,0.)
    for axis in (0,1):
        values = {k:median(v[axis] for v in profiles[k]) for k in hosts+[target]}
        center = median(values[k] for k in hosts)
        scale = max(1.,1.4826*median(abs(values[k]-center) for k in hosts))
        z = {k:(v-center)/scale*len(profiles[k])/(len(profiles[k])+5)
             for k,v in values.items()}
        for k in hosts:
            distances[k] += (z[k]-z[target])**2
    weighted = Counter()
    for _,k,x,y in usable:
        weighted[x,y] += (.1+.9*exp(-.5*distances[k]))/counts[k]
    norm = fsum(weighted.values())
    law = [[x,y,w/norm] for (x,y),w in sorted(weighted.items())]
    trace = dict(method=MIXED, host_d1_games=len(profiles[target]),
                 visitor_games_seen=visitor_games, visitor_specific_rating=False,
                 visitor_division='UNVERIFIED', comparable_hosts=len(counts),
                 mixed_finals=len(usable), support_sha256=_digest(usable),
                 selection='NO_PICK', action_authority=False, units=0)
    return law,trace


def forecast(root, history, members, g, provenance, cutoff):
    """Hosted freeze only. Verify the exact D1 roster behind the parent history."""
    try:
        receipt=json.loads((root/'paired'/'CBB.json').read_bytes())
        roster=receipt['roster']
        raw=gzip.decompress((root/'history'/'CBB'/'league.json.gz').read_bytes())
        observed=_clock(provenance['cutoff'])
        _need(roster['url']==URL and hashlib.sha256(raw).hexdigest()==roster['sha256']
              and _clock(roster['retrieved'])<=observed<_clock(cutoff)<_clock(g['start']),
              'ROSTER_OR_CLOCK')
        ids=[str(r['team']['id']) for r in json.loads(raw)['sports'][0]['leagues'][0]['teams']]
        _need(300<len(ids)<430 and len(ids)==len(set(ids)) and set(ids)==members,
              'ROSTER_MEMBERSHIP')
        _need(g['hid'] not in provenance['failed_teams'] and g['hid'] in receipt['sources']
              and 'failed' not in receipt['sources'][g['hid']], 'HOST_RECEIPT')
        body=dict(league='CBB', season=provenance['season'], history=history,
                  teams=sorted(members))
        _need(_digest(body)==receipt['sha256']==provenance['sha256']
              and provenance['cutoff']==receipt['cutoff'], 'HISTORY_BINDING')
        law,trace=_fit(history,members,g,observed)
        trace.update(roster_sha256=roster['sha256'], history_sha256=receipt['sha256'],
                     observed_by=provenance['cutoff'],cutoff=cutoff)
        return law,trace
    except (OSError,TypeError,AttributeError,IndexError,KeyError,ArithmeticError) as exc:
        raise ValueError('MIXED_INPUT '+type(exc).__name__) from exc
