"""Follow-up tasks, GitHub activity, repository setup and alerts."""

import json
import tempfile
import unittest
from pathlib import Path
from datetime import UTC, datetime, timedelta
from email.message import Message
from unittest.mock import patch
from urllib.error import HTTPError

from aiagentpm import github, setup
from aiagentpm.alerts import alerts
from aiagentpm.database import confirmed_rows
from aiagentpm.protocol import block, validate_record
from aiagentpm.queries import Queries
from aiagentpm.repositories import Conflict, ManagedRepository, git
from aiagentpm.server import Worker
from aiagentpm.sync import Service


class Workspace(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name) / 'shop'
        self.root.mkdir()
        git(self.root, 'init', '-b', 'main')
        self.service = Service(Path(directory.name) / 'data')
        self.queries = Queries(self.service)

    def write(self, name, content):
        target = self.root / name
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(content, encoding='utf-8', newline='\n')


class FollowUpTests(Workspace):
    def setUp(self):
        super().setUp()
        self.write('.aiagentpm/project.md', block([{'type': 'project', 'id': 'shop', 'name': 'Shop'}]))
        self.write('.aiagentpm/tasks.md', block([{'type': 'task', 'id': 'T-1', 'project_id': 'shop', 'title': 'Review checkout',
                                                  'status': 'needs_human', 'priority': 'P0', 'requested_by': 'builder'}]))
        self.repo = self.service.register(str(self.root))['id']
        self.service.sync()

    def request_changes(self):
        operation = self.service.queue_action(self.repo, 'T-1', {
            'action': 'request_changes', 'operation_id': 'abcd1234-0000', 'response': 'Fix the shipping total\nThen retest.'})
        return operation['id']

    def open_tasks(self):
        return {item['id']: item for item in self.queries.list('task', {'status': 'open'})['items']}

    def test_request_changes_closes_the_review_and_opens_a_follow_up(self):
        key = self.request_changes()
        pending = self.open_tasks()
        self.assertEqual(list(pending), ['T-1-changes-abcd1234'])
        self.assertTrue(pending['T-1-changes-abcd1234']['pending_follow_up'])
        with self.assertRaises(Conflict):
            self.service.queue_action(self.repo, 'T-1-changes-abcd1234', {'action': 'complete'})
        self.assertEqual(self.service.flush(key)[0]['status'], 'synced')
        task = self.open_tasks()['T-1-changes-abcd1234']
        self.assertFalse(task['pending_follow_up'])
        self.assertEqual((task['title'], task['priority'], task['requested_by'], task['status']),
                         ('Fix the shipping total', 'P0', 'builder', 'todo'))
        self.service.sync(rebuild_index=True)
        self.assertEqual(list(self.open_tasks()), ['T-1-changes-abcd1234'])

    def confirmed(self):
        with self.service.database.open() as db:
            rows = db.execute("SELECT * FROM entities WHERE type='task'")
            return {row['id']: json.loads(row['payload']) for row in confirmed_rows(db, rows, self.repo)}

    def test_pending_changes_never_hide_or_publish_confirmed_work(self):
        op = self.request_changes()
        self.assertEqual(list(self.confirmed()), ['T-1'])
        self.assertEqual(self.confirmed()['T-1']['status'], 'needs_human')
        self.service.flush(op)
        first = 'T-1-changes-abcd1234'
        self.service.queue_action(self.repo, first, {'action': 'request_changes', 'response': 'Try again'})
        self.assertEqual(self.confirmed()[first]['status'], 'todo')
        self.assertEqual(len(self.confirmed()), 2)
        self.assertEqual(len(self.open_tasks()), 1)

    def test_real_task_overrides_a_pending_follow_up(self):
        self.request_changes()
        key = 'T-1-changes-abcd1234'
        self.write('reports/explicit.md', block([{'type': 'task', 'id': key, 'project_id': 'shop',
                                                  'title': 'Explicit task', 'status': 'todo'}]))
        self.service.sync()
        self.assertEqual(self.confirmed()[key]['title'], 'Explicit task')
        self.assertEqual(self.open_tasks()[key]['title'], 'Explicit task')

    def test_repeated_review_gets_a_new_follow_up_even_with_matching_operation_prefix(self):
        self.service.flush(self.request_changes())
        self.service.flush(self.service.queue_action(self.repo, 'T-1', {'action': 'reopen'})['id'])
        self.service.queue_action(self.repo, 'T-1', {'action': 'request_changes', 'operation_id': 'abcd1234-1111',
                                                     'response': 'Test refunds'})
        self.assertEqual({task['title'] for task in self.open_tasks().values()}, {'Fix the shipping total', 'Test refunds'})

    def test_invalid_follow_up_has_a_diagnostic(self):
        record = {'type': 'decision', 'id': 'd', 'task_id': 't', 'project_id': 'shop',
                  'action': 'request_changes', 'resolved_at': '2026-01-02T10:00:00Z'}
        self.assertFalse(validate_record(record))
        for item in [None, {}, {'id': 't', 'title': 'Same ID'}, {'id': 'new', 'title': ' '}]:
            self.assertTrue(validate_record(record | {'follow_up_task': item}))

    def test_follow_up_can_be_completed(self):
        self.service.flush(self.request_changes())
        done = self.service.queue_action(self.repo, 'T-1-changes-abcd1234', {'action': 'complete', 'operation_id': 'done-1'})
        self.assertEqual(self.service.flush(done['id'])[0]['status'], 'synced')
        self.assertEqual(self.open_tasks(), {})

    def test_follow_ups_keep_the_current_agent_and_can_be_updated_and_sent_back_again(self):
        self.write('reports/move.md', block([{'type': 'task_update', 'id': 'U-1', 'project_id': 'shop', 'task_id': 'T-1',
                                              'updated_at': '2026-01-01T10:00:00Z', 'changes': {'assigned_to': 'fixer'}}]))
        self.service.sync()
        self.service.flush(self.request_changes())
        first = 'T-1-changes-abcd1234'
        self.assertEqual(self.open_tasks()[first]['assigned_to'], 'fixer')
        self.write('reports/ask.md', block([{'type': 'task_update', 'id': 'U-2', 'project_id': 'shop', 'task_id': first,
                                             'updated_at': '2099-01-01T10:00:00Z', 'changes': {'status': 'needs_human'}}]))
        self.service.sync()
        self.assertEqual(self.open_tasks()[first]['status'], 'needs_human')
        # Sorts before the first decision's ID, so the order of records must not matter.
        again = self.service.queue_action(self.repo, first, {
            'action': 'request_changes', 'operation_id': '0000aaaa-0000', 'response': 'Round to cents'})
        self.assertEqual(self.service.flush(again['id'])[0]['status'], 'synced')
        for _ in range(2):
            task = self.open_tasks()[first + '-changes-0000aaaa']
            self.assertEqual((task['priority'], task['assigned_to']), ('P0', 'fixer'))
            self.service.sync(rebuild_index=True)


