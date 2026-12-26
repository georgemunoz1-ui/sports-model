"""Synthetic Actions API inventory. No live GitHub calls."""
from copy import deepcopy
from datetime import datetime, timezone
from unittest import TestCase
from unittest.mock import patch
from urllib.parse import parse_qs

from scripts import check_training_capture as watch

SHA = 'a'*40
DAY = '2026-12-25'
NOW = datetime(2026,12,26,18,tzinfo=timezone.utc)


def page(key, rows):
    return dict(total_count=len(rows), **{key:rows})


class Keepalive(TestCase):
    def setUp(self):
        self.repo = dict(id=watch.REPO_ID, full_name=watch.REPO, default_branch='main')
        self.flow = dict(id=9, path=watch.PATH, state='active')
        self.calls = []
        self.runs, self.attempts = [], {}
        self.add(1)
        self.art = dict(id=99, name='training-2026-12-25-1-1', expired=False, size_in_bytes=100,
                        created_at=DAY+'T15:21:00Z',
                        workflow_run=dict(id=1, repository_id=watch.REPO_ID, head_repository_id=watch.REPO_ID,
                                          head_sha=SHA, head_branch='main'))

    def add(self, rid, state='success'):
        self.runs.append(dict(id=rid, head_sha=SHA, run_attempt=1, workflow_id=9,
                              path=watch.PATH, repository=self.repo, head_repository=self.repo, head_branch='main',
                              event='schedule', created_at=DAY+'T15:17:05Z',
                              status='completed', conclusion='success'))
        self.attempts[rid,1] = [dict(id=rid+20, run_id=rid, run_attempt=1, head_sha=SHA,
                                    name=watch.JOB, status='completed', conclusion=state,
                                    started_at=DAY+'T15:18:00Z', completed_at=DAY+'T15:22:00Z')]

    def get(self, path):
        self.calls.append(path)
        if path == watch.ROOT:
            return self.repo
        if path == watch.FLOW:
            return self.flow
        if path.startswith(watch.FLOW+'/runs?'):
            query = parse_qs(path.split('?')[1])
            self.assertEqual((query['branch'],query['event']), (['main'],['schedule']))
            return page('workflow_runs',self.runs)
        for (rid, attempt), jobs in self.attempts.items():
            if path == watch.ROOT+f'/actions/runs/{rid}/attempts/{attempt}/jobs?per_page=100':
                return page('jobs',jobs)
        if path == watch.ROOT+'/actions/runs/1/artifacts?per_page=100':
            return page('artifacts',[self.art])
        self.fail('unexpected GET '+path)

    def check(self, status, day=None):
        result = watch.check(self.get, day, now=NOW)
        self.assertEqual(result['status'], status)
        self.assertEqual(result['healthy'], status == 'HEALTHY')
        self.assertFalse(result['action_authority'])
        return result

    def test_healthy_and_suppressed_reserve(self):
        self.add(2,'skipped')
        result = self.check('HEALTHY')
        self.assertEqual(result['day'],DAY)
        self.assertEqual(result['artifact_id'],99)
        self.assertEqual(result['start_delay_seconds'],60)
        self.assertEqual(result['reserve'],DAY+'T07:29:00-08:00')

    def test_inactivity_disabled_and_missing(self):
        for state, status in [('disabled_inactivity','DISABLED_INACTIVITY'),
                              ('disabled_manually','WORKFLOW_INACTIVE')]:
            self.flow['state'] = state
            self.check(status)
        self.flow['state'] = 'active'
        self.runs.clear()
        self.check('NO_SCHEDULED_RUN')

    def test_skip_is_not_capture_and_cannot_hide_failure(self):
        self.attempts[1,1][0]['conclusion'] = 'skipped'
        self.check('NO_PRODUCER')
        self.add(2,'failure')
        self.check('PRODUCER_FAILED_OR_SUPERSEDED')

    def test_duplicate_across_run_or_attempt(self):
        self.add(2)
        self.check('DUPLICATE_PRODUCER')
        self.runs.pop()
        self.runs[0]['run_attempt'] = 2
        self.attempts[1,2] = [dict(self.attempts[1,1][0],run_attempt=2,id=32)]
        self.check('DUPLICATE_PRODUCER')

    def test_attempt_two_cannot_be_the_only_success(self):
        self.runs[0]['run_attempt'] = 2
        self.attempts[1,2] = [dict(self.attempts[1,1][0],run_attempt=2,id=32)]
        self.attempts[1,1][0]['conclusion'] = 'skipped'
        self.art['name'] = 'training-2026-12-25-1-2'
        self.check('PRODUCER_FAILED_OR_SUPERSEDED')

    def test_capture_job_at_window_close_is_late(self):
        self.attempts[1,1][0].update(started_at=DAY+'T15:55:00Z',completed_at=DAY+'T15:58:00Z')
        self.art['created_at'] = DAY+'T15:56:00Z'
        self.check('LATE_PRODUCER')

    def test_uncertain_inventories_hold(self):
        self.attempts[1,1] = []
        self.check('PRODUCER_JOB_INVENTORY')
        self.runs[0]['run_attempt'] = 4
        self.check('UNSETTLED_OR_EXCESS_ATTEMPTS')
        with self.assertRaises(watch.Refusal):
            watch.inventory(dict(total_count=2,jobs=[{'id':9}]),'jobs')

    def test_manual_or_other_branch_not_credit(self):
        for name, bad in [('head_branch','test'),('event','workflow_dispatch'),('workflow_id',10),
                          ('path','.github/workflows/daily-card.yml')]:
            original = self.runs[0][name]
            self.runs[0][name] = bad
            self.check('RUN_IDENTITY')
            self.runs[0][name] = original
        self.repo['default_branch'] = 'other'
        self.check('DEFAULT_BRANCH')

    def test_early_or_wrong_job(self):
        self.runs[0]['created_at'] = DAY+'T15:16:59Z'
        self.check('RUN_DATE_OR_CLOCK')
        self.runs[0]['created_at'] = DAY+'T15:17:05Z'
        self.attempts[1,1][0]['head_sha'] = 'b'*40
        self.check('JOB_IDENTITY')

    def test_artifact_requirements(self):
        original = deepcopy(self.art)
        for bad in [dict(expired=True),dict(size_in_bytes=0),dict(created_at=DAY+'T15:17:00Z'),
                    dict(workflow_run=dict(original['workflow_run'],id=3))]:
            self.art = dict(original,**bad)
            self.check('ARTIFACT_IDENTITY')
        self.art = dict(original,name='training-2026-12-25-1-2')
        self.check('ARTIFACT_INVENTORY')

    def test_utc_range_on_transition_dates(self):
        self.runs.clear()
        for day, span in [('2026-03-08','2026-03-08T08:00:00Z..2026-03-09T06:59:59Z'),
                          ('2026-11-01','2026-11-01T07:00:00Z..2026-11-02T07:59:59Z')]:
            self.check('NO_SCHEDULED_RUN',day)
            self.assertEqual(parse_qs(self.calls[-1].split('?')[1])['created'],[span])

    def test_open_day_and_api_errors_are_unhealthy(self):
        self.check('DAY_NOT_CLOSED','2026-12-26')
        self.assertEqual(self.calls,[])
        def down(path):
            raise TimeoutError('sensitive')
        status = watch.check(down,now=NOW)
        self.assertFalse(status['healthy'])
        self.assertNotIn('sensitive',str(status))

    @patch.object(watch.subprocess, 'run')
    def test_transport_get_only_and_bounded(self, run):
        run.return_value.stdout = b'{}'
        get = watch.github_reader()
        for _ in range(watch.MAX_CALLS):
            self.assertEqual(get(watch.FLOW),{})
        with self.assertRaises(watch.Refusal):
            get(watch.FLOW)
        for call in run.call_args_list:
            self.assertEqual(call.args[0], ['gh','api','--hostname','github.com',
                                             '--method','GET',watch.FLOW])
            self.assertEqual(call.kwargs['timeout'],10)

    @patch.object(watch.subprocess, 'run')
    def test_hard_timeout(self, run):
        run.side_effect = watch.subprocess.TimeoutExpired('gh', 10)
        result = watch.check(watch.github_reader(), now=NOW)
        self.assertEqual(result['status'], 'API_TIMEOUT')
        self.assertFalse(result['healthy'])

    def test_repository_identity(self):
        self.runs[0]['head_repository'] = dict(self.repo,id=1)
        self.check('RUN_IDENTITY')
        self.runs[0]['head_repository'] = self.repo
        self.art['workflow_run']['repository_id'] = 1
        self.check('ARTIFACT_IDENTITY')
