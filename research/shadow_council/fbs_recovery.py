"""Separate Dec 22 FBS offline-history diagnostic. No forecast or registry writer."""
from datetime import timedelta
import os
from pathlib import Path
from tempfile import TemporaryDirectory

from . import freeze as f, grade, hosted
from .models import require

DAY = '2026-12-22'
REPO = 'georgemunoz1-ui/sports-model'
RUN = '51127132634'
SHA = 'b445877f138d2979089eb8f235f14e43350f5cfd'
INITIAL = 'slate-initial-51127132634-1'
RAW = 'evidence-raw-recovery-2026-12-22-51127132634-1'
PINS = {
    INITIAL: (17576762027, 'sha256:3f987c77b985dcfd90ac78f0834c35659d19de91260c08a7082c7077d8083da9'),
    RAW: (17577166096, 'sha256:cafa2884bea0fe71c4a1664e152481bbbebfa8ff7c4138bbcad08a045c9b7a1e'),
}
IDS = {'401874409', '401874410', '401874411'}
SCOPE = 'fbs.offline.recovery.20261222.v1'
FILES = Path(__file__).parent


def acquire(stages):
    require(os.environ['GITHUB_REPOSITORY'] == REPO and os.environ.get('GITHUB_ACTIONS') == 'true',
            'hosted repository only')
    run = hosted.api(f'runs/{RUN}/attempts/1')
    require(str(run['id']) == RUN and run['run_attempt'] == 1 and run['head_sha'] == SHA
            and run['head_branch'] == 'main' and run['event'] == 'workflow_dispatch'
            and run['path'] == '.github/workflows/daily-card.yml'
            and run['repository']['full_name'] == run['head_repository']['full_name'] == REPO
            and f.CLOCK(run['created_at']).astimezone(f.live.PT).date().isoformat() == DAY,
            'wrong producer')
    parent = dict(run=RUN, revision=SHA, day=DAY, attempt='1', artifacts={})
    for name, (artifact, digest) in PINS.items():
        a = hosted.api(f'artifacts/{artifact}')
        wf = a['workflow_run']
        require(a['id'] == artifact and a['digest'] == digest and a['name'] == name
                and a['expired'] is False and wf['head_sha'] == SHA and str(wf['id']) == RUN
                and wf['head_branch'] == 'main' and wf['head_repository_id'] == wf['repository_id']
                == run['repository']['id'], 'wrong parent artifact')
        hosted.download(a, stages/name)
        parent['artifacts'][name] = dict(id=artifact, digest=digest)
    return parent


def projection(original, slate, observed):
    """Build a new as-of union. Never change the earlier producer card or its clock."""
    require(original['authority'] is False and original['run'] == RUN and original['revision'] == SHA
            and original['day'] == DAY and observed.astimezone(f.live.PT).date().isoformat() == DAY
            and timedelta(0) <= observed - f.CLOCK(original['built']) <= timedelta(hours=6),
            'invalid source or slate clock')
    targets = [f.identity(g) for g in slate if g['league'] == 'FBS']
    require(len(targets) == len(IDS) and {g['id'] for g in targets} == IDS and
            targets == [f.identity(g) for g in original['games'] if g['league'] == 'FBS'],
            'wrong FBS cohort')
    for g in targets:
        start = f.CLOCK(g['start'])
        require(start.astimezone(f.live.PT).date().isoformat() == DAY and g['neutral'] is True,
                'unexpected fixture')
        g['archive'] = start <= observed
    return dict(run=RUN, revision=SHA, day=DAY, built=observed.isoformat(),
                initial_built=original['built'], projection=SCOPE, authority=False, games=targets)


