"""Render the archived December 8 fixture inventory and the hosted reconstruction."""
from __future__ import annotations

import argparse
import csv
import hashlib
import html
import json
import math
import os
from collections import Counter
from datetime import datetime, timezone
from html.parser import HTMLParser
from pathlib import Path
from zoneinfo import ZoneInfo

import numpy as np


DAY = '2026-12-08'
ORIGINAL = '48187922976'
PT = ZoneInfo('America/Los_Angeles')
LEAGUES = ['cbb', 'nba', 'nhl', 'cfb', 'nfl', 'wnba', 'mlb', 'mls']
REPO = 'https://github.com/georgemunoz1-ui/sports-model'
OUTCOMES = ('win', 'push', 'loss')
PUBLIC_FIELDS = ['league', 'event_id', 'start_time_utc', 'away_team', 'home_team', 'status', 'reason',
                 'model_id', 'model_favorite', 'simulation_favorite', 'market_favorite', 'home_win_probability',
                 'sim_home_win_probability', 'projected_away_score', 'projected_home_score',
                 'projected_home_margin', 'projected_total', 'margin_p05', 'margin_p50', 'margin_p95',
                 'total_p05', 'total_p50', 'total_p95', 'draw_count', 'generated_at_utc', 'feature_cutoff_utc',
                 'source_file', 'source_sha256', 'schedule_sha256', 'contracts']


def read(path):
    return json.loads(path.read_text())


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def stamp(value):
    result = datetime.fromisoformat(value.replace('Z', '+00:00'))
    if result.tzinfo is None:
        raise ValueError('Missing timezone')
    return result


def fmt(value, digits=1):
    return '—' if value is None else f'{value:.{digits}f}'


def favorite(home, away, p):
    return home if p > .5 else away if p < .5 else 'Even'


def num(value):
    if isinstance(value, bool) or not isinstance(value, (float, int)) or not math.isfinite(value):
        raise ValueError('Invalid numeric input')
    return value


def prob(value):
    if not 0 <= num(value) <= 1:
        raise ValueError('Invalid probability')
    return value


def krow(league, eid, home, away, start, source):
    return dict(league=league, event_id=f'{league.upper()}:{str(eid).split(":")[-1]}',
                home_team=home, away_team=away, start_time_utc=start, schedule_sha256=source,
                status='UNAVAILABLE', reason='Recovery producer supplied no forecast.', contracts=[])


def fixture_inventory(inputs):
    inventory = {}
    bundle = inputs/'operational'/DAY/'operational'
    for league, events in read(bundle/'events.json').items():
        for eid, wrapper in events.items():
            item = wrapper['event']
            if stamp(item['date']).astimezone(PT).date().isoformat() != DAY:
                continue
            teams = {d['homeAway']: d['team']['displayName'] for d in item['competitions'][0]['competitors']}
            row = krow(league, eid, teams['home'], teams['away'], item['date'], wrapper['source_sha256'])
            inventory[row['event_id']] = row

    folder = inputs/'cbb'/'reconciliation'
    schedule = read(folder/'schedule-20261208.json')
    coverage = read(folder/'coverage.json')
    issues = {x['event_id']: x['issue'] for x in coverage['issues']}
    for x in schedule['events']:
        row = krow('cbb', x['event_id'], x['home_team'], x['away_team'], x['start_time_utc'],
                   schedule['source']['sha256'])
        if not x['both_d1']:
            row.update(status='OUTSIDE_SCOPE', reason='Outside men’s Division I versus Division I.')
        elif row['event_id'] in issues:
            row['reason'] = issues[row['event_id']]
        row['identity_issue_at_original_run'] = issues.get(row['event_id'])
        inventory[row['event_id']] = row
    return inventory, coverage


def expectation(law):
    support = np.asarray(law['support'], dtype=float)
    mass = np.asarray(law['masses'], dtype=float)
    if support.ndim != 1 or mass.shape != support.shape or len(support) == 0 or not np.all(np.isfinite(support)) or not np.all(np.diff(support) > 0):
        raise ValueError('Invalid discrete outcome support')
    if not np.all(np.isfinite(mass)) or np.any(mass < 0) or not math.isclose(float(mass.sum()), 1, abs_tol=1e-8):
        raise ValueError('Invalid probability mass')
    q = np.searchsorted(mass.cumsum(), [.05, .5, .95])
    return support, mass, support[q].tolist()


