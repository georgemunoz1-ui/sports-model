"""External, read-only health check for a completed Pacific training day.

Run outside Actions. Install GitHub CLI (gh) and use GH_TOKEN with repository metadata and Actions read.
No dispatch, re-enable, keepalive commit, credential persistence or artifact download.
A green result verifies hosted job and artifact metadata, not training-data content.
"""
import argparse
from datetime import date, datetime, time, timedelta, timezone
import json
import os
import subprocess
from urllib.parse import urlencode
from zoneinfo import ZoneInfo

REPO = 'georgemunoz1-ui/sports-model'
REPO_ID = 1176296395
ROOT = '/repos/' + REPO
FILE = 'training-capture.yml'
PATH = '.github/workflows/' + FILE
FLOW = ROOT + '/actions/workflows/' + FILE
JOB = 'Capture training schedules'
PT = ZoneInfo('America/Los_Angeles')
UTC = timezone.utc
MAX_BYTES = 4 * 1024 * 1024
MAX_CALLS = 16


class Refusal(ValueError):
    pass


def require(condition, code):
    if not condition:
        raise Refusal(code)


def instant(value):
    dt = datetime.fromisoformat(value.replace('Z', '+00:00'))
    require(dt.utcoffset() is not None, 'INVALID_CLOCK')
    return dt.astimezone(UTC)


def inventory(page, key):
    rows = page[key]
    require(isinstance(rows, list) and type(page['total_count']) is int
            and len(rows) == page['total_count'] < 100
            and all(type(r['id']) is int and r['id'] > 0 for r in rows)
            and len(set(r['id'] for r in rows)) == len(rows), 'INCOMPLETE_INVENTORY')
    return rows


