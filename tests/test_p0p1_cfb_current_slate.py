"""Synthetic calendar and replay contracts; no training or forecast execution."""
import datetime as dt
import json
from pathlib import Path
from unittest.mock import patch

import pandas as pd
import pytest

from scripts import daily_card_workflow as daily
from scripts import prepare_cfb_current as prepare
from scripts import verify_cfb_consumption as replay


DAY = dt.date(2026, 12, 13)
NOW = dt.datetime(2026, 12, 13, 9, tzinfo=dt.timezone.utc)


def current_source():
    rows = []
    for event, start, week, done in (
        (1, '2026-12-12T18:00:00Z', 14, True),
        (2, '2026-12-14T07:59:00Z', 15, False),
        (3, '2026-12-14T08:00:00Z', 1, False),
        (4, '2026-12-15T22:30:00Z', 1, False),
    ):
        rows.append(dict(game_id=event, season=2026, week=week, start_date=start,
                         completed=done, home_division='fbs', away_division='fbs',
                         home_team='TEST_HOME', away_team='TEST_AWAY',
                         home_points=21 if done else None, away_points=17 if done else None))
    frame = pd.DataFrame(rows)
    frame['kick'] = pd.to_datetime(frame.start_date, utc=True)
    return frame


def package():
    return dict(training_cutoff_utc=NOW.isoformat(), forecast_date=DAY.isoformat(),
                covered_dates=[DAY.isoformat()], events=[dict(
                    event_id='CFB:2', season=2026, week=15, slate_date=DAY.isoformat(),
                    start_time_utc='2026-12-14T07:59:00Z', home_team='TEST_HOME', away_team='TEST_AWAY')])


def test_current_date_excludes_future_bowl_week_from_freeze():
    source = current_source()
    before = source.copy(deep=True)
    legacy = prepare.pending_window(source, NOW)
    scoped = prepare.pending_window(source, NOW, DAY)
    assert legacy.week.min() == 1 and scoped.week.tolist() == [15]
    assert scoped.game_id.tolist() == [2]
    finals = source[source.completed & (source.week < int(scoped.week.min()))]
    assert finals.game_id.tolist() == [1]
    pd.testing.assert_frame_equal(source, before)


@pytest.mark.parametrize('day,now,last,following', [
    ('2026-03-08', '2026-03-08T08:00:00Z', '2026-03-09T06:59:59Z', '2026-03-09T07:00:00Z'),
    ('2026-11-01', '2026-11-01T07:00:00Z', '2026-11-02T07:59:59Z', '2026-11-02T08:00:00Z'),
])
def test_pacific_day_boundaries_on_dst_changes(day, now, last, following):
    frame = current_source().iloc[1:3].copy()
    frame['week'] = [15, 1]
    frame['start_date'] = [last, following]
    frame['kick'] = pd.to_datetime(frame.start_date, utc=True)
    result = prepare.pending_window(frame, pd.Timestamp(now), dt.date.fromisoformat(day))
    assert result.game_id.tolist() == [2]


def test_live_date_uses_pacific_clock_and_empty_is_only_empty_window():
    frame = current_source()
    assert prepare.pending_window(frame.iloc[[0, 2, 3]], NOW, DAY).empty
    # UTC is already December 14 while the Pacific slate is still December 13.
    now = pd.Timestamp('2026-12-14T07:30:00Z')
    assert prepare.pending_window(frame, now, DAY).game_id.tolist() == [2]
    for target in ('2026-12-13', dt.datetime(2026, 12, 13), dt.date(2026, 12, 14)):
        with pytest.raises(ValueError, match='LIVE_PACIFIC_DATE_REQUIRED'):
            prepare.pending_window(frame, now, target)
    with pytest.raises(ValueError, match='CLOCK_REQUIRED'):
        prepare.pending_window(frame, dt.datetime(2026, 12, 13), DAY)


@pytest.mark.parametrize('field,value,reason', [
    ('completed', None, 'CLOCK_OR_STATUS'), ('completed', 0, 'CLOCK_OR_STATUS'),
    ('week', 15.5, 'SOURCE_IDENTITY'), ('week', True, 'SOURCE_IDENTITY'),
    ('season', 2025, 'SEASON_MISMATCH'), ('game_id', None, 'SOURCE_IDENTITY'),
    ('home_division', 'unknown', 'DIVISION_AMBIGUITY'),
    ('start_date', '2026-12-14T07:59:00', 'SOURCE_TIMEZONE'),
])
def test_malformed_current_source_refuses(field, value, reason):
    frame = current_source()
    frame[field] = frame[field].astype(object)
    frame.loc[1, field] = value
    with pytest.raises(ValueError, match=reason):
        prepare.pending_window(frame, NOW, DAY)


