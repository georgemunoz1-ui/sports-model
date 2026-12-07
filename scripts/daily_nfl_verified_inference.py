#!/usr/bin/env python3
"""Prepare a new NFL package from verified state, then run frozen default inference.

No acquisition, fitting, default change, registration, publication, or betting.
Requires already captured raw schedule bytes and independently pinned weekly state.
"""
from __future__ import annotations
import argparse
import fcntl
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from scripts.source_attestation import attest_sources, retained_file
from scripts.recovery_capture import save_json, utc


def _adapter_row_from_trace(trace, sources, recorded_dir):
    """Independently project the frozen NFL adapter contract for exact display verification."""
    from models.nfl.contextual.recovered_inference import digest

    event = trace['event']
    home_p = trace['prediction']['home_win']
    home_leads = home_p >= 0.5
    sim_home = trace['winner_simulation']['home_win_probability']
    analytic = home_p if home_leads else 1 - home_p
    simulated = sim_home if home_leads else 1 - sim_home
    joint = trace['joint_distribution']
    margin = joint['mean_margin'] if joint else None
    return {
        'model_id': trace['model_id'], 'coverage_label': trace['coverage_label'],
        'model_winner': event['home_team'] if home_leads else event['away_team'],
        'model_p': analytic, 'sim_p': simulated, 'analytic_p': analytic, 'stochastic_sim_p': simulated,
        'projected_margin': -margin if margin is not None and not home_leads else margin,
        'projected_total': joint['mean_total'] if joint else None,
        'projected_home_points': joint['mean_home_score'] if joint else None,
        'projected_away_points': joint['mean_away_score'] if joint else None,
        'forecast_tier': 'REDUCED', 'data_quality': 'PARTIAL_CURRENT_CONTEXT_APPLIED',
        'diagnostics': trace, 'model_input_snapshot': trace['features'],
        'input_snapshot_hash': digest(trace['features']), 'model_state_config_hash': trace['model_artifact_sha256'],
        'simulation': {'binary': trace['winner_simulation'], 'joint_scores': trace['score_simulation'],
                       'draw_directory': str(recorded_dir)},
        'warnings': trace['warnings'], 'provenance': {'source_fetches': sources, 'model_id': trace['model_id']},
    }