def settle(vector, margin, line, side):
    if margin:
        return vector + line if side == 'HOME' else -vector + line
    return vector - line if side == 'OVER' else line - vector


def cbb_contract(product, side, line, odds, support, mass, samples, quote):
    adjusted = settle(support, product == 'margin', line, side)
    s = settle(samples, product == 'margin', line, side)
    return dict(product=product, side=side, line=line, american_odds=odds, provider=quote.get('book'),
                observed=quote.get('provider_quote_observed_at_utc'), retrieved=quote.get('quote_retrieved_at_utc'),
                probabilities=dict(zip(OUTCOMES, [float(mass[adjusted > 0].sum()), float(mass[adjusted == 0].sum()),
                                                  float(mass[adjusted < 0].sum())])),
                simulation_counts=dict(zip(OUTCOMES, [int((s > 0).sum()), int((s == 0).sum()), int((s < 0).sum())])))


def safe_path(root, name):
    path = (root/name).resolve()
    if not path.is_relative_to(root.resolve()):
        raise ValueError('Invalid evidence path')
    return path


def cbb_values(native, source):
    simulation = native['simulation']
    path = safe_path(source.parent, simulation['file'])
    with np.load(path, allow_pickle=False) as a:
        home, away = a['home'], a['away']
    count = int(simulation['n'])
    if home.ndim != 1 or home.shape != away.shape or len(home) != count or count < 1 or np.any(home == away) or min(home.min(), away.min()) < 0:
        raise ValueError('Invalid CBB paired score arrays')
    p = prob(native['p_home_win'])
    psim = prob(native['p_home_win_sim'])
    if not math.isclose(float((home > away).mean()), psim, abs_tol=1e-6):
        raise ValueError('CBB winner rate differs from retained scores')
    out = dict(model_id=native['model'], home_win_probability=p, sim_home_win_probability=psim,
               projected_home_score=num(native['projected_home_score']), projected_away_score=num(native['projected_away_score']),
               projected_home_margin=num(native['home_margin']), projected_total=num(native['total']),
               draw_count=count, contracts=[])
    quote = native.get('quote') or {}
    for product, samples, sides, prices in [
            ('margin', home.astype(int)-away, ('HOME', 'AWAY'), ('home_spread_price','away_spread_price')),
            ('total', home.astype(int)+away, ('OVER','UNDER'), ('over_price','under_price'))]:
        support, mass, quantiles = expectation(native['distributions'][product])
        for q,v in zip(('p05','p50','p95'),quantiles):
            out[f'{product}_{q}'] = v
        for side, key in zip(sides, prices):
            line = quote.get('home_spread') if product == 'margin' else quote.get('total')
            if line is None:
                continue
            if side == 'AWAY':
                line = -line
            out['contracts'].append(cbb_contract(product,side,line,quote.get(key),support,mass,samples,quote))
    wins = int((home>away).sum())
    for side, key, wp, count_w in [('HOME','home_ml_price',p,wins),('AWAY','away_ml_price',1-p,count-wins)]:
        if quote.get(key) is not None:
            out['contracts'].append(dict(product='moneyline',side=side,line=None,american_odds=quote[key],
                observed=quote.get('provider_quote_observed_at_utc'),retrieved=quote.get('quote_retrieved_at_utc'),
                provider=quote.get('book'),probabilities=dict(win=wp,push=0,loss=1-wp),
                simulation_counts=dict(win=count_w,push=0,loss=count-count_w)))
    out['draw_sha256'] = digest(path)
    return out


