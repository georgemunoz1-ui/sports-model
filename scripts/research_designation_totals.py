"""Weekly designation research, isolated from NFL primary output and contracts."""
import json
import os
from pathlib import Path
import subprocess
import sys
from datetime import datetime, timezone


def clock():
    return datetime.now(timezone.utc)


def prepare(event, packet, directory, source, cutoff):
    from scripts.nfl_official_status import bind_weekly_report
    from scripts.card_admission import COMBINED
    from scripts.fixture_recovery import save
    descriptor = json.loads((source/'manifest.json').read_bytes())
    context, trace = bind_weekly_report(descriptor, source, directory, event, packet, cutoff, COMBINED)
    context.pop('weather', None)
    save(directory/'observations.json', trace)
    return dict(event=event, context=context, base=packet['base'], cutoff=cutoff, model_id=COMBINED)


def run_stage(day, inputs, output, checkout, result):
    from scripts.daily_nfl_recovery import verify_checkout, SEED_ID, WEEK12_SEED_ID
    from scripts.nfl_contract_products import status_directory
    from scripts.fixture_recovery import save, digest, stamp, OFF
    checkout = verify_checkout(checkout)
    status = status_directory(inputs, day)
    if status is None:
        raise ValueError('WEEKLY_SOURCE_UNAVAILABLE')
    directory = output/'designation-research'
    card = output/result['card']
    receipt = json.loads((card.parent/'fresh_run_receipt.json').read_bytes())
    raw = (card.parent/'event_package.json').read_bytes()
    # The reviewed controller selects a seed for the target week.
    seed = result.get('seed_id')
    if (seed not in (SEED_ID, WEEK12_SEED_ID) or receipt.get('state_id') != result.get('state_id')
            or digest(raw) != receipt['package_sha256'] or digest(card.read_bytes()) != receipt['card_sha256']
            or receipt['seed_id'] != seed or not receipt['forecast_consumption_verified']):
        raise ValueError('UNBOUND_PARENT')
    package = json.loads(raw)
    allowed = set(result['verified_event_ids'])
    tasks, holds = {}, {}
    for event in package['events']:
        key = event['event_id']
        if key not in allowed:
            continue
        try:
            if key in tasks or not key.replace('_','').isalnum() or event['gameday'] != day:
                raise ValueError('SCHEDULE_CONFLICT')
            if stamp(event['start_time_utc']) <= clock():
                raise ValueError('POST_START')
            packet = package['event_inputs'][key]
            if packet['context']['weekly_state']['state_id'] != receipt['state_id']:
                raise ValueError('WRONG_STATE')
            tasks[key] = prepare(event, packet, directory/key, status/'weekly', clock().isoformat())
        except Exception as exc:
            tasks.pop(key, None)
            holds[key] = str(exc)
    save(directory/'inputs.json', dict(tasks=tasks, holds=holds, package_sha256=digest(raw),
                                      model_digest=package['model_digest'], **OFF))
    if tasks:
        subprocess.run([sys.executable, str(Path(__file__).resolve()), str(directory.resolve())],
                       cwd=checkout, env={**os.environ, 'PYTHONPATH':str(checkout),
                       'PYTHONDONTWRITEBYTECODE':'1', 'NFL_WEEKLY_STATE_SEED_SHA256':seed},
                       check=True, timeout=1200)


def worker(directory):
    import numpy as np
    from pipelines.cards.adapters import nfl
    from models.nfl.contextual.recovered_inference import digest
    from fixture_recovery import save, stamp, OFF
    info = json.loads((directory/'inputs.json').read_bytes())
    model = nfl.load_artifact(nfl.DATA/'model_packed.json')
    if digest(model) != info['model_digest']:
        raise ValueError('MODEL_MISMATCH')
    recovered = json.loads((nfl.DATA/'recovered_parameters.json').read_bytes())
    for key, task in info['tasks'].items():
        folder = directory/key
        try:
            event = task['event']
            start = stamp(event['start_time_utc'])
            if key != event['event_id'] or clock() >= start:
                raise ValueError('POST_START_OR_EVENT_MISMATCH')
            trace, _, pairs = nfl.run(model, recovered, task['base'], task['context'], event,
                                      task['cutoff'], 100000, model_id=task['model_id'])
            if (trace['selected_arm'] != 'combined' or trace['action_authority'] is not False
                    or trace['market_input'] is not False or pairs.shape != (100000,2)):
                raise ValueError('INVALID_TOTAL_OUTPUT')
            import hashlib
            with (folder/'pairs.npy').open('xb') as f:
                np.save(f,pairs,allow_pickle=False)
            created = clock()
            if created >= start:
                raise ValueError('START_CROSSED')
            save(folder/'result.json',dict(event_id=key, computed=created.isoformat(), trace=trace,
                 pairs_sha256=hashlib.sha256((folder/'pairs.npy').read_bytes()).hexdigest(),
                 mean_total=float(pairs.sum(axis=1).mean()), settlement_eligible=False, **OFF))
        except Exception as exc:
            save(folder/'refusal.json',dict(event_id=key, reason=str(exc), **OFF))


if __name__ == '__main__':
    worker(Path(sys.argv[1]))