def verify_inference_traces(card, selected, package, state_id, output, *, recorded_output=None):
    """Read back frozen files and reproduce exactly the rows displayed by this runner."""
    import numpy as np
    from models.nfl.contextual.model import load_artifact
    from models.nfl.contextual.recovered_inference import digest, utc as timestamp
    from pipelines.cards.nfl_flip_integration import attach_diagnostic
    from pipelines.cards.selected import apply_default
    from scripts.generate_card_force import attach_grading, normalize
    from sports.rosters import attach

    output = Path(output).resolve()
    # Relocation affects only the spelling of the captured display path, never where we read.
    recorded_output = output if recorded_output is None else Path(recorded_output)
    if not recorded_output.is_absolute():
        raise ValueError('ABSOLUTE_RECORDED_OUTPUT_REQUIRED')
    rows = card['forecasts']
    events = {event['event_id']: event for event in selected}
    if (not rows or card.get('incidents') or len(rows) != len(selected)
            or len(events) != len(selected) or {row['event_id'] for row in rows} != set(events)
            or any(row.get('forecast_status') != 'FORECAST_GENERATED' for row in rows)):
        raise ValueError('FRESH_INFERENCE_COVERAGE_INCOMPLETE')
    model = load_artifact(output / package['model_path'])
    if digest(model) != package['model_digest']:
        raise ValueError('FROZEN_MODEL_CONSUMPTION_UNVERIFIED')

    traces = []
    expected_rows = []
    for row in rows:
        event = events[row['event_id']]
        relative_dir = Path('draws') / event['event_id'].replace(':', '_')
        draw_dir = (output / relative_dir).resolve()
        recorded_dir = recorded_output / relative_dir
        if (not draw_dir.is_relative_to(output / 'draws') or
                row['simulation'].get('draw_directory') != str(recorded_dir)):
            raise ValueError('RETAINED_INFERENCE_TRACE_REQUIRED')
        manifest_path = retained_file(draw_dir, 'manifest.json')
        files = json.loads(manifest_path.read_text())
        if 'forecast.json' not in files or 'winner_draws.npy' not in files:
            raise ValueError('RETAINED_DRAW_FILES_REQUIRED')
        for relative, expected_hash in files.items():
            if hashlib.sha256(retained_file(draw_dir, relative).read_bytes()).hexdigest() != expected_hash:
                raise ValueError('INFERENCE_TRACE_DIGEST_MISMATCH')
        retained = json.loads((draw_dir / 'forecast.json').read_text())
        if retained['model_id'] != package['selected_model_id']:
            raise ValueError('SELECTED_MODEL_IDENTITY_MISMATCH')
        if retained['model_artifact_sha256'] != package['model_digest']:
            raise ValueError('FROZEN_MODEL_CONSUMPTION_UNVERIFIED')
        if (digest(retained['event']) != digest(event) or retained['cutoff_utc'] != card['as_of_utc']
                or not timestamp(card['as_of_utc']) <= timestamp(card['generated_at_utc']) < timestamp(event['start_time_utc'])):
            raise ValueError('INFERENCE_TRACE_EVENT_OR_CUTOFF_MISMATCH')
        if (retained.get('assimilation') or {}).get('state_id') != state_id:
            raise ValueError('WEEKLY_STATE_CONSUMPTION_UNVERIFIED')
        features = retained.get('features')
        if not isinstance(features, dict) or not features:
            raise ValueError('INFERENCE_FEATURES_REQUIRED')
        sim = retained['winner_simulation']
        draws = np.load(draw_dir / 'winner_draws.npy', allow_pickle=False)
        if (not draws.size or draws.shape != (card['simulation_count'],)
                or sim['count'] != draws.size or hashlib.sha256(draws.tobytes()).hexdigest() != sim['sha256']
                or not np.isin(draws, (0, 1)).all() or float(draws.mean()) != sim['home_win_probability']):
            raise ValueError('INFERENCE_WINNER_DRAW_MISMATCH')

        # The adapter persists the numerical result before selection and presentation.
        # Rebuild both layers from it; never trust or strip fields from the display.
        if {'default_selection', 'arm_feature_references', 'flip_diagnostics'}.intersection(retained):
            raise ValueError('INFERENCE_TRACE_CONTAINS_CARD_METADATA')
        raw = _adapter_row_from_trace(retained, package['source_fetches'], recorded_dir)
        raw = apply_default('nfl', event, raw)
        raw['diagnostics'] = attach_diagnostic(raw['diagnostics'], model)
        expected_rows.append(normalize(event, attach(raw, 'nfl', event, card['as_of_utc'])))
        traces.append({'event_id': event['event_id'], 'model_id': retained['model_id'],
                       'input_snapshot_hash': digest(features),
                       'model_state_config_hash': retained['model_artifact_sha256'],
                       'draw_manifest_sha256': hashlib.sha256(manifest_path.read_bytes()).hexdigest(),
                       'forecast_file_sha256': files['forecast.json'],
                       'display_row_sha256': digest(row)})

    projected = attach_grading({**card, 'forecasts': expected_rows})
    if digest(projected['forecasts']) != digest(rows):
        raise ValueError('INFERENCE_TRACE_CARD_MISMATCH')
    return traces



def write_staged(path, data):
    # The enclosing directory is the atomic commit. A killed writer may leave
    # this visible staging file, but it cannot be accepted as committed work.
    with path.open('x') as stream:
        json.dump(data, stream, sort_keys=True, indent=2, allow_nan=False)
        stream.write('\n')


def file_hash(path):
    digest = hashlib.sha256()
    with path.open('rb') as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b''):
            digest.update(chunk)
    return digest.hexdigest()


def tree_hashes(root, *, omit=None):
    """Bind the complete file inventory, including unlisted extra files."""
    result = {}
    for path in sorted(root.rglob('*')):
        if path.is_symlink():
            raise ValueError('NFL_CHECKPOINT_SYMLINK')
        if path.is_file() and path != root / (omit or ''):
            result[path.relative_to(root).as_posix()] = file_hash(path)
    return result


def load_json(path):
    return json.loads(path.read_bytes())


