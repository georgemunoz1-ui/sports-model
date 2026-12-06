"""Independent closing-consensus SOURCE rows. No authenticated H2 or executable quote.

These are publisher originals, not a claim that bytes from Mendeley's distribution
were compared. The source's displayed game date is never a quote observation clock.
"""
import csv
import gzip
import hashlib
import io
import json
import math
from collections import Counter, defaultdict
from datetime import date, datetime, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

DATA = Path(__file__).resolve().parents[2] / 'data/research/closing_benchmark_sources_20261205'
PUBLISHER = 'https://betbetter.world/studies/'
ARCHIVE_DOI = '10.17632/5mygfmbjsj.1'
FILES = {
    'NFL': ('nfl-home-field-2026','03502d6e86234cb8c5183fbb9c0302eebeb57deba43b0ecba5d3af0ef49c0b96'),
    'CFB': ('ncaaf-favourites-2026','260c78df3840aba57e494901a6ca3f65fb874a677d62abefeaba19ae7dff17cf'),
    'NHL': ('nhl-home-ice-2026','c1411732e71679c1b551fb2411b320e95b3aada6bb1e254ca0746f4a02967465'),
    'MLB': ('mlb-favourites-2026','491c38426adca59c8605bd441f890b755286e088e00a71a51340971c45f1dcc3'),
    'WNBA': ('wnba-favourites-2026','0ffb5efff5765582a128a504a2d7a7367649b0397be2ca418727967cbd4d70ae'),
    'NBA': ('nba-back-to-backs-2021-2026','d479fd6b16efb5c6931adb996737185e9b599e7db9ec7d5852080d29279287c0'),
    'CBB': ('college-basketball-home-court-2024-25','b58267935593e97a2be9210908baa5322a0943f20d01d03094adf9fb9dfae883'),
    'MLS': ('soccer-draws-2026','3635ee6e2addc46f2047a766664e90f6d09a94a25be467e807e4a871f35e391b'),
}
SOURCE_COHORT = 'RETROSPECTIVE_PUBLISHER_CLOSING_CONSENSUS'
NBA_RUN = 'nba-efficiency-20261023T100514Z-3545fd54'
NBA_MODELS = ('nba.initial_causal_score.cutoff_aligned_refit.control.v1',
              'nba.possession_efficiency.research.v2','nba.possession_efficiency.joint.research.v2')
SWARM_DIGEST = 'c91e7b49a1e0f86eacc4d711e5bbe6e80457dc0521f28c11eee345f084c8d8c7'
NBA_COMPONENTS = {
    'schedule': ('workers/nba/inputs/nba-bound-regular-season-v2.json','03cc0ad82c649c9852414854989a00bf5f323d7b161de280d7feb08434b2d3de'),
    'eff': ('runs/nba-efficiency-cutoff-v3/efficiency/predictions.json','364eaafb5e5405080a5e8eb2a8bcda1e07e93fba8cf92df79541eb11dfecad06'),
    'joint': ('runs/nba-efficiency-cutoff-v3/joint/predictions.json','1d442121366d78f12e055f6bc90b1679569fa9b3f2799cf96595ad1fb4961fd8'),
}
NBA_PANEL_HASH = 'acab2971bbbc7a2dfe999cc62965c29e54ca53480dc72891fbed43a60f020e46'
EAST, WEST = ZoneInfo('America/New_York'), ZoneInfo('America/Los_Angeles')


def _check(ok, message):
    if not ok:
        raise ValueError(message)


def _hash(raw):
    return hashlib.sha256(raw).hexdigest()


def _p(raw):
    p = float(raw)
    _check(math.isfinite(p) and 0<=p<=1,'INVALID_PROBABILITY')
    return p


def _load(directory, filename, digest):
    path = Path(directory)/filename
    data = path.read_bytes() if path.is_file() else gzip.decompress(Path(str(path)+'.gz').read_bytes())
    _check(_hash(data)==digest,'SOURCE_DIGEST_MISMATCH:'+filename)
    return data


