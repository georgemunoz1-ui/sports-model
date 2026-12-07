"""Research-only postgame diagnostics from retained discrete margin and total laws.

Compare issued laws against source-bound final scores. The dated mode can read
retained results or acquire public provider results into a fresh directory.
The historical CSV comparison can also include an original local archive.
"""
import argparse
import csv
import hashlib
import io
import json
import math
import sys
from collections import Counter, defaultdict
from datetime import datetime
from pathlib import Path
from statistics import fmean, pstdev
from zipfile import ZipFile

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from scripts.dated_postgame_results import bound_results, capture_board, dated_board, result_identities

PRODUCTS = ('margin', 'total')
# Retained source-specific contract labels. Unknown periods must be mapped before scoring.
SCORE_PERIOD = {
    'FULL_GAME_INCLUDING_OVERTIME': 'full',
    'FULL_GAME_OT': 'full',
    'FULL_GAME_OT_REGULAR': 'full',
    'REGULATION_90_STOPPAGE': 'regulation',
    'Full game including OT': 'full',
    'FULL_GAME_PROVIDER_FINAL_INCLUDING_OT_AND_SO': 'full',
    'REGULATION_90_INCLUDING_STOPPAGE_TIME': 'regulation',
    'Full game incl. OT; integer line can push.': 'full',
    'Combined joint final-score law, incl. OT; integer line can push.': 'full',
    'FULL_GAME_OT_SO_PLUS_ONE': 'full',
    'Full game including OT/shootout +1': 'full',
    'Regulation 90 minutes plus stoppage only': 'regulation',
}
DISPLAY_FIELDS = {'margin': 'spread_forecast', 'total': 'total_forecast'}
LOCAL_FIELDS = {'margin': ('ATS', 'spread_direction'), 'total': ('TOTAL', 'total_direction')}


def sha(data):
    return hashlib.sha256(data).hexdigest()


def records(data):
    return list(csv.DictReader(io.StringIO(data.decode('utf-8-sig'))))


def instant(value):
    return datetime.fromisoformat(value.replace('Z', '+00:00'))


def unique_index(rows, key):
    result = {}
    for row in rows:
        value = row[key]
        if value in result:
            raise ValueError(f'Duplicate {key}: {value}')
        result[value] = row
    return result


def selected_snapshot(row, market, pick):
    """Match the published named side, at its actual source line and settlement."""
    side = pick['snapshot']['side'].upper()
    name = row[side.lower()] if market == 'margin' else side.title()
    line = pick['snapshot']['line']
    contract = f'{name} {line:+g} (' if market == 'margin' else f'{name} {line:g} ('
    return row[DISPLAY_FIELDS[market]].startswith(contract)


def add_issued_nfl_contracts(packet, archive, manifest, row):
    refs = row.get('nfl_contract_receipts') or []
    if isinstance(refs, str):
        refs = json.loads(refs)
    seen = set()
    def bound(ref, kind):
        member, expected = ref[kind + '_path'], ref[kind + '_sha256']
        raw = archive.read(member)
        if manifest.get(member) != expected or sha(raw) != expected:
            raise ValueError('NFL aggregate product evidence hash mismatch')
        return json.loads(raw)
    for ref in refs:
        product = ref['product']
        if product not in PRODUCTS:
            continue
        if row['league'].lower() != 'nfl' or product in seen:
            raise ValueError('Duplicate or misattributed NFL product')
        receipt, law = bound(ref, 'receipt'), bound(ref, 'law')
        q, prob = receipt['quote'], receipt['probabilities']
        d = dict(law)
        identity = d.pop('distribution_sha256')
        expected_identity = sha(json.dumps(d, sort_keys=True, separators=(',', ':'), allow_nan=False).encode())
        if (identity != expected_identity or receipt['model_parent']['distribution_sha256'] != identity
                or receipt['product_key'] != ref['product_key'] or receipt['event_id'] != row['event_id']
                or receipt['product'] != law['product'] or product != receipt['product']
                or receipt['quote'] != ref['quote'] or prob != ref['probabilities']
                or receipt['terms'] != ref['terms'] or receipt['terms']['period'] != law['settlement']
                or receipt['source']['procedure'] != ref['model_id']
                or (q['home'], q['away']) != (row['home'], row['away'])
                or not instant(q['retrieved']) <= instant(receipt['input_cutoff_utc']) <= instant(receipt['issued_utc'])
                < instant(row['start_utc']) or instant(q['event_start']) != instant(row['start_utc'])):
            raise ValueError('NFL aggregate settlement, clock or model binding mismatch')
        add_product(packet, 'hosted', row['event_id'], row['home'], row['away'], product,
                    q['side'], q['line'], law['settlement'], ref['model_id'], prob['win'], prob['push'],
                    law['support'], law['masses'])
        packet['contracts'][-1].update(quote_digest=sha(json.dumps(q, sort_keys=True, separators=(',', ':')).encode()),
                                       product_receipt_sha256=ref['receipt_sha256'])
        seen.add(product)
    return seen


