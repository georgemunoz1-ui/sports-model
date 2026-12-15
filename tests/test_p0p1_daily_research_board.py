import pytest
from scripts.daily_research_board import render, display


def test_blocked_provider_event_remains_visible():
    stage = dict(receipt_status='BLOCKED_OR_FAILED', fixture_rows=[],
                 provider_scope={'fixtures': {'NBA:1': ['date','1','2','Team|A','B','hash']}})
    text = '\n'.join(render({'stages': {'nba': stage}}))
    assert 'B at Team&#124;A' in text and 'HOLD' in text and 'Missing native row' in text


def test_unknown_is_not_an_empty_schedule():
    stage = dict(receipt_status='MISSING_OR_INVALID_ARTIFACT')
    assert 'MISSING_OR_INVALID_ARTIFACT' in render({'stages': {'cfb': stage}})[-1]


def test_away_winner_and_invalid_probability():
    row = dict(winner_draws=100000, home='H', away='A', home_win=.3, home_margin=-5, total=144)
    assert display('cbb', row)[:2] == ('A 70.0%', '-5.00 / 144.00')
    for bad in [True, -1, float('nan'), 1.01]:
        assert display('cbb', dict(row, home_win=bad))[0] == 'HOLD'


def test_held_row_and_duplicate():
    row = dict(event_id='CBB:1', winner_draws=None, reason='VENUE_HOLD')
    stage = dict(fixture_rows=[row])
    assert 'VENUE_HOLD' in render({'stages': {'cbb': stage}})[-1]
    stage['fixture_rows'].append(row)
    with pytest.raises(ValueError, match='DUPLICATE_BOARD_EVENT'):
        render({'stages': {'cbb': stage}})


def test_nfl_distinct_event_key_and_no_invented_products():
    row = dict(event_id='2026_14_PIT_JAX', winner_draws=100000, model_p=.671,
               model_winner='JAX', home='JAX', away='PIT')
    stage = dict(fixture_rows=[row], provider_scope={'fixtures': {'NFL:1': []}})
    text = '\n'.join(render({'stages': {'nfl': stage}}))
    assert 'JAX 67.1% | —' in text and 'Missing native' not in text and 'NO_PICK' in text