def pro_values(native):
    p, psim = prob(native['home_win_probability']), prob(native['sim_home_win_probability'])
    sim = native['winner_simulation']
    if int(sim['home_wins'])+int(sim['away_wins']) != int(sim['count']) or not math.isclose(sim['home_wins']/sim['count'], psim, abs_tol=1e-10):
        raise ValueError('Inconsistent winner simulation counts')
    out = dict(model_id=native['model_id'], home_win_probability=p, sim_home_win_probability=psim,
               projected_home_margin=num(native['projected_home_margin']), projected_total=num(native['projected_total']),
               draw_count=int(sim['count']), contracts=native['contracts'], availability_hold=native['availability_hold'])
    for product, info in native['products'].items():
        if product in ('margin','total'):
            for key, member in [('p05','q05'),('p50','median'),('p95','q95')]:
                out[f'{product}_{key}'] = num(info[member])
    return out


def add_forecasts(inventory, products):
    warnings = []
    sources = []
    for league in ('nba','nhl','cbb'):
        path = products/league/('card.json' if league=='cbb' else 'replay.json')
        if not path.is_file():
            warnings.append(f'{league.upper()} reconstruction file unavailable')
            continue
        payload = read(path)
        source_hash = digest(path)
        sources.append(dict(league=league, file=str(path), sha256=source_hash))
        seen = set()
        items = payload['forecasts'] if league=='cbb' else payload['rows']
        for native in items:
            eid = f'{league.upper()}:{str(native["event_id"]).split(":")[-1]}'
            if eid not in inventory or eid in seen:
                raise ValueError(f'Duplicate or unscheduled reconstruction {eid}')
            seen.add(eid)
            row = inventory[eid]
            if (row['away_team'],row['home_team']) != (native['away_team'],native['home_team']) or stamp(row['start_time_utc']) != stamp(native['start_time_utc']):
                raise ValueError(f'Forecast identity differs from schedule for {eid}')
            if row['status']=='OUTSIDE_SCOPE':
                if native.get('forecast_status')=='RETROSPECTIVE_FORECAST':
                    raise ValueError(f'Out-of-scope forecast {eid}')
                continue
            if league=='cbb' and native.get('forecast_status')!='RETROSPECTIVE_FORECAST':
                row['reason'] = native.get('reason') or row['reason']
                continue
            row['source_file'] = str(path)
            row['source_sha256'] = source_hash
            try:
                out = cbb_values(native,path) if league=='cbb' else pro_values(native)
                for c in out['contracts']:
                    if not math.isclose(sum(prob(c['probabilities'][x]) for x in OUTCOMES), 1, abs_tol=1e-7):
                        raise ValueError('Invalid contract probabilities')
                    counts = c['simulation_counts']
                    if any(type(counts[x]) is not int or counts[x]<0 for x in OUTCOMES) or sum(counts[x] for x in OUTCOMES) < 1:
                        raise ValueError('Invalid contract simulation counts')
                generated = payload['generated_at_utc']
                if stamp(generated) < stamp(row['start_time_utc']):
                    raise ValueError('Reconstruction timestamp precedes start')
                feature_time = payload.get('feature_cutoff_utc') or payload.get('historical_information_cutoff_utc')
                if not feature_time:
                    raise ValueError('Missing information cutoff')
                row.update(out, status='RETROSPECTIVE', reason='Post-start reconstruction.',
                           feature_cutoff_utc=feature_time, generated_at_utc=generated)
                row['model_favorite'] = favorite(row['home_team'],row['away_team'],row['home_win_probability'])
                row['simulation_favorite'] = favorite(row['home_team'],row['away_team'],row['sim_home_win_probability'])
                prices = {c['side']: c['american_odds'] for c in out['contracts'] if c['product']=='moneyline' and c.get('american_odds') is not None}
                if set(prices)=={'HOME','AWAY'}:
                    convert=lambda a: a/100+1 if a>0 else 1-100/a
                    home,away = convert(prices['HOME']),convert(prices['AWAY'])
                    row['market_favorite'] = row['home_team'] if home<away else row['away_team'] if away<home else 'Even'
            except (ValueError,KeyError,TypeError,OSError,ZeroDivisionError) as exc:
                row.update(status='UNAVAILABLE',reason=f'Reconstruction verification failed ({exc}).')
                warnings.append(eid+' '+row['reason'])
    return sources, warnings