def add_hosted(packet, path):
    with ZipFile(path) as archive:
        board = json.loads(archive.read('board.json'))
        manifest = json.loads(archive.read('manifest.json'))
        reviews = {}
        for row in board:
            if not row['verified_pregame']:
                continue
            member = row['forecast_review']
            if member not in reviews:
                context = json.loads(archive.read(member))
                reviews[member] = (unique_index(context['rows'], 'event_id'), context.get('parent_writer_utc'))
            indexed, issued = reviews[member]
            review = indexed[row['event_id']]
            if 'dated_aggregate' in packet:
                if not issued or instant(issued) >= instant(row['start_utc']) or review.get('timing') != 'PRE_START':
                    raise ValueError(f"Hosted issue time does not prove pregame forecast: {row['event_id']}")
            if (review['home'], review['away']) != (row['home'], row['away']):
                raise ValueError(f"Hosted review team mismatch: {row['event_id']}")
            already_issued = add_issued_nfl_contracts(packet, archive, manifest, row)
            exact = json.loads(row['exact_contracts'])
            for product in PRODUCTS:
                if product in already_issued:
                    continue
                matches = [c for c in exact if c['snapshot']['product'] == product and selected_snapshot(row, product, c)]
                if not matches and product not in review['products']:
                    continue
                if len(matches) != 1:
                    if not any(c['snapshot']['product'] == product for c in exact):
                        continue  # No exact contract at which to settle this product.
                    raise ValueError(f"Missing or ambiguous displayed {product}: {row['event_id']}")
                contract = matches[0]
                s = contract['snapshot']
                law = review['products'][product]
                if (s['home'], s['away'], s['settlement']) != (row['home'], row['away'], law['settlement']):
                    raise ValueError(f"Hosted contract identity mismatch: {row['event_id']}")
                if 'dated_aggregate' in packet:
                    quote_time = s.get('observed') or s.get('retrieved')
                    if not quote_time or instant(quote_time) >= instant(row['start_utc']):
                        raise ValueError(f"Missing pregame quote clock: {row['event_id']}")
                if instant(s['event_start']) != instant(row['start_utc']):
                    raise ValueError(f"Hosted event start mismatch: {row['event_id']}")
                probabilities = contract['probabilities']
                if probabilities.get('half_win', 0) or probabilities.get('half_loss', 0):
                    raise ValueError('Split-stake settlement requires a separate diagnostic')
                add_product(packet, 'hosted', row['event_id'], row['home'], row['away'], product,
                            s['side'], s['line'], s['settlement'], law['model_id'],
                            probabilities['win'], probabilities['push'], law['support'], law['masses'])
                packet['contracts'][-1]['quote_digest'] = sha(json.dumps(s, sort_keys=True, separators=(',', ':')).encode())
        packet['source_hashes']['hosted_aggregate_zip'] = sha(path.read_bytes())


def add_local(packet, path):
    with ZipFile(path) as archive:
        distributions = json.loads(archive.read('board/distributions.json'))
        contracts = defaultdict(list)
        for c in records(archive.read('board/contracts.csv')):
            contracts[(c['event'], c['market'], c['named_side'])].append(c)
        for game in records(archive.read('board/games.csv')):
            event = game['event']
            for product, (market, name) in LOCAL_FIELDS.items():
                if product not in distributions.get(event, {}):
                    continue
                picks = contracts[(event, market, game[name])]
                if len(picks) != 1:
                    raise ValueError(f'Missing or ambiguous local {market}: {event}')
                pick = picks[0]
                law = distributions[event][product]
                add_product(packet, 'local', event, game['home'], game['away'], product,
                            pick['side'], float(pick['line']), pick['settlement'], law['model'],
                            float(pick['law_win']), float(pick['law_push']), law['support'], law['probability'])
        packet['source_hashes']['local_members'] = {
            member:sha(archive.read(member)) for member in ('board/distributions.json','board/contracts.csv','board/games.csv')
        }


