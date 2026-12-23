"""Independent readback of the Dec 22 scheduled paper workflow. No prediction code."""
from pathlib import Path
from hashlib import sha256
from datetime import datetime
from zoneinfo import ZoneInfo
from zipfile import ZipFile
import csv, gzip, io, json, math, sys

def check(ok, reason):
    if not ok:
        raise ValueError(reason)

def digest(b):
    return sha256(b).hexdigest()

def verify_archive(root, archive):
    # Identities from GitHub main, event=workflow_run. Pinned workflow only
    # executes verify on scheduled Daily Card completion or manual/PR triggers.
    check(digest(archive.read_bytes())=='170336a3fdbedc80df73843fae348399803c26e9487bfcd20b53e1ab749b5191','wrong artifact')
    with ZipFile(archive) as z:
        raw=z.read('paper-output/receipt.json')
        r=json.loads(raw)
        source=json.loads(z.read('paper-input/SOURCE_MANIFEST.json'))
        check(source==r['source'] and len(source['files'])==2,'manifest')
        t=datetime.fromisoformat
        issued=t(r['generated_utc'])
        cutoff=t(r['cutoff_utc'])
        check(cutoff<=issued and r['policy_id']=='nfl.rj006.paper.weekly.2026.v1'
              and r['model_id']=='nfl.rs.epa_logit_ridge.v0_2.shadow','policy')
        pins={'.github/workflows/rj006-paper.yml':'934eb5c240c5fdf85d6c3081bdffd04575ee1a22f79e4c8b7136ac61f3508b91',
              'scripts/rj006_paper.py':r['policy_sha256'],
              'scripts/rj006_capture.py':'4e7565afaaba014634bcb77c5230dcff3bcc27201fe56a1ed053d6abe4c48412',
              'data/nfl/model/registry_v4.json':r['parent_registry_sha256'],
              'docs/releases/2026-12-20-rj006-recovery/paper-seed-2026.json':r['seed_sha256']}
        for name,pin in pins.items():
            check(digest((root/name).read_bytes())==pin,name)
        check(r['status']=='PAPER_ONLY' and r['selection']=='NO_PICK' and r['official_units']==0
              and r['disposition']=='RED/HOLD' and all(r[k] is False for k in
              ('action_authority','forecast_registration','qualified_evidence','market_overlay','score_simulation')),'authority')
        for f in source['files']:
            check(t(f['retrieved_utc'])<=cutoff and digest(z.read('paper-input/'+f['filename']))==f['sha256'],'receipt')
        season={g['game_id']:g for g in csv.DictReader(io.StringIO(z.read('paper-input/nfl_games.csv').decode()))
                if g['season']=='2026' and g['game_type']=='REG'}
        past={i:g for i,g in season.items() if int(g['week'])<16}
        check(len(past)==224 and '2026_15_NE_KC' in past and all(
            g['home_score'] and g['away_score'] for g in past.values()),'prior coverage')
        with gzip.open(z.open('paper-input/play_by_play_2026.csv.gz'),'rt') as fh:
            reader=csv.reader(fh)
            header=next(reader)
            j,h,a,w=(header.index(k) for k in ['game_id','home_team','away_team','week'])
            covered=set()
            n=0
            for row in reader:
                n+=1
                i=row[j]
                check(i in past and (row[h],row[a],int(row[w]))==
                      (past[i]['home_team'],past[i]['away_team'],int(past[i]['week'])),'play identifiers')
                covered.add(i)
        audit=r['history_audit']
        check(covered==set(past) and len(covered)==audit['completed_games_with_pbp']
              and n==audit['pbp_rows_loaded'] and audit['completed_games_without_pbp']==0,'play coverage')
        target={i:g for i,g in season.items() if g['week']=='16'}
        check(len(r['events'])==len(target)==16 and set(target)=={e['game_id'] for e in r['events']},'target games')
        for e in r['events']:
            g=target[e['game_id']]
            start=t(g['gameday']+'T'+g['gametime']).replace(tzinfo=ZoneInfo('America/New_York'))
            check(e['week']==16 and (e['home'],e['away'])==(g['home_team'],g['away_team'])
                  and issued<t(e['start_utc'])==start and not g['home_score'] and not g['away_score']
                  and all(math.isfinite(x) for x in e['prediction'].values()) and
                  0<=e['prediction']['home_win']<=1,'week 16 freeze')
        return dict(workflow_run=51148309807,artifact_id=17586375111,
                    trigger='workflow_run following scheduled Daily Card',sha='b445877f138d2979089eb8f235f14e43350f5cfd',
                    receipt_sha256=digest(raw),artifact_sha256=digest(archive.read_bytes()),
                    cutoff=r['cutoff_utc'],issued=r['generated_utc'],first_start=min(e['start_utc'] for e in r['events']),
                    prior_games=len(past),raw_pbp_rows=n,prior_missing_pbp=0,week=16,paper_events=len(target),
                    scheduled_paper_execution_observed=True,registry_changed=False,
                    qualification_credit=0,action_authority=False,official_units=0)

