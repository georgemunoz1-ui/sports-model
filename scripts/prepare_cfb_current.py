#!/usr/bin/env python3
"""Reproduce the incumbent historical features, then assimilate captured 2026 finals."""
import argparse,copy,datetime as dt,hashlib,json,sys
from pathlib import Path
from zoneinfo import ZoneInfo
ROOT=Path(__file__).resolve().parents[1];sys.path.insert(0,str(ROOT))
import numpy as np
import pandas as pd
from sklearn.pipeline import make_pipeline
from sklearn.impute import SimpleImputer
from sklearn.preprocessing import StandardScaler
from sklearn.linear_model import LogisticRegression,Ridge
from models.current.common import save
from models.current.linear import pack,predict
from models.current.cfb import feature_row
from models.nfl.contextual.recovered_inference import digest,utc
from scripts.verify_nfl_weekly_sources import manifest
from pipelines.cards.selection import select


def pending_window(current, now, target=None):
    """Resolve the forecast window before it can choose the training freeze week.

    The current-date path has one Pacific slate and one season/week identity.
    The undated API retains its historical seven-day window for existing callers.
    """
    if not isinstance(now, dt.datetime) or now.tzinfo is None or now.utcoffset() is None:
        raise ValueError('CFB_FORECAST_CLOCK_REQUIRED')
    pacific = ZoneInfo('America/Los_Angeles')
    if target is not None and (type(target) is not dt.date or target != now.astimezone(pacific).date()):
        raise ValueError('LIVE_PACIFIC_DATE_REQUIRED')
    required = {'kick', 'completed', 'week', 'season', 'game_id', 'home_division', 'away_division'}
    if not required.issubset(current.columns):
        raise ValueError('CFB_FORECAST_SOURCE_COLUMNS')
    if (current[['kick', 'completed']].isna().any().any()
            or not isinstance(current['kick'].dtype, pd.DatetimeTZDtype)
            or any(type(value) is not bool for value in current['completed'].tolist())):
        raise ValueError('CFB_FORECAST_SOURCE_CLOCK_OR_STATUS')
    # Parsing with utc=True alone would silently treat a naive source time as UTC.
    if 'start_date' in current:
        for raw, parsed in zip(current['start_date'], current['kick']):
            try:
                stamp = pd.Timestamp(raw)
            except (ValueError, TypeError):
                raise ValueError('CFB_FORECAST_SOURCE_TIMEZONE') from None
            if pd.isna(stamp) or stamp.tzinfo is None or stamp != parsed:
                raise ValueError('CFB_FORECAST_SOURCE_TIMEZONE')
    pending = current[(~current.completed) & (current.kick > now) & (current.kick < now + dt.timedelta(days=7))]
    if target is not None:
        pending = pending[pending.kick.dt.tz_convert(pacific).dt.date == target]
        for field in ('week', 'season', 'game_id'):
            if any(type(value) is not int or value < 1 for value in pending[field].tolist()):
                raise ValueError('CFB_FORECAST_SOURCE_IDENTITY:' + field)
        if (pending.game_id.duplicated().any() or len(set(pending.week)) > 1
                or len(set(pending.season)) > 1):
            raise ValueError('CFB_MIXED_OR_DUPLICATE_FORECAST_SCOPE')
        expected_season = target.year - int(target.month < 3)
        if any(value != expected_season for value in pending.season):
            raise ValueError('CFB_FORECAST_SEASON_MISMATCH')
        if 'slate_date' in pending and any(value != target.isoformat() for value in pending.slate_date):
            raise ValueError('CFB_FORECAST_SLATE_DATE_MISMATCH')
        if not pending[['home_division', 'away_division']].isin(['fbs', 'fcs']).all().all():
            raise ValueError('CFB_FORECAST_DIVISION_AMBIGUITY')
        if ((pending.week == 1) & (pending.home_division == 'fbs') & (pending.away_division == 'fbs')).any():
            raise ValueError('USE_REGISTERED_WEEK1_SELECTED_ARM')
    return pending.copy()


