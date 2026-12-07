"""Crash recovery with real selected-QB inference on a synthetic two-game slate."""

from contextlib import ExitStack, contextmanager
import datetime as dt
import hashlib
import json
import multiprocessing
import os
from pathlib import Path
import signal
import shutil
import tempfile
import unittest
from unittest.mock import patch

import numpy as np

from models.nfl.contextual import base_features, runtime, weekly_state
from models.nfl.contextual.assimilation import serialize_states
from models.nfl.contextual.model import load_artifact
from models.nfl.contextual.recovered_inference import digest
from pipelines.cards.adapters import nfl
from scripts import daily_nfl_verified_inference as worker
from scripts import generate_card_force, recovery_capture
from tests.test_nfl_weekly_state import DATA, TEAMS, fixture, source


DAY = '2026-12-06'
CAPTURE = DAY + 'T08:00:00Z'
FIRST = '2026_02_DEN_KC'
SECOND = '2026_02_DET_BUF'
DRAWS = 100_000


@contextmanager
def fixture_clock(hour):
    """Fix the wall clock only in these synthetic fixtures."""
    class Clock(dt.datetime):
        @classmethod
        def now(cls, tz=None):
            value = cls(2026, 12, 6, hour, tzinfo=dt.timezone.utc)
            return value.astimezone(tz) if tz else value.replace(tzinfo=None)

    with ExitStack() as stack:
        stack.enter_context(patch.object(dt, 'datetime', Clock))
        stack.enter_context(patch.object(generate_card_force, 'datetime', Clock))
        stack.enter_context(patch.object(recovery_capture, 'datetime', Clock))
        yield


def file_hashes(root):
    return {path.relative_to(root): hashlib.sha256(path.read_bytes()).hexdigest()
            for path in root.rglob('*') if path.is_file()}


def make_slate(tmp_path):
    games, plays = fixture()
    games.loc[games.week <= 2, 'gameday'] = '2026-12-01'
    games.loc[games.game_id.isin([FIRST, SECOND]), 'gameday'] = DAY
    games.loc[games.week == 2, ['home_score', 'away_score', 'temp', 'wind']] = None
    schedule, pbp = source(games, schedule=True), source(plays)
    for item in (schedule, pbp):
        item['receipt']['retrieved_at_utc'] = CAPTURE
    states = serialize_states({team: base_features.TeamState() for team in TEAMS})
    historical_seed = {
        'schema': 'nfl.reconstructed_week_start_state.v1', 'season': 2026, 'week': 1,
        'states': states, 'state_sha256': digest(states),
        'base_feature_code_sha256': weekly_state.code_identity()['base_features.py'],
        'source_receipts': [{'source': 'SYNTHETIC_INTERRUPTION_TEST_ONLY'}],
    }
    store = tmp_path / 'state'
    model = load_artifact(DATA / 'model_packed.json')
    with fixture_clock(9):
        seed = weekly_state.initialize(store, historical_seed, schedule, model, CAPTURE)
        state = weekly_state.advance(store, seed, seed, model, schedule, pbp, 1, CAPTURE)

    sources = tmp_path / 'sources'
    sources.mkdir()
    (sources / 'schedule.csv').write_text(schedule['text'])
    receipt = schedule['receipt']
    (sources / 'report.json').write_text(json.dumps({'sources': [{
        'status': 'CAPTURED', 'url': receipt['source_url'], 'raw_path': 'schedule.csv',
        'sha256': receipt['sha256'], 'retrieved_at_utc': CAPTURE,
    }]}))
    return store, state, seed, [sources]


def execute(slate, output, checkpoints=None, *, hour=9, simulations=DRAWS):
    with fixture_clock(hour), patch.dict(os.environ, {'NFL_WEEKLY_STATE_SEED_SHA256': slate[2]}):
        kwargs = {} if checkpoints is None else {'checkpoint_dir': checkpoints}
        return worker.run(*slate, DAY, output, simulations, **kwargs)