def load_benchmark_rows(source_dir=None):
    """Return publisher-sourced market/final records; no native admission or invented event ID."""
    rows=[]
    for sport,(slug,digest) in FILES.items():
        data=_load(source_dir or DATA,slug+'.csv',digest)
        for idx,r in enumerate(csv.DictReader(io.StringIO(data.decode('utf-8-sig'))),start=2):
            if sport=='MLS' and r['league']!='MLS':
                continue
            day=r.get('date_utc') or r['date']
            _check(date.fromisoformat(day).isoformat()==day,'INVALID_SOURCE_DATE')
            home,away=r.get('home_team') or r['home'],r.get('away_team') or r['away']
            h,a = int(r['home_goals'] if sport=='MLS' else r['home_score']),int(r['away_goals'] if sport=='MLS' else r['away_score'])
            ph=_p(r.get('home_no_vig_close_prob') or r['home_chance'])
            count=int(r.get('n_books') or r['books'])
            outcome='HOME' if h>a else 'AWAY' if a>h else 'DRAW'
            _check(min(h,a)>=0 and home and away and home!=away and count>=3,'INVALID_FIXTURE_OR_BOOK_COUNT')
            if sport=='MLS':
                pd,pa=map(_p,(r['draw_chance'],r['away_chance']))
                _check(abs(ph+pd+pa-1)<=0.0002 and r['result']=={'HOME':'H','AWAY':'A','DRAW':'D'}[outcome],
                       'INVALID_THREE_WAY_RESULT')
            else:
                pd,pa=None,None
                _check(int(r['home_won'])==int(h>a),'OUTCOME_DISAGREES_WITH_SCORES')
            rows.append(dict(sport=sport,model=None,event_id=None,source_event_ref=f'{digest}:{idx}',
                market='moneyline',target='THREE_WAY_REGULATION' if sport=='MLS' else 'BINARY_DECISIVE',
                source_cohort=SOURCE_COHORT,source_date=day,source_date_basis='UTC_GAME_DATE' if 'date_utc' in r else 'PUBLISHER_GAME_DATE',
                home=home,away=away,home_score=h,away_score=a,p_market=ph,p_draw=pd,p_away=pa,outcome=outcome,
                book_count=count,source_sha256=digest,source_csv_row=idx,source_url=PUBLISHER+'data/'+slug+'.csv',
                source_scope=r.get('stage') or 'PUBLISHER_STUDY_SAMPLE',source_clock=None,book=None,
                price=None,clock_status='NO_PER_GAME_PROVIDER_OBSERVATION',native_status='NO_NATIVE_FORECAST_BOUND',
                snapshot_definition='MEAN_OF_PER_BOOK_NORMALIZED_PROBABILITIES',source_eligible=True,source_reasons=[]))
    # Identical source date/team orientation is ambiguous without IDs (e.g. MLB doubleheaders).
    census=Counter((r['sport'],r['source_date'],r['home'],r['away']) for r in rows)
    for r in rows:
        if census[r['sport'],r['source_date'],r['home'],r['away']]>1:
            r['source_reasons'].append('AMBIGUOUS_DATE_AND_TEAMS_MULTIPLE_ROWS')
        if r['target']=='BINARY_DECISIVE' and r['outcome']=='DRAW':
            r['source_reasons'].append('TIE_EXCLUDED_FROM_DECISIVE_BINARY_SCORE')
        r['source_eligible']=not r['source_reasons']
    return rows


def _index_unique(rows):
    out={}
    for r in rows:
        eid=r['event_id']
        _check(eid not in out,'DUPLICATE_NATIVE_EVENT:'+eid)
        out[eid]=r
    return out


def compile_nba_panel(extracted_dir):
    """Rebuild normalized model rows + schedule multiplicities from pinned October archive members."""
    o={k:json.loads(_load(extracted_dir,fn,d)) for k,(fn,d) in NBA_COMPONENTS.items()}
    games=_index_unique(o['schedule']['score_history'])
    eff=_index_unique(o['eff']);joint=_index_unique(o['joint'])
    _check(set(eff)==set(joint),'NATIVE_ARM_CENSUS_MISMATCH')
    def game_key(g):
        t=datetime.fromisoformat(g['start_time_utc']);_check(t.utcoffset() is not None,'MISSING_START_OFFSET')
        return t.astimezone(WEST).date().isoformat(),g['home_team'],g['away_team']
    counts=Counter(game_key(g) for g in games.values())
    rows=[]
    for eid in sorted(eff):
        e,j,g=eff[eid],joint[eid],games[eid]
        _check(g['final'] is True and e['start_time_utc']==j['start_time_utc']==g['start_time_utc'] and
               e['baseline']==j['baseline'] and e['season']==j['season']==g['season'],'NATIVE_PARENT_IDENTITY')
        h,a=g['home_score'],g['away_score']
        _check(h!=a and all((v['actual_home_win'],v['actual_home_margin'],v['actual_total'])==
                            (int(h>a),h-a,h+a) for v in (e,j)), 'NATIVE_FINAL_DISAGREES')
        arms=[e['baseline'],e['challenger'],j['challenger']]
        _check(tuple(v['model_id'] for v in arms)==NBA_MODELS and all(v['event_id']==eid for v in arms),
               'NATIVE_MODEL_IDENTITY')
        k=game_key(g)
        rows.append(dict(event_id=eid,home=g['home_team'],away=g['away_team'],home_id=g['home_id'],away_id=g['away_id'],
                         home_score=h,away_score=a,start=g['start_time_utc'],slate=k[0],native_count_for_key=counts[k],
                         p_models=[_p(v['p_home']) for v in arms],source_score_refs=[x['sha256'] for x in g['sources']]))
    return (json.dumps(rows,sort_keys=True,separators=(',',':'))+'\n').encode()