def calendar_weeks(current, target, cutoff):
    """Preserve provider clocks and labels, use season-relative weeks for the opener rule.

    Bowl schedules reset week numbers. Require an ordered, completed regular season
    and an explicit phase, never a date heuristic. The whole first postseason block
    has one freeze, even after early bowls conclude. No change to undated callers.
    """
    if target is None or 'season_type' not in current:
        return current
    day = current.kick.dt.tz_convert('America/Los_Angeles').dt.date == target
    if not day.any():
        return current
    if not current.season_type.isin(['regular', 'postseason']).all():
        raise ValueError('CFB_PHASE_UNKNOWN')
    if current.loc[day, 'season_type'].nunique() != 1:
        raise ValueError('CFB_PHASE_MIXED')
    if current.loc[day, 'season_type'].iloc[0] == 'regular':
        return current
    regular = current[current.season_type == 'regular']
    bowls = current[current.season_type == 'postseason']
    if (regular.empty or current.season.isna().any() or current.season.nunique() != 1
            or current.game_id.duplicated().any() or current.kick.isna().any()
            or any(type(w) is not int or w < 1 for w in current.week.tolist())
            or any(type(v) is not bool or not v for v in regular.completed.tolist())
            or regular[['home_points', 'away_points']].isna().any().any()
            or regular.kick.max() >= min(cutoff, bowls.kick.min())
            or any(type(v) is not bool or v for v in current.loc[day, 'start_time_tbd'].tolist())):
        raise ValueError('CFB_PHASE_UNVERIFIED')
    offset = int(regular.week.max())
    if (offset < 2 or sorted(regular.week.unique()) != list(range(1, offset + 1))
            or set(bowls.week) != {1}):
        raise ValueError('CFB_PHASE_WEEK_SEQUENCE')
    teams = set(regular.home_id) | set(regular.away_id)
    if not (set(current.loc[day, 'home_id']) | set(current.loc[day, 'away_id'])) <= teams:
        raise ValueError('CFB_PHASE_TEAM_WITHOUT_REGULAR_SEASON')
    # The model state is keyed by exact team name. ID membership alone can
    # silently route a renamed team to default Elo and imputed history.
    registry = pd.concat([
        regular[[side + '_id', side + '_team']].set_axis(['id', 'name'], axis=1)
        for side in ('home', 'away')
    ], ignore_index=True)
    for row in current.loc[day].itertuples():
        if (type(row.neutral_site) is not bool or type(row.conference_game) is not bool
                or row.home_id == row.away_id):
            raise ValueError('CFB_PHASE_MATCHUP_IDENTITY')
        for team_id, name in ((row.home_id, row.home_team), (row.away_id, row.away_team)):
            if (type(team_id) is not int or team_id <= 0 or not isinstance(name, str)
                    or not name.strip() or set(registry.loc[registry.id == team_id, 'name']) != {name}
                    or set(registry.loc[registry.name == name, 'id']) != {team_id}):
                raise ValueError('CFB_PHASE_TEAM_STATE_IDENTITY')
    normalized = current.copy()
    normalized['provider_week'] = current.week
    normalized.loc[current.season_type == 'postseason', 'week'] = offset + 1
    return normalized