def cfb_scope(inputs):
    path = inputs/'recovery'/DAY/'recovery'/'binary'/'cfb_current.parquet'
    if not path.is_file():
        return '0 in the operational feed. Additional schedule evidence unavailable.'
    try:
        import pandas as pd
        f = pd.read_parquet(path, columns=['start_date','home_division','away_division'])
        days = pd.to_datetime(f['start_date'], utc=True, format='mixed').dt.tz_convert(PT).dt.strftime('%Y-%m-%d')
        divisions = f[['home_division','away_division']].apply(lambda s: sorted(set(s.dropna())), axis=0)
        del divisions
        n = int((days==DAY).sum())
        return f'{n} in the cfbfastR season file ({len(f):,} rows). FCS-only schedule coverage is unverified.'
    except (ImportError,ValueError,KeyError,OSError):
        return '0 in the operational feed. Additional schedule coverage unverified.'


def settlement_side(row, side):
    if side in ('HOME','AWAY'):
        return row[side.lower()+'_team']
    return side.title()


def cell_values(row):
    h,a=row['home_team'],row['away_team']
    if row['status']!='RETROSPECTIVE':
        return ['—']*5
    p,ps=row['home_win_probability'],row['sim_home_win_probability']
    def named(probability):
        return f'{favorite(h,a,probability)} {max(probability,1-probability):.1%}'
    def line_summary(kind):
        cs=[c for c in row['contracts'] if c['product']==kind]
        if len(cs)!=2 or cs[0]['side']==cs[1]['side']:
            return 'Line unavailable'
        first,second=cs
        if not math.isclose(first['probabilities']['win'],second['probabilities']['loss'],abs_tol=1e-7):
            raise ValueError('Two sides have incompatible settlement probabilities')
        if math.isclose(first['probabilities']['win'],second['probabilities']['win'],abs_tol=1e-12):
            return 'Even at the archived line'
        best=max(cs,key=lambda c:c['probabilities']['win'])
        return f"{settlement_side(row,best['side'])} {best['line']:+g}" if kind=='margin' else f"{best['side'].title()} {best['line']:g}"
    return [named(p),named(ps),row.get('market_favorite') or 'Unavailable',line_summary('margin'),line_summary('total')]


def enc(value):
    return html.escape(str(value),quote=True)


def info(row):
    if row['status']!='RETROSPECTIVE':
        return '<p>'+enc(row['reason'])+'</p>'
    h = [f'<p>Estimated home margin <b>{fmt(row["projected_home_margin"])}</b> · estimated total <b>{fmt(row["projected_total"])}</b>.</p>']
    if row.get('projected_home_score') is not None:
        h.append(f'<p>Team score estimates · {enc(row["away_team"])} {fmt(row["projected_away_score"])} · {enc(row["home_team"])} {fmt(row["projected_home_score"])}</p>')
    h.append('<p>Central 90% outcome ranges with medians · home margin '
             +f'{fmt(row.get("margin_p05"),0)} to {fmt(row.get("margin_p95"),0)} ({fmt(row.get("margin_p50"),0)}) · total '
             +f'{fmt(row.get("total_p05"),0)} to {fmt(row.get("total_p95"),0)} ({fmt(row.get("total_p50"),0)}).</p>')
    h.append('<p>'+enc(row['model_id'])+f' · {row["draw_count"]:,} winner draws. '
             +'Inputs cut off '+enc(row['feature_cutoff_utc'])+' · Generated '+enc(row['generated_at_utc'])+'.</p>')
    if row.get('availability_hold'):
        h.append('<p>Original availability hold · '+enc(row['availability_hold'])+'</p>')
    if row['contracts']:
        h.append('<div class="scroll"><table><thead><tr>'+''.join('<th>'+v+'</th>' for v in
                 ['Product','Side','Line','American odds','Win','Push','Loss','Simulated W / P / L','Price source'])+'</tr></thead><tbody>')
        for c in row['contracts']:
            p=c['probabilities']
            line=c.get('line')
            odds=c.get('american_odds')
            counts=c['simulation_counts']
            product={'margin':'ATS','total':'Total','moneyline':'ML'}.get(c['product'],c['product'])
            vals=[product,settlement_side(row,c['side']),f'{line:+g}' if line is not None and c['product']=='margin' else f'{line:g}' if line is not None else '—',
                  f'{odds:+g}' if odds is not None else '—',*[f'{p[k]:.2%}' for k in OUTCOMES],
                  ' / '.join(f'{counts[k]:,}' for k in OUTCOMES),c.get('provider') or 'Unspecified']
            h.append('<tr>'+''.join('<td>'+enc(v)+'</td>' for v in vals)+'</tr>')
        h.append('</tbody></table></div>')
    else:
        h.append('<p>No eligible archived lines were available.</p>')
    return ''.join(h)