DIRECTORY = 'docs/releases/2026-12-22-recovery/'
PINS = {'scheduled-receipt.json': '9e301bf8682426c0755d77a80d9ebe1678f0331dcf2df77351dc928b0713b589',
        'scheduled-readback.json': '04e680b691a87e00dc0398b6c21a7b7b593d5e0b72b47d93e6a3bc63fe68fae1'}


def verify(root, archive=None):
    """Only a pinned scheduled successor can finish unit six.

    The full ZIP was independently verified at review. CI checks the small
    immutable receipts and executable lineage on every reconciliation.
    Pass the original archive to repeat the row-by-row check as well.
    """
    from scripts.recovery_intake import read_pinned
    from scripts import rj006_acceptance
    base = root / DIRECTORY
    for name in PINS:
        check(not (base/name).is_symlink(), 'SYMLINK')
    r, report = [read_pinned(base/name, pin) for name, pin in PINS.items()]
    # Re-check all parent pins, including the schedule-only workflow guard.
    validation = rj006_acceptance.verify(root)
    check(validation['policy_id'] == r['policy_id'] and
          r['model_id'] == 'nfl.rs.epa_logit_ridge.v0_2.shadow', 'IDENTITY')
    for name, key in [('scripts/rj006_paper.py', 'policy_sha256'),
                      ('data/nfl/model/registry_v4.json', 'parent_registry_sha256'),
                      ('docs/releases/2026-12-20-rj006-recovery/paper-seed-2026.json', 'seed_sha256')]:
        path = root/name
        check(not path.is_symlink() and digest(path.read_bytes()) == r[key], 'LINEAGE')
    check(r['status'] == 'PAPER_ONLY' and r['selection'] == 'NO_PICK'
          and r['official_units'] == 0 and r['disposition'] == 'RED/HOLD'
          and all(r[k] is False for k in ('action_authority', 'forecast_registration',
                  'qualified_evidence', 'market_overlay', 'score_simulation')), 'AUTHORITY')
    t = datetime.fromisoformat
    cutoff = t(r['cutoff_utc'])
    issued = t(r['generated_utc'])
    events = r['events']
    check(report['receipt_sha256'] == PINS['scheduled-receipt.json'] and
          report['scheduled_paper_execution_observed'] is True and
          report['workflow_run'] == 51148309807 and report['artifact_id'] == 17586375111
          and report['issued'] == r['generated_utc'] and report['cutoff'] == r['cutoff_utc']
          and cutoff <= issued < min(t(e['start_utc']) for e in events)
          and len(r['source']['files']) == 2 and
          all(t(f['retrieved_utc']) <= cutoff for f in r['source']['files']), 'SCHEDULED_CLOCK')
    h = r['history_audit']
    check(h['games_loaded'] == h['completed_games_with_pbp'] == report['prior_games'] == 224
          and h['completed_games_without_pbp'] == 0
          and h['pbp_rows_loaded'] == report['raw_pbp_rows'] == 38996
          and len(events) == len({e['game_id'] for e in events}) == report['paper_events'] == 16
          and all(e['week'] == 16 for e in events), 'COVERAGE')
    if archive is not None:
        check(verify_archive(root, archive) == report, 'ARCHIVE_READBACK')
    return dict(report, checked_zip_this_run=archive is not None)


if __name__ == '__main__':
    print(json.dumps(verify(Path(__file__).resolve().parents[1], Path(sys.argv[1])), indent=2))