def _join_oos(source_rows, panel, *, sport, models, run, local_game_date):
    """Audit every native replay fixture; admit only bidirectionally unique team, date AND score joins.

    Deliberately no fuzzy matches, inferred time zones/aliases or use of scores to
    break competing identities. Require the same East/West US calendar date.
    """
    idx=defaultdict(list)
    for r in source_rows:
        if r['sport']==sport:
            idx[(r['source_date'],r['home'],r['away'])].append(r)
    result=[]
    for r in panel:
        day=r['slate']; t=datetime.fromisoformat(r['start'])
        expected_date=day if local_game_date else t.astimezone(timezone.utc).date().isoformat()
        k=(expected_date,r['home'],r['away']); candidates=idx[k]
        reason=None
        if r['native_count_for_key']!=1 or len(candidates)>1: reason='AMBIGUOUS_FIXTURE'
        elif local_game_date and day!=t.astimezone(EAST).date().isoformat(): reason='SOURCE_LOCAL_DATE_AMBIGUOUS'
        elif not candidates: reason='NO_EXACT_SAME_DATE_AND_ORIENTED_TEAMS'
        elif not candidates[0]['source_eligible']: reason='SOURCE_ROW_INELIGIBLE'
        elif (r['home_score'],r['away_score'])!=(candidates[0]['home_score'],candidates[0]['away_score']):
            reason='INDEPENDENT_ORIENTED_FINAL_DISAGREES'
        hit=None if reason else candidates[0]
        for model,prob in zip(models,r['p_models'],strict=True):
            result.append(dict(sport=sport,model=model,event_id=r['event_id'],home=r['home'],away=r['away'],
                slate=day,start=r['start'],native_run=run,p_model=prob,
                p_market=hit['p_market'] if hit else None,outcome=int(r['home_score']>r['away_score']),
                source_event_ref=hit['source_event_ref'] if hit else None,
                delta_brier=((prob-int(r['home_score']>r['away_score']))**2-
                             (hit['p_market']-int(r['home_score']>r['away_score']))**2) if hit else None,
                source_scope='REUSED_HISTORICAL_OOS_RECONSTRUCTION',source_cohort=sport+'_RECONSTRUCTED_OOS_VS_PUBLISHER_CLOSE',
                historical_pit_authenticated=False,source_clock=None,native_archive_sha256=SWARM_DIGEST,
                settlement='FULL_GAME_OT_WINNER',status='EXCLUDED' if reason else 'ADMITTED_RETROSPECTIVE_ONLY',
                reasons=[reason] if reason else []))
    return result


def join_nba_oos(source_rows, panel):
    return _join_oos(source_rows,panel,sport='NBA',models=NBA_MODELS,run=NBA_RUN,local_game_date=True)


def load_nba_oos_rows(source_rows=None, *, panel_dir=None):
    panel=json.loads(_load(panel_dir or DATA,'nba-oos-panel.json',NBA_PANEL_HASH))
    return join_nba_oos(load_benchmark_rows() if source_rows is None else source_rows,panel)

CFB_RUN = 'cfb-efficiency-20261023T095215Z-b1d678e9'
CFB_MODELS = ('cfb.fbs.elo_form_logit_ridge.v1_0.shadow.reconstructed_2024fit',
              'cfb.fbs.matchup_efficiency.v1.research','cfb.fbs.matchup_efficiency.joint.v1.research')
