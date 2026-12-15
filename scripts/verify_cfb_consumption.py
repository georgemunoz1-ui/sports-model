#!/usr/bin/env python3
"""Prove selected-model state consumption, without waiving the wider CFB gate."""
import argparse, copy, datetime as dt, hashlib, json, sys
from pathlib import Path
from zoneinfo import ZoneInfo
ROOT=Path(__file__).resolve().parents[1];sys.path.insert(0,str(ROOT))
import numpy as np
import pandas as pd
from models.current.cfb import feature_row
from models.current.linear import predict
from models.current.common import save
from models.nfl.contextual.recovered_inference import digest
from scripts.verify_nfl_weekly_sources import manifest


def package_pending_window(current, package):
    """Independently reconstruct the declared calendar scope, then bind its IDs.

    A historical undated package retains the original seven-day replay contract.
    A dated package cannot acquire events or a freeze week from another slate.
    """
    cutoff = pd.Timestamp(package['training_cutoff_utc'])
    if pd.isna(cutoff) or cutoff.tzinfo is None:
        raise ValueError('CFB_PACKAGE_CUTOFF_TIMEZONE')
    if (current[['kick', 'completed']].isna().any().any()
            or not isinstance(current['kick'].dtype, pd.DatetimeTZDtype)
            or any(type(value) is not bool for value in current['completed'].tolist())):
        raise ValueError('CFB_PACKAGE_SOURCE_CLOCK_OR_STATUS')
    for raw, parsed in zip(current['start_date'], current['kick']):
        stamp = pd.Timestamp(raw)
        if pd.isna(stamp) or stamp.tzinfo is None or stamp != parsed:
            raise ValueError('CFB_PACKAGE_SOURCE_TIMEZONE')
    pending = current[(~current.completed) & (current.kick > cutoff) & (current.kick < cutoff + pd.Timedelta(days=7))]
    if 'forecast_date' not in package:
        return pending
    value = package['forecast_date']
    try:
        day = dt.date.fromisoformat(value)
    except (TypeError, ValueError):
        raise ValueError('CFB_PACKAGE_FORECAST_DATE') from None
    pacific = ZoneInfo('America/Los_Angeles')
    if (day.isoformat() != value or day != cutoff.astimezone(pacific).date()
            or package.get('covered_dates') != [value]):
        raise ValueError('CFB_PACKAGE_DATE_COVERAGE')
    pending = pending[pending.kick.dt.tz_convert(pacific).dt.date == day]
    if pending.empty:
        raise ValueError('FREEZE_WEEK_UNRESOLVED')
    for field in ('week', 'season', 'game_id'):
        if any(type(item) is not int or item < 1 for item in pending[field].tolist()):
            raise ValueError('CFB_PACKAGE_SOURCE_IDENTITY:' + field)
    if (pending.game_id.duplicated().any() or len(set(pending.week)) != 1
            or set(pending.season) != {day.year - int(day.month < 3)}):
        raise ValueError('CFB_PACKAGE_MIXED_OR_DUPLICATE_SCOPE')
    if not pending[['home_division', 'away_division']].isin(['fbs', 'fcs']).all().all():
        raise ValueError('CFB_PACKAGE_DIVISION_AMBIGUITY')
    selected = pending[(pending.home_division == 'fbs') & (pending.away_division == 'fbs')]
    if 'season_type' in selected and (selected.season_type == 'postseason').any():
        if 'provider_week' not in selected or set(selected.provider_week) != {1}:
            raise ValueError('CFB_PACKAGE_POSTSEASON_WEEK_BINDING')
    if (selected.week == 1).any():
        raise ValueError('USE_REGISTERED_WEEK1_SELECTED_ARM')
    expected = {'CFB:' + str(row.game_id): row for row in selected.itertuples()}
    events = package['events']
    ids = [event['event_id'] for event in events]
    if len(ids) != len(set(ids)) or set(ids) != set(expected):
        raise ValueError('CFB_PACKAGE_SOURCE_EVENT_CENSUS')
    for event in events:
        source = expected[event['event_id']]
        if 'provider_week' in selected:
            if (event.get('season_type') != source.season_type
                    or type(event.get('provider_week')) is not int or event['provider_week'] != source.provider_week
                    or event.get('neutral_site') is not source.neutral_site
                    or event.get('conference_game') is not source.conference_game):
                raise ValueError('CFB_PACKAGE_PHASE_IDENTITY')
        elif 'provider_week' in event or 'season_type' in event:
            raise ValueError('CFB_PACKAGE_PHASE_IDENTITY')
        stamp = pd.Timestamp(event['start_time_utc'])
        if (type(event['season']) is not int or type(event['week']) is not int
                or pd.isna(stamp) or stamp.tzinfo is None or stamp != source.kick
                or event['slate_date'] != value or event['season'] != source.season
                or event['week'] != source.week or event['home_team'] != source.home_team
                or event['away_team'] != source.away_team):
            raise ValueError('CFB_PACKAGE_SOURCE_EVENT_IDENTITY')
    return pending