def prepare(source,output,target=None):
    from harness import cfb_v1_port as C
    manifest(source,'manifest.json');now=dt.datetime.now(dt.timezone.utc)
    current=pd.read_parquet(source/'binary/cfb_current.parquet');current['kick']=pd.to_datetime(current.start_date,utc=True,format='mixed')
    current=calendar_weeks(current,target,now)
    pending=pending_window(current,now,target)
    frames=[pd.read_parquet(p) for p in sorted((source/'binary/schedules/parquet').glob('*.parquet'))]
    hist=pd.concat(frames,ignore_index=True);hist=hist[hist.completed&hist.home_points.notna()&hist.away_points.notna()].copy()
    hist['kick']=pd.to_datetime(hist.start_date,utc=True,format='mixed');hist=hist.sort_values(['kick','game_id'],kind='mergesort').reset_index(drop=True)
    params={'k':28.,'hfa':55.,'regress':.75,'alpha':.4}
    recovered=C.build_state(hist,**params);frozen=pd.read_parquet(ROOT/'data/cfb/model/cfb_v1_features.parquet')
    if recovered.game_id.tolist()!=frozen.game_id.tolist() or not np.allclose(recovered[C.FEATURES],frozen[C.FEATURES],equal_nan=True,rtol=0,atol=1e-10):
        raise ValueError('FROZEN_CFB_FEATURE_REPLAY_MISMATCH')
    finals=current[current.completed&current.home_points.notna()&current.away_points.notna()].copy()
    if (finals.kick>=now).any():raise ValueError('FUTURE_FINAL')
    if len(pending):
        first_week=int(pending.week.min())
        finals=finals[finals.week<first_week].copy()  # Freeze before the forecast week, including midweek refreshes.
    allgames=pd.concat([hist,finals],ignore_index=True).sort_values(['kick','game_id'],kind='mergesort').reset_index(drop=True)
    if allgames.game_id.duplicated().any():raise ValueError('DUPLICATE_CFB_ID')
    captured={};previous=sys.getprofile()
    def capture(frame,event,arg):
        if frame.f_code is C.build_state.__code__ and event=='return':
            for k in ('elo','ewpf','ewpa','ewm','last','last_season'):captured[k]=copy.deepcopy(frame.f_locals[k])
    try:
        sys.setprofile(capture);features=C.build_state(allgames,**params)
    finally:sys.setprofile(previous)
    captured['last']={k:v.isoformat() for k,v in captured['last'].items()}
    cohort=features[(features.home_division=='fbs')&(features.away_division=='fbs')]
    clf=make_pipeline(SimpleImputer(strategy='median'),StandardScaler(),LogisticRegression(C=1,max_iter=2000)).fit(cohort[C.FEATURES],cohort.home_win)
    reg=make_pipeline(SimpleImputer(strategy='median'),StandardScaler(),Ridge(alpha=1)).fit(cohort[C.FEATURES],cohort.home_margin)
    fitted={'winner':pack(clf,'logistic'),'margin':pack(reg,'linear')}
    events=[]
    upcoming=pending[(pending.home_division=='fbs')&(pending.away_division=='fbs')]
    for row in upcoming.to_dict('records'):
        e={'event_id':'CFB:'+str(row['game_id']),'home_team':row['home_team'],'away_team':row['away_team'],'start_time_utc':row['kick'].isoformat(),
            'slate_date':row['kick'].astimezone(ZoneInfo('America/Los_Angeles')).date().isoformat(),'season':int(row['season']),'week':int(row['week']),
            'division_scope':'FBS_VS_FBS','neutral_site':bool(row['neutral_site']),'conference_game':bool(row['conference_game'])}
        if 'provider_week' in row:
            e.update(provider_week=int(row['provider_week']),season_type=row['season_type'])
        # Validate the portable state against the untouched original transform.
        test=dict(row,home_points=0,away_points=0);probe=C.build_state(pd.concat([allgames,pd.DataFrame([test])],ignore_index=True),**params).iloc[-1]
        x=feature_row(captured,e,params)
        if not np.allclose([np.nan if x[k] is None else x[k] for k in C.FEATURES],probe[C.FEATURES].astype(float),equal_nan=True,rtol=0,atol=1e-10):raise ValueError('CURRENT_FEATURE_REPLAY_MISMATCH')
        events.append(e)
    if any(e['week']==1 for e in events):raise ValueError('USE_REGISTERED_WEEK1_SELECTED_ARM')
    report=json.loads((source/'report.json').read_text());receipts=[r for r in report['binary_sources'] if 'cfb' in r['name'] and r['status']=='CAPTURED']
    pkg={'schema':'sports.current_research_package.v1','league':'cfb','model_id':select('cfb',week=2,division='FBS_VS_FBS')['default_model_id'],'captured_at_utc':now.isoformat(),'training_cutoff_utc':now.isoformat(),'ttl_hours':6,'covered_dates':[(now.astimezone(ZoneInfo('America/Los_Angeles')).date()+dt.timedelta(days=i)).isoformat() for i in range(7)],'events':events,'parameters':params,'fitted_model':fitted,'team_state':captured,'feature_names':C.FEATURES,'consumed_game_ids':allgames.game_id.astype(str).tolist(),'model_sha256':digest({'model':fitted,'state':captured,'parameters':params}),'data_grade':'PINNED_HISTORY_PLUS_CURRENT_FBS_SCHEDULE_FINALS','model_lineage':{'historical_feature_rows_replayed':len(recovered),'exact_historical_replay':True,'current_finals_assimilated':len(finals),'training_rows':len(cohort),'current_feature_replay_events':len(events)},'source_fetches':[{'source':r['url'],'sha256':r['sha256'],'fetched_at_utc':r['retrieved_at_utc']} for r in receipts],'limitations':['FBS_VS_FBS_ONLY','NO_CURRENT_QB_OR_PERSONNEL_TRANSFORM_IN_SELECTED_ARM','NO_WAGERING_AUTHORITY'],'action_authority':False,'code_pins':{p:hashlib.sha256((ROOT/p).read_bytes()).hexdigest() for p in ['harness/cfb_v1_port.py','models/current/common.py','models/current/linear.py','models/current/cfb.py','pipelines/cards/adapters/cfb.py']}}
    if target is not None:
        pkg.update(forecast_date=target.isoformat(), covered_dates=[target.isoformat()])
    if 'provider_week' in pending and not pending.empty:
        pkg['limitations'].append('POSTSEASON_BLOCK_RESEARCH_ONLY_NO_BOWL_SPECIFIC_VALIDATION')
        pkg['model_lineage'].update(provider_week=1,season_type='postseason',
                                    season_week=int(pending.week.min()))
    save(output/'cfb/package.json',pkg);print(json.dumps(pkg['model_lineage']));return pkg

if __name__=='__main__':
    p=argparse.ArgumentParser();p.add_argument('--source',type=Path,required=True);p.add_argument('--output',type=Path,required=True);p.add_argument('--date',type=dt.date.fromisoformat);a=p.parse_args();prepare(a.source,a.output,a.date)