def test_mixed_duplicate_or_unreviewed_current_slate_refuses():
    frame = current_source().iloc[[1]].copy()
    later = frame.copy()
    later['game_id'] = 20
    later['week'] = 16
    with pytest.raises(ValueError, match='MIXED_OR_DUPLICATE'):
        prepare.pending_window(pd.concat([frame, later]), NOW, DAY)
    with pytest.raises(ValueError, match='MIXED_OR_DUPLICATE'):
        prepare.pending_window(pd.concat([frame, frame]), NOW, DAY)
    frame['slate_date'] = '2026-12-14'
    with pytest.raises(ValueError, match='SLATE_DATE_MISMATCH'):
        prepare.pending_window(frame, NOW, DAY)
    frame = current_source().iloc[[1]].copy()
    frame['week'] = 1
    with pytest.raises(ValueError, match='USE_REGISTERED_WEEK1_SELECTED_ARM'):
        prepare.pending_window(frame, NOW, DAY)


def test_scope_keeps_fcs_source_rows_without_promoting_them():
    frame = current_source().iloc[[1]].copy()
    frame['away_division'] = 'fcs'
    result = prepare.pending_window(frame, NOW, DAY)
    assert result.away_division.tolist() == ['fcs']
    assert result[(result.home_division == 'fbs') & (result.away_division == 'fbs')].empty


def test_daily_producer_passes_its_exact_validated_date(tmp_path):
    class StopBeforePreparation(RuntimeError):
        pass
    with patch.object(daily, 'verify_manifest') as manifest, patch.object(
            daily, 'run', side_effect=StopBeforePreparation) as command:
        with pytest.raises(StopBeforePreparation):
            daily.shared('cfb', DAY.isoformat(), tmp_path/'source', tmp_path/'output')
    manifest.assert_called_once_with(tmp_path/'source/recovery')
    assert command.call_args.args == ('prepare_cfb_current', '--source', tmp_path/'source/recovery',
                                     '--output', tmp_path/'output/packages', '--date', DAY.isoformat())


def test_bad_current_slate_stops_before_model_state_or_fit(tmp_path, monkeypatch):
    from harness import cfb_v1_port as native
    class FrozenDateTime(dt.datetime):
        @classmethod
        def now(cls, tz=None):
            return cls(2026, 12, 13, 9, tzinfo=dt.timezone.utc)
    frame = current_source()
    frame.loc[1, 'week'] = 1
    monkeypatch.setattr(prepare.dt, 'datetime', FrozenDateTime)
    with patch.object(prepare, 'manifest'), patch.object(prepare.pd, 'read_parquet', return_value=frame), \
            patch.object(native, 'build_state') as state, patch.object(prepare, 'make_pipeline') as fit, \
            patch.object(prepare, 'save') as save:
        with pytest.raises(ValueError, match='USE_REGISTERED_WEEK1_SELECTED_ARM'):
            prepare.prepare(tmp_path, tmp_path/'out', DAY)
    state.assert_not_called()
    fit.assert_not_called()
    save.assert_not_called()


def test_consumption_replays_declared_date_and_keeps_legacy_window():
    source, declared = current_source(), package()
    assert replay.package_pending_window(source, declared).week.tolist() == [15]
    legacy = dict(declared)
    legacy.pop('forecast_date')
    assert replay.package_pending_window(source, legacy).week.min() == 1


@pytest.mark.parametrize('changes', [
    {'forecast_date': '2026-12-14'}, {'forecast_date': '20261213'}, {'forecast_date': None},
    {'covered_dates': ['2026-12-13', '2026-12-14']}, {'covered_dates': []},
    {'training_cutoff_utc': '2026-12-13T09:00:00'}, {'events': []},
])
def test_consumption_refuses_tampered_calendar_contract(changes):
    with pytest.raises(ValueError):
        replay.package_pending_window(current_source(), dict(package(), **changes))


