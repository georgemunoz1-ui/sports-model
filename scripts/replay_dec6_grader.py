#!/usr/bin/env python3
"""Regrade frozen December 6 receipts on private registry copies. No network or inference."""
import argparse
from collections import Counter
from contextlib import chdir
import hashlib
import json
import os
from pathlib import Path
import shutil
import sys
import tempfile
import zipfile

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO))
from scripts.canonical_forecasts import grade
from scripts.canonical_results import acquire_results
from scripts.register_mlb_calibration import digest

CANONICAL = REPO / 'data/grading/canonical'
FIXTURE = REPO / 'tests/fixtures/dec06_grader'
REGISTRY_SHA = '12c78eb5ed6ebe45decf255589632266c8e26edcc8a48f76a937343025a4b5be'
FAILED_RESULTS_SHA = 'bd308122bdc583e3bf8f69be37c73a61d27448a01404573f6b21b1c1b25774e4'
MANIFEST_SHA = '31c21d1a0061147ed177c58a330e3f77f6341e7910bb3e447173080c61cc5e54'
LEAGUE_ERRORS = {'NBA': 31, 'NHL': 21, 'CFB': 8, 'NFL': 4}
UNREGISTERED = {'NBA:401937096', 'NHL:401892871'}
DATE = '2026-12-06'


def check(condition, message):
    if not condition:
        raise ValueError(message)


def save(path, payload):
    path.write_text(json.dumps(payload, indent=2, sort_keys=True, allow_nan=False) + '\n')


def pinned_json(path, sha):
    check(digest(path) == sha, f'Frozen evidence digest mismatch: {path}')
    return json.loads(path.read_bytes())


def copy_registry(root, registry):
    """Copy exact receipt objects and the registered cards/draws/sidecars they bind."""
    root.mkdir()
    save(root / 'registry.json', registry)
    for directory in ('cards', 'draws', 'selections'):
        shutil.copytree(CANONICAL / directory, root / directory)


def input_digests(root):
    files = [root / 'registry.json']
    for directory in ('cards', 'draws', 'selections'):
        files.extend(sorted((root / directory).iterdir()))
    return {str(p.relative_to(root)): digest(p) for p in files}


def manifest_digest(digests):
    return hashlib.sha256(json.dumps(digests, sort_keys=True).encode()).hexdigest()


def recover_failures(root, registry):
    path = CANONICAL / 'results/47704181418-1/results.json'
    failed = pinned_json(path, FAILED_RESULTS_SHA)
    check(len(registry['forecasts']) == len(failed) == 64, 'Expected the pinned 64-receipt registry')
    check(all(r['status'] == 'BLOCKED' and r['reason'] == 'HTTP Error 400: Bad Request' for r in failed),
          'Historical blocked acquisition evidence differs')
    copy_registry(root, registry)
    attempt = grade(root, failed)
    errors = attempt['acquisition_errors']
    counts = Counter(r['league'] for r in errors)
    check(counts == LEAGUE_ERRORS, f'Wrong error population: {counts}')
    check(len(errors) == attempt['acquisition_error_count'] == 64 and
          attempt['pending_count'] == 0 and attempt['added_count'] == 0,
          'Historic HTTP 400s must be 64 acquisition errors with zero pending and zero grades')
    check({r['receipt_id'] for r in errors} == set(registry['forecasts']), 'Missing or repeated failure identities')
    save(Path('failed-acquisition-attempt.json'), attempt)
    return {'acquisition_errors': len(errors), 'pending': attempt['pending_count'],
            'grades_added': attempt['added_count'], 'by_league': counts, 'result_input_sha256': FAILED_RESULTS_SHA}


