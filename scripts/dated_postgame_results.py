"""Read-only result acquisition or independent replay for one dated aggregate board."""
from collections import Counter
from datetime import date
import hashlib
import json
from pathlib import Path
from zipfile import ZipFile

from scripts import canonical_results


def dated_board(aggregate, slate_date):
    day = date.fromisoformat(slate_date).isoformat()
    with ZipFile(aggregate) as archive:
        if len(archive.namelist()) != len(set(archive.namelist())):
            raise ValueError('Duplicate aggregate archive member')
        manifest = json.loads(archive.read('manifest.json'))
        for name, expected in manifest.items():
            if hashlib.sha256(archive.read(name)).hexdigest() != expected:
                raise ValueError(f'Aggregate member digest mismatch: {name}')
        report = json.loads(archive.read('report.json'))
        board = json.loads(archive.read('board.json'))
    required = {'report.json', 'board.json'} | {r['forecast_review'] for r in board if r['verified_pregame']}
    if not required <= manifest.keys():
        raise ValueError('Unbound aggregate board, report or native forecast review')
    if report.get('schema') != 'sports.daily_card_aggregate.v1' or report['date'] != day:
        raise ValueError('Dated aggregate identity mismatch')
    if not board or report['board_rows'] != len(board):
        raise ValueError('Expected nonempty dated board with exact row count')
    if any(not row['event_id'] for row in board) or len({row['event_id'] for row in board}) != len(board):
        raise ValueError('Missing or duplicate board event identity')
    ids = {r['event_id']: {'event_id':r['event_id'], 'league':r['league'].upper(),
                           'start_time_utc':r['start_utc'], 'home_team':r['home'], 'away_team':r['away']}
           for r in board}
    return ids, {'slate_date':day, 'board_rows':len(board), 'aggregate_status':report['status'],
                 'full_slate_certified':report.get('full_slate_certified') is True,
                 'denominator':'Unique fixtures present in the supplied dated aggregate'}


def result_identities(identities):
    """Classify unsupported IDs identically during capture and offline replay."""
    eligible = []
    unsupported = {}
    for event, fixture in identities.items():
        try:
            canonical_results.source_urls(fixture)
        except (KeyError, ValueError, TypeError) as exc:
            unsupported[event] = str(exc)
        else:
            eligible.append(fixture)
    return eligible, unsupported


def capture_board(eligible, destination):
    canonical_store = Path(__file__).resolve().parents[1] / 'data' / 'grading' / 'canonical'
    if destination.resolve().is_relative_to(canonical_store):
        raise ValueError('Diagnostic capture requires a separate research directory')
    canonical_results.acquire_results(eligible, destination)
    return destination / 'results.json'


def bound_results(identities, observations, unsupported=None):
    unsupported = unsupported or {}
    raw = observations.read_bytes()
    lookup = {}
    for row in json.loads(raw):
        event = row['event_id']
        if event not in identities:
            continue  # A registry capture can legitimately contain several dated slates.
        if event in lookup:
            raise ValueError(f'Duplicate acquired event: {event}')
        lookup[event] = row
    fixtures = {}
    for event, issued in identities.items():
        result = lookup.get(event, {})
        fixture = {'event_id':event, 'league':issued['league'], 'home':issued['home_team'],
                   'away':issued['away_team'], 'final':'False', 'source_sha256':'',
                   'result_status':result.get('status','MISSING_RESULT'),
                   'result_reason':result.get('reason','NO_MATCHING_RESULT_IN_CAPTURE')}
        if event in unsupported:
            fixture.update(result_status='UNSUPPORTED_IDENTITY', result_reason=unsupported[event])
        elif result.get('status') == 'FINAL':
            if (result['league'],result['home_team'],result['away_team']) != (
                    issued['league'],issued['home_team'],issued['away_team']):
                raise ValueError(f'Final and forecast teams or league mismatch: {event}')
            if canonical_results.stamp(result['start_time_utc']) != canonical_results.stamp(issued['start_time_utc']):
                raise ValueError(f'Final and forecast kickoff mismatch: {event}')
            digest = result['source_sha256']
            if len(digest) != 64 or any(ch not in '0123456789abcdef' for ch in digest):
                raise ValueError(f'Invalid final source digest: {event}')
            # The original capture may come from a different runner. Verify its exact
            # archived bytes under the supplied capture, never a path embedded by a caller.
            path = (observations.parent / 'raw' / f'{digest}.json').resolve()
            canonical_results.verify_result_source({**result, 'raw_path':str(path)})
            fixture.update(final='True', away_score=result['away_score'], home_score=result['home_score'],
                           source_sha256=digest, source_url=result['source_url'],
                           fetched_at_utc=result['fetched_at_utc'], score_period=result['score_period'])
            if result['league'] == 'NFL':
                # The canonical winner parser already verifies teams, season, week, kickoff and
                # final score. Phase is a further condition on the regular-season total product.
                events = [game for game in json.loads(path.read_bytes())['events']
                          if str(game.get('id')) == result['provider_event_id']]
                fixture['provider_season_type'] = events[0].get('season', {}).get('type') if len(events) == 1 else None
            if result['score_period'] == 'REGULATION_90':
                fixture.update(away_regulation=result['away_score'], home_regulation=result['home_score'])
        fixtures[event] = fixture
    return fixtures, hashlib.sha256(raw).hexdigest(), dict(Counter(r['result_status'] for r in fixtures.values()))
