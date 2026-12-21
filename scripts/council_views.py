"""Offline view of a hosted card and versioned council reference evidence.

Run python scripts/council_views.py CARD_DIR [AUDIT_DIR]. A same-named local audit
input in CARD_DIR supersedes the supplied reference. No network or action path.
"""
import csv
import hashlib
import html
import io
import json
import math
import random
import statistics as st
import sys
from collections import Counter, defaultdict
from datetime import datetime
from pathlib import Path


def esc(v):
    return html.escape(str(v))


def sha(raw):
    return hashlib.sha256(raw).hexdigest()


def stamp(s):
    return datetime.fromisoformat(s.replace("Z", "+00:00"))


def table(headers, rows):
    return '<div class="scroll"><table><tr>' + ''.join('<th>'+esc(s)+'</th>' for s in headers) + '</tr>' + ''.join(
        '<tr>'+''.join('<td>'+str(cell)+'</td>' for cell in row)+'</tr>' for row in rows)+'</table></div>'


def spark(lo, hi, left, right, color='#197275'):
    a, b = sorted(100*(v-left)/(right-left) for v in (lo, hi))
    z = -100*left/(right-left)
    zero = f'<i style="left:{z}%;width:1px;background:#415569"></i>' if 0 < z < 100 else ''
    return f'<div class="rail" title="{lo:+.5f} to {hi:+.5f}">{zero}<i style="left:{a}%;width:{max(.4,b-a)}%;background:{color}"></i></div>'


def local_fit(xy, v):
    d = sorted(abs(x-v) for x, y in xy)[math.ceil(.7*len(xy))-1]
    if not d:
        return None
    s = a = b = c = e = 0.
    for x, y in xy:
        u = x-v
        w = max(0, 1-abs(u/d)**3)**3
        s += w
        a += w*u
        b += w*u*u
        c += w*y
        e += w*u*y
    if s*b - a*a > 1e-10:
        return (c*b-a*e)/(s*b-a*a)