def fixture_inputs(manifest):
    """Collect the provider's 13 dated IDs independently of registration membership."""
    target_ids, responses = set(), {}
    metadata = {r['url']: r for r in manifest['scoreboards']}
    with zipfile.ZipFile(FIXTURE / 'scoreboards.zip') as z:
        for url, source in metadata.items():
            raw = z.read(source['file'])
            check(hashlib.sha256(raw).hexdigest() == source['sha256'], f'Scoreboard digest mismatch: {url}')
            responses[url] = (raw, source['retrieved_utc'])
            if source['day'] != '20261206':
                continue
            for event in json.loads(raw)['events']:
                event_id = source['league'] + ':' + event['id']
                check(event_id not in target_ids, f'Duplicate dated source ID: {event_id}')
                target_ids.add(event_id)
    check(len(target_ids) == 13 and target_ids == set(manifest['independent_finals']),
          'Dated ESPN inventory differs from independent NBA/NHL final IDs')
    return target_ids, responses, metadata


def check_ledger(ledger, receipts, finals):
    records = [json.loads(line) for line in ledger.read_text().splitlines()]
    check(len(records) == 11 and {r['grade_id'] for r in records} == set(receipts),
          'Expected exactly one winner grade per dated registered receipt ID')
    # Legacy grade IDs are immutable. Verify the complete registered subject independently.
    semantic_keys = set()
    for row in records:
        receipt = receipts[row['grade_id']]
        terms = row['grade_basis']
        key = (receipt['league'], receipt['event_id'], receipt['product'], receipt['artifact']['repository'],
               receipt['model_id'], receipt['card_sha256'], terms['score_period'], terms['settlement'], receipt['tie_policy'])
        check(tuple(terms[k] for k in ('league', 'event_id', 'product', 'source_repository', 'source_model',
                                      'source_card_sha256', 'score_period', 'settlement', 'tie_policy')) == key
              and all(key) and key not in semantic_keys, 'Missing or duplicated registered settlement identity')
        semantic_keys.add(key)
        expected = finals[row['event_id']]
        check(row['receipt_id'] == receipt['receipt_id'] and row['event_id'] == receipt['event_id'] and
              row['product'] == receipt['product'] == 'home_win_binary' and not row['action_authority'],
              'Winner grade must bind the original research-only receipt and product')
        check((row['home_score'], row['away_score']) == (expected['home_score'], expected['away_score']),
              f"Independent score disagreement: {row['event_id']}")
        check(row['probabilities'] == receipt['probabilities'] and row['output_hash'] == receipt['output_hash'],
              'Original forecast changed')
    return {r['event_id']: r['grade_id'] for r in records}


