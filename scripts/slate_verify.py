"""Independent replay of a hosted artifact. Run after extraction, under Python without -O."""
from datetime import datetime
from collections import Counter
import csv
import gzip
import hashlib
import json
import math
from pathlib import Path
import sys

import numpy as np

if __package__:
    from .slate_panels import verify_packet
else:
    from slate_panels import verify_packet


def sha(blob):
    return hashlib.sha256(blob).hexdigest()


def verify(root, prior=None):
    if not __debug__:
        raise RuntimeError('Assertions required')
    read = lambda p: json.loads((root/p).read_bytes())
    d,s = read('card.json'),read('sources.json')
    assert not d['authority'] and s['complete_sources'] and s['day']==d['day']
    assert len(set((x['league'],x['date']) for x in s['sources']))==18
    for x in s['sources']:
        assert x['status']=='ok' and sha(gzip.decompress((root/x['file']).read_bytes()))==x['sha256_raw']
    games = d['games']
    views = verify_packet(root, d)
    assert len(games)==len(set(g['id'] for g in games))==sum(s['counts'].values())
    assert [g['id'] for g in games]==[g['id'] for g in read('slate.json')]
    if prior:
        old = json.loads((prior/'card.json').read_bytes())
        assert d['run']==old['run'] and d['revision']==old['revision'] and d['day']==old['day']
        assert datetime.fromisoformat(old['built'])<=datetime.fromisoformat(d['built'])
        index = {g['id']:g for g in old['games']}
    counts = Counter()
    records = []
    for g, view in zip(games, views):
        k=g['id']
        if g['league'] in ('FBS','FCS'):
            assert g['id'] in [x['id'] for x in read('slate.json') if x['league']==g['league']]
            assert g.get('disposition') == 'CFB_OFFLINE_ONLY' and not g.get('archive')
            assert not any(k in g for k in ('markets','meta','grid','sweep','refresh','n'))
            counts['cfb_held'] += 1
            continue
        if 'meta' not in g:
            assert 'markets' not in g and 'n' not in g and g['issues']
            assert not g['quote']
            counts['unpaired_held'] += 1
            continue
        m=g['meta']
        stamp=lambda t:datetime.fromisoformat(t.replace('Z','+00:00'))
        assert stamp(m['created'])<=stamp(d['built'])<stamp(g['start'])
        assert not g['archive'] and stamp(g['captured'])<stamp(g['start'])
        if g['quote']:
            assert stamp(g['quote']['captured'])<stamp(g['start'])
        path=root/m['draws']
        assert path.resolve().is_relative_to(root.resolve()) and sha(path.read_bytes())==m['sha256']
        with np.load(path,allow_pickle=False) as f:
            h,a = (f[i].astype('int64') for i in ('home','away'))
        assert h.shape==a.shape==(g['n'],) and h.min()>=0 and a.min()>=0
        assert np.all(h!=a) or g['league'] in ('NFL','MLS')
        assert h.mean()==g['home_mean'] and a.mean()==g['away_mean']
        packed = view['visual']
        assert (packed['n'], packed['line'], packed['total']) == (g['n'], g['line'], g['total'])
        freq = Counter(zip(h.tolist(), a.tolist()))
        assert packed['pairs'] == [[home, away, freq[home, away]] for home, away in sorted(freq)]
        counts['matchup_panels'] += 8
        margin,total=h-a,h+a
        if 'ml_draws' in m:
            b=root/m['ml_draws']
            assert sha(b.read_bytes())==m['ml_sha256'] and np.load(b,allow_pickle=False).mean()==m['ml_home']
        grid=np.asarray(g['grid'])
        assert np.array_equal(grid,np.histogram2d(margin,total,bins=grid.shape,range=[g['y'],g['x']])[0])
        tests=[('ML',margin),('ATS',margin+g['line']),('OU',total-g['total'])]
        for key,v in tests:
            for i,r in enumerate(g['markets'][key]):
                t=v if i==0 else -v
                w,p,l=np.mean(t>0),np.mean(t==0),np.mean(t<0)
                if key=='ML' and g['league']=='MLS':
                    w=p if i==2 else w
                    p,l=0,1-w
                assert [r['win'],r['push'],r['loss']]==[w,p,l]
                if r['odds'] is None:
                    assert r['roi'] is None and r['edge_pp'] is None
                else:
                    z=r['odds']
                    pay=z/100 if z>0 else -100/z
                    assert math.isclose(w*pay-l,r['roi'],abs_tol=1e-10)
                    assert math.isclose(math.sqrt(max(0,w*pay**2+l-r['roi']**2)),r['sd'],abs_tol=1e-7)
                    counts['prices']+=1
                counts['sides']+=1
            if key=='ML':
                continue
            assert len(g['sweep'][key])==17
            for i,(line,w,p,l) in enumerate(g['sweep'][key]):
                base = g['line'] if key=='ATS' else g['total']
                assert line==base+(i-8)*.5
                t=margin+line if key=='ATS' else total-line
                assert [w,p,l]==[np.mean(t>0),np.mean(t==0),np.mean(t<0)]
                counts['sweep_lines']+=1
        if prior and k in index and 'markets' in index[k]:
            o=index[k]
            assert all(g.get(f)==o.get(f) for f in ('hid','aid','start','league','neutral'))
            assert g['prior_quote'] == o['quote']
            assert g['refresh'][:4]==[o['total'],o['markets']['OU'][0]['win'],np.mean(total>o['total']),np.mean(total>g['total'])]
            counts['matched']+=1
        counts['trials']+=len(margin)
        counts[g['kind']]+=1
        counts['pooled']+=int(bool(m.get('pooled')))
        counts['games']+=1
        records.append(dict(event=k,league=g['league'],away=g['away'],home=g['home'],time_pt=g['pt'],
                            model=g['kind'],pooled=bool(m.get('pooled')),draws=g['n'],
                            paired_prices=sum(r['odds'] is not None for v in g['markets'].values() for r in v),
                            spread='quoted' if 'home_line' in g['quote'] else 'scenario',
                            total='quoted' if 'total' in g['quote'] else 'scenario',
                            flags=' | '.join(g['flags']),sha256=m['sha256']))
    with (root/'markets.csv').open() as f:
        rows=list(csv.DictReader(f))
    assert len(rows)==counts['sides'] and all(r['decision']=='NO_PICK' for r in rows)
    return dict(run=d['run'],revision=d['revision'],built=d['built'],excluded=s['excluded'],counts=dict(counts)),records


if __name__=='__main__':
    result,records=verify(*map(Path,sys.argv[1:]))
    print(json.dumps(result,indent=2))
    if records:
        with (Path(sys.argv[1])/'event-audit.csv').open('w',newline='') as f:
            w=csv.DictWriter(f,fieldnames=records[0])
            w.writeheader()
            w.writerows(records)
    if result['counts'].get('unpaired_held'):
        raise SystemExit('Partial coverage. Held games lack verified paired draws.')
    if result['counts'].get('cfb_held'):
        raise SystemExit('Partial coverage: CFB offline only. Retained independent readback.')