def session_binding(store, state_id, seed_id, date, simulations):
    import importlib.metadata
    from pipelines.cards.selection import select

    data = ROOT / 'data/nfl/contextual_v1'
    return {
        'schema': 'nfl.inference_session.v1', 'state_store': str(store.resolve()),
        'state_id': state_id, 'seed_id': seed_id, 'date': date, 'simulations': simulations,
        'worker_sha256': file_hash(Path(__file__)),
        'checkout': subprocess.check_output(['git', 'rev-parse', 'HEAD'], cwd=ROOT, text=True).strip(),
        'model_file_sha256': file_hash(data / 'model_packed.json'),
        'parameters_sha256': file_hash(data / 'recovered_parameters.json'),
        'selection': select('nfl'), 'python': sys.version,
        'versions': {name: importlib.metadata.version(name)
                     for name in ('numpy', 'pandas', 'scipy', 'scikit-learn')},
        'research_only': True, 'action_authority': False,
    }


def frozen_session(journal, binding, bundles):
    from scripts.prepare_nfl_weekly_events import build

    session = journal / 'session'
    if not session.exists():
        if (journal / 'events').exists():
            raise ValueError('NFL_CHECKPOINT_SESSION_MISSING')
        # Atomic directory publication leaves a SIGKILL during package preparation
        # distinguishable from a committed, corrupt session.
        with tempfile.TemporaryDirectory(dir=journal, prefix='pending-') as tmp:
            stage = Path(tmp) / 'session'
            package_path = stage / 'event_package.json'
            package = build(Path(binding['state_store']), binding['state_id'],
                            binding['seed_id'], package_path)
            # The package and final card can move to a successor attempt directory.
            # Keep its immutable input paths independent of staging directory depth.
            for key in ('model_path', 'recovered_parameters_path'):
                package[key] = str((stage / package[key]).resolve())
            package_path.write_text(json.dumps(package, indent=2, allow_nan=False))
            cutoff = utc()
            header = {'binding': binding, 'as_of_utc': cutoff,
                      'package_sha256': file_hash(package_path),
                      'sources': attest_sources(package['source_fetches'], bundles, cutoff)}
            write_staged(stage / 'session.json', header)
            write_staged(stage / 'manifest.json', tree_hashes(stage))
            stage.rename(session)
    if session.is_symlink() or load_json(session / 'manifest.json') != tree_hashes(session, omit='manifest.json'):
        raise ValueError('NFL_CHECKPOINT_SESSION_CORRUPT')
    header = load_json(session / 'session.json')
    package = load_json(session / 'event_package.json')
    if (header['binding'] != binding or file_hash(session / 'event_package.json') != header['package_sha256']
            or file_hash(Path(package['model_path'])) != binding['model_file_sha256']
            or file_hash(Path(package['recovered_parameters_path'])) != binding['parameters_sha256']
            or attest_sources(package['source_fetches'], bundles, header['as_of_utc']) != header['sources']):
        raise ValueError('NFL_CHECKPOINT_INPUT_CONFLICT')
    return session, header, package


def event_folder(event):
    name = event['event_id'].replace(':', '_')
    if not name or not all(c.isalnum() or c in '_-' for c in name):
        raise ValueError('NFL_CHECKPOINT_EVENT_ID')
    return name