class SetupTests(Workspace):
    def test_one_step_setup_previews_then_adds_files_without_overwriting(self):
        self.write('AGENTS.md', '# Rules\n')
        self.write('reports/week.md', '# Week\n')
        with self.assertRaises(ValueError):
            self.service.register(str(self.root / 'missing'))
        repo = self.service.register(str(self.root))['id']
        plan = setup.preview(self.service, repo, instructions=True)
        self.assertTrue(plan['needed'])
        self.assertIn('reports/', plan['found'])
        self.assertFalse((self.root / '.aiagentpm').exists())
        setup.apply(self.service, repo, instructions=True, digest=plan['digest'])
        self.assertTrue((self.root / 'AGENTS.md').read_text(encoding='utf-8').startswith('# Rules\n'))
        self.assertIn(setup.LINE, (self.root / 'AGENTS.md').read_text(encoding='utf-8'))
        self.assertEqual([p['name'] for p in self.queries.projects()], ['shop'])
        self.assertFalse(setup.preview(self.service, repo)['needed'])
        with self.assertRaises(Conflict):
            setup.apply(self.service, repo, digest=plan['digest'])


    def managed(self, *links):
        self.write('README.md', '# Shop\n')
        git(self.root, 'add', '.')
        for path, target in links:
            oid = git(self.root, 'hash-object', '-w', '--stdin', data=target.encode()).decode().strip()
            git(self.root, 'update-index', '--add', '--cacheinfo', '120000', oid, path)
        git(self.root, '-c', 'user.name=t', '-c', 'user.email=t@example.com', 'commit', '-m', 'one')
        adapter = ManagedRepository(self.root.parent / 'bare', self.root.as_uri(), 'main', allow_file=True)
        adapter.fetch()
        repo = self.service.register(str(self.root))['id']
        with adapter:
            return setup._plan(self.service, repo, adapter, True)

    def test_setup_uses_markdown_defaults_including_future_folders(self):
        self.write('artifacts/example.bin', 'Fictional attachment')
        repo = self.service.register(str(self.root))['id']
        plan = setup.preview(self.service, repo)
        setup.apply(self.service, repo, digest=plan['digest'])
        self.write('reports/later.md', '# Later')
        self.service.sync()
        with self.service.database.open() as db:
            paths = {row['path'] for row in db.execute('SELECT path FROM source_files')}
        self.assertIn('reports/later.md', paths)
        self.assertNotIn('artifacts/example.bin', paths)

    def test_managed_setup_preserves_directories_and_case_variants(self):
        self.write('AGENTS.md/other.md', '# Other')
        plan, changes = self.managed()
        self.assertNotIn('AGENTS.md', changes)
        self.assertIn('left unchanged', plan['note'])

    def test_managed_setup_rejects_directory_at_project_file(self):
        self.write('.aiagentpm/project.md/notes.md', '# Notes')
        with self.assertRaises(Conflict):
            self.managed()

    def test_managed_setup_rejects_differently_cased_control_directory(self):
        self.write('.AIAGENTPM/notes.md', '# Notes')
        with self.assertRaises(Conflict):
            self.managed()

    def test_setup_never_replaces_a_symbolic_link_on_github(self):
        plan, changes = self.managed(('AGENTS.md', 'CLAUDE.md'))
        self.assertNotIn('AGENTS.md', changes)
        self.assertIn('left unchanged', plan['note'])

    def test_setup_stops_when_the_control_folder_is_a_link(self):
        with self.assertRaises(Conflict):
            self.managed(('.aiagentpm', 'elsewhere'))

    def test_interrupted_setup_can_be_repeated(self):
        repo = self.service.register(str(self.root))['id']
        plan = setup.preview(self.service, repo)
        original = Path.open

        def fail(path, *args, **kwargs):
            if path.name == 'decisions.md' and args and args[0] == 'xb':
                raise OSError('disk full')
            return original(path, *args, **kwargs)
        with patch.object(Path, 'open', fail), self.assertRaises(OSError):
            setup.apply(self.service, repo, digest=plan['digest'])
        plan = setup.preview(self.service, repo)
        self.assertTrue(plan['needed'])
        setup.apply(self.service, repo, digest=plan['digest'])
        self.assertFalse(setup.preview(self.service, repo)['needed'])

    def test_setup_requires_a_repository_and_the_reviewed_files(self):
        with self.assertRaises(LookupError):
            setup.preview(self.service, None)
        repo = self.service.register(str(self.root))['id']
        plan = setup.preview(self.service, repo)
        with self.assertRaises(Conflict):
            setup.apply(self.service, repo, instructions=True, digest=plan['digest'])
        self.assertFalse((self.root / '.aiagentpm').exists())