@pytest.mark.parametrize('changes', [
    {'event_id': 'CFB:3'}, {'slate_date': '2026-12-14'}, {'week': 14}, {'season': 2025},
    {'start_time_utc': '2026-12-14T08:00:00Z'}, {'home_team': 'TEST_AWAY'},
])
def test_consumption_refuses_foreign_or_retimed_event(changes):
    declared = package()
    declared['events'][0].update(changes)
    with pytest.raises(ValueError, match='SOURCE_EVENT'):
        replay.package_pending_window(current_source(), declared)


def test_consumption_requires_current_date_source_rows():
    with pytest.raises(ValueError, match='FREEZE_WEEK_UNRESOLVED'):
        replay.package_pending_window(current_source().iloc[[0, 2, 3]], package())


def test_consumed_id_tampering_still_refuses_before_state_replay(tmp_path):
    from harness import cfb_v1_port as native
    source = tmp_path/'source'
    history_path = source/'binary/schedules/parquet/history.parquet'
    history_path.parent.mkdir(parents=True)
    history_path.touch()
    (source/'report.json').write_text(json.dumps({'binary_sources': [{'name': 'cfb_current.parquet'}]}))
    declared = dict(package(), consumed_game_ids=['tampered'])
    path = tmp_path/'package.json'
    path.write_text(json.dumps(declared))
    history = current_source().iloc[[0]].copy()
    history['game_id'] = 100
    history['season'] = 2025
    history['start_date'] = '2025-12-12T18:00:00Z'
    history['kick'] = pd.to_datetime(history.start_date, utc=True)
    def parquet(path):
        return history.copy() if Path(path) == history_path else current_source()
    with patch.object(replay, 'manifest'), patch.object(replay.pd, 'read_parquet', side_effect=parquet), \
            patch.object(native, 'build_state') as state, patch.object(replay, 'save') as save:
        with pytest.raises(ValueError, match='CONSUMED_RESULT_SET_MISMATCH'):
            replay.verify(source, path, tmp_path/'output.json')
    state.assert_not_called()
    save.assert_not_called()


@pytest.mark.parametrize('damaged,reason', [
    ('team_state', 'STATE_REPLAY_MISMATCH'), ('model_sha256', 'MODEL_STATE_HASH_MISMATCH'),
])
def test_date_fix_preserves_state_and_model_hash_refusals(tmp_path, damaged, reason):
    from harness import cfb_v1_port as native
    source = tmp_path/'source'
    history_path = source/'binary/schedules/parquet/history.parquet'
    history_path.parent.mkdir(parents=True)
    history_path.touch()
    (source/'report.json').write_text(json.dumps({'binary_sources': [{'name': 'cfb_current.parquet'}]}))
    synthetic_state = {key: {} for key in ('elo', 'ewpf', 'ewpa', 'ewm', 'last', 'last_season')}
    declared = dict(package(), consumed_game_ids=['100', '1'], team_state=synthetic_state,
                    parameters={}, fitted_model={}, model_sha256='0'*64)
    if damaged == 'team_state':
        declared['team_state'] = {'tampered': True}
    path = tmp_path/'package.json'
    path.write_text(json.dumps(declared))
    history = current_source().iloc[[0]].copy()
    history['game_id'] = 100
    history['season'] = 2025
    history['start_date'] = '2025-12-12T18:00:00Z'
    history['kick'] = pd.to_datetime(history.start_date, utc=True)
    def parquet(path):
        return history.copy() if Path(path) == history_path else current_source()
    def synthetic_state_builder(rows, **parameters):
        # Deliberate local names exercise the existing profiler-bound state receipt.
        elo, ewpf, ewpa, ewm, last, last_season = {}, {}, {}, {}, {}, {}
        return None
    with patch.object(replay, 'manifest'), patch.object(replay.pd, 'read_parquet', side_effect=parquet), \
            patch.object(native, 'build_state', synthetic_state_builder), \
            patch.object(replay, 'predict') as infer, patch.object(replay, 'save') as save:
        with pytest.raises(ValueError, match=reason):
            replay.verify(source, path, tmp_path/'output.json')
    infer.assert_not_called()
    save.assert_not_called()


BOWL_DAY = dt.date(2026, 12, 15)
BOWL_CLOCK = pd.Timestamp('2026-12-15T12:30:00Z')