def check_event(directory, name, session_hash, previous):
    if directory.is_symlink() or directory.parent.is_symlink():
        raise ValueError('NFL_EVENT_CHECKPOINT_CORRUPT')
    record = load_json(directory / 'checkpoint.json')
    expected = {'event': name, 'session_sha256': session_hash,
                'previous_stream_sha256': hashlib.sha256(previous).hexdigest(),
                'files': tree_hashes(directory, omit='checkpoint.json')}
    if record != expected:
        raise ValueError('NFL_EVENT_CHECKPOINT_CORRUPT:' + name)
    chain = (directory / 'forecast_stream.jsonl').read_bytes()
    if not chain.startswith(previous) or len(chain[len(previous):].splitlines()) != 1:
        raise ValueError('NFL_CHECKPOINT_STREAM_DISCONTINUITY')
    # Validate native persistence independently of the checkpoint's own inventory.
    from models.nfl.contextual.recovered_inference import digest, utc as timestamp
    draw_dir = directory / name
    manifest = load_json(draw_dir / 'manifest.json')
    trace = load_json(draw_dir / 'forecast.json')
    write = load_json(draw_dir / 'registration.jsonl')
    tail = json.loads(chain[len(previous):])
    write_hash = write.pop('record_hash')
    tail_hash = tail.pop('record_hash')
    previous_hash = json.loads(previous.splitlines()[-1])['record_hash'] if previous else None
    if (tree_hashes(draw_dir, omit='manifest.json') != manifest
            or write_hash != digest(write) or tail_hash != digest(tail)
            or tail['previous_hash'] != previous_hash or tail['artifact_manifest_sha256'] != digest(manifest)
            or tail['event_id'] != trace['event']['event_id'] or tail['model_id'] != trace['model_id']
            or tail['forecast_identity'] != trace['identity'] or write['forecast_identity'] != trace['identity']
            or tail['decision'] != 'NO_BET_RESEARCH_ONLY' or tail['promotion_eligible'] is not False
            or write['type'] != 'LOCAL_RESEARCH_ARTIFACT' or write['canonical_prospective_eligible'] is not False
            or tail['cutoff_utc'] != trace['cutoff_utc'] or write['information_cutoff_utc'] != trace['cutoff_utc']
            or not timestamp(trace['cutoff_utc']) <= timestamp(write['created_at_utc'])
            <= timestamp(tail['created_at_utc']) < timestamp(trace['event']['start_time_utc'])):
        raise ValueError('NFL_NATIVE_EVENT_PERSISTENCE_CONFLICT:' + name)
    return chain


def verify_completed(output, journal, session, header, package, selected):
    if (output.is_symlink()
            or load_json(output / 'manifest.json') != tree_hashes(output, omit='manifest.json')):
        raise ValueError('NFL_COMPLETED_OUTPUT_MANIFEST_CONFLICT')
    receipt = load_json(output / 'fresh_run_receipt.json')
    card = load_json(output / 'diagnostic_card.json')
    binding = header['binding']
    session_hash = file_hash(session / 'session.json')
    previous = b''
    for event in selected:
        name = event_folder(event)
        saved = journal / 'events' / name
        previous = check_event(saved, name, session_hash, previous)
        if tree_hashes(saved / name) != tree_hashes(output / 'draws' / name):
            raise ValueError('NFL_COMPLETED_DRAW_CONFLICT')
    event_ids = [event['event_id'] for event in selected]
    policy = card['grading_policy']
    if (not selected or previous != (output / 'draws/forecast_stream.jsonl').read_bytes()
            or file_hash(output / 'event_package.json') != header['package_sha256']
            or card['as_of_utc'] != header['as_of_utc'] or card['requested_as_of_utc'] != header['as_of_utc']
            or card['card_date'] != binding['date'] or card['simulation_count'] != binding['simulations']
            or card['artifact_type'] != 'diagnostic_force_card_v1' or card['league'] != 'NFL'
            or [row['event_id'] for row in card['forecasts']] != event_ids
            or card['forecast_count'] != len(selected) or card['scheduled_game_count'] != len(selected)
            or card['pregame_coverage'] != 1 or card['coverage_breach_event_ids'] or card['incidents']
            or card['actionable'] is not False or card['authority'] != 'SHADOW_ONLY'
            or policy['eligible_forecast_count'] != 0 or policy['market_overlay_enabled'] is not False
            or policy['action_authority'] is not False):
        raise ValueError('NFL_COMPLETED_OUTPUT_BINDING_CONFLICT')
    # An archived card retains its original display paths. Never dereference a
    # path from the card: verify_inference_traces reads only from this copy.
    first_path = Path(card['forecasts'][0]['simulation']['draw_directory'])
    if (not first_path.is_absolute() or first_path.name != event_folder(selected[0])
            or first_path.parent.name != 'draws'):
        raise ValueError('NFL_COMPLETED_DRAW_PATH_CONFLICT')
    traces = verify_inference_traces(card, selected, package, binding['state_id'], output,
                                     recorded_output=first_path.parent.parent)
    if receipt != completion_receipt(output, header, session_hash, traces):
        raise ValueError('NFL_COMPLETED_OUTPUT_BINDING_CONFLICT')
    return receipt