class GitHubTests(Workspace):
    def test_activity_and_alerts_show_failing_checks_and_runs(self):
        replies = {
            'pulls?': [{'number': 7, 'title': 'Add coupons', 'html_url': 'https://github.com/o/r/pull/7',
                        'user': {'login': 'bot'}, 'draft': False, 'head': {'sha': 'abc'}, 'updated_at': 'now'},
                       {'number': 8, 'title': 'Draft', 'html_url': 'javascript:alert(1)', 'draft': True, 'head': {'sha': 'def'}}],
            'check-runs': {'check_runs': [{'status': 'completed', 'conclusion': 'failure'}]},
            '/status': {'statuses': []},
            'actions/runs': {'workflow_runs': [
                {'workflow_id': 1, 'status': 'completed', 'conclusion': 'failure', 'name': 'tests',
                 'html_url': 'https://github.com/o/r/actions/runs/2'},
                {'workflow_id': 1, 'status': 'completed', 'conclusion': 'success', 'name': 'tests'}]},
        }
        with patch.object(github, 'api', lambda path, token: next(v for k, v in replies.items() if k in path)):
            activity, error = github.fetch('o/r', 'main', {}, 'token')
        self.assertIsNone(error)
        self.assertEqual([p['checks'] for p in activity['pulls']], ['failing', 'failing'])
        self.assertEqual(activity['pulls'][1]['url'], '')
        self.assertEqual([run['name'] for run in activity['runs']], ['tests'])
        with patch.object(Service, 'refresh_metadata', return_value={}):
            repo = self.service.register('o/r')['id']
        with patch.object(github, 'github_token', return_value='token'), \
                patch.object(github, 'fetch', return_value=(activity, None)), \
                patch.object(github, 'branches', return_value=3):
            github.refresh(self.service, repo)
        self.assertEqual(len(self.queries.home()['github'][0]['pulls']), 1)
        self.assertEqual(sorted(a['title'] for a in alerts(self.queries)),
                         ['CI failing on main', 'Checks failing on a pull request', 'Pull request open'])

    def pull(self, **fields):
        return {'number': 7, 'title': 'Add coupons', 'html_url': 'https://github.com/o/r/pull/7',
                'head': {'sha': 'abc'}, 'updated_at': 'now'} | fields

    def test_a_pass_is_checked_again_after_a_while(self):
        calls = []

        def api(path, token):
            calls.append(path)
            return [self.pull()] if 'pulls?' in path else {'check_runs': [{'status': 'completed', 'conclusion': 'failure'}]}
        stamp = datetime.now(UTC)
        old = {'number': 7, 'sha': 'abc', 'updated_at': 'now', 'checks': 'passing', 'checked_at': stamp.isoformat()}
        with patch.object(github, 'api', api):
            self.assertEqual(github.fetch('o/r', None, {'pulls': [old]}, 't')[0]['pulls'][0]['checks'], 'passing')
            self.assertEqual(len(calls), 1)
            old['checked_at'] = (stamp - timedelta(hours=1)).isoformat()
            self.assertEqual(github.fetch('o/r', None, {'pulls': [old]}, 't')[0]['pulls'][0]['checks'], 'failing')

    def test_refused_checks_are_asked_once_and_fork_runs_are_ignored(self):
        calls = []

        def api(path, token):
            calls.append(path)
            if 'check-runs' in path:
                raise HTTPError(path, 403, 'Forbidden', Message(), None)
            return [self.pull(), self.pull(number=8)] if 'pulls?' in path else {'workflow_runs': [
                {'workflow_id': 1, 'status': 'completed', 'conclusion': 'failure', 'name': 'tests', 'event': 'pull_request'}]}
        with patch.object(github, 'api', api):
            activity, error = github.fetch('o/r', 'main', {}, 't')
        self.assertEqual(sum('check-runs' in path for path in calls), 1)
        self.assertIn('check results', error)
        self.assertEqual((len(activity['pulls']), activity['runs']), (2, []))

    def test_incomplete_check_results_cannot_pass(self):
        def api(path, token):
            return [self.pull()] if 'pulls?' in path else {
                'total_count': 101, 'check_runs': [{'status': 'completed', 'conclusion': 'success'}]}
        with patch.object(github, 'api', api):
            activity, error = github.fetch('o/r', None, {}, 't')
        self.assertEqual(activity['pulls'][0]['checks'], 'unknown')
        self.assertIn('100 checks', error)
        self.assertIn('No branch', error)

    def test_check_state_needs_a_result(self):
        done = lambda result: {'status': 'completed', 'conclusion': result}
        self.assertEqual(github.check_state([done('cancelled')], []), 'none')
        self.assertEqual(github.check_state([done('success'), done('skipped')], []), 'passing')
        self.assertEqual(github.check_state([done('success'), {'status': 'queued'}], []), 'pending')

    def test_a_request_limit_keeps_the_last_activity(self):
        with patch.object(Service, 'refresh_metadata', return_value={}):
            repo = self.service.register('o/r')['id']
        seen = {'pulls': [{'number': 7, 'title': 'Add coupons', 'url': '', 'author': '', 'draft': False, 'sha': 'abc',
                           'updated_at': 'now', 'checks': 'passing'}], 'runs': []}
        with patch.object(github, 'github_token', return_value='t'), patch.object(github, 'branches', side_effect=[3, None]), \
                patch.object(github, 'fetch', side_effect=[(seen, None), github.RateLimited('GitHub request limit reached.')]):
            github.refresh(self.service, repo)
            with self.service.database.open(write=True) as db:
                db.execute("UPDATE github_activity SET attempted_at='2026-01-01T00:00:00Z'")
            github.refresh(self.service, repo)
        item = self.queries.home()['github'][0]
        self.assertEqual((len(item['pulls']), item['error']), (1, 'GitHub request limit reached.'))
        with self.service.database.open() as db:
            self.assertIn('"branches": 3', db.execute('SELECT payload FROM github_activity').fetchone()[0])

    def test_a_github_failure_does_not_stop_the_worker(self):
        local = self.service.register(str(self.root))
        self.service.register('example/other')
        with patch.object(Service, 'metadata', return_value={'visibility': 'private'}), \
                patch.object(github, 'refresh', side_effect=RuntimeError('boom')) as refresh, \
                patch.object(Service, 'refresh_metadata', return_value={}), \
                patch.object(Service, 'publish_briefs', return_value=[]) as briefs, self.assertLogs('aiagentpm.server', 'ERROR'):
            worker = Worker(self.service, startup=False)
            worker.submit('sync', local['id'])
            try:
                deadline = datetime.now(UTC) + timedelta(seconds=15)
                while not (refresh.called and briefs.called) and datetime.now(UTC) < deadline:
                    worker.stop.wait(.05)
                refresh.assert_called_once_with(self.service, local['id'])
                self.assertTrue(briefs.called)
                self.assertFalse(worker.busy())
            finally:
                worker.stop.set()
                worker.thread.join(5)
                worker.watcher.join(5)


class AlertTests(Workspace):
    def test_two_agents_in_one_repository_have_separate_alerts(self):
        runs = [{'type': 'run', 'id': agent + '-1', 'project_id': 'shop', 'agent_id': agent, 'status': 'failed',
                 'started_at': '2026-01-01T10:00:00Z'} for agent in ('one', 'two')]
        self.write('.aiagentpm/project.md', block([{'type': 'project', 'id': 'shop', 'name': 'Shop'}]))
        self.write('.aiagentpm/agents.md', block([{'type': 'agent', 'id': agent, 'name': agent} for agent in ('one', 'two')]))
        self.write('reports/runs.md', block(runs))
        self.service.register(str(self.root))
        self.service.sync()
        found = [item['key'] for item in alerts(self.queries) if item['title'] == 'Check an agent']
        self.assertEqual(len(set(found)), 2)


if __name__ == '__main__':
    unittest.main()