def bowl_source():
    def row(game, phase, week, start, home, away):
        done = phase == 'regular'
        return dict(game_id=game, season=2026, season_type=phase, week=week,
                    home_id=home, away_id=away, home_team=str(home), away_team=str(away),
                    home_division='fbs', away_division='fbs', completed=done,
                    neutral_site=True, conference_game=False, start_time_tbd=False,
                    home_points=21 if done else None, away_points=7 if done else None,
                    start_date=start, kick=pd.Timestamp(start))
    rows = [row(i, 'regular', i, (BOWL_CLOCK - dt.timedelta(weeks=16-i)).isoformat(),
                202 if i%2 else 249, 338 if i%2 else 2084) for i in range(1,16)]
    rows.extend([row(401874403, 'postseason', 1, '2026-12-15T22:30:00Z', 202, 338),
                 row(401874404, 'postseason', 1, '2026-12-16T02:00:00Z', 249, 2084)])
    return pd.DataFrame(rows)


def test_dec15_postseason_is_not_an_opener_and_has_its_own_freeze():
    source = bowl_source()
    assert prepare.pending_window(source, BOWL_CLOCK-dt.timedelta(days=1), DAY+dt.timedelta(days=1)).empty
    data = prepare.calendar_weeks(source, BOWL_DAY, BOWL_CLOCK)
    selected = prepare.pending_window(data, BOWL_CLOCK, BOWL_DAY)
    assert selected.game_id.tolist() == [401874403,401874404]
    assert selected.week.tolist() == [16,16] and selected.provider_week.tolist() == [1,1]
    assert source.week.iloc[-1] == 1 and 'provider_week' not in source
    events = [dict(event_id='CFB:'+str(r.game_id), season=r.season, week=r.week,
                   season_type=r.season_type, provider_week=r.provider_week,
                   neutral_site=True, conference_game=False, home_team=r.home_team,
                   away_team=r.away_team, start_time_utc=r.start_date,
                   slate_date=BOWL_DAY.isoformat()) for r in selected.itertuples()]
    pkg = dict(forecast_date=BOWL_DAY.isoformat(), covered_dates=[BOWL_DAY.isoformat()],
               events=events, training_cutoff_utc=BOWL_CLOCK.isoformat())
    assert replay.package_pending_window(data, pkg).week.tolist() == [16,16]
    events[0]['provider_week'] = 16
    with pytest.raises(ValueError, match='PHASE_IDENTITY'):
        replay.package_pending_window(data, pkg)
    source.loc[15, ['completed','home_points','away_points']] = [True,14,7]
    later = pd.Timestamp('2026-12-16T01:59:00Z')
    data = prepare.calendar_weeks(source, BOWL_DAY, later)
    selected = prepare.pending_window(data, later, BOWL_DAY)
    assert selected.game_id.tolist() == [401874404]
    assert set(data.loc[data.completed & (data.week < selected.week.min()),'game_id']) == set(range(1,16))


@pytest.mark.parametrize('i,field,value', [
    (0,'completed',False), (0,'week',3), (1,'home_points',None),
    (15,'home_id',9999), (15,'start_time_tbd',True), (15,'season_type','other'),
    (15,'week',2), (15,'game_id',401874404), (15,'season_type','regular'),
    (14,'kick',BOWL_CLOCK), (14,'season',2025)])
def test_bowl_phase_requires_explicit_and_ordered_regular_history(i,field,value):
    frame = bowl_source()
    frame.loc[i,field] = value
    with pytest.raises(ValueError, match='CFB_PHASE'):
        prepare.calendar_weeks(frame,BOWL_DAY,BOWL_CLOCK)


@pytest.mark.parametrize('index,field,value', [
    (15, 'home_team', 'renamed'), (15, 'away_team', '202'),
    (15, 'home_id', 249), (15, 'away_id', 202),
    (1, 'home_team', '202'), (0, 'away_team', 'renamed'),
    (15, 'neutral_site', 'False'), (15, 'conference_game', None),
])
def test_bowl_rejects_ambiguous_team_state_and_nonboolean_flags(index,field,value):
    source = bowl_source()
    if field in ('neutral_site', 'conference_game'):
        source[field] = source[field].astype(object)
    source.loc[index, field] = value
    with pytest.raises(ValueError, match='CFB_PHASE_(TEAM_STATE|MATCHUP)_IDENTITY'):
        prepare.calendar_weeks(source, BOWL_DAY, BOWL_CLOCK)
