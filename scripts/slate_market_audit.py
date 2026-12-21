"""Read-only market diagnostics. No registration, selection or model imports."""
import html
import math


def panels(b, games, markets, qualification, epoch, table, spark):
    out = []
    esc = lambda s: html.escape(str(s))
    def add(title, basis, body):
        out.append(f'<section><small>v2 · {epoch[:10]}</small><h2>{len(out)+1:02}　{title}</h2>'
                   f'<small>{esc(basis)}</small>{body}</section>')

    def heat(x, label):
        color = '#f9ddce' if x > 0 else '#ceece9' if x < 0 else '#eef4f7'
        return f'<b style="background:{color}">{label}</b>'

    def pct(x):
        x = float(x)
        if not 0 <= x <= 1:
            raise ValueError('probability outside support')
        return f'{x:.2%}'

    def match(g):
        return esc(g['league']+' · '+g['away']+' @ '+g['home'])

    def detail(title, heads, data):
        return f'<details><summary>{esc(title)} · {len(data)}</summary>'+table(heads,data)+'</details>'

    pace = {(r['pace_bin'],r['efficiency_bin']):r for r in b['pace']}
    if len(pace)!=9 or sum(int(v['n']) for v in pace.values())!=33:
        raise ValueError('CBB reference partition')
    grid = []
    for p in ('High','Mid','Low'):
        row = [p]
        for e in ('Low','Mid','High'):
            r = pace[p,e]
            v = float(r['mean_error'])
            row.append(heat(v,f"{v:+.1f} · n={int(r['n'])}"))
        grid.append(row)
    add('Pace × efficiency','CBB · Dec 20, 2026 · 33 reconstructed references',
        table(['Pace','Low PPP','Mid PPP','High PPP'],grid)+
        'Final minus projected points. Thirds of trailing five-game pace and combined points per possession. Native use unverified.')

    pairs, flips, margins, close = [], [], [], []
    for r in markets:
        g = games[r['event']]
        if (r['market']=='ML' and r['side']==g['away'] and r.get('fair')
                and r.get('conditional') and r.get('quoted')=='True'):
            p, q = float(r['conditional']), float(r['fair'])
            pairs.append([match(g),esc(r.get('model','')),pct(p),pct(q),f'{100*(p-q):+.2f}'])
    for g in games.values():
        v = g.get('refresh')
        if v and v[4] and 'total' in g['quote']:
            a,m,z = map(float,v[1:4])
            cross = lambda x,y: (x-.5)*(y-.5)<0
            steps = [s for x,y,s in [(a,m,'forecast'),(m,z,'line')] if cross(x,y)]
            flips.append([match(g),pct(a),pct(m),pct(z),esc(' + '.join(steps) or 'none')])
        if g.get('n') and 'home_mean' in g and 'away_mean' in g:
            d = float(g['home_mean'])-float(g['away_mean'])
            if not math.isfinite(d):
                raise ValueError('invalid margin')
            margins.append([match(g),esc(g.get('kind','')),f'{d:+.2f}',int(g['n'])])
        if 'one_score_probability' in g:
            close.append([match(g),pct(g['one_score_probability']),int(g['n'])])

    add('Road team gaps','NFL · 2023–25 · model minus fair market · equal odds treated as even',
        table(['Role','Games','Gap (pp)','Δ Brier'],[
            [esc(r['road_role']),int(r['n']),f"{float(r['mean_gap_pp']):+.2f}",f"{float(r['delta_brier']):+.5f}"] for r in b['roles']])+
        detail('Card · quoted away probabilities, diagnostic only',['Game','Model','Model P','Fair','Gap pp'],pairs))
    add('Refresh crossings','Dec 20, 2026 · four of 34 crossed 50%. Two stayed within 44–56%.',
        table(['Game','Original','Fixed line','Latest','Step'],[
            [esc(r['game']),pct(r['old_over']),pct(r['fixed_over']),pct(r['latest_over']),esc(r['step'])] for r in b['flips']])+
        detail('Card · comparable quoted totals, unconditional P(over)',['Game','Original','Fixed line','Latest','Step'],flips))
    counts = {(r['division'],r['level']):int(r['n']) for r in b['rest']}
    if len(counts)!=32 or sum(counts.values())!=104:
        raise ValueError('NFL reference partition')
    add('Rest by division','NFL · 9–<12 pp gap · 104 games by away division and away rest',
        table(['Division','Opener','<7 days','7 days','>7 days'],[
            [esc(k)]+[f'<b style="background:rgba(25,114,117,{counts[k,j]/(2*max(counts.values()))})">{counts[k,j]}</b>'
             for j in ('opener','<7','7','>7')] for k in sorted({k for k,_ in counts})])+'Counts only. Sparse cells cannot establish an edge.')
    cbb, nhl = [[r for r in b['draws'] if r['league']==lg] for lg in ('CBB','NHL')]
    add('Margin calibration','CBB · Dec 20, 2026 · projected favorite perspective',
        detail('Saved outcomes',['Game','Projected','Final'],[
            [esc(r['game']),f"{abs(float(r['margin'])):.2f}",int(r['actual_margin'])*(1 if float(r['margin'])>0 else -1)] for r in cbb])+
        detail('Card · home margin',['Game','Source','Home minus away','Draws'],margins))
    add('One-unit final margins','NHL · Dec 20, 2026 · seven pregame distributions',
        table(['Game','P(one goal)','Observed'],[[esc(r['game']),pct(r['one_goal_p']),int(r['one_goal'])] for r in nhl])+
        detail('Card · absolute final margin of one point, run or goal',['Game','Probability','Draws'],close))
    score = b['score']
    add('Reliability and resolution','NFL · 368 historical games · eight probability bins',
        table(['Estimate','Reliability error','Raw RES','Adjusted RES'],[
            [name]+[f"{float(score[k+'_'+v]):.5f}" for v in ('reliability','resolution_raw','resolution_penalized')]
            for name,k in [('Archived','native'),('Market','market')]])+
        f"Model minus market Brier {float(score['delta_brier']):+.5f}. Lower loss is better.")
    n = b['nfl']
    rows = [['CBB · '+esc(r['arm']),int(r['n']),f"{float(r['brier']):.5f}",f"{float(r['ll']):.5f}"] for r in b['cbb']]
    rows += [['NFL · '+arm,int(n['n']),f"{float(n['brier_'+arm]):.5f}",f"{float(n['logloss_'+arm]):.5f}"] for arm in ('market','archived','challenger')]
    intervals = []
    for label,r,prefix in [('CBB interaction',next(x for x in b['cbb'] if x['arm']=='pace_eff'),'brier_vs_market'),('NFL slope',n,'brier_minus_market')]:
        lo,hi = float(r[prefix+'_lo']),float(r[prefix+'_hi'])
        intervals.append([label,f'{lo:+.5f}',spark(lo,hi,-.06,.06),f'{hi:+.5f}'])
    add('Market benchmark and qualification','Diagnostic · CBB Dec 20, 2026 and NFL 2024–25',
        table(['Arm','Games','Brier','Log loss'],rows)+
        '<p>95% paired bootstrap intervals for challenger minus market Brier. Negative favors the challenger. CBB resamples games on one known slate. NFL resamples weeks by season.</p>'+
        table(['Arm','Lower','Zero centered','Upper'],intervals)+
        '<p>Neither challenger cleared the market benchmark. No automatic promotion.</p>'+
        (f"Qualification snapshot · {int(qualification['diagnostic_n_games'])} diagnostic games, {int(qualification['diagnostic_n_picks'])} picks." if qualification else 'Qualification receipt unavailable.'))
    return ''.join(out)


def market_readback(result):
    """Report only same-sample pairs from the verified grader, never a promotion."""
    rows = []
    for cell, group in sorted(result['cells'].items()):
        for key, pair in sorted(group['comparisons'].items()):
            names = key.split('+')
            if len(names) != 2 or 'market' not in names:
                continue
            arm = next(n for n in names if n != 'market')
            scores = pair['scores']
            row = dict(cell=cell, arm=arm, **{k:pair[k] for k in ('graded','pending','pushes','frozen')})
            for metric in ('brier','log_loss'):
                value = None
                if pair['graded']:
                    a, b = scores[arm][metric], scores['market'][metric]
                    if isinstance(a, (float,int)) and isinstance(b, (float,int)):
                        value = a-b
                row[metric+'_minus_market'] = value
            rows.append(row)
    return dict(day=result['day'],freeze_sha256=result['freeze_sha256'],
                results_sha256=result['results_sha256'],rows=rows,
                sign='negative favors arm',automatic_promotion=False,action_authority=False)
