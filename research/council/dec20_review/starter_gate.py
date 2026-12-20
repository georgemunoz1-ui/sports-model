"""Advisory starter check for trusted normalized snapshots. No publishing authority.
Pass an independently pinned schedule, expected team-role pairs, decision time
and a separately authenticated source digest + capture time per team. The caller
must supply the latest eligible report, never a self-attested producer manifest.
This module checks binding and chronology, not provider authentication or native use.
"""
import json,hashlib
from datetime import datetime,timedelta,timezone

def timestamp(s):
    if not isinstance(s,str): raise ValueError()
    d=datetime.fromisoformat(s.replace('Z','+00:00'))
    if d.tzinfo is None: raise ValueError()
    return d.astimezone(timezone.utc)

def unique(pairs):
    if len(dict(pairs))!=len(pairs): raise ValueError()
    return dict(pairs)

def validate(event_id,start,as_of,roles,receipts,raw):
    try:
        kickoff,cut=timestamp(start),timestamp(as_of)
        if cut>=kickoff: return 'POST_START'
        if not isinstance(event_id,str) or not event_id.strip(): return 'HOLD_EVENT'
        if not isinstance(roles,dict) or len(roles)!=2: return 'HOLD_SCOPE'
        if set(roles)!=set(raw) or set(raw)!=set(receipts): return 'HOLD_TEAMS'
        seen=set()
        for team,required in roles.items():
            if not isinstance(team,str) or not team.strip() or not isinstance(required,list) or not required or len(set(required))!=len(required) or any(not isinstance(r,str) or not r.strip() for r in required): return 'HOLD_ROLES'
            b=raw[team]
            if not isinstance(b,bytes) or hashlib.sha256(b).hexdigest()!=receipts[team]['sha256']:return 'HOLD_DIGEST'
            doc=json.loads(b,object_pairs_hook=unique)
            if doc['team']!=team or doc['event_id']!=event_id or timestamp(doc['start'])!=kickoff:return 'HOLD_IDENTITY'
            if not kickoff-timedelta(hours=2)<=timestamp(doc['observed'])<=timestamp(doc['published'])<=timestamp(receipts[team]['captured'])<=cut:return 'HOLD_CLOCK'
            if doc['status']!='confirmed' or doc['report_complete'] is not True:return 'HOLD_UNCONFIRMED'
            players=doc['players']
            if not isinstance(players,dict) or set(players)!=set(required):return 'HOLD_ROLES'
            for p in players.values():
                pid=p['player_id']
                if p['status']!='confirmed' or not isinstance(pid,str) or not pid.strip() or pid in seen:return 'HOLD_PLAYER'
                seen.add(pid)
        return 'STARTER_CHECK_ONLY_PASS'
    except (TypeError,KeyError,ValueError,OverflowError,RecursionError,AttributeError):
        return 'HOLD_INVALID'