STYLE = """body{margin:0;color:#1b2734;background:#f3f5f8;font:16px/1.46 system-ui,sans-serif}main{max-width:1360px;margin:auto;padding:28px}header,section{background:#fff;margin-bottom:18px;padding:20px;border:1px solid #d6dee8;border-radius:10px}header{border-top:5px solid #28476a}h1,h2,p{margin:.3em 0 .65em}h1{font-size:2em}h2{font-size:1.25em}.scroll{overflow:auto}table{border-collapse:collapse;width:100%;font-size:14px}th{text-align:left;background:#e8eef5}th,td{padding:8px;border-bottom:1px solid #d7dfe8;vertical-align:top}tr.detail>td{padding-top:0}details{font-size:14px}summary{cursor:pointer;color:#154870}.detail table{font-variant-numeric:tabular-nums;background:#f9fafb}a{color:#164f82}.note{color:#47586c}"""


def render(report):
    rows=report['fixtures']; generated=report['report_generated_at_utc']
    content=['<!doctype html><html lang="en"><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">',
        '<title>December 8 research reconstruction</title><style>'+STYLE+'</style><main><header><h1>December 8 research reconstruction</h1>',
        f'<p><b>{sum(r["status"]=="RETROSPECTIVE" for r in rows)} reconstructed matchups</b> · {len(rows)} observed fixtures · 0 original registered picks · 0 official units</p>',
        '<p>The scheduled run produced zero native forecasts. Every numerical row below was reconstructed after its scheduled start. Forecasts and historic prices are research-only.</p>',
        '<p class="note">The model, simulation and market favorites refer to the winner. The ATS and total columns show the higher win probability at the archived line. Expand a game to see projections, draw counts and both sides. Price observation times are incomplete.</p>',
        f'<p><a href="{REPO}/actions/runs/{ORIGINAL}">Original attempt</a> · <a href="{REPO}/actions/runs/{enc(report["recovery_run_id"])}">Hosted reconstruction</a> · Compiled {enc(generated)}</p></header>']
    for league in LEAGUES:
        subset=[r for r in rows if r['league']==league]
        if not subset:
            continue
        content.append('<section><h2>'+league.upper()+'</h2><div class="scroll"><table><thead><tr>'+''.join('<th>'+t+'</th>' for t in ['PT','Matchup','Disposition','Model favorite','Simulation favorite','Market favorite','ATS','Total'])+'</tr></thead><tbody>')
        for row in subset:
            cells=[stamp(row['start_time_utc']).astimezone(PT).strftime('%I:%M %p').lower().lstrip('0'),
                   row['away_team']+' at '+row['home_team'],row['status'],*cell_values(row)]
            content.append('<tr data-id="'+enc(row['event_id'])+'">'+''.join('<td>'+enc(x)+'</td>' for x in cells)+'</tr>')
            content.append('<tr class="detail"><td colspan="8"><details><summary>Game details · '+enc(row['event_id'])+'</summary>'+info(row)+'</details></td></tr>')
        content.append('</tbody></table></div></section>')
    content.append('<section><h2>Fixture coverage</h2><ul>')
    for league,note in report['coverage_notes'].items():
        content.append('<li><b>'+league.upper()+'</b> · '+enc(note)+'</li>')
    content.append('</ul></section></main></html>')
    return ''.join(content)


