"""Synthetic boundary cases. Never read production scores or register forecasts."""
import json

import numpy as np
import pytest

from models.cfb.joint_empirical_v1 import summarize, simulate
from pipelines.cards.selection import select, SelectionError, CATALOG
from pipelines.margins.mlb import mlb_runline_cover, MarginAdapterError
from scripts.nfl_contract_products import _daily_events


def test_away_win_and_attained_margin_endpoints():
    pairs = np.array([[2, 9], [17, 10], [13, 7], [10, 13]], dtype=np.uint8)
    result = summarize(pairs, 3, 23)
    assert result == summarize(pairs.astype(np.int64), 3, 23)
    assert result['home_margin'] == .75 and result['home_win'] == .5
    assert result['home_cover'] == {'win': .5, 'push': .25, 'loss': .25}
    assert result['margin_quantiles'] == [-7, -7, -3, 6, 7]
    assert result['total_quantiles'] == [11, 11, 20, 23, 27]
    assert result['quantile_method'] == 'inverted_cdf'
    assert result['summary_version'] == 2


def test_original_signed_stream():
    _, meta = simulate([[2, 9], [17, 10], [13, 7]], 'proof-14', n=4096)
    assert meta['seed'] == 4790862254298338162
    assert meta['draw_sha256'] == '168e31892465099329a0cd67ce460448d96ec66753ccda9670ea8b0c4d2bc391'


@pytest.mark.parametrize('bad', [[[3.5, 1]], [[0, -1]], [[True, 6]], [[2**31, 0]],
                                 np.array([[2**31, 1]], dtype=np.float32),
                                 [[np.inf, 0]], [[np.nan, 0]], [2, 3], []])
def test_invalid_fbs_support_refused_before_cast(bad):
    with pytest.raises(ValueError):
        summarize(bad)
    with pytest.raises(ValueError):
        simulate(bad, 'never-cast', n=1)


@pytest.mark.parametrize('home,away', [([2.5], [1.5]), ([1.0000001], [0]),
                                      ([-1], [0]), ([True, 3], [1, 0]),
                                      ([[2, 1]], [1, 3]), ([1], [[1]]),
                                      ([float('nan')], [0]), ([2**53], [0]), (['1'], [0])])
def test_mlb_validate_operands(home, away):
    with pytest.raises(MarginAdapterError, match='SCORE_DRAW_SHAPE|RUN_MARGIN_DRAWS|SIMULATED_MARGIN_NAN'):
        mlb_runline_cover(home, away, event={}, artifact_sha256='a'*64)


@pytest.mark.parametrize('status', ['UNKNOWN', 'HOLD', None, 'BASELINE_VALIDATED_DEFAULT'])
def test_scope_specific_default_status(status):
    catalog = json.loads(CATALOG.read_bytes())
    catalog['profiles']['nfl:winner']['selection_status'] = status
    with pytest.raises(SelectionError, match='INELIGIBLE_DEFAULT'):
        select('nfl', catalog=catalog)


DAY = '2026-11-01'
SUN = dict(event_id='Sun', gameday=DAY, start_time_utc='2026-11-02T01:20:00Z')
MON = dict(event_id='Mon', gameday='2026-11-02', start_time_utc='2026-11-03T01:15:00Z')
CARD = {'forecasts':[{'event_id':'Sun'}]}


def test_nfl_retain_missing_today_exclude_other_days():
    same_day = dict(SUN, event_id='Missing')
    package = {'events': [MON, SUN, same_day]}
    assert _daily_events(package, DAY, CARD) == {'Sun':SUN, 'Missing':same_day}
    assert len(package['events']) == 3


@pytest.mark.parametrize('events,card', [([SUN, SUN], CARD), ([MON], CARD),
                                        ([SUN, MON], {'forecasts':[{'event_id':'Mon'}]}),
                                        ([SUN], {'forecasts': CARD['forecasts'] * 2}),
                                        ([dict(SUN, gameday='2026-11-02')], CARD),
                                        ([dict(SUN, start_time_utc='2026-11-02T01:20:00')], CARD)])
def test_nfl_conflicts(events, card):
    with pytest.raises(ValueError):
        _daily_events({'events':events}, DAY, card)