def settle(rows, fresh, frozen, issued):
    require(frozen <= issued and issued.astimezone(f.live.PT).date().isoformat() == DAY,
            'invalid observation window')
    output = []
    for r in rows:
        require(set(r['laws']) <= {f.FORM, f.ANALOG, f.LAB}
                and not {'qb', 'stage_control', 'incumbent'}.intersection(r), 'non-shadow law')
        item = dict(f.identity(r), issues=r['issues'], models=list(r['laws']))
        output.append(item)
        games = [g for g in fresh if g['league'] == 'FBS' and g['id'] == r['id']]
        if issued >= f.CLOCK(r['start']):
            item['hold'] = 'POST_START'
        elif not r['laws']:
            item['hold'] = 'NO_OFFLINE_LAW'
        elif len(games) != 1 or f.identity(games[0]) != f.identity(r):
            item['hold'] = 'SCHEDULE_NOT_RECONFIRMED'
        else:
            g = games[0]
            require(frozen <= f.CLOCK(g['captured']) <= issued, 'quote clock')
            require(not g['quote'] or g['quote']['captured'] == g['captured'], 'price clock')
            item.update(quote=g['quote'], source=g['source'], cells=f.compare(r,g['quote']))
    return output


def main():
    root = Path('fbs-recovery')
    root.mkdir(exist_ok=False)
    with TemporaryDirectory() as tmp:
        stages = Path(tmp)
        parent = acquire(stages)
        initial = stages/INITIAL
        card = projection(f.read(initial/'card.json'), f.read(initial/'slate.json'), f.now())
        f.source.record(root/'projection.json',card)
        f.source.record(root/'slate.json',card['games'])
        f.source.record(root/'parent.json',parent)
        # prepare resolves the archive's complete manifests, retrieval clocks, SHA,
        # exact fixture identities, season and same-division regular finals.
        rows, provenance, errors = f.prepare(root,card,root,stages,parent)
    require(not errors and 'FBS' in provenance, 'offline binding failed: '+str(errors))
    code = {p.name:f.source.sha(p.read_bytes()) for p in
            [Path(__file__), Path(f.__file__), Path(f.source.__file__), Path(f.live.__file__),
             Path(f.lab_bridge.__file__), Path(f.team.__file__), FILES/'models.py', FILES/'college.py']}
    f.source.record(root/'laws.json',dict(cohort=SCOPE, code=code, history=provenance,
                                          rows=rows, parent=parent, **f.POLICY))
    digest = f.source.sha((root/'laws.json').read_bytes())
    frozen = f.now()
    require(timedelta(0) <= frozen - f.CLOCK(provenance['FBS']['cutoff']) <= timedelta(hours=6),
            'recovery source outside lifetime')
    fresh = f.live.capture(DAY, root/'snapshot')
    issued = f.now()
    results = settle(rows,fresh,frozen,issued)
    summary = dict(scheduled=len(results), eligible=sum('cells' in r for r in results))
    for key in f.MARKETS:
        cells = [r['cells'][key] for r in results if 'cells' in r]
        summary[key] = dict(lab=sum(f.LAB in c['arms'] for c in cells),
                            lab_market=sum(bool(c.get('market')) and f.LAB in c['arms'] for c in cells),
                            incumbent=0, lab_matched=0)
    def pin(name):
        return f.source.sha((FILES/name).read_bytes())
    result = dict(schema='council.shadow.v3', cohort=SCOPE, day=DAY, parent=parent,
                  run=os.environ['GITHUB_RUN_ID'], attempt=os.environ['GITHUB_RUN_ATTEMPT'],
                  revision=os.environ['GITHUB_SHA'], law_sha256=digest, protocol=pin('protocol.md'),
                  extension=pin('extension.md'), lab_protocol=pin('lab.md'), frozen=frozen.isoformat(),
                  issued=issued.isoformat(), summary=dict(FBS=summary), rows=results, **f.POLICY)
    f.source.record(root/'freeze.json',result)
    freeze_pin = f.source.sha((root/'freeze.json').read_bytes())
    grade.run(root,freeze_pin,root/'pregame')
    print('FBS RECOVERY',freeze_pin,summary)
    require(any(summary[k]['lab_market'] for k in f.MARKETS), 'no pregame market pairs')
    f.source.record(root/'verified.json',dict(freeze_sha256=freeze_pin,cohort=SCOPE,**f.POLICY))


if __name__ == '__main__':
    main()