def check(get, day=None, *, now=None):
    """Inject get(relative_path) for offline tests. Never use a manual run as coverage."""
    now = now or datetime.now(UTC)
    result = dict(repository=REPO, workflow=PATH, healthy=False, action_authority=False,
                  scope='HOSTED_METADATA_ONLY', observed_at=now.isoformat())
    try:
        require(now.utcoffset() is not None, 'INVALID_CLOCK')
        today = now.astimezone(PT).date()
        target = date.fromisoformat(day) if day is not None else today - timedelta(days=1)
        require(target < today, 'DAY_NOT_CLOSED')
        result['day'] = str(target)
        start = datetime.combine(target, time.min, PT)
        end = start + timedelta(days=1)
        due = start.replace(hour=7, minute=17)
        result.update(primary=due.isoformat(), reserve=due.replace(minute=29).isoformat())
        repo = get(ROOT)
        require(repo['full_name'] == REPO and repo['id'] == REPO_ID
                and repo['default_branch'] == 'main', 'DEFAULT_BRANCH')
        wf = get(FLOW)
        require(wf['path'] == PATH and type(wf['id']) is int and wf['id'] > 0, 'WORKFLOW_IDENTITY')
        result['workflow_state'] = wf['state']
        require(wf['state'] != 'disabled_inactivity', 'DISABLED_INACTIVITY')
        require(wf['state'] == 'active', 'WORKFLOW_INACTIVE')
        def utc(t):
            return t.astimezone(UTC).strftime('%Y-%m-%dT%H:%M:%SZ')
        query = urlencode(dict(branch='main', event='schedule', per_page=100,
                               created=utc(start)+'..'+utc(end-timedelta(seconds=1))))
        runs = inventory(get(FLOW+'/runs?'+query), 'workflow_runs')
        result['scheduled_runs'] = len(runs)
        require(runs, 'NO_SCHEDULED_RUN')
        require(len(runs) <= 4, 'EXCESS_RUNS')
        producers = []
        for run in runs:
            rid, sha, attempts = run['id'], run['head_sha'], run['run_attempt']
            require(run['workflow_id'] == wf['id'] and run['path'] == PATH
                    and run['repository']['full_name'] == REPO and run['repository']['id'] == REPO_ID
                    and run['head_repository']['id'] == REPO_ID and run['head_branch'] == 'main'
                    and run['event'] == 'schedule' and isinstance(sha, str)
                    and len(sha) == 40 and all(c in '0123456789abcdef' for c in sha),
                    'RUN_IDENTITY')
            created = instant(run['created_at'])
            require(due <= created < end, 'RUN_DATE_OR_CLOCK')
            require(run['status'] == 'completed' and type(attempts) is int
                    and 1 <= attempts <= 3, 'UNSETTLED_OR_EXCESS_ATTEMPTS')
            for attempt in range(1, attempts+1):
                route = ROOT+f'/actions/runs/{rid}/attempts/{attempt}/jobs?per_page=100'
                jobs = inventory(get(route), 'jobs')
                require(all(j['run_id'] == rid and j['run_attempt'] == attempt
                            and j['head_sha'] == sha and j['status'] == 'completed'
                            for j in jobs), 'JOB_IDENTITY')
                producer = [j for j in jobs if j['name'] == JOB]
                require(len(producer) == 1, 'PRODUCER_JOB_INVENTORY')
                if producer[0]['conclusion'] != 'skipped':
                    producers.append((run, attempt, producer[0]))
        require(producers, 'NO_PRODUCER')
        require(len(producers) == 1, 'DUPLICATE_PRODUCER')
        run, attempt, job = producers[0]
        rid = run['id']
        result.update(run_id=rid, attempt=attempt, sha=run['head_sha'], job_id=job['id'])
        require(attempt == run['run_attempt'] == 1 and run['conclusion'] == 'success'
                and job['conclusion'] == 'success', 'PRODUCER_FAILED_OR_SUPERSEDED')
        began, finished = instant(job['started_at']), instant(job['completed_at'])
        require(instant(run['created_at']) <= began <= finished < end, 'PRODUCER_CLOCK')
        result['start_delay_seconds'] = (began-due).total_seconds()
        require(began < due.replace(minute=55), 'LATE_PRODUCER')
        expected = f'training-{target}-{rid}-{attempt}'
        page = get(ROOT+f'/actions/runs/{rid}/artifacts?per_page=100')
        found = [a for a in inventory(page, 'artifacts') if a['name'] == expected]
        require(len(found) == 1, 'ARTIFACT_INVENTORY')
        item = found[0]
        source = item['workflow_run']
        require(source['id'] == rid and source['repository_id'] == REPO_ID
                and source['head_repository_id'] == REPO_ID and source['head_sha'] == run['head_sha']
                and source['head_branch'] == 'main' and item['expired'] is False
                and type(item['size_in_bytes']) is int and item['size_in_bytes'] > 0
                and began <= instant(item['created_at']) <= finished, 'ARTIFACT_IDENTITY')
        result.update(status='HEALTHY', healthy=True, artifact=expected, artifact_id=item['id'])
    except Refusal as exc:
        result['status'] = str(exc)
    except subprocess.TimeoutExpired:
        result.update(status='API_TIMEOUT')
    except subprocess.CalledProcessError:
        result.update(status='API_UNVERIFIED')
    except (OSError, ValueError, KeyError, TypeError, AttributeError, OverflowError) as exc:
        result.update(status='UNVERIFIED', error=type(exc).__name__)
    return result


def github_reader():
    """The GitHub CLI handles credentials. Never echo process stderr or tokens."""
    remaining = MAX_CALLS
    env = dict(os.environ, GH_PROMPT_DISABLED='1', GH_NO_UPDATE_NOTIFIER='1')

    def get(path):
        nonlocal remaining
        require(remaining > 0 and (path == ROOT or path.startswith(ROOT+'/actions/')), 'REQUEST_SCOPE')
        remaining -= 1
        cmd = ['gh', 'api', '--hostname', 'github.com', '--method', 'GET', path]
        body = subprocess.run(cmd, timeout=10, check=True, capture_output=True, env=env).stdout
        require(len(body) <= MAX_BYTES, 'RESPONSE_TOO_LARGE')
        return json.loads(body)

    return get


if __name__ == '__main__':
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument('--day', help='Completed Pacific YYYY-MM-DD. Default is yesterday.')
    report = check(github_reader(), cli.parse_args().day)
    print(json.dumps(report, sort_keys=True))
    raise SystemExit(0 if report['healthy'] else 1)
