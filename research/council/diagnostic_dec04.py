"""Matched archival exercise. Never call the live verifier with a false clock."""
from collections import Counter
from hashlib import sha256
import gzip
import json
import math
from pathlib import Path
from statistics import mean
import sys
import tarfile

from .blind_dec04 import CLOSE, panel
from .council import ROLES, RED, disagreement

HERE = Path(__file__).with_name('dec04')
VERSIONS = ('v1','v2')
PRODUCTS = ('ML','ATS','OU')


def check(ok):
    if not ok:
        raise ValueError('historical evidence mismatch')


def load_votes(data):
    packet = (json.dumps(data, sort_keys=True)+'\n').encode()
    for manifest, pin in [('seal','9597339b7d28649cb601e7616646ebd40ad2811ce42c91b428e7427eb5cca11d'),
                          ('votes.sha256','722567c19ca05d248c36e815f310c7d0d30a647ce2a42f2e344a95612600bd54')]:
        raw = (HERE/manifest).read_bytes()
        check(sha256(raw).hexdigest()==pin)
        for line in raw.decode().splitlines():
            digest, name = line.split('  ')
            check(sha256(packet if name=='packet.json' else (HERE/name).read_bytes()).hexdigest()==digest)
    votes = {}
    for role in ROLES:
        first, second = (json.loads((HERE/phase/(role+'.json')).read_text()) for phase in ('first','second'))
        for version in VERSIONS:
            checks, final = first[version]['checks'], second[version]['votes']
            check(checks.keys()==final.keys()==data.keys())
            for eid,g in data.items():
                decision = final[eid]
                check(len(decision)==3 and set(decision)<={'HOLD','CONTROL'})
                check(checks[eid]['status'] in ('HOLD','REVIEWED') and checks[eid]['note'].strip())
                for key,v in zip(PRODUCTS,decision):
                    if 'margin' not in g:
                        check(v=='HOLD')
                    if version=='v2' and checks[eid]['status']=='HOLD':
                        v='HOLD'
                    votes.setdefault((version,eid,key),{})[role]=v
    return votes


def moneylines():
    pre = json.loads(gzip.decompress((CLOSE/'dec04_pregame_espn_scoreboard.json.gz').read_bytes()))
    result = {}
    with tarfile.open(CLOSE/'espn_draftkings_responses.tar.gz') as archive:
        for g in pre['events']:
            eid = g['id']
            path = eid+'-odds.json'
            if path not in archive.getnames():
                continue
            entry, = [q for q in g['competitions'][0]['odds'] if q['provider']['id']=='100']
            close, = [q for q in json.load(archive.extractfile(path))['items'] if str(q['provider']['id'])=='100']
            sides = ('home','away')
            prices = [entry['moneyline'][k]['close']['odds'] for k in sides]
            if 'OFF' in prices:
                continue
            result['CBB:'+eid] = (list(map(int, prices)),
                [int(close[k+'TeamOdds']['close']['moneyLine']['american']) for k in sides])
    return result


def fair(prices):
    check(len(prices)==2 and all(abs(x)>=100 for x in prices))
    a,b = [100/(100+x) if x>0 else -x/(100-x) for x in prices]
    return a/(a+b)


def score(rows, key):
    if not rows:
        return None
    losses=[]
    for r in rows:
        p = r[key] if r['outcome'] else 1-r[key]
        check(0<=p<=1)
        losses.append(-math.log(p) if p else math.inf)
    return dict(n=len(rows), brier=mean((r[key]-r['outcome'])**2 for r in rows),
                log_loss=mean(losses) if all(map(math.isfinite,losses)) else 'infinite')


def evaluate():
    data = panel()
    votes = load_votes(data)
    # This archived verifier checks both raw response hashes, identity and provider.
    paths = sys.path.copy()
    sys.path.insert(0, str(CLOSE))
    try:
        from score_dec04_draftkings import compare
        pairs = compare()['products']
    finally:
        sys.path[:] = paths
    ml = moneylines()
    rows = []
    for product,market in [('margin','ATS'), ('total','OU')]:
        for r in pairs[product]['rows']:
            eid = r['event_id']
            g = data[eid]
            a,b = r['entry'],r['close']
            if market=='ATS':
                law = g['margin']
                check(0 not in law['support'] and r['actual']!=0)
                prob = math.fsum(p for x,p in zip(law['support'],law['masses']) if x>0)
                if eid in ml:
                    early,late=ml[eid]
                    rows.append(dict(event=eid,market='ML',p=prob,outcome=int(r['actual']>0),
                                     entry=fair(early),close=fair(late),movement=None))
            if a['side_outcome']=='push':
                continue
            prob = a['conditional_on_decisive']['raw']
            # Positive change is favorable for the HOME handicap or OVER bettor.
            edge = (a['line']-b['line']) if market=='ATS' else (b['line']-a['line'])
            rows.append(dict(event=eid,market=market,p=prob,outcome=int(a['side_outcome']=='win'),
                             entry=a['no_vig_decisive'],close=b['no_vig_decisive'] if not edge else None,
                             movement=edge,entry_line=a['line'],close_line=b['line']))
    check(len({(r['event'],r['market']) for r in rows})==len(rows))
    for r in rows:
        for v in VERSIONS:
            r[v] = r['p'] if set(votes[v,r['event'],r['market']].values())=={'CONTROL'} else None
    check(Counter(r['market'] for r in rows)=={'ML':16,'ATS':17,'OU':17})
    summaries = {}
    for key in PRODUCTS:
        subset = [r for r in rows if r['market']==key and all(r[v] is not None for v in VERSIONS)]
        stats = {k:score(subset,k) for k in (*VERSIONS,'entry')}
        # Same probability means the same ex-post descriptive direction, never a ticket.
        for k in (*VERSIONS,'entry'):
            moves, price = [], []
            for r in subset:
                if abs(r[k]-.5)<1e-12:
                    continue
                sign = 1 if r[k]>.5 else -1
                if r['movement'] is not None:
                    moves.append(sign*r['movement'])
                if r['close'] is not None:
                    price.append(100*sign*(r['close']-r['entry']))
            stats[k].update(price_n=len(price),same_line_pp=mean(price) if price else None,
                            line_n=len(moves),line_points=mean(moves) if moves else None)
        summaries[key]=stats
    return dict(**RED,mode='MATCHED_REVIEWER_DIAGNOSTIC_ONLY',auto_promotion=False,
                scheduled=len(data),contracts=rows,scores=summaries,
                exclusions={eid:'NO_NATIVE_LAW' if 'margin' not in g else 'ML_OFF'
                            for eid,g in data.items() if eid not in ml},
                score_scope='single-book public diagnostics, pregame snapshot, no executable CLV',
                shadow_period='NOT_STARTED', release_evidence=False,
                disagreement={v:{name:disagreement([r for (ver,e,k),r in votes.items()
                    if ver==v and (name=='all' or 'margin' in data[e])])
                    for name in ('all','discretionary')} for v in VERSIONS})


if __name__=='__main__':
    print(json.dumps(evaluate(),indent=2, allow_nan=False))