def kill_after_second_draw(slate, output, checkpoints):
    # SIGKILL allows no finally/atexit handlers. The second draw file reaches
    # disk before its event can be accepted as a complete checkpoint.
    persist = runtime.persist_run

    def die_during_second_event(folder, bundle, *args):
        persist(folder, bundle, *args)
        if bundle['event']['event_id'] == SECOND:
            os.kill(os.getpid(), signal.SIGKILL)

    with patch.object(runtime, 'persist_run', die_during_second_event):
        execute(slate, output, checkpoints)


def kill_before_final_rename(slate, output, checkpoints):
    rename = os.rename

    def stop_at_commit(source, destination, *args, **kwargs):
        if Path(destination) == output:
            assert not output.exists()
            candidate = Path(source)
            manifest = read(candidate / 'manifest.json')
            assert 'diagnostic_card.json' in manifest
            assert manifest['diagnostic_card.json'] == hashlib.sha256(
                (candidate / 'diagnostic_card.json').read_bytes()).hexdigest()
            # Retain the pre-kill manifest outside the tested stage as our oracle.
            (slate[0].parent / 'at-final-rename.json').write_bytes(
                (candidate / 'manifest.json').read_bytes())
            os.kill(os.getpid(), signal.SIGKILL)
        return rename(source, destination, *args, **kwargs)

    with patch.object(os, 'rename', stop_at_commit):
        execute(slate, output, checkpoints)


def kill_after_card_write(slate, output, checkpoints):
    write = worker.write_staged

    def stop_after_card(path, data):
        write(path, data)
        if path.name == 'diagnostic_card.json':
            assert not output.exists()
            assert not (path.parent / 'manifest.json').exists()
            os.kill(os.getpid(), signal.SIGKILL)

    with patch.object(worker, 'write_staged', stop_after_card):
        execute(slate, output, checkpoints)


def interrupted(slate, output, checkpoints, *, target=kill_after_second_draw):
    child = multiprocessing.get_context('spawn').Process(
        target=target, args=(slate, output, checkpoints))
    child.start()
    try:
        child.join(timeout=60)
        assert child.exitcode == -signal.SIGKILL
    finally:
        if child.is_alive():
            child.kill()
            child.join()
        child.close()
    assert not output.exists()


def read(path):
    return json.loads(path.read_bytes())


class ResumableInferenceTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.slate = make_slate(self.root)

    def test_interrupted_native_draws_replay_and_preserve_state(self):
        tmp_path, slate = self.root, self.slate
        original = tmp_path / 'original'
        output = tmp_path / 'resumed'
        checkpoints = tmp_path / 'checkpoints'
        state_before = file_hashes(slate[0])

        # Invoke the previous all-at-once path with the same verified state.
        original_receipt = execute(slate, original)
        assert original_receipt['forecast_consumption_verified'], original_receipt
        original_bytes = file_hashes(original)

        interrupted(slate, output, checkpoints)
        first_checkpoint = checkpoints / 'events' / FIRST
        first_before = file_hashes(first_checkpoint)
        assert first_before
        assert not (checkpoints / 'events' / SECOND).exists()
        completed = []

        def record_persistence(folder, bundle, *args):
            completed.append(bundle['event']['event_id'])
            return persist(folder, bundle, *args)

        persist = runtime.persist_run
        with patch.object(runtime, 'persist_run', record_persistence):
            result = execute(slate, output, checkpoints, hour=10)
        assert result['forecast_consumption_verified'], result
        assert completed == [SECOND]
        assert not result['action_authority']
        assert not result['defaults_changed']
        assert not result['market_overlay_enabled']
        assert not result['model_refitted']
        assert [t['event_id'] for t in result['inference_traces']] == [FIRST, SECOND]
        baseline = read(original / 'diagnostic_card.json')
        card = read(output / 'diagnostic_card.json')
        assert card['as_of_utc'] == baseline['as_of_utc']
        assert card['authority'] == 'SHADOW_ONLY'
        assert card['actionable'] is False
        assert card['forecast_count'] == card['scheduled_game_count'] == 2
        assert not card['incidents']
        assert card['generated_at_utc'] == DAY + 'T10:00:00Z'
        for base_row, resumed_row in zip(baseline['forecasts'], card['forecasts'], strict=True):
            event_id = resumed_row['event_id']
            relative = Path('draws') / event_id
            # Normalise only the physical path to these separately published draws.
            for row, folder in ((base_row, original), (resumed_row, output)):
                assert row['simulation'].pop('draw_directory') == str(folder / relative)
            self.assertEqual(resumed_row, base_row)
            actual, expected = output / relative, original / relative
            for filename in ('forecast.json', 'winner_draws.npy'):
                self.assertEqual((actual / filename).read_bytes(), (expected / filename).read_bytes())
            trace = read(actual / 'forecast.json')
            draws = np.load(actual / 'winner_draws.npy', allow_pickle=False)
            assert draws.shape == (DRAWS,)
            seed = trace['winner_simulation']['seed']
            seed_material = {'id': trace['identity'], 'kind': 'BERNOULLI_WINNER_DIAGNOSTIC', 'n': DRAWS}
            self.assertEqual(seed, int(digest(seed_material)[:16], 16))
            self.assertEqual(draws.dtype, np.dtype('uint8'))
            uniforms = np.random.default_rng(seed).random(DRAWS)
            np.testing.assert_array_equal(draws, uniforms < trace['prediction']['home_win'])
            registration = read(actual / 'registration.jsonl')
            assert registration['canonical_prospective_eligible'] is False
            expected_hour = 9 if event_id == FIRST else 10
            assert dt.datetime.fromisoformat(registration['created_at_utc']).hour == expected_hour
        assert file_hashes(original) == original_bytes
        assert file_hashes(slate[0]) == state_before
        assert file_hashes(first_checkpoint) == first_before

        # Simulate losing the caller after atomic publication. Re-entry must
        # verify the existing card without rerunning any model or retiming it.
        final_bytes = file_hashes(output)
        with patch.object(nfl, 'forecast_event', side_effect=AssertionError('unexpected inference')):
            replayed = execute(slate, output, checkpoints, hour=11)
        assert replayed == result
        assert file_hashes(output) == final_bytes
        # Archived cards contain absolute historical display paths. Reverify a
        # relocated copy using its own bytes while those old paths are absent.
        successor = tmp_path / 'successor'
        moved_card = shutil.copytree(output, successor / 'archived-card')
        moved_journal = shutil.copytree(checkpoints, successor / 'journal')
        output.rename(tmp_path / 'unmounted')
        assert not output.exists()
        with patch.object(nfl, 'forecast_event', side_effect=AssertionError('unexpected inference')):
            moved = execute(slate, moved_card, moved_journal, hour=19)
        self.assertEqual(moved, result)
        self.assertEqual(file_hashes(moved_card), final_bytes)
        published_card = moved_card / 'diagnostic_card.json'
        published_card.write_bytes(published_card.read_bytes() + b' ')
        with self.assertRaisesRegex(ValueError, 'COMPLETED_OUTPUT_MANIFEST_CONFLICT'):
            execute(slate, moved_card, moved_journal, hour=19)
        self.assertEqual(file_hashes(first_checkpoint), first_before)
        self.assertEqual(file_hashes(original), original_bytes)

    def test_conflicting_identity_late_retry_and_corrupt_array_refused(self):
        output = self.root / 'card'
        checkpoints = self.root / 'journal'
        interrupted(self.slate, output, checkpoints)
        first = checkpoints / 'events' / FIRST
        accepted = file_hashes(first)
        session = file_hashes(checkpoints / 'session')
        state = file_hashes(self.slate[0])

        with self.assertRaisesRegex(ValueError, 'CHECKPOINT_INPUT_CONFLICT'):
            execute(self.slate, output, checkpoints, simulations=DRAWS + 1)
        store, _, seed_id, sources = self.slate
        with self.assertRaisesRegex(ValueError, 'CHECKPOINT_INPUT_CONFLICT'):
            execute((store, seed_id, seed_id, sources), output, checkpoints)
        raw_source = sources[0] / 'schedule.csv'
        original_source = raw_source.read_bytes()
        raw_source.write_bytes(original_source + b'\n')
        with self.assertRaisesRegex(ValueError, 'SOURCE_BYTES_DIGEST_MISMATCH'):
            execute(self.slate, output, checkpoints)
        raw_source.write_bytes(original_source)
        with self.assertRaisesRegex(ValueError, 'CURRENT_SCHEDULE_REFRESH_REQUIRED'):
            execute(self.slate, output, checkpoints, hour=15)
        # 13:00 Eastern is 18:00 UTC in this fixture. The uncommitted
        # second event cannot be recomputed at the earlier pregame cutoff.
        with self.assertRaisesRegex(ValueError, 'INCOMPLETE_OR_POST_START'):
            execute(self.slate, output, checkpoints, hour=18)
        self.assertFalse(output.exists())
        self.assertEqual(file_hashes(first), accepted)
        self.assertEqual(file_hashes(checkpoints / 'session'), session)
        self.assertEqual(file_hashes(self.slate[0]), state)

        # Keep the .npy header valid and change one physical binary draw.
        draws = first / FIRST / 'winner_draws.npy'
        raw = bytearray(draws.read_bytes())
        raw[-1] ^= 1
        draws.write_bytes(raw)
        with self.assertRaisesRegex(ValueError, 'EVENT_CHECKPOINT_CORRUPT'):
            execute(self.slate, output, checkpoints, hour=10)
        self.assertFalse(output.exists())
        self.assertEqual(draws.read_bytes(), raw, 'a failed audit must preserve evidence')
        self.assertEqual(file_hashes(self.slate[0]), state)

    def test_sigkill_before_publish_leaves_one_discoverable_card_on_retry(self):
        # The existing canonical reader rejects a stage with two files named
        # diagnostic_card.json, including one left inside an abandoned temp dir.
        stage = self.root / 'attempt'
        card = stage / 'card'
        journal = stage / 'inference-checkpoints'
        state_before = file_hashes(self.slate[0])
        interrupted(self.slate, card, journal, target=kill_before_final_rename)
        self.assertFalse(card.exists())
        self.assertEqual({p.name for p in (journal / 'events').iterdir()}, {FIRST, SECOND})
        committed = file_hashes(journal / 'events')
        binding = file_hashes(journal / 'session')
        with patch.object(nfl, 'forecast_event', side_effect=AssertionError('unexpected inference')):
            receipt = execute(self.slate, card, journal, hour=19)
        self.assertEqual((self.root / 'at-final-rename.json').read_bytes(),
                         (card / 'manifest.json').read_bytes())
        self.assertTrue(receipt['forecast_consumption_verified'])
        self.assertFalse(receipt['action_authority'])
        self.assertEqual(list(stage.rglob('diagnostic_card.json')), [card / 'diagnostic_card.json'])
        self.assertEqual(file_hashes(self.slate[0]), state_before)
        self.assertEqual(file_hashes(journal / 'events'), committed)
        self.assertEqual(file_hashes(journal / 'session'), binding)
        for event_id in (FIRST, SECOND):
            self.assertEqual(file_hashes(card / 'draws' / event_id),
                             file_hashes(journal / 'events' / event_id / event_id))

    def test_sigkill_during_card_write_cannot_pollute_stage_census(self):
        stage = self.root / 'attempt'
        card = stage / 'card'
        journal = stage / 'inference-checkpoints'
        interrupted(self.slate, card, journal, target=kill_after_card_write)
        committed = file_hashes(journal / 'events')
        with patch.object(nfl, 'forecast_event', side_effect=AssertionError('unexpected inference')):
            receipt = execute(self.slate, card, journal, hour=10)
        self.assertTrue(receipt['forecast_consumption_verified'])
        self.assertEqual(list(stage.rglob('diagnostic_card.json')), [card / 'diagnostic_card.json'])
        self.assertEqual(file_hashes(journal / 'events'), committed)

    def test_foreign_existing_card_is_preserved(self):
        output = self.root / 'card'
        output.mkdir()
        (output / 'diagnostic_card.json').write_bytes(b'original card bytes')
        (output / 'fresh_run_receipt.json').write_bytes(b'original receipt bytes')
        original = file_hashes(output)
        with self.assertRaises((FileExistsError, ValueError)):
            execute(self.slate, output, self.root / 'checkpoints')
        self.assertEqual(file_hashes(output), original)
