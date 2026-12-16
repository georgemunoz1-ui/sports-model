"""Audit immutable opportunity exports. A pass never enables selection or release."""
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import platform
import sys
import tempfile
import zipfile

import numpy as np
import pandas as pd
import pyarrow
from gates import (KEY, check, equal, sha, unique, csvfile, jsonfile, inspect_zip,
                   load_pairs, validate_support, nba_checks)
import paired
import replay

HERE = Path(__file__).resolve().parent
PRODUCERS = HERE.parent / 'opportunity16'
SEATS = ('07', '08', '09', '10', '11')
BRANCH = 'lab/dec16-opportunity-20261216'


def now():
    return datetime.now(timezone.utc).isoformat()


def dump(path, obj):
    with path.open('x', encoding='utf-8') as f:
        json.dump(obj, f, allow_nan=False, indent=2)
        f.write('\n')


def retention(p_values):
    """Only a complete five-seat primary p-value family can enter the correction.

    This interface performs statistics only. It cannot authenticate seat inputs or
    approve retention. The frozen player archives have no seat-level observations.
    """
    check(set(p_values) <= set(SEATS), 'wrong candidate identity')
    missing = [k for k in SEATS if p_values.get(k) is None]
    result = dict(required=list(SEATS), missing=missing, promotion=False,
                  decision='NON_DECISIONAL', verified_addendum=False)
    if missing:
        result.update(status='BLOCKED_MISSING_SEAT_EVIDENCE', holm=None)
    else:
        result.update(status='DIAGNOSTIC_ONLY', holm=paired.holm(p_values))
    return result


def bind_historical(frames, out):
    """Each observed score must match one verified support per arm."""
    hist = pd.read_csv(out / 'historical_support.csv', dtype={'player_id':str},
                       float_precision='round_trip', keep_default_na=False)
    unique(hist, KEY + ['league','arm'])
    check(len(hist) == 19578 and (hist.n == hist.over_n + hist.under_n).all()
          and hist.push_n.eq(0).all(), 'historical support mass')
    rows = []
    for league, frame in frames.items():
        frame['player_id'] = frame.player_id.astype(str)
        for arm, prob in [('baseline','baseline_over'), ('adjusted','over')]:
            h = hist[(hist.league == league) & (hist.arm == arm)]
            check(len(h) == len(frame), 'historical coverage')
            h = h.set_index(KEY).loc[pd.MultiIndex.from_frame(frame[KEY])]
            for observed, retained in [(h.actual, frame.actual), (h.line, frame.line),
                                       (h.brier, frame[arm+'_brier']), (h.p_over, frame[prob])]:
                equal(observed.to_numpy(), retained.to_numpy(), 'archived support link')
            if league == 'NFL':
                # MAE is new and derived strictly from digest-checked replay.
                frame[arm+'_mae'] = h.abs_error.to_numpy()
            else:
                equal(h.abs_error.to_numpy(), frame[arm+'_mae'].to_numpy(), 'MAE')
            flags = h['flags']
            rows.append(dict(league=league, arm=arm, rows=len(h),
                             constant=int(flags.str.contains('CONSTANT').sum()),
                             one_sided=int(flags.str.contains('ONE_SIDED').sum()),
                             gaps=int(flags.str.contains('INTERIOR_GAPS').sum()),
                             flagged=int(flags.ne('').sum()),
                             digest_bound=int(h.reference_joint_hash.ne('').sum())))
    pd.DataFrame(rows).to_csv(out / 'historical_quality.csv',index=False)
    return rows


def execute():
    check(os.environ.get('GITHUB_ACTIONS') == 'true' and
          os.environ.get('GITHUB_REF') == 'refs/heads/'+BRANCH and
          os.environ.get('GITHUB_REPOSITORY') == 'georgemunoz1-ui/sports-model' and
          os.environ.get('GITHUB_EVENT_NAME') == 'push', 'isolated hosted workflow only')
    root = Path(os.environ['RUNNER_TEMP'])
    out = root / 'report'
    out.mkdir()
    started = now()
    sys.path.insert(0, str(PRODUCERS))
    sources = jsonfile(HERE / 'sources.json')
    check(len(sources)==3 and {s['name'] for s in sources}==
          {'player-nfl','player-nhl','player-nba'}, 'wrong archive population')
    with tempfile.TemporaryDirectory() as tmp:
        stage = Path(tmp)
        for m in sources:
            source = root / 'archives' / (str(m['id'])+'.zip')
            m['verified_files'] = inspect_zip(source,m)
            with zipfile.ZipFile(source) as z:
                z.extractall(stage / m['name'])
        dump(out/'verified_sources.json', sources)
        print('All original player archives verified.', flush=True)
        ds, live = validate_support(stage, out)
        nba_checks(stage,out,ds)
        labels = ds.disposition.value_counts().to_dict()
        check(labels == {'CONDITIONAL':2182, 'COUNTERFACTUAL':4, 'SUPPRESSED':40},'dispositions')
        print('Retained support verified', labels, flush=True)
        frames = load_pairs(stage, out)
        historical = replay.run(stage, out)
        quality = bind_historical(frames, out)
        print('Paired score and support gates passed', historical, flush=True)
        # No exclusions based on shape flags. Doing so changes the estimand.
        detail = paired.run(frames, out)
        seats = retention({})
        dump(out/'retention.json',seats)
        print('Exploratory cohorts', detail['candidate_favorable'], flush=True)
    workflow = HERE.parents[1]/'.github/workflows/opportunity16-audit.yml'
    files = [workflow, HERE/'sources.json', *sorted(HERE.glob('*.py'))]
    sources_used = {p.name:sha(p.read_bytes()) for p in files}
    receipt = dict(schema='opportunity16.paired-audit.v1', started=started, completed=now(),
                   branch=BRANCH, commit=os.environ['GITHUB_SHA'], run=os.environ['GITHUB_RUN_ID'],
                   attempt=os.environ['GITHUB_RUN_ATTEMPT'], python=platform.python_version(),
                   numpy=np.__version__, pandas=pd.__version__, pyarrow=pyarrow.__version__,
                   code=sources_used, historical=historical, quality=quality, live_labels=labels,
                   live_support_rows=len(live), live_gates=live.gate.value_counts().to_dict(),
                   live_baselines=len(ds), primary_favorable=detail['candidate_favorable']['2'],
                   bootstrap_replicates=paired.B, seat_family=seats['status'],
                   health_exit=int((root/'checks'/'health_exit.txt').read_text().strip()),
                   integrity='PASS', validation='HOLD', release='RED_HOLD', pick='NO_PICK',
                   action=False, units=0, overlay=False, registration=False, promotion=False,
                   scope='Frozen December 16 player backtests. No prospective council credit.')
    dump(out/'receipt.json',receipt)
    with (out/'SHA256SUMS').open('x') as fh:
        for p in sorted(out.iterdir()):
            if p.name!='SHA256SUMS':
                print(sha(p.read_bytes()),p.name,sep='  ',file=fh)


if __name__ == '__main__':
    execute()