def add_product(packet, source, event, home, away, product, side, line, settlement, model,
                p_win, p_push, support, masses):
    f = packet['fixtures'][event]
    if (f['home'], f['away']) != (home, away):
        raise ValueError(f'{source} fixture identity mismatch: {event}')
    if not settlement or not model:
        raise ValueError(f'Missing settlement or model identity: {event}')
    content = {'support':support, 'masses':masses}
    key = sha(json.dumps(content, sort_keys=True, separators=(',', ':')).encode())
    packet['laws'][key] = content
    packet['contracts'].append(dict(source=source, event=event, product=product, side=side.lower(),
        line=line, settlement=settlement, model=model, p_win=p_win, p_push=p_push, law=key))


def freeze(hosted, finals, local=None):
    final_bytes = finals.read_bytes()
    fields = ('event_id','league','home','away','final','home_score','away_score','home_regulation','away_regulation','source_sha256')
    fixtures = unique_index(({k:r[k] for k in fields} for r in records(final_bytes)), 'event_id')
    packet = {'schema':'frozen.postgame.laws.v1', 'fixtures':fixtures, 'contracts':[], 'laws':{},
              'source_hashes':{'finals_csv':sha(final_bytes)}, 'sources':['hosted']}
    add_hosted(packet, hosted)
    if local:
        packet['sources'].append('local')
        add_local(packet, local)
    return packet


def freeze_hosted(aggregate, slate_date, *, results_path=None, capture_dir=None):
    if (results_path is None) == (capture_dir is None):
        raise ValueError('Provide one canonical capture or one fresh output directory')
    identities, scope = dated_board(aggregate, slate_date)
    eligible, unsupported = result_identities(identities)
    if capture_dir is not None:
        results_path = capture_board(eligible, capture_dir)
    fixtures, digest, statuses = bound_results(identities, results_path, unsupported)
    packet = {'schema':'frozen.postgame.laws.v1', 'fixtures':fixtures, 'contracts':[], 'laws':{},
              'source_hashes':{'canonical_observations':digest}, 'sources':['hosted'],
              'dated_aggregate':scope, 'result_dispositions':statuses}
    add_hosted(packet, aggregate)
    return packet


def quantile(law, fraction):
    cumulative = 0.0
    for value, probability in law:
        cumulative += probability
        if cumulative >= fraction:
            return value
    return law[-1][0]


def confidence_band(p):
    for lo, hi in ((0, .5), (.5, .6), (.6, .7), (.7, .8), (.8, .9), (.9, 1.01)):
        if lo <= p < hi:
            return f'{int(100*lo)}–{min(100,int(100*hi))}%'
    raise ValueError(f'Invalid win probability {p}')