def completion_receipt(directory, header, session_hash, traces):
    binding = header['binding']
    return {'schema': 'nfl.fresh_frozen_inference.v1', 'requested_date': binding['date'],
            'date_basis': 'NFL_PACKAGE_GAMEDAY_AMERICA_NEW_YORK',
            'state_id': binding['state_id'], 'seed_id': binding['seed_id'],
            'session_sha256': session_hash, 'package_sha256': header['package_sha256'],
            'source_attestation': header['sources'], 'status': 'FRESH_RESEARCH_INFERENCE_GENERATED',
            'forecast_consumption_verified': True, 'model_refitted': False, 'defaults_changed': False,
            'market_overlay_enabled': False, 'action_authority': False, 'inference_traces': traces,
            'card_sha256': file_hash(directory / 'diagnostic_card.json')}


def resume_inference(store, state_id, seed_id, bundles, date, output, simulations, journal):
    from models.nfl.contextual.model import load_artifact
    from models.nfl.contextual.weekly_state import for_event
    from pipelines.cards.adapters import nfl
    from scripts.generate_card_force import generate

    if journal.is_symlink() or output.is_symlink():
        raise ValueError('NFL_CHECKPOINT_SYMLINK')
    journal, output = journal.resolve(), output.resolve()
    if journal == output or journal.parent != output.parent:
        raise ValueError('NFL_SIBLING_CHECKPOINT_AND_OUTPUT_REQUIRED')
    if output.exists() and not (journal / 'session').is_dir():
        raise FileExistsError(output)
    journal.mkdir(exist_ok=True, parents=True)
    fd = os.open(journal.parent, os.O_RDONLY | os.O_DIRECTORY)
    try:
        # Also serialize two different journals targeting the same output directory.
        fcntl.flock(fd, fcntl.LOCK_EX)
        binding = session_binding(store, state_id, seed_id, date, simulations)
        session, header, package = frozen_session(journal, binding, bundles)
        session_hash = file_hash(session / 'session.json')
        selected = [e for e in package['events'] if e['gameday'] == date]
        names = [event_folder(event) for event in selected]
        if not selected or len(set(names)) != len(names):
            raise ValueError('NFL_CHECKPOINT_EVENT_CENSUS')
        events = journal / 'events'
        if events.is_symlink():
            raise ValueError('NFL_CHECKPOINT_SYMLINK')
        events.mkdir(exist_ok=True)
        committed = {entry.name for entry in events.iterdir()}
        if committed != set(names[:len(committed)]):
            raise ValueError('NFL_CHECKPOINT_EVENT_PREFIX')
        # Recheck publication, pinned seed and transition bytes even if every
        # forecast has a checkpoint and the native adapter only reads cached rows.
        first = selected[0]
        context = package['event_inputs'][first['event_id']]['context']
        if context['weekly_state'] != {'store': str(store.resolve()), 'state_id': state_id}:
            raise ValueError('NFL_CHECKPOINT_STATE_CONFLICT')
        for_event(context, load_artifact(package['model_path']), first, header['as_of_utc'])
        if output.exists():
            return verify_completed(output, journal, session, header, package, selected)

        # The downstream registrar demands exactly one diagnostic_card.json in
        # the stage. Recover even a kill in the interval before the final rename.
        owner = hashlib.sha256(json.dumps([session_hash, str(output)]).encode()).hexdigest()
        assemblies = journal / ('assemblies-' + owner)
        if assemblies.is_symlink():
            raise ValueError('NFL_CHECKPOINT_SYMLINK')
        assemblies.mkdir(exist_ok=True)
        sealed = []
        for previous in assemblies.glob('pending-*/card'):
            if previous.parent.is_symlink() or previous.is_symlink():
                raise ValueError('NFL_CHECKPOINT_SYMLINK')
            if (previous / 'manifest.json').exists():
                sealed.append(previous)
            elif (previous / 'diagnostic_card.json').exists():
                # Preserve the bytes of the uncommitted draft outside the
                # registrar's canonical filename. Never change a committed card.
                archive = previous / 'unpublished-card.json'
                if archive.exists() or archive.is_symlink():
                    raise ValueError('NFL_UNPUBLISHED_CARD_CONFLICT')
                (previous / 'diagnostic_card.json').rename(archive)
        if sealed:
            if len(sealed) != 1:
                raise ValueError('NFL_MULTIPLE_SEALED_CARDS')
            receipt = verify_completed(sealed[0], journal, session, header, package, selected)
            sealed[0].rename(output)
            return receipt

        with tempfile.TemporaryDirectory(dir=assemblies, prefix='pending-') as tmp:
            stage = Path(tmp) / 'card'
            stage.mkdir()
            shutil.copyfile(session / 'event_package.json', stage / 'event_package.json')
            (stage / 'draws').mkdir()
            native_forecast = nfl.forecast_event
            stream = b''
            completed = 0

            def forecast(event, context, count):
                nonlocal stream, completed
                name = event_folder(event)
                if completed >= len(names) or names[completed] != name:
                    raise ValueError('NFL_CHECKPOINT_EVENT_ORDER')
                dest = events / name
                if not dest.exists():
                    from scripts.source_attestation import instant
                    for source in package['source_fetches']:
                        age = (instant(utc()) - instant(source['fetched_at_utc'])).total_seconds()
                        if not 0 <= age <= 6 * 3600:
                            raise ValueError('CURRENT_SCHEDULE_REFRESH_REQUIRED')
                    # The native writer appends to the previous stream and freezes
                    # actual registration clocks. Commit the game only after it returns.
                    with tempfile.TemporaryDirectory(dir=journal, prefix='pending-') as tmp_event:
                        pending = Path(tmp_event) / 'event'
                        pending.mkdir()
                        if stream:
                            (pending / 'forecast_stream.jsonl').write_bytes(stream)
                        with patch.dict(os.environ, {'SPORTS_RESEARCH_DRAW_OUTPUT': str(pending)}):
                            raw = native_forecast(event, context, count)
                        if raw['simulation']['draw_directory'] != str(pending / name):
                            raise ValueError('NFL_NATIVE_CHECKPOINT_DRAW_BINDING')
                        # Save the actual adapter output, upstream of selection and
                        # display verification. Only relocate its draw path on read.
                        write_staged(pending / 'adapter_row.json', raw)
                        write_staged(pending / 'checkpoint.json', {
                            'event': name, 'session_sha256': session_hash,
                            'previous_stream_sha256': hashlib.sha256(stream).hexdigest(),
                            'files': tree_hashes(pending)})
                        next_stream = check_event(pending, name, session_hash, stream)
                        pending.rename(dest)
                else:
                    next_stream = check_event(dest, name, session_hash, stream)
                stream = next_stream
                shutil.copytree(dest / name, stage / 'draws' / name)
                raw = load_json(dest / 'adapter_row.json')
                raw['simulation']['draw_directory'] = str(output / 'draws' / name)
                completed += 1
                return raw

            env = {'NFL_CONTEXT_PACKAGE': str(session / 'event_package.json'),
                   'SPORTS_SOURCE_BUNDLES': json.dumps([str(Path(p).resolve()) for p in bundles])}
            with patch.dict(os.environ, env), patch.object(nfl, 'forecast_event', forecast):
                card = generate(date, 'nfl', header['as_of_utc'], simulations, None)
            if card['incidents']:
                raise ValueError('NFL_CHECKPOINT_INFERENCE_FAILED:' + str(card['incidents']))
            if completed != len(selected):
                raise ValueError('NFL_CHECKPOINT_INCOMPLETE_OR_POST_START')
            (stage / 'draws/forecast_stream.jsonl').write_bytes(stream)
            traces = verify_inference_traces(card, selected, package, state_id, stage, recorded_output=output)
            write_staged(stage / 'diagnostic_card.json', card)
            receipt = completion_receipt(stage, header, session_hash, traces)
            write_staged(stage / 'fresh_run_receipt.json', receipt)
            # Only a complete, atomically installed manifest seals the candidate.
            write_staged(stage / 'pending-manifest.json', tree_hashes(stage))
            (stage / 'pending-manifest.json').rename(stage / 'manifest.json')
            if output.exists():
                raise FileExistsError(output)
            stage.rename(output)
            return receipt
    finally:
        os.close(fd)


