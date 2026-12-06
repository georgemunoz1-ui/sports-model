from collections import Counter
import hashlib
import pytest
from pipelines.cards import close_benchmark_source as C


def test_publisher_census_keeps_benchmark_identity_and_soccer_draws():
    rows=C.load_benchmark_rows()
    assert len(rows)==10137==len(set(r['source_event_ref'] for r in rows))
    assert {r['sport'] for r in rows}==set(C.FILES)
    assert all(r['event_id'] is None and r['model'] is None and r['source_clock'] is None
               and r['native_status']=='NO_NATIVE_FORECAST_BOUND' for r in rows)
    mls=[r for r in rows if r['sport']=='MLS']
    assert Counter(r['outcome'] for r in mls)=={'HOME':74,'AWAY':50,'DRAW':58}
    assert all(r['target']=='THREE_WAY_REGULATION' and r['p_draw'] is not None for r in mls)
    assert sum(not r['source_eligible'] for r in rows if r['sport']=='MLB')==468


def test_native_matches_verify_provenance_without_counting_arms_as_games():
    rows=C.load_nba_oos_rows()
    ok=[r for r in rows if r['status']=='ADMITTED_RETROSPECTIVE_ONLY']
    assert len(rows)==2458*3 and len(ok)==2068*3 and len({r['event_id'] for r in ok})==2068
    assert set(C.NBA_MODELS)=={r['model'] for r in ok}
    assert len({r['source_event_ref'] for r in ok})==2068
    assert all(r['source_clock'] is None and r['historical_pit_authenticated'] is False and r['reasons']==[]
               for r in ok)
    assert all(r['delta_brier'] is None for r in rows if r['status']=='EXCLUDED')


def test_no_join_by_day_team_alone_or_score_based_ambiguity_resolution():
    source=dict(sport='NBA',home='Alpha',away='Bravo',home_score=110,away_score=100,
                source_date='2024-11-13',source_eligible=True,p_market=.56,source_event_ref='source:4')
    panel=dict(event_id='NBA:X',slate='2024-11-13',start='2024-11-14T02:00:00Z',
               home='Alpha',away='Bravo',home_score=110,away_score=100,native_count_for_key=1,
               p_models=[.7,.66,.63])
    for sources, override,reason in [
        ([dict(source,away_score=101)],{},'INDEPENDENT_ORIENTED_FINAL_DISAGREES'),
        ([source,dict(source,away_score=101)],{},'AMBIGUOUS_FIXTURE'),
        ([source],dict(native_count_for_key=2),'AMBIGUOUS_FIXTURE'),
        ([dict(source,home='Bravo',away='Alpha')],{},'NO_EXACT_SAME_DATE_AND_ORIENTED_TEAMS'),
        ([source],dict(start='2024-11-14T06:00:00Z'),'SOURCE_LOCAL_DATE_AMBIGUOUS'),
    ]:
        result=C.join_nba_oos(sources,[dict(panel,**override)])
        assert all(r['reasons']==[reason] and r['p_market'] is None and r['delta_brier'] is None for r in result)


def test_only_pinned_input_bytes_are_read(tmp_path):
    p=tmp_path/'source.csv';p.write_text('a,b\n1,2\n')
    proof=hashlib.sha256(p.read_bytes()).hexdigest()
    p.write_text('a,b\n1,3\n')
    with pytest.raises(ValueError,match='SOURCE_DIGEST_MISMATCH'):
        C._load(tmp_path,p.name,proof)


def test_common_control_cohort_has_one_observation_per_fixture_and_no_2025_cfb_evaluation():
    src=C.load_benchmark_rows()
    cfb=C.load_cfb_oos_rows(src)
    ok=[r for r in cfb if r['status']=='ADMITTED_RETROSPECTIVE_ONLY']
    assert len(cfb)==334*3 and len(ok)==270*3
    assert len({r['source_event_ref'] for r in ok})==270
    assert set(C.CFB_MODELS)=={r['model'] for r in ok}
    assert all(r['slate'].startswith('2026-') and not r['historical_pit_authenticated'] for r in cfb)
    combined=[r for r in C.load_nba_oos_rows(src)+cfb if r['model'] in (C.NBA_MODELS[0],C.CFB_MODELS[0])
              and r['status']=='ADMITTED_RETROSPECTIVE_ONLY']
    assert len(combined)==len({r['event_id'] for r in combined})==2338