def score_contract(c, f, dist):
    is_margin = c['product'] == 'margin'
    if c['side'] not in (('home','away') if is_margin else ('over','under')):
        raise ValueError(f"Unsupported side {c['side']}")
    if f['final'] not in ('True','False'):
        raise ValueError('Finality must be explicit')
    support = dist['support']
    masses = dist['masses']
    if not support or support != sorted(set(support)) or len(support) != len(masses):
        raise ValueError('Law needs ordered, distinct support')
    if not all(math.isfinite(x) for x in support) or not all(math.isfinite(p) and 0 <= p <= 1 for p in masses):
        raise ValueError('Invalid law value or mass')
    if not math.isclose(sum(masses), 1, rel_tol=0, abs_tol=1e-8):
        raise ValueError('Law does not sum to one')
    sign = 1 if c['side'] in ('home','over') else -1
    # The law always uses home minus away or raw total. Signs only orient a contract.
    line = c['line']
    def payoff(x):
        return sign*x + line if is_margin else sign*(x-line)
    law = list(zip(support, masses))
    w = sum(p for x,p in law if payoff(x)>0)
    push = sum(p for x,p in law if payoff(x)==0)
    if not all(math.isclose(a,b,rel_tol=0,abs_tol=1e-8) for a,b in ((w,c['p_win']),(push,c['p_push']))):
        raise ValueError(f"Frozen win/push mass disagrees with law: {c['event']} {c['product']} {c['settlement']}")
    oriented = sorted((sign*x,p) for x,p in law)
    q05,q95 = (quantile(oriented,q) for q in (.05,.95))
    adverse = sum(p for x,p in oriented if x<q05)
    covered = sum(p for x,p in oriented if q05<=x<=q95)
    mean = sum(x*p for x,p in law)
    result = {**c, 'league':f['league'], 'home':f['home'], 'away':f['away'], 'confidence_band':confidence_band(c['p_win']),
              'law_mean':mean, 'sd':sum((x-mean)**2*p for x,p in law)**.5,
              'selected_direction_q05':q05, 'selected_direction_q95':q95, 'lower_tail_mass':adverse,
              'result_source_sha256':f['source_sha256'],
              'central_mass':covered, 'p_loss':max(0,1-w-push), 'status':'PENDING_FINAL',
              'location_basis':'home minus away' if is_margin else 'total points/goals'}
    if f.get('result_status') and f['final'] != 'True':
        result.update(status=f['result_status'], reason=f['result_reason'])
    if f['final']=='True':
        period = SCORE_PERIOD.get(c['settlement'])
        if 'score_period' in f:
            required_period = {'full':'FULL_GAME','regulation':'REGULATION_90'}.get(period)
            if c['settlement'] == 'FULL_GAME_OT_REGULAR' and (f['league'] != 'NFL' or f.get('provider_season_type') != 2):
                return {**result, 'status':'UNSUPPORTED_SETTLEMENT', 'reason':'NFL_REGULAR_SEASON_UNCONFIRMED'}
            if required_period is None or f['score_period'] != required_period:
                return {**result, 'status':'UNSUPPORTED_SETTLEMENT', 'reason':'CONTRACT_AND_FINAL_PERIOD_UNCONFIRMED'}
        if period == 'regulation':
            a,h = int(f['away_regulation']),int(f['home_regulation'])
        elif period == 'full':
            a,h = int(f['away_score']),int(f['home_score'])
        else:
            raise ValueError(f"Unsupported score period: {c['settlement']}")
        actual = h-a if is_margin else h+a
        realized = payoff(actual)
        result.update(status='GRADED', actual=actual, signed_error=mean-actual, absolute_error=abs(mean-actual),
                      selected_direction_actual=sign*actual, graded_margin=realized, realized_loss=realized<0,
                      realized_push=realized==0, below_lower_tail=sign*actual<q05,
                      in_interval=q05<=sign*actual<=q95,
                      lower_cdf_at_outcome=sum(p for x,p in oriented if x<=sign*actual))
    return result


def summarize(rows):
    graded = [r for r in rows if r['status']=='GRADED']
    pending = sum(r['status'] in ('PENDING', 'PENDING_FINAL') for r in rows)
    sample = {'issued':len(rows), 'graded':len(graded), 'pending':pending,
              'ungraded':len(rows)-len(graded), 'dispositions':dict(Counter(r['status'] for r in rows))}
    if not graded:
        return sample
    return {**sample, 'signed_error':fmean(r['signed_error'] for r in graded),
            'mae':fmean(r['absolute_error'] for r in graded),
            'mean_law_sd':fmean(r['sd'] for r in graded),
            'centered_error_sd':pstdev(r['signed_error'] for r in graded) if len(graded)>=2 else None,
            'mean_interval_width':fmean(r['selected_direction_q95']-r['selected_direction_q05'] for r in graded),
            'expected_interval_count':sum(r['central_mass'] for r in graded),
            'observed_interval_count':sum(r['in_interval'] for r in graded),
            'expected_adverse_tail_count':sum(r['lower_tail_mass'] for r in graded),
            'observed_adverse_tail_count':sum(r['below_lower_tail'] for r in graded),
            'expected_losses':sum(r['p_loss'] for r in graded), 'observed_losses':sum(r['realized_loss'] for r in graded),
            'observed_pushes':sum(r['realized_push'] for r in graded)}