def regrade(root, receipts, manifest):
    target_ids, responses, metadata = fixture_inputs(manifest)
    registered_ids = {r['event_id'] for r in receipts.values()}
    check(target_ids - registered_ids == UNREGISTERED, 'Unexpected dated unregistered population')
    check(Counter(r['league'] for r in receipts.values()) == {'NBA': 6, 'NHL': 5}, 'Wrong registered population')
    inputs = input_digests(root)
    save(Path('input-digests.json'), inputs)
    # The production acquirer invokes the same fetch interface as HTTP. Only transport is replayed.
    attempts = {}
    pairs = None
    first_ledger = None
    ledger_path = root / 'ledger.jsonl'
    for name in ('first', 'retry'):
        lookup_calls = Counter()
        def read_capture(url):
            check(url in responses, f'Unrecorded request: {url}')
            lookup_calls[url] += 1
            return responses[url]

        # Relative evidence paths remain verifiable after an Actions artifact is downloaded.
        result_rows = acquire_results(receipts.values(), Path('capture-' + name), fetcher=read_capture)
        check(set(lookup_calls) == set(responses) and all(n == 1 for n in lookup_calls.values()),
              'Expected one single-day acquisition per recorded provider/date, including UTC neighbors')
        check(len(result_rows) == 13 and {r['event_id'] for r in result_rows} == target_ids,
              'Expected 13 unique acquired result IDs')
        for row in result_rows:
            receipt = metadata[row['source_url']]
            expected_status = 'FINAL' if row['event_id'] in registered_ids else 'NO_REGISTRATION'
            check(row['status'] == expected_status and receipt['day'] == '20261206' and
                  row['source_sha256'] == receipt['sha256'] and row['fetched_at_utc'] == receipt['retrieved_utc'],
                  'Selected result must bind the original single-date provider capture')
        attempt = grade(root, result_rows)
        save(Path(name + '-grading-attempt.json'), attempt)
        unregistered = attempt['unregistered']
        check(len(unregistered) == 2 and {r['event_id'] for r in unregistered} == UNREGISTERED and
              all(r['reason'] == 'NO_REGISTRATION' for r in unregistered), 'Missing unregistered dispositions')
        check(attempt['added_count'] == (11 if name == 'first' else 0) and
              not attempt['acquisition_errors'] and attempt['pending_count'] == 0 and not attempt['excluded'],
              f'Unexpected {name} grade counts')
        check(input_digests(root) == inputs, f'{name} changed frozen registry, cards, draws or selections')
        mapping = check_ledger(ledger_path, receipts, manifest['independent_finals'])
        ledger_sha = digest(ledger_path)
        if name == 'first':
            first_ledger, pairs = ledger_sha, mapping
        else:
            check((ledger_sha, mapping) == (first_ledger, pairs), 'Retry changed winner IDs or a stored grade payload')
        attempts[name] = {'grades_added': attempt['added_count'], 'ledger_count': len(mapping),
                          'duplicate_grade_ids': len(mapping) - len(set(mapping.values())),
                          'ledger_sha256': ledger_sha, 'inputs_sha256': manifest_digest(inputs),
                          'no_registration': unregistered, 'acquisition_errors': attempt['acquisition_error_count'],
                          'pending': attempt['pending_count'], 'single_date_queries': sorted(lookup_calls),
                          'selection_sidecar_grades_added': attempt['selection_added_count']}
    for filename in ('ledger.jsonl', 'selection_ledger.jsonl', 'summary.json', 'registry.json'):
        shutil.copyfile(root / filename, filename)
    return attempts, pairs


def run(output):
    output = output.resolve()
    check(not output.is_relative_to(CANONICAL), 'Replay output must be separate from the canonical registry')
    registry = pinned_json(CANONICAL / 'registry.json', REGISTRY_SHA)
    manifest = pinned_json(FIXTURE / 'sources.json', MANIFEST_SHA)
    receipts = {key: row for key, row in registry['forecasts'].items() if row['card_date'] == DATE}
    output.mkdir(parents=True, exist_ok=False)
    with tempfile.TemporaryDirectory() as temp, chdir(output):
        scratch = Path(temp)
        failed = recover_failures(scratch / 'failed', registry)
        dated = scratch / 'dated'
        copy_registry(dated, {**registry, 'forecasts': receipts})
        attempts, pairs = regrade(dated, receipts, manifest)
        check(digest(CANONICAL / 'registry.json') == REGISTRY_SHA, 'Source registry changed')
        host = {'run_id': os.environ.get('GITHUB_RUN_ID'), 'run_attempt': os.environ.get('GITHUB_RUN_ATTEMPT'),
                'commit': os.environ.get('GITHUB_SHA'), 'repository': os.environ.get('GITHUB_REPOSITORY')}
        report = {'status': 'PASS', 'scope': 'Archived December 6 research grader replay on disposable registries',
                  'action_authority': False, 'production_verified': False, 'github': host,
                  'evidence_source_commit': manifest['source_commit'], 'immutable_registry_sha256': REGISTRY_SHA,
                  'error_taxonomy': failed, 'passes': attempts, 'event_to_grade_id': pairs,
                  'registered_grades_by_league': {'NBA': 6, 'NHL': 5}, 'fixture_manifest_sha256': MANIFEST_SHA}
        save(Path('report.json'), report)
    return report


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--output', type=Path, required=True, help='Fresh artifact output directory')
    accepted = run(parser.parse_args().output)
    print(json.dumps(accepted, indent=2, sort_keys=True))