def run(store, state_id, seed_id, source_bundles, date, output, simulations=100000, *, checkpoint_dir=None):
    from scripts.prepare_nfl_weekly_events import build
    from scripts.generate_card_force import generate
    if not 1 <= simulations <= 1000000:
        raise ValueError('DRAW_COUNT_RANGE')
    # The seed must already be pinned independently; never set it from the input.
    if os.environ.get('NFL_WEEKLY_STATE_SEED_SHA256') != seed_id:
        raise ValueError('INDEPENDENT_OPERATOR_SEED_PIN_REQUIRED')
    if checkpoint_dir is not None:
        return resume_inference(Path(store), state_id, seed_id, source_bundles, date,
                                Path(output), simulations, Path(checkpoint_dir))
    output = Path(output).resolve()
    output.mkdir(parents=True, exist_ok=False)
    report = {'schema': 'nfl.fresh_frozen_inference.v1', 'requested_date': date,
              'date_basis': 'NFL_PACKAGE_GAMEDAY_AMERICA_NEW_YORK',
              'state_id': state_id, 'seed_id': seed_id,
              'forecast_consumption_verified': False, 'model_refitted': False,
              'defaults_changed': False, 'market_overlay_enabled': False,
              'action_authority': False, 'status': 'BLOCKED'}
    try:
        package_path = output / 'event_package.json'
        package = build(Path(store), state_id, seed_id, package_path)
        if date not in package['covered_dates']:
            raise ValueError('REQUESTED_DATE_NOT_IN_VERIFIED_WEEKLY_PACKAGE')
        selected = [e for e in package['events'] if e['gameday'] == date]
        if not selected:
            raise ValueError('EMPTY_PACKAGE_DATE_NOT_AUTHORITATIVE_ZERO_GAME_PROOF')
        cutoff = utc()
        attestation = attest_sources(package['source_fetches'], source_bundles, cutoff)
        package_hash = hashlib.sha256(package_path.read_bytes()).hexdigest()
        report['package_sha256'] = package_hash
        report['source_attestation'] = attestation
        # Explicit environment binding avoids the archived/default package path.
        with patch.dict(os.environ, {'NFL_CONTEXT_PACKAGE': str(package_path),
                                    'SPORTS_RESEARCH_DRAW_OUTPUT': str(output / 'draws'),
                                    'SPORTS_SOURCE_BUNDLES': json.dumps([str(Path(p).resolve()) for p in source_bundles])}):
            card = generate(date, 'nfl', cutoff, simulations, None)
        if hashlib.sha256(package_path.read_bytes()).hexdigest() != package_hash:
            raise ValueError('PACKAGE_CHANGED_DURING_INFERENCE')
        save_json(output / 'diagnostic_card.json', card)
        traces = verify_inference_traces(card, selected, package, state_id, output)
        report.update(status='FRESH_RESEARCH_INFERENCE_GENERATED',
                      forecast_consumption_verified=True, inference_traces=traces,
                      card_sha256=hashlib.sha256((output / 'diagnostic_card.json').read_bytes()).hexdigest())
    except Exception as exc:
        report.update(error_type=type(exc).__name__, reason=str(exc))
    save_json(output / 'fresh_run_receipt.json', report)
    save_json(output / 'manifest.json', {str(p.relative_to(output)): hashlib.sha256(p.read_bytes()).hexdigest()
              for p in sorted(output.rglob('*')) if p.is_file()})
    return report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--store', type=Path, required=True)
    parser.add_argument('--state-id', required=True)
    parser.add_argument('--seed-id', required=True)
    parser.add_argument('--source-bundles', type=Path, nargs='+', required=True)
    parser.add_argument('--date', required=True)
    parser.add_argument('--output', type=Path, required=True)
    parser.add_argument('--simulations', type=int, default=100000)
    parser.add_argument('--checkpoint-dir', type=Path, help='Resume verified games from a sibling directory')
    args = parser.parse_args()
    report = run(args.store, args.state_id, args.seed_id, args.source_bundles, args.date,
                 args.output, args.simulations, checkpoint_dir=args.checkpoint_dir)
    print(json.dumps(report, indent=2))
    return 0 if report['forecast_consumption_verified'] else 2


if __name__ == '__main__':
    raise SystemExit(main())