class TableReadback(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.rows={}
        self.eid=None
        self.cell=None

    def handle_starttag(self,tag,attrs):
        if tag=='tr':
            self.eid=dict(attrs).get('data-id')
            if self.eid is not None:
                if self.eid in self.rows:
                    raise ValueError('Duplicate visible event')
                self.rows[self.eid]=[]
        if tag=='td' and self.eid:
            self.cell=''

    def handle_data(self,data):
        if self.cell is not None:
            self.cell+=data

    def handle_endtag(self,tag):
        if tag=='td' and self.cell is not None:
            self.rows[self.eid].append(self.cell)
            self.cell=None
        if tag=='tr':
            self.eid=None


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    for k in ('inputs','products','output'):
        parser.add_argument('--'+k,required=True,type=Path)
    args=parser.parse_args()
    inventory,coverage=fixture_inventory(args.inputs)
    sources,warnings=add_forecasts(inventory,args.products)
    rows=sorted(inventory.values(),key=lambda r:(LEAGUES.index(r['league']),stamp(r['start_time_utc']),r['event_id']))
    notes={l:(str(sum(r['league']==l for r in rows))+' observed in the archived provider schedule.') for l in LEAGUES}
    notes['cbb']=(f'{coverage["espn_events"]} ESPN fixtures, {coverage["ncaa_events"]} NCAA entries, '
        f'{coverage["d1_vs_d1"]} Division I pairs and {coverage["outside_d1_pair_scope"]} outside scope. '
        f'{len(coverage["unmatched_ncaa"])} NCAA entries had unresolved identity at original acquisition.')
    notes['cfb']=cfb_scope(args.inputs)
    for league in ['mlb','mls','wnba','nfl']:
        receipt=args.inputs/league/'stage_receipt.json'
        if receipt.is_file():
            notes[league]+=' Original stage disposition '+str(read(receipt).get('status'))+'.'
    report=dict(slate_date=DAY, timezone='America/Los_Angeles',
        original_run_id=ORIGINAL,recovery_run_id=os.getenv('GITHUB_RUN_ID','local-render-test'),
        recovery_run_attempt=os.getenv('GITHUB_RUN_ATTEMPT'),recovery_commit=os.getenv('GITHUB_SHA'),
        report_generated_at_utc=datetime.now(timezone.utc).isoformat(), original_native_forecasts=0,
        original_registered_picks=0,official_units=0, action_authority=False,fixtures=rows,
        coverage_notes=notes,unmatched_ncaa_contest_ids=[str(x.get('contestId')) for x in coverage['unmatched_ncaa']],
        verified_producer_files=sources,verification_issues=warnings)
    out=args.output
    out.mkdir(parents=True,exist_ok=True)
    (out/'card.json').write_text(json.dumps(report,indent=2,allow_nan=False)+'\n')
    with (out/'fixtures.csv').open('w',newline='') as f:
        writer=csv.DictWriter(f,fieldnames=PUBLIC_FIELDS,extrasaction='ignore')
        writer.writeheader()
        for r in rows:
            writer.writerow(dict(r,contracts=json.dumps(r['contracts'],separators=(',',':'))))
    (out/'index.html').write_text(render(report))
    check=TableReadback()
    check.feed((out/'index.html').read_text())
    if set(check.rows)!=set(inventory):
        raise ValueError('Visible inventory differs from frozen source inventory')
    for row in rows:
        visible=check.rows[row['event_id']]
        if len(visible)!=8 or visible[1]!=row['away_team']+' at '+row['home_team'] or visible[2]!=row['status'] or visible[3:]!=cell_values(row):
            raise ValueError('Visible field differs from source for '+row['event_id'])
    with (out/'fixtures.csv').open() as f:
        if [r['event_id'] for r in csv.DictReader(f)] != [r['event_id'] for r in rows]:
            raise ValueError('CSV inventory differs from source')
    outcome=dict(visible_rows_verified=len(check.rows),counts=dict(Counter(r['status'] for r in rows)),
                 disposition_by_league={l:dict(Counter(r['status'] for r in rows if r['league']==l)) for l in LEAGUES},
                 warnings=warnings,files={p:digest(out/p) for p in ('index.html','fixtures.csv','card.json')})
    (out/'verification.json').write_text(json.dumps(outcome,indent=2)+'\n')
    print(json.dumps(outcome,indent=2))


if __name__=='__main__':
    main()