def tilt(cb):
    xy = [(100*float(r['model_p']),float(r['actual'])-float(r['call'].split()[-1])) for r in cb]
    if len(set(x for x,y in xy)) < 5:
        return 'Insufficient distinct confidence values for a local fit.'
    first, last = min(x for x,y in xy), max(x for x,y in xy)
    rng = random.Random(20261221)
    samples = [rng.choices(xy,k=len(xy)) for _ in range(1000)]
    line, low, high = [], [], []
    for j in range(41):
        v = first + (last-first)*j/40
        fit = local_fit(xy,v)
        bs = sorted(z for z in (local_fit(s,v) for s in samples) if z is not None)
        if fit is None or len(bs)<900:
            return 'Unstable bootstrap support. Curve withheld.'
        line.append((v,fit))
        low.append((v,bs[len(bs)//40]))
        high.append((v,bs[-len(bs)//40]))
    top = max(1,max(y for x,y in xy+high))
    bot = min(-1,min(y for x,y in xy+low))
    def X(x):
        return 43+321*(x-first)/(last-first)
    def Y(y):
        return 19+153*(top-y)/(top-bot)
    def points(seq):
        return ' '.join(f'{X(x):.1f},{Y(y):.1f}' for x,y in seq)
    chart = f'''<svg viewBox="0 0 580 220" role="img" aria-label="Actual minus line in points by confidence">
    <polygon points="{points(low+high[::-1])}" fill="#dbe7fa"/>
    <polyline points="{points(line)}" fill="none" stroke="#27549b" stroke-width="2"/>
    <path d="M40 {Y(0)}h334" stroke="#708393" stroke-dasharray="4"/>
    <text x="3" y="19">{top:+.0f}</text><text x="3" y="175">{bot:+.0f}</text>
    <text x="43" y="198">{first:.1f}%</text><text x="318" y="198">{last:.1f}%</text>
    <text x="128" y="198">Side confidence</text>'''
    bins = defaultdict(list)
    for x,y in xy:
        bins[int(x//5)].append((x,y))
        chart += f'<circle cx="{X(x)}" cy="{Y(y)}" r="3" fill="{"#c54a2c" if x>=60 else "#167971"}"><title>{x:.2f}% · {y:+g}</title></circle>'
    for pairs in bins.values():
        x,y = map(st.mean,zip(*pairs))
        chart += f'<rect x="{X(x)-3}" y="{Y(y)-3}" width="6" height="6" fill="#0a213b"/>'
    counts = Counter(math.floor(y/5) for x,y in xy if x>=60)
    if counts:
        a,b = min(counts),max(counts)+1
        w = 153/(b-a)
        chart += f'<text x="404" y="19">≥60% · n={sum(counts.values())}</text><text x="405" y="198">{5*a}</text><text x="535" y="198">{5*b}</text>'
        for j,n in counts.items():
            h = 118*n/max(counts.values())
            x = 404+(j-a)*w
            chart += f'<rect x="{x}" y="{172-h}" width="{.9*w}" height="{h}" fill="#c54a2c"/><text x="{x+.45*w}" y="{167-h}" text-anchor="middle">{n}</text>'
    return chart+'</svg><small>Squares mark 5 pp bin means. LOESS uses individual games, 70% spans and pointwise 95% intervals from 1,000 resamples. Inset groups scores in 5-point bins.</small>'


def coverage_by_game(games, markets):
    """Count distinct expected sides, even for a fixture without any rows."""
    coverage = {}
    for eid, game in games.items():
        teams = [game['home'], game['away']]
        winners = teams + (['Draw'] if game['league'] == 'MLS' else [])
        if not all(isinstance(v, str) and v.strip() for v in winners) or len(set(winners)) != len(winners):
            raise ValueError('Ambiguous fixture sides')
        coverage[eid] = dict(event=eid, league=game['league'])
        for market, sides in [('ML', winners), ('ATS', teams), ('OU', ['Over', 'Under'])]:
            coverage[eid][market] = dict(expected=len(sides), missing=sides.copy(), priced=0)
    for row in markets:
        event = coverage.get(row['event'])
        if not event or row['league'] != event['league'] or row['market'] not in ('ML','ATS','OU'):
            raise ValueError('Market outside fixture scope')
        cell = event[row['market']]
        if row['side'] not in cell['missing']:
            raise ValueError('Duplicate or unknown market side')
        cell['missing'].remove(row['side'])
        if row['odds']:
            if row['quoted'] != 'True' or not math.isfinite(float(row['odds'])) or abs(float(row['odds'])) < 100:
                raise ValueError('Invalid quoted American price')
            cell['priced'] += 1
    return list(coverage.values())


def coverage_table(games, coverage):
    rows = []
    for item in coverage:
        game = games[item['event']]
        row = [esc(item['league']), esc(item['event']), esc(game['away']+' @ '+game['home'])]
        for market in ('ML', 'ATS', 'OU'):
            cell = item[market]
            missing = cell['missing']
            label = f"{cell['expected']-len(missing)}/{cell['expected']} · {cell['priced']} priced"
            if missing:
                label += ' · missing ' + ', '.join(missing)
            row.append(esc(label))
        rows.append(row)
    return ('<details><summary>Fixture coverage · observed / expected sides</summary>'
            + table(['League','Event','Fixture','ML','ATS','Total'], rows) + '</details>'
            + '<small>No independent ballots are counted here. Row presence and price capture '
              'do not establish eligibility or agreement.</small>')


def render(folder, audit=None):
    root = Path(folder)
    audit = Path(audit or folder)
    hashes = {'renderer':sha(Path(__file__).read_bytes())}
    def read(name, required=False):
        f = root/name
        if not required and not f.exists():
            f = audit/name
        if not required and not f.exists():
            return []
        raw = f.read_bytes()
        hashes[name] = sha(raw)
        if name.endswith('.csv'):
            return list(csv.DictReader(io.StringIO(raw.decode('utf-8-sig'))))
        return json.loads(raw)
    card = read('card.json',True)
    markets = read('markets.csv',True)
    nfl, totals, q = map(read,['nfl.csv','totals.csv','forward-qualification.json'])
    holds = [read(k+'.json') for k in ('nba','nhl')]
    if __package__:
        from . import slate_market_audit as extra
    else:
        import slate_market_audit as extra
    hashes['audit_renderer'] = sha(Path(extra.__file__).read_bytes())
    reference = Path(__file__).resolve().parents[1]/'research'/'council_baseline'/'market-audit.json'
    evidence = reference.read_bytes()
    hashes['market-audit.json'] = sha(evidence)
    identity = sha(json.dumps(hashes,sort_keys=True).encode())
    panels = []
    def panel(title, content, tag='file-v1'):
        panels.append(f'<section><small>{tag if content else "unbound"} · {identity[:10]}</small><h2>{len(panels)+1:02}　{title}</h2>{content or "Evidence unavailable. No estimate."}</section>')
    body = ''
    if nfl:
        extent = max(abs(float(r[k])) for r in nfl for k in ('game_lo','game_hi','week_lo','week_hi'))
        def ci(r,mode,col):
            return spark(float(r[mode+'_lo']),float(r[mode+'_hi']),-extent,extent,col)
        body = '9–&lt;12 pp gap · Δ Brier above zero favors the market.' + table(
            ['Cohort','n','Gap²','Direction','Δ Brier','Game / week 95%'],
            [[esc(r['group']),int(r['n']),*(f'<b style="background:{"#f7dbce" if float(r[k])>0 else "#ccece3"}">{float(r[k]):+.4f}</b>' for k in ('gap_squared','alignment','delta_brier')),ci(r,'game','#2856a5')+ci(r,'week','#00796e')] for r in nfl])
        body += f'<small>Bootstrap · game in blue, season-week in teal. ±{extent:.4f} scale centered on zero. Hover for bounds.</small>'
    panel('NFL historical cohorts',body)
    panel('NFL single look','''NFL-ML-RES-HD-NSR · Protocol snapshot, 0 of 30 scored. Independent registration unconfirmed.
        <svg viewBox="0 0 540 175"><path d="M460 5v144" stroke="#b74220"/><text x="466" y="35">n = 30</text>''' +
        ''.join(f'<path d="M8 {y}h452" stroke="#397488" stroke-dasharray="5"/><text x="13" y="{y+14}">{s}</text>' for y,s in [(13,'+0.0293 · 85 games'),(36,'+0.0278 · 75 games'),(86,'+0.0139 · half effect'),(138,'Zero')])+
        '</svg><p>At 30 games, replicate for a positive lower bound, contradict for a negative upper bound, otherwise retire. No interim test.</p>', 'spec-v1')
    games = {str(g['id']):g for g in card['games']}
    mat = defaultdict(Counter)
    if len(games) != len(card['games']):
        raise ValueError('Duplicate fixture ID')
    coverage = coverage_by_game(games, markets)
    for r in markets:
        g = games[r['event']]
        i = 0 if r['odds'] else 3 if g.get('meta',{}).get('pooled') else 1 if r['market']!='ML' and r['quoted']=='False' else 2
        mat[r['league']][i] += 1
    total = sum(mat.values(),Counter())
    counts = sum(total.values())
    expected = sum(row[k]['expected'] for row in coverage for k in ('ML','ATS','OU'))
    for g in games.values():
        mat[g['league']]
    panel('Market capture',f'{counts} rows · {counts-total[0]} unpriced · {expected-counts} missing side rows, including MLS draws in the census.'+table(
        ['League','Captured','Hyp-Thresh','Missing-Px','Pooled-Opp','Sides'],[[esc(k),*(f'<b style="background:{color}">{v[i]}</b>' for i,color in enumerate(['#b5d5ea','#f3ecd1','#ffd6b5','#ffb6ae'])),str(sum(v.values()))+spark(0,sum(v.values()),0,max(1,counts))] for k,v in sorted(mat.items())+[('All',total)]])+'<small>One reason per side. Pooled opponents take priority over scenarios among unpriced sides.</small>'+coverage_table(games, coverage))
    cb = [r for r in totals if r['league']=='CBB']
    high = [r for r in cb if float(r['model_p'])>=.6]
    panel('CBB actual minus line',f'{esc(cb[0]["start"][:10])} reference · {len(cb)} totals · {sum(r["result"]=="W" for r in high)}/{len(high)} wins at ≥60% confidence.'+tilt(cb) if cb else '')
    body = ''
    for lg,lower,upper in [('NFL',40,55),('NBA',220,228)]:
        rows = [r for r in totals if r['matched']=='True' and r['league']==lg]
        if not rows:
            continue
        vals = [float(r['bridge_'+k+'_line']) for r in rows for k in ('first','last')]
        left,right = min(lower,math.floor(min(vals))),max(upper,math.ceil(max(vals)))
        def pair(r):
            a,b = (float(r['bridge_'+k+'_line']) for k in ('first','last'))
            d = 100*(float(r['bridge_fixed_over'])-float(r['bridge_old_over']))
            marks = spark(a,b,left,right)
            for z,color in [(a,'#112e4b'),(b,'#b54524')]:
                marks = marks[:-6]+f'<i style="left:{100*(z-left)/(right-left)}%;width:6px;border-radius:50%;background:{color}"></i></div>'
            return [esc(r['game']),f'{a:g} → {b:g}',marks,f'{"⚑ " if lg=="NFL" and abs(d)>=15 else ""}{d:+.2f} pp']
        body += f'<p>{lg} · {esc(rows[0]["start"][:10])} reference</p>'+table(['Game','Line',f'{left} – {right}','Fixed Δ over'],map(pair,rows))
    current = defaultdict(list)
    for g in games.values():
        prior = g.get('refresh')
        if not prior or 'markets' not in g:
            continue
        line, old, fixed, new, quoted, model = prior
        delta = 100*(fixed-old)
        mark = ' ⚑' if g['league']=='NFL' and abs(delta)>=15 else ''
        desc = 'quoted' if quoted and 'total' in g['quote'] else 'scenario involved'
        current[g['league']].append([esc(g['away']+' @ '+g['home']), f'{line:g} → {g["total"]:g} · {desc}',
                   f'{100*old:.2f}% → {100*fixed:.2f}%', f'{delta:+.2f} pp{mark}',f'{100*new:.2f}%'])
    detail = ''.join('<details><summary>'+esc(k)+' · '+str(len(v))+' current pairs</summary>'+
                     table(['Game','Total','Over at original','Change','Final over'],v)+'</details>'
                     for k,v in sorted(current.items()))
    body = (detail or '<p>No current refresh pairs.</p>') + body
    panel('Refresh monitor',body+'<small>Original line in navy, refresh in orange. Flag for absolute NFL moves ≥15 pp at the original line.</small>' if body else '')
    if q:
        rows = []
        for lg,items in sorted(q['tracks'].items()):
            row = [esc(lg)]
            for name in ('ML','ATS','TOTAL'):
                data = items[name]
                row.append(str(sum(data['excluded'].values()))+' / '+str(data['contracts']))
            rows.append(row)
        body = table(['Track','ML','ATS','Total'],rows)
        if q['input_contracts'] and sum(sum(t['excluded'].values()) for d in q['tracks'].values() for t in d.values()) == q['input_contracts']:
            body += '<p>0% of submitted contracts accepted. No authenticated receipts demonstrated here.</p>'
        body += '<small>Qualification snapshot · excluded / submitted. Decision-time certification and execution windows require separate receipts. No live certification inferred.</small>'
    else:
        body = ''
    panel('Quote evidence · #173',body)
    ages = defaultdict(list)
    for g in games.values():
        when = (g.get('quote') or {}).get('captured')
        if when:
            ages[g['league']].append((stamp(card['built'])-stamp(when)).total_seconds())
    body = table(['Track','Captured','Median seconds','Maximum seconds'],
        [[esc(k),len(ages[k]),f'{st.median(ages[k]):.1f}' if ages[k] else '—',f'{max(ages[k]):.1f}' if ages[k] else '—'] for k in sorted(mat)])
    body += '<p>Capture to build. Provider freshness and the proposed 15-minute SLA remain unverified.</p>'
    context = Counter((g['league'],g['context']) for g in games.values() if g.get('context'))
    if context:
        body += '<details open><summary>Current native status</summary>'+table(['League','Receipt or hold','Games'],
                   [[esc(k),esc(v),n] for (k,v),n in sorted(context.items())])+'</details>'
    for lg,items in zip(('NBA','NHL'),holds):
        if items:
            reasons = Counter((r.get('source_hold') or {}).get('reason','unknown') for r in items)
            body += f'<p>{lg} reference holds · {esc(items[0]["evaluation_utc"])}<br>'+esc(' · '.join(f'{v} {k}' for k,v in reasons.items()))+'</p>'
        else:
            body += f'<p>{lg} reference holds unavailable</p>'
    panel('Availability and quote age',body)
    body = ''
    if q:
        body = f'{int(q["family_size"])} league and market cells · test start {esc(q["first_test_date"])}. Aggregate diagnostics only.'
        for key,label,floor in [('games','Unique games',100),('picks','Picks',200)]:
            n = int(q['diagnostic_n_'+key])
            body += f'<h3>{label}　{n} / {floor}</h3><progress value="{n}" max="{floor}"></progress>'
        body += '<p>Sample floors apply within each cell. No projected pass date or automatic promotion. Review checkpoint 15 January 2027.</p>'
    panel('Forward qualification',body)
    page = '''<!DOCTYPE html><html lang="en"><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>Council dashboard</title><style>
body{background:#eef4f7;color:#15344a;font:15px/1.5 system-ui;margin:3% auto;max-width:1450px;padding:0 12px}
main{display:grid;grid-template-columns:repeat(auto-fit,minmax(min(100%,600px),1fr));gap:18px}
section{background:white;border:1px solid #d6e3ed;border-radius:12px;padding:18px;min-width:0;break-inside:avoid}
h2{font-size:20px;margin:0 0 14px}small{color:#366071}section>small:first-child{float:right}
table{width:100%;font-size:13px;border-collapse:collapse;margin:12px 0;font-variant-numeric:tabular-nums}
td,th{padding:5px;border-bottom:1px solid #dae4ee;text-align:right}td:first-child,th:first-child{text-align:left}
b{padding:4px;display:block}svg,progress{width:100%;display:block;margin:14px 0;accent-color:#14796c}
svg{font:13px system-ui;fill:#15344a}.scroll{overflow:auto}.rail{min-width:120px;background:#ebf1f5;height:7px;margin:5px;position:relative}
i{position:absolute;top:0;bottom:0} a{color:#135da1}</style>'''
    page += f'<h1>Council dashboard　{esc(card["day"])}</h1><p>{len(games)} fixtures · built {esc(card["built"])} · RED/HOLD · NO_PICK · ACTION_OFF · 0 units · overlay off</p>'
    page += '<p><a href="card.html">Game card</a> · <a href="markets.csv">Market rows</a> · <a href="dashboard-manifest.json">Input hashes</a></p>'
    supplementary = extra.panels(json.loads(evidence),games,markets,q,identity,table,spark)
    page += '<h2>Market diagnostics</h2><p>Historical panels are dated. Card tables include research and archival rows across all available tracks. Empty tables mean no comparable records.</p>'
    page += '<main>'+supplementary+'</main><h2>Operational controls</h2><main>'+''.join(panels)+'</main></html>'
    raw = page.encode()
    manifest = dict(epoch='file-v1',render_id=identity,inputs=hashes,panels=len(panels),market_panels=8,games=len(games),
                    coverage=coverage,missing_sides=expected-counts,market_rows=counts,priced=total[0],dashboard_sha256=sha(raw))
    meta = json.dumps(manifest,indent=2).encode()
    for directory in (root/'epochs'/identity,root):
        directory.mkdir(parents=True,exist_ok=True)
        for name,payload in [('dashboard.html',raw),('dashboard-manifest.json',meta)]:
            dest = directory/name
            if directory != root and dest.exists():
                if dest.read_bytes()!=payload:
                    raise ValueError('Existing epoch differs')
                continue
            dest.write_bytes(payload)
    return manifest


if __name__ == '__main__':
    print(json.dumps(render(*sys.argv[1:]),indent=2))
