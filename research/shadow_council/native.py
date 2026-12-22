"""Read only eligible native products from the same hosted attempt. No refitting."""
import io
import json
from pathlib import Path
import numpy as np
from models.common import discrete_research as D
from scripts import slate_native as native
from .models import require


def bind(game,receipt,card,day):
    league=card['league']
    require(league==('CFB' if game['league'] in ('FBS','FCS') else game['league'])
            and card['card_date']==day and card['authority']=='SHADOW_ONLY'
            and card['actionable'] is False and card['simulation_count']==100000
            and card['pit_provenance']['source_attestation']['status']=='RAW_BYTES_AND_RECEIPTS_VERIFIED',
            'unverified stage inputs')
    eid=league+':'+game['id']
    selected=[r for r in card['forecasts'] if r['event_id']==eid]
    require(len(selected)==1 and eid in receipt['verified_event_ids'], 'missing verified event')
    r=selected[0]
    require(r['forecast_status']=='FORECAST_GENERATED' and r['action_authority'] is False
            and r['dose']==0 and r.get('market_input',False) is False
            and r.get('diagnostics',{}).get('market_input',False) is False
            and r['input_snapshot_hash'] and r['model_state_config_hash']
            and native.clock(r['start_time_utc'])==native.clock(game['start'])
            and native.clock(card['generated_at_utc'])<native.clock(game['start']), 'native binding')
    for side in ('home','away'):
        names={game[side],game[side[0]+'abbr']}
        require(r[side+'_team'] in names or game[side].startswith(r[side+'_team']+' '), 'team orientation')
    return r


def retained(r,receipt,card,read):
    folder=Path(r['simulation']['draw_directory']).name
    slug=r['event_id'].replace(':','_')
    require(folder in (slug,slug+'.semantic-v2') and '/' not in slug,'draw identity')
    path=Path(receipt['card']).parent/'draws'/folder
    manifest=json.loads(read(str(path/'manifest.json')))

    def array(name):
        key=name+'.npy'
        arr=np.load(io.BytesIO(read(str(path/key),manifest[key])),allow_pickle=False)
        require(arr.shape==(card['simulation_count'],) and arr.dtype.kind in 'iub' and
                np.all(arr>=0),'invalid draw array')
        return arr

    lg=card['league']
    if lg=='MLS':
        home,away=array('home_goals'),array('away_goals')
        prob=[float(x.mean()) for x in (home>away,home<away,home==away)]
    else:
        flags=array('hw' if lg=='MLB' else 'winner_draws')
        require(np.isin(flags,[0,1]).all(),'invalid winner draws')
        p=float(flags.mean())
        prob=[p,1-p]
    labels=[r['home_team'],r['away_team']]+(['Draw'] if lg=='MLS' else [])
    require(abs(prob[labels.index(r['model_winner'])]-r['sim_p'])<1e-12,'winner replay')
    return prob


def products(card,row,review):
    lg=card['league'].lower()
    require(review['parent_card_sha256']==D.digest(card) and review['phase']=='pregame'
            and review['schema']=='sports.cross_league_forecast_review.v1'
            and review['league']==lg, 'wrong review')
    entry,=[v for v in review['rows'] if v['event_id']==row['event_id']]
    require(entry['parent_row_sha256']==D.digest(row) and entry.get('market_input',False) is False
            and (entry['home'],entry['away'],entry['start'])==
                (row['home_team'],row['away_team'],row['start_time_utc']), 'review fixture')
    result={}
    expected={'nhl':'FULL_GAME_OT_SO_PLUS_ONE','mls':'REGULATION_90_STOPPAGE',
              'mlb':'COMPLETED_GAME_EXTRA_INNINGS'}.get(lg,'FULL_GAME_OT')
    for product,market in [('margin','ATS'),('total','OU')]:
        law=entry['products'].get(product)
        if law and law['settlement']==expected and law['league']==lg and law['product']==product:
            D.validate(law)
            result[market]=law
    return result


def parent_stage(base, day, league, parent):
    """Archived variant of scripts.slate_native.stage bound to the producer."""
    from datetime import datetime, timezone
    from .freeze import source
    sha, clock, check = source.sha, native.clock, require
    rid, attempt = parent['run'], parent['attempt']
    folders = list(base.glob(f'evidence-{league}-{day}-{rid}-{attempt}'))
    check(len(folders) == 1, f'{len(folders)} matching stages')
    folder = folders[0].resolve()
    manifest = (folder / 'stage_manifest.json').read_bytes()
    hashes = json.loads(manifest)

    def read(name, expected=None):
        p = (folder / name).resolve()
        check(p.is_relative_to(folder), 'invalid artifact path')
        raw = p.read_bytes()
        check(sha(raw) == hashes[name] and (expected is None or sha(raw) == expected),
              'digest mismatch ' + name)
        return raw

    r = json.loads(read('stage_receipt.json'))
    check(r['schema'] == 'sports.daily_card_stage.v1' and r['stage'] == league and r['date'] == day
          and folder.name == f"evidence-{league}-{day}-{r['run_id']}-{r['run_attempt']}"
          and parent['revision'] == r['code_sha'], 'wrong stage identity')
    check(r['status'] in ('VERIFIED_NATIVE_OUTPUT', 'PARTIAL_NATIVE_OUTPUT') and r['research_only'] is True
          and r['official_units'] == 0 and r['action_authority'] is False and r['market_overlay'] is False,
          'stage not authorized for research import')
    c = json.loads(read(r['card'], r['card_sha256']))
    created = clock(c['generated_at_utc'])
    check(c['league'] == league.upper() and c.get('market_input', False) is False
          and clock(c['as_of_utc']) <= created and clock(r['started_at_utc']) <= created
          <= clock(r['finished_at_utc']) <= datetime.now(timezone.utc), 'invalid stage clock or league')
    provenance = dict(stage=folder.name, manifest_sha256=sha(manifest), code_sha=r['code_sha'],
                      receipt_sha256=hashes['stage_receipt.json'], card_sha256=r['card_sha256'])
    return r, c, read, provenance


def attach(stages,day,game,row,cache,parent=None):
    league='cfb' if game['league'] in ('FBS','FCS') else game['league'].lower()
    try:
        if league not in cache:
            cache[league]=parent_stage(stages,day,league,parent) if parent else native.stage(stages,day,league)
        receipt,card,read,proof=cache[league]
        r=bind(game,receipt,card,day)
        p=retained(r,receipt,card,read)
        row['stage_control']=dict(ML=p)
        row['incumbent']=dict(**proof,model=r['model_id'],created=card['generated_at_utc'],
                              event=r['event_id'],row_sha256=D.digest(r))
        review_path=Path(receipt['card']).with_name('forecast_review.json')
        row['stage_control'].update(products(card,r,json.loads(read(str(review_path)))))
    except (OSError,KeyError,ValueError,TypeError) as exc:
        row['issues'].append('NATIVE: '+str(exc))


def arm(control,market,line):
    if market=='ML':
        return dict(p=control[market],push=0.)
    result=D.price(control[market],line,'HOME' if market=='ATS' else 'OVER')
    denom=result['win']+result['loss']
    if denom>0:
        return dict(p=[result['win']/denom,result['loss']/denom],push=result['push'])