CFB_COMPONENTS = {
    'schedule': ('retained-inputs/2388945bd76e55b2adf97bf388b01912d9236da2a7cd2a34d50df12af401c727/cfb-bound-v1.json',
                 '2388945bd76e55b2adf97bf388b01912d9236da2a7cd2a34d50df12af401c727'),
    'eff': ('runs/cfb-efficiency-20261023-v1/efficiency/predictions.json',
            'beedfdc10a5513eb50057533125951465f842e5e96228a37731863afd47184fb'),
    'joint': ('runs/cfb-efficiency-20261023-v1/joint/predictions.json',
              '7ddf573aa26891edd4a6cabeb08135ce32ae0a52ff2bbf6044b26bff781cd9e7'),
}
CFB_TEAMS_URL='https://site.api.espn.com/apis/site/v2/sports/football/college-football/teams?limit=1000'
CFB_TEAMS_HASH='a1f7a09fa76786c707265ae507c45295bebead75d7651b41dd42ccfeea2f8917'
CFB_PANEL_HASH='e2bb7884a081cc52a0c3b91466b20d1f4ce6dbb538fbfd257525f633529c7299'


def compile_cfb_panel(extracted_dir, espn_team_file):
    """Project only the already-exercised 2026 season, the source study's year."""
    o={k:json.loads(_load(extracted_dir,fn,d)) for k,(fn,d) in CFB_COMPONENTS.items()}
    raw=Path(espn_team_file).read_bytes()
    _check(_hash(raw)==CFB_TEAMS_HASH,'CFB_TEAM_DIRECTORY_DIGEST_MISMATCH')
    team_list=[x['team'] for s in json.loads(raw)['sports'] for l in s['leagues'] for x in l['teams']]
    teams={x['id']:x for x in team_list}
    _check(len(teams)==len(team_list),'AMBIGUOUS_TEAM_ID')
    games=_index_unique([g for g in o['schedule']['games'] if g['season']==2026])
    eff,joint=(_index_unique([r for r in o[k] if r['season']==2026]) for k in ('eff','joint'))
    _check(set(eff)==set(joint),'NATIVE_ARM_CENSUS_MISMATCH')
    counts=Counter((g['start_time_utc'][:10],g['home_id'],g['away_id']) for g in games.values())
    rows=[]
    for eid in sorted(eff):
        e,j,g=eff[eid],joint[eid],games[eid]
        _check(g['completed'] is True and e['start_time_utc']==j['start_time_utc']==g['start_time_utc'] and
               g['season_type']=='regular' and e['baseline']==j['baseline'],'CFB_NATIVE_PARENT_IDENTITY')
        h,a=g['home_points'],g['away_points']
        _check(h!=a and all((v['actual_home_win'],v['actual_home_margin'],v['actual_total'])==
                    (int(h>a),h-a,h+a) for v in (e,j)),'CFB_NATIVE_FINAL_DISAGREES')
        arms=[e['baseline'],e['challenger'],j['challenger']]
        _check(tuple(v['model_id'] for v in arms)==CFB_MODELS and all(v['event_id']==eid for v in arms),
               'CFB_NATIVE_MODEL_IDENTITY')
        names=[]
        for side in ('home','away'):
            team=teams.get(str(g[side+'_id']))
            # No fuzzy aliases. Refuse names when the school and ID don't both bind.
            names.append(team['displayName'] if team and team['location']==g[side+'_team'] else None)
        start=datetime.fromisoformat(g['start_time_utc'])
        count=counts[start.astimezone(timezone.utc).date().isoformat(),g['home_id'],g['away_id']]
        rows.append(dict(event_id=eid,home=names[0],away=names[1],home_id=g['home_id'],away_id=g['away_id'],
                         source_home_school=g['home_team'],source_away_school=g['away_team'],
                         home_score=h,away_score=a,start=g['start_time_utc'],slate=start.astimezone(WEST).date().isoformat(),
                         p_models=[_p(v['p_home']) for v in arms],native_count_for_key=count))
    return (json.dumps(rows,sort_keys=True,separators=(',',':'))+'\n').encode()


def load_cfb_oos_rows(source_rows=None, *, panel_dir=None):
    panel=json.loads(_load(panel_dir or DATA,'cfb-oos-panel.json',CFB_PANEL_HASH))
    return _join_oos(load_benchmark_rows() if source_rows is None else source_rows,panel,
                     sport='CFB',models=CFB_MODELS,run=CFB_RUN,local_game_date=False)