def verify(source,package,output):
    from harness import cfb_v1_port as C
    manifest(source,'manifest.json');p=json.loads(package.read_text())
    report=json.loads((source/'report.json').read_text())
    receipts=[r for r in report['binary_sources']if 'current'in r['name']]
    if len(receipts)!=1:raise ValueError('CURRENT_SOURCE_RECEIPT_REQUIRED')
    h=pd.concat([pd.read_parquet(f)for f in sorted((source/'binary/schedules/parquet').glob('*.parquet'))],ignore_index=True)
    h=h[h.completed & h.home_points.notna() & h.away_points.notna()].copy()
    c=pd.read_parquet(source/'binary/cfb_current.parquet');c['kick']=pd.to_datetime(c.start_date,utc=True,format='mixed')
    cutoff=pd.Timestamp(p['training_cutoff_utc'])
    if 'forecast_date' in p:
        from scripts.prepare_cfb_current import calendar_weeks
        raw=c
        c=calendar_weeks(raw,dt.date.fromisoformat(p['forecast_date']),cutoff)
        if 'provider_week' in c:
            regular=raw[raw.season_type=='regular']
            week=int(regular.week.max())+1
            if (not c.loc[raw.season_type=='postseason','week'].eq(week).all()
                    or not c.loc[regular.index,'week'].equals(regular.week)
                    or p['model_lineage'].get('season_week')!=week
                    or p['model_lineage'].get('season_type')!='postseason'
                    or p['model_lineage'].get('provider_week')!=1):
                raise ValueError('CFB_PACKAGE_WEEK_REPLAY')
    pending=package_pending_window(c,p)
    if pending.empty:raise ValueError('FREEZE_WEEK_UNRESOLVED')
    wk=int(pending.week.min());finals=c[c.completed&c.home_points.notna()&c.away_points.notna()&(c.week<wk)].copy()
    if not (finals.kick<cutoff).all():raise ValueError('FUTURE_FINAL')
    rows=pd.concat([h,finals],ignore_index=True);rows['kick']=pd.to_datetime(rows.start_date,utc=True,format='mixed');rows=rows.sort_values(['kick','game_id'],kind='stable')
    if rows.game_id.duplicated().any():raise ValueError('DUPLICATE_RESULT')
    if rows.game_id.astype(str).tolist()!=p['consumed_game_ids']:raise ValueError('CONSUMED_RESULT_SET_MISMATCH')
    def state(data):
        captured={};old=sys.getprofile()
        def capture(frame,event,arg):
            if frame.f_code is C.build_state.__code__ and event=='return':
                for k in ('elo','ewpf','ewpa','ewm','last','last_season'):captured[k]=copy.deepcopy(frame.f_locals[k])
        try:sys.setprofile(capture);C.build_state(data,**p['parameters'])
        finally:sys.setprofile(old)
        captured['last']={k:v.isoformat()for k,v in captured['last'].items()};return captured
    after=state(rows);before=state(rows[rows.season<2026])
    if digest(after)!=digest(p['team_state']):raise ValueError('STATE_REPLAY_MISMATCH')
    if digest({'model':p['fitted_model'],'state':after,'parameters':p['parameters']})!=p['model_sha256']:raise ValueError('MODEL_STATE_HASH_MISMATCH')
    changes=[]
    for e in p['events']:
        new=feature_row(after,e,p['parameters']);old=feature_row(before,e,p['parameters'])
        vals=[new[k]for k in p['feature_names']];prior=[old[k]for k in p['feature_names']]
        actual=predict(p['fitted_model']['winner'],vals);control=predict(p['fitted_model']['winner'],prior)
        changes.append({'event_id':e['event_id'],'loaded_feature_values':new,'feature_sha256':digest(new),'consumed_state_sha256':p['model_sha256'],'changed_features':[k for k in new if new[k]!=old[k]],'current_state_p_home':actual,'historical_only_state_same_head_p_home':control,'p_delta':actual-control})
    result={'scope':'SELECTED_STATE_RESULT_SET_REPLAY_AND_NUMERICAL_INPUT_BINDING','status':'PASS','created_at_utc':dt.datetime.now(dt.timezone.utc).isoformat(),'source_manifest_sha256':hashlib.sha256((source/'manifest.json').read_bytes()).hexdigest(),'package_sha256':hashlib.sha256(package.read_bytes()).hexdigest(),'parent_team_state_sha256':digest(before),'successor_team_state_sha256':digest(after),'eligible_current_finals':len(finals),'excluded_current_week':wk,'eligible_current_ids':finals.game_id.astype(str).tolist(),'event_traces':changes,'broader_assimilation_acceptance':'HOLD_ROSTER_TRANSFER_DEPTH_IDENTITY_AND_PROVIDER_SCHEDULE_LINEAGE','historical_source_publication_time':'UNPROVEN','official_release_eligible':False,'action_authority':False}
    save(output,result);return result


if __name__=='__main__':
    a=argparse.ArgumentParser();a.add_argument('--source',type=Path,required=True);a.add_argument('--package',type=Path,required=True);a.add_argument('--output',type=Path,required=True);p=a.parse_args();r=verify(p.source,p.package,p.output);print(json.dumps({k:v for k,v in r.items()if k not in ['event_traces','eligible_current_ids']},indent=2))