def diagnose(packet):
    if packet['schema']!='frozen.postgame.laws.v1':
        raise ValueError('Unsupported frozen law schema')
    for key, law in packet['laws'].items():
        if sha(json.dumps(law, sort_keys=True, separators=(',', ':')).encode()) != key:
            raise ValueError('Frozen law digest mismatch')
    scored = []
    seen = set()
    for c in packet['contracts']:
        key = (c['source'],c['event'],c['product'])
        if key in seen:
            raise ValueError(f'Duplicate reported contract {key}')
        seen.add(key)
        scored.append(score_contract(c,packet['fixtures'][c['event']],packet['laws'][c['law']]))
    # Pool only within the same issue source, sport and target. Include exact-line/side
    # slices and confidence bands, each with its own denominator.
    groups = {}
    for view, more in (('by_product',()),('by_confidence',('confidence_band',)),('by_contract',('side','line','confidence_band'))):
        bins = defaultdict(list)
        keys = ('source','league','product')+more
        for r in scored:
            bins[tuple(r[k] for k in keys)].append(r)
        groups[view] = [{**dict(zip(keys,key)), **summarize(rs)} for key,rs in sorted(bins.items())]
    league_counts = Counter(r['league'] for r in packet['fixtures'].values())
    coverage = []
    for source in packet['sources']:
        for league,n in sorted(league_counts.items()):
            for product in PRODUCTS:
                issued = sum(r['source']==source and r['league']==league and r['product']==product for r in scored)
                coverage.append(dict(source=source, league=league, product=product, scheduled=n,
                                     with_contract=issued, without_contract=n-issued))
    dogs = [r for r in scored if r['source']=='hosted' and r['league']=='CBB' and r['product']=='margin'
            and r['line']>0 and r['p_win']>=.70]
    return {'scope':'Retained margin and total distributions; overlapping sources stay separate.',
            'dated_aggregate':packet.get('dated_aggregate'), 'result_dispositions':packet.get('result_dispositions'),
            'report_status':('NO_ISSUED_CONTRACTS' if not scored else
                             'PARTIAL' if any(r['status'] != 'GRADED' for r in scored) else 'ALL_ISSUED_CONTRACTS_GRADED'),
            'ungraded_fixtures':[{k:f[k] for k in ('event_id','league','result_status','result_reason')} for f in packet['fixtures'].values()
                                 if f['final']!='True' and 'result_status' in f],
            'source_hashes':packet['source_hashes'],
            'research_only':True, 'coverage':coverage, **groups, 'fixture_contracts':scored,
            'cbb_hosted_underdogs_ge70':{**summarize(dogs), 'events':[r['event'] for r in dogs],
               'interpretation':'Retrospective candidate cohort. Loss at the issued spread and a strict miss below the 5th percentile are different events. Expected counts sum marginal probabilities; no independence assumption.'}}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    group=parser.add_mutually_exclusive_group(required=True)
    group.add_argument('--fixture',type=Path,help='Frozen ZIP containing inputs.json')
    group.add_argument('--hosted-aggregate',type=Path,help='Dated aggregate ZIP with board.json and native reviews')
    result_group = parser.add_mutually_exclusive_group()
    result_group.add_argument('--finals',type=Path,help='Original archive finality/score CSV for historical comparison')
    result_group.add_argument('--canonical-results',type=Path,help='Canonical results.json plus sibling raw/<digest>.json')
    result_group.add_argument('--capture-finals',type=Path,help='Fresh directory for read-only canonical provider observations')
    parser.add_argument('--date',help='Required aggregate date (YYYY-MM-DD) for dated hosted postgame diagnostics')
    parser.add_argument('--local-evidence',type=Path,help='Optional original local ZIP; compared as a separate source')
    parser.add_argument('--output',type=Path,required=True)
    args=parser.parse_args()
    if args.fixture:
        if args.finals or args.canonical_results or args.capture_finals or args.date or args.local_evidence:
            parser.error('--fixture cannot be combined with new evidence')
        with ZipFile(args.fixture) as archive:
            packet=json.loads(archive.read('inputs.json'))
    elif args.canonical_results or args.capture_finals:
        if not args.date or args.local_evidence:
            parser.error('Canonical result mode requires --date and a hosted-only aggregate')
        packet=freeze_hosted(args.hosted_aggregate,args.date,results_path=args.canonical_results,capture_dir=args.capture_finals)
    else:
        if not args.finals or args.date:
            parser.error('Use --date with canonical results, or --finals for the archived CSV comparison')
        packet=freeze(args.hosted_aggregate,args.finals,args.local_evidence)
    args.output.write_text(json.dumps(diagnose(packet),indent=2,sort_keys=True,allow_nan=False)+'\n')


if __name__=='__main__':
    main()
