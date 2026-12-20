import json
import os
import tempfile
import threading
import time
import unittest
from datetime import UTC, datetime, timedelta
from pathlib import Path
from unittest.mock import patch
from urllib.error import HTTPError
from urllib.request import Request, urlopen

from aiagentpm.examples import create_examples
from aiagentpm.metrics import performance
from aiagentpm.profiles import PALETTE
from aiagentpm.protocol import block, initialize, parse
from aiagentpm.queries import Queries
from aiagentpm.repositories import Conflict, GitError, ManagedRepository, git
from aiagentpm.server import Handler, LocalServer
from aiagentpm.sync import LEDGER, Service

STAMP = '2026-01-01T10:00:00+00:00'


def task(key, project='test-project', **fields):
    return {'type': 'task', 'id': key, 'title': 'Investigate reporting ' + key, 'project_id': project,
            'status': 'todo', 'created_at': STAMP} | fields


def add_records(root, path, records):
    output = root / path
    output.parent.mkdir(exist_ok=True, parents=True)
    output.write_text('# Reporting evidence\n\n' + block(records), encoding='utf-8')
    return output


def commit(root, message='Fixture update'):
    git(root, 'add', '--', '.')
    git(root, '-c', 'user.name=Fixture', '-c', 'user.email=fixture@example.org', 'commit', '-m', message)


class LocalTests(unittest.TestCase):
    def test_tools_scope_references_filters_and_incremental_sync(self):
        project_path = self.root / '.aiagentpm/project.md'
        project_path.write_text(block([{'type': 'project', 'id': 'test-project', 'name': 'Test Project',
                                       'scan': {'include': [], 'exclude': ['**']}}]), encoding='utf-8')
        add_records(self.root, '.aiagentpm/agents.md', [{'type': 'agent', 'id': 'reporter', 'name': 'Reporter'}])
        tool = {'type': 'tool', 'id': 'db', 'project_id': 'test-project', 'name': 'Reporting DB', 'kind': 'database',
                'credentials': [{'id': 'login', 'storage': 'External vault / production', 'reference': 'db-login'}],
                'access': [{'agent_id': 'reporter', 'runtime': 'Cron on reporting host', 'permissions': ['Read'],
                            'credential_ids': ['login'], 'verification': 'documented'},
                           {'agent_id': 'unregistered', 'runtime': 'Local', 'verification': 'unknown'}]}
        inventory = add_records(self.root, '.aiagentpm/tools.md', [tool])
        self.service.sync()
        items = self.query.tools({'repo': self.key, 'agent': 'reporter'})['items']
        self.assertEqual(len(items), 1)
        self.assertEqual(items[0]['access'][0]['agent_name'], 'Reporter')
        self.assertFalse(items[0]['access'][1]['registered'])
        self.assertEqual(self.query.tools({'q': 'external vault'})['total'], 1)
        self.assertEqual(self.query.tools({'repo': 'another'})['total'], 0)
        self.assertEqual(self.query.tools({'agent': 'missing'})['total'], 0)
        self.assertIn(b'External vault', self.service.preview(self.key, '.aiagentpm/tools.md')[0])
        # References never authorize previews or reads of credential files.
        with self.assertRaises(LookupError):
            self.service.preview(self.key, '.env')
        add_records(self.root, '.aiagentpm/tools.md', [tool | {'project_id': 'another'}])
        self.service.sync()
        self.assertEqual(self.query.tools()['total'], 0)
        self.assertIn('APM-104', {issue['code'] for issue in self.service.diagnostics()['issues']})
        add_records(self.root, '.aiagentpm/tools.md', [tool | {'name': 'Revised DB'}])
        self.service.sync(rebuild_index=True)
        self.assertEqual(self.query.tools()['items'][0]['name'], 'Revised DB')
        inventory.unlink()
        self.service.sync()
        self.assertEqual(self.query.tools()['total'], 0)

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name) / 'project'
        self.root.mkdir()
        initialize(self.root, 'test-project', 'Test Project')
        self.service = Service(Path(self.temp.name) / 'data')
        self.key = self.service.register(str(self.root))['id']
        self.query = Queries(self.service)

    def test_incremental_changes_deletion_search_and_offline(self):
        report = add_records(self.root, 'reports/round.md', [task('first'), task('second', priority='P0')])
        self.assertEqual(self.service.sync()[0]['changed'], 5)
        self.assertEqual(self.service.sync()[0]['changed'], 0)
        self.assertEqual(self.query.list('task', {'limit': 1})['total'], 2)
        self.assertEqual(self.query.list('task', {'q': 'evidence'})['total'], 2)
        self.assertEqual(self.query.list('task', {'sort': 'priority'})['items'][0]['id'], 'second')
        report.write_text('# Another report\n\n' + block([task('first', title='Revised')]), encoding='utf-8')
        self.assertEqual(self.service.sync()[0]['changed'], 1)
        self.assertEqual(self.query.list('task', {'q': 'revised'})['total'], 1)
        self.query.database.fts = False
        self.assertEqual(self.query.list('task', {'q': 'another report'})['total'], 1)
        self.assertEqual(self.query.list('task', {'q': '%'})['total'], 0)
        self.query.database.fts = True
        moved = self.root.rename(self.root.with_name('offline'))
        self.assertEqual(self.service.sync()[0]['status'], 'unavailable')
        self.assertEqual(self.query.list('task')['total'], 1)
        moved.rename(self.root)
        report.unlink()
        self.assertEqual(self.service.sync()[0]['changed'], 1)
        self.assertEqual(self.query.list('task')['total'], 0)
        self.assertEqual(self.query.search('another'), [])

    def test_resolution_rebuild_history_reopen_and_preserved_manual_files(self):
        handoff = task('hitl', status='needs_human', action_type='approval', priority='P0')
        report = add_records(self.root, 'reports/round.md', [handoff])
        original = report.read_bytes()
        self.service.sync()
        with self.assertRaises(ValueError):
            self.service.queue_action(self.key, 'hitl', {'action': 'approve'})
        payload = {'operation_id': 'test-op', 'action': 'approve', 'response': 'Approved.', 'human_minutes': 3}
        queued = self.service.queue_action(self.key, 'hitl', payload)
        self.assertEqual(queued['status'], 'pending_sync')
        self.assertEqual(self.service.queue_action(self.key, 'hitl', payload)['id'], 'test-op')
        self.assertEqual(self.query.list('task')['total'], 0)
        with self.assertRaises(Conflict):
            self.service.remove(self.key)
        restarted = Service(self.service.data)
        restarted.sync(rebuild_index=True)
        self.assertEqual(restarted.operation_id(queued['id'])['status'], 'pending_sync')
        self.assertEqual(restarted.flush(queued['id'])[0]['status'], 'synced')
        self.assertEqual(restarted.flush(queued['id'])[0]['status'], 'synced')
        self.assertEqual(report.read_bytes(), original)
        ledger = self.root / LEDGER
        rows, errors = parse(ledger.read_text(encoding='utf-8'))
        self.assertEqual(len(rows), 1)
        self.assertFalse(errors)
        update = {'type': 'task_update', 'id': 'late-update', 'task_id': 'hitl', 'project_id': 'test-project',
                  'updated_at': (datetime.now(UTC) + timedelta(minutes=5)).isoformat(),
                  'changes': {'status': 'needs_human', 'priority': 'P1'}}
        add_records(self.root, 'reports/new.md', [handoff, update])
        restarted.sync()
        self.assertEqual(Queries(restarted).detail('task', self.key, 'hitl')['status'], 'completed')
        ledger.unlink()
        restarted.sync(rebuild_index=True)
        self.assertEqual(Queries(restarted).detail('task', self.key, 'hitl')['status'], 'completed')
        reopen = restarted.queue_action(self.key, 'hitl', {'action': 'reopen', 'response': 'Needs one more check.'})
        self.assertEqual(restarted.flush(reopen['id'])[0]['status'], 'synced')
        self.assertEqual(Queries(restarted).detail('task', self.key, 'hitl')['status'], 'todo')

    def test_skill_files_are_listed_linked_and_briefed(self):
        def body(folder, text='# Steps\n'):
            path = self.root / folder / 'SKILL.md'
            path.parent.mkdir(parents=True)
            path.write_text(text, encoding='utf-8')
        body('.cursor/skills/humanizer')
        body('team/.claude/skills/outreach')
        body('.agents/skills/orphan')
        add_records(self.root, '.aiagentpm/skills.md', [
            {'type': 'skill', 'id': 'humanizer', 'project_id': 'test-project', 'name': 'Humanizer',
             'path': '.cursor/skills/humanizer/SKILL.md',
             'description': 'Rewrite text so it reads naturally.'},
            {'type': 'skill', 'id': 'outreach', 'project_id': 'test-project', 'name': 'outreach',
             'path': 'team/.claude/skills/outreach/SKILL.md',
             'description': 'Draft supplier outreach.'}])
        add_records(self.root, '.aiagentpm/agents.md', [
            {'type': 'agent', 'id': 'writer', 'name': 'Writer', 'skills': ['outreach']},
            {'type': 'agent', 'id': 'scout', 'name': 'Scout'}])
        self.service.sync()
        items = {item['name']: item for item in self.query.skills()['items']}
        self.assertEqual(set(items), {'Humanizer', 'outreach'})
        self.assertEqual(items['Humanizer']['description'], 'Rewrite text so it reads naturally.')
        self.assertEqual(items['Humanizer']['project_name'], 'Test Project')
        self.assertTrue(items['Humanizer']['shared'])
        self.assertEqual([agent['id'] for agent in items['outreach']['agents']], ['writer'])
        self.assertEqual([item['name'] for item in self.query.skills({'agent': 'scout'})['items']], ['Humanizer'])
        self.assertIn('APM-107', [issue['code'] for issue in self.service.diagnostics()['issues']])
        self.service.publish_briefs()
        writer = (self.root / '.aiagentpm/briefs/writer.md').read_text(encoding='utf-8')
        scout = (self.root / '.aiagentpm/briefs/scout.md').read_text(encoding='utf-8')
        self.assertIn('`team/.claude/skills/outreach/SKILL.md`: Draft supplier outreach.', writer)
        self.assertIn('Humanizer `.cursor/skills/humanizer/SKILL.md`', scout)
        self.assertNotIn('outreach', scout)
        self.assertIn('# Steps', self.service.preview(self.key, '.cursor/skills/humanizer/SKILL.md')[0].decode())

    def test_agent_briefs_handover_and_publication(self):
        agents = [{'type': 'agent', 'id': 'scout-v1', 'name': 'Scout', 'status': 'retired'},
                  {'type': 'agent', 'id': 'scout-v2', 'name': 'Scout Two', 'succeeds': ['scout-v1']},
                  {'type': 'agent', 'id': 'writer', 'name': 'Writer', 'status': 'paused'}]
        add_records(self.root, '.aiagentpm/agents.md', agents)
        add_records(self.root, 'reports/round.md', [
            task('carry', assigned_to='scout-v1', priority='P1', instructions='Compare the two sources.'),
            task('ask', status='needs_human', requested_by='scout-v1', action_type='review'),
            task('orphan', assigned_to='former-writer'),
            {'type': 'run', 'id': 'scout-v1-run', 'project_id': 'test-project', 'agent_id': 'scout-v1',
             'status': 'completed', 'started_at': STAMP, 'summary': 'Collected sources.',
             'next_steps': 'Review the carry task.'}])
        self.service.sync()
        self.assertEqual(self.service.publish_briefs()[0]['status'], 'published')
        folder = self.root / '.aiagentpm/briefs'
        brief = (folder / 'scout-v2.md').read_text(encoding='utf-8')
        for expected in ('Continues work from: `scout-v1`', '`carry` · P1 · todo', 'Next: Compare the two sources.',
                         'Next steps: Review the carry task.', '## Waiting on a human, do not redo (1)',
                         '"agent_id":"scout-v2"', 'reports/'):
            self.assertIn(expected, brief)
        self.assertIn('continues with `scout-v2`', (folder / 'scout-v1.md').read_text(encoding='utf-8'))
        overview = (folder / 'README.md').read_text(encoding='utf-8')
        unheld = overview.split('## Open tasks no active agent holds')[1]
        self.assertIn('`orphan`', unheld)
        self.assertNotIn('`carry`', unheld)
        # Briefs are never indexed, and identical output is not rewritten.
        self.assertEqual(self.service.sync()[0]['changed'], 0)
        self.assertEqual(self.service.publish_briefs()[0]['status'], 'unchanged')
        health = {agent['id']: agent['health'] for agent in self.query.agents()['items']}
        self.assertEqual((health['scout-v1'], health['writer']), ('retired', 'paused'))
        self.assertEqual(self.query.agents()['items'][1]['assignments'][0]['brief_path'], '.aiagentpm/briefs/scout-v2.md')

        op = self.service.queue_action(self.key, 'ask', {'action': 'approve', 'response': 'Looks good.'})
        self.assertEqual(self.service.flush(op['id'])[0]['status'], 'synced')
        self.service.publish_briefs()
        brief = (folder / 'scout-v2.md').read_text(encoding='utf-8')
        self.assertIn('`ask` approve: Looks good. (task now completed)', brief)
        self.assertNotIn('Waiting on a human', brief)

        add_records(self.root, '.aiagentpm/agents.md', [agents[0], agents[1] | {'succeeds': []}])
        self.service.sync()
        self.assertIn(('APM-204', 'carry'), {(i['code'], i['record_id']) for i in self.query.agents()['issues']})
        self.service.publish_briefs()
        self.assertFalse((folder / 'writer.md').exists())

    def test_untrusted_report_decision_and_missing_artifact(self):
        add_records(self.root, 'reports/round.md', [task('hitl'), {
            'type': 'decision', 'id': 'agent-approval', 'project_id': 'test-project',
            'task_id': 'hitl', 'action': 'approve', 'resolved_at': STAMP, 'response': 'Pretend.',
        }, {'type': 'artifact', 'id': 'absent', 'project_id': 'test-project', 'title': 'Missing',
            'kind': 'document', 'path': 'unavailable.txt', 'task_ids': ['hitl']}])
        self.service.sync()
        self.assertEqual(self.query.detail('task', self.key, 'hitl')['status'], 'todo')
        self.assertEqual({issue['code'] for issue in self.service.diagnostics()['issues']}, {'APM-201', 'APM-106'})
        with self.assertRaises(LookupError):
            self.service.preview(self.key, 'unavailable.txt')
        with self.assertRaises(ValueError):
            self.service.preview(self.key, '../secret.txt')

    def test_shared_agents_metrics_and_schedule_maintenance(self):
        examples = create_examples(Path(self.temp.name) / 'examples')
        for project in examples:
            self.service.register(str(project))
        self.service.sync()
        agents = self.query.agents()['items']
        shared = next(agent for agent in agents if agent['id'] == 'codex-builder')
        self.assertEqual(len(shared['assignments']), 2)
        self.assertEqual(self.query.agent(shared['id'])['usage']['runs'], 2)
        studio = next(agent for agent in agents if agent['id'] == 'editorial-agent')
        self.assertEqual(studio['health'], 'missed')
        metrics = performance(self.query)
        atlas = next(project for project in metrics['projects'] if project['project_id'] == 'atlas-research')
        self.assertEqual(atlas['funnels'][0]['stages'][1]['value'], 7)
        self.assertEqual(atlas['funnels'][0]['stages'][1]['rate'], 7/12)
        self.assertIsNone(atlas['funnels'][0]['stages'][-1]['value'])
        self.assertAlmostEqual(metrics['usage']['cost_usd'], 2.63)
        studio_path = examples[2] / '.aiagentpm/agents.md'
        studio_path.write_text(studio_path.read_text(encoding='utf-8').replace('"cron": "0 8 * * *"', '"expected_interval_hours": 240'),
                               encoding='utf-8')
        self.service.sync()
        studio = next(agent for agent in self.query.agents()['items'] if agent['id'] == 'editorial-agent')
        self.assertFalse(studio['assignments'][0]['missed'])
        self.assertEqual(self.query.agent('editorial-agent')['usage']['runs'], 1)


class RemoteTests(LocalTests):
    def setUp(self):
        super().setUp()
        self.service.remove(self.key)
        base = Path(self.temp.name)
        self.remote = base / 'remote.git'
        self.remote.mkdir()
        git(self.remote, 'init', '--bare', '-b', 'main')
        git(self.root, 'init', '-b', 'main')
        add_records(self.root, 'reports/round.md', [task('hitl', status='needs_human', action_type='review')])
        self.push()
        self.key = 'test/remote'
        self.service._register(self.key, 'test', str(base / 'managed.git'), str(self.remote), None, False)
        initial = self.service.sync()[0]
        self.assertEqual(initial['status'], 'synced', initial)
        self.assertEqual(initial['branch'], 'main')
        git(base / 'managed.git', 'config', 'user.name', 'Dashboard Tester')
        git(base / 'managed.git', 'config', 'user.email', 'tester@example.org')

    def push(self):
        commit(self.root)
        git(self.root, 'push', '--', str(self.remote), 'HEAD:refs/heads/main', allow_file=True)

    def test_remote_updates_authorization_failure_retry_and_only_ledger(self):
        add_records(self.root, 'reports/new.md', [task('normal')])
        self.push()
        update = self.service.sync()[0]
        self.assertEqual(update['changed'], 1)
        self.assertEqual(self.service.sync()[0]['changed'], 0)
        self.assertEqual(self.query.list('task')['total'], 2)
        op = self.service.queue_action(self.key, 'hitl', {'action': 'approve', 'response': 'Approved through fixture.'})
        self.assertEqual(self.service.flush(op['id'])[0]['status'], 'pending_sync')
        self.service.authorize(self.key, True)
        with patch.object(ManagedRepository, 'write', side_effect=GitError('Protected branch rejects the push.')):
            failed = self.service.flush(op['id'])[0]
        self.assertEqual(failed['status'], 'failed')
        self.assertIn('Protected branch', failed['error'])
        self.assertIn('Approved through fixture.', self.query.detail('task', self.key, 'hitl')['decisions'][0]['response'])
        result = Service(self.service.data).flush(op['id'])[0]
        self.assertEqual(result['status'], 'synced', result)
        self.assertEqual(self.service.flush(op['id'])[0]['status'], 'synced')
        paths = git(self.remote, 'diff-tree', '--no-commit-id', '--name-only', '-r', 'HEAD').decode().splitlines()
        self.assertEqual(paths, [LEDGER])
        ledger = git(self.remote, 'show', 'HEAD:' + LEDGER).decode('utf-8')
        self.assertEqual(ledger.count(op['id']), 1)
        self.assertNotIn(op['id'], (self.root / LEDGER).read_text(encoding='utf-8'))

    def test_conflict_with_concurrent_ledger_change_requires_review(self):
        self.service.authorize(self.key, True)
        op = self.service.queue_action(self.key, 'hitl', {'action': 'approve', 'response': 'My response'})
        def concurrently(adapter, path, data, parent):
            future = (datetime.now(UTC) + timedelta(minutes=15)).isoformat()
            add_records(self.root, LEDGER, [{'type': 'decision', 'id': 'other-response',
                'project_id': 'test-project', 'task_id': 'hitl', 'action': 'start', 'resolved_at': future,
                'response': 'Other response'}])
            self.push()
            return original(adapter, path, data, parent)
        original = ManagedRepository.write
        with patch.object(ManagedRepository, 'write', concurrently):
            first = self.service.flush(op['id'])[0]
        self.assertEqual(first['status'], 'conflict', first)
        retry = self.service.flush(op['id'])[0]
        self.assertEqual(retry['status'], 'conflict', retry)
        result = self.service.flush(op['id'], confirm=True)[0]
        self.assertEqual(result['status'], 'synced', result)
        ledger = git(self.remote, 'show', 'HEAD:' + LEDGER).decode('utf-8')
        self.assertIn('other-response', ledger)
        self.assertIn('My response', ledger)

    def test_briefs_publish_one_commit_only_when_changed(self):
        add_records(self.root, '.aiagentpm/agents.md', [{'type': 'agent', 'id': 'reporter', 'name': 'Reporter'}])
        self.push()
        self.service.sync()
        self.assertEqual(self.service.publish_briefs()[0]['status'], 'skipped')
        self.service.authorize(self.key, True)
        self.assertEqual(self.service.publish_briefs()[0]['status'], 'published')
        paths = git(self.remote, 'diff-tree', '--no-commit-id', '--name-only', '-r', 'HEAD').decode().splitlines()
        self.assertEqual(sorted(paths), ['.aiagentpm/briefs/README.md', '.aiagentpm/briefs/reporter.md'])
        head = git(self.remote, 'rev-parse', 'HEAD').decode().strip()
        self.assertEqual(self.service.repository(self.key)['revision'], head)
        self.assertEqual(self.service.publish_briefs()[0]['status'], 'unchanged')
        self.assertEqual(git(self.remote, 'rev-parse', 'HEAD').decode().strip(), head)
        self.assertIn('`hitl`', git(self.remote, 'show', 'HEAD:.aiagentpm/briefs/README.md').decode('utf-8'))

    # The local cases use a different connection and have already run in LocalTests.
    test_agent_briefs_handover_and_publication = None
    test_skill_files_are_listed_linked_and_briefed = None
    test_incremental_changes_deletion_search_and_offline = None
    test_resolution_rebuild_history_reopen_and_preserved_manual_files = None
    test_untrusted_report_decision_and_missing_artifact = None
    test_shared_agents_metrics_and_schedule_maintenance = None
    test_tools_scope_references_filters_and_incremental_sync = None


class APITests(unittest.TestCase):
    def test_project_directory_tracks_setup_progress(self):
        with tempfile.TemporaryDirectory() as directory:
            base = Path(directory)
            root = base / 'unconfigured'
            root.mkdir()
            git(root, 'init', '-b', 'main')
            service = Service(base / 'data')
            repo = service.register(str(root))['id']
            query = Queries(service)

            def setup_state():
                setup, = query.projects(include_setup=True)['setup']
                self.assertEqual(setup['id'], repo)
                return setup['setup_state']

            self.assertEqual(setup_state(), 'new')
            service.sync()
            self.assertEqual(setup_state(), 'missing_project')

            (root / '.aiagentpm').mkdir()
            project = root / '.aiagentpm/project.md'
            project.write_text('# A project with no definition\n', encoding='utf-8')
            service.sync()
            self.assertEqual(setup_state(), 'invalid_project')
            add_records(root, '.aiagentpm/project.md', [{'type': 'project', 'id': 'bad id', 'name': 'Broken'}])
            service.sync()
            problems = query.projects(include_setup=True)['setup'][0]['problems']
            self.assertTrue(problems and problems[0].startswith('Line '), problems)
            project.write_text('# A project with no definition\n', encoding='utf-8')

            moved = root.rename(base / 'offline')
            service.sync()
            self.assertEqual(setup_state(), 'unavailable')
            moved.rename(root)

            add_records(root, '.aiagentpm/project.md', [{'type': 'project', 'id': 'configured', 'name': 'Configured'}])
            service.sync()
            self.assertEqual([item['id'] for item in query.projects()], ['configured'])
            directory = query.projects({'q': 'unmatched'}, include_setup=True)
            self.assertEqual(directory, {'projects': [], 'setup': [], 'configured_count': 1})

    def test_repository_colors_and_profiles_stay_local(self):
        with tempfile.TemporaryDirectory() as directory:
            base = Path(directory)
            service = Service(base / 'data')
            repos = []
            for name in ('first', 'second', 'third'):
                root = base / name
                root.mkdir()
                initialize(root, name)
                repos.append(service.register(str(root))['id'])
            colors = [service.repository(repo)['color'] for repo in repos]
            self.assertEqual(colors, list(PALETTE[:3]))
            self.assertEqual(Queries(service).catalog()['colors'], dict(zip(repos, colors)))

            before = sorted(path.read_bytes() for path in (base / 'first').rglob('*') if path.is_file())
            body = {'color': '#1A2B3C', 'port': 5173, 'links': [
                {'label': 'Website', 'url': 'https://example.org/'}, {'label': '', 'url': 'http://localhost:5173/docs'}]}
            saved = service.set_profile(repos[0], body)
            self.assertEqual(saved['color'], '#1a2b3c')
            self.assertEqual(saved['profile'], {'port': 5173, 'links': [
                {'label': 'Website', 'url': 'https://example.org/'}, {'label': 'localhost', 'url': 'http://localhost:5173/docs'}]})
            service.sync(repos[0])
            self.assertEqual(Queries(service).detail('project', repos[0])['repository']['profile']['port'], 5173)
            # A local display name replaces the project file's name everywhere it is shown, and is searchable.
            service.set_profile(repos[0], body | {'name': '  Renamed locally  '})
            query = Queries(service)
            detail = query.detail('project', repos[0])
            self.assertEqual((detail['name'], detail['source_name']), ('Renamed locally', 'first'))
            self.assertEqual(query.catalog()['projects'][0]['name'], 'Renamed locally')
            self.assertEqual(query.projects()[0]['name'], 'Renamed locally')
            self.assertEqual([item['name'] for item in query.search('renamed') if item['type'] == 'project'], ['Renamed locally'])
            service.set_profile(repos[0], body)
            self.assertEqual(Queries(service).detail('project', repos[0])['name'], 'first')
            # Preferences are local. The connected repository is unchanged.
            self.assertEqual(sorted(path.read_bytes() for path in (base / 'first').rglob('*') if path.is_file()), before)

            for invalid in ({'color': 'red'}, {'color': '#123456', 'port': 0}, {'color': '#123456', 'port': '80'},
                            {'color': '#123456', 'links': [{'url': 'javascript:alert(1)'}]},
                            {'color': '#123456', 'links': [{'url': 'https://user:secret@example.org/'}]},
                            {'color': '#123456', 'links': [{'url': 'https://example.org/a b'}]},
                            {'color': '#123456', 'links': [{'url': 'https://example.org/'}] * 21},
                            {'color': '#123456', 'links': [{'label': 'x' * 81, 'url': 'https://example.org/'}]},
                            {'color': '#123456', 'name': 'x' * 121}, {'color': '#123456', 'name': 5}):
                with self.subTest(invalid=invalid), self.assertRaises(ValueError):
                    service.set_profile(repos[1], invalid)
            self.assertEqual(service.repository(repos[1])['profile'], {})

            # A new connection takes the least used palette color, earliest first. Custom colors free theirs.
            service.remove(repos[1])
            for name, expected in (('fourth', PALETTE[0]), ('fifth', PALETTE[1]), ('sixth', PALETTE[3])):
                root = base / name
                root.mkdir()
                initialize(root, name)
                self.assertEqual(service.register(str(root))['color'], expected)

    def test_client_reset_during_request_line_is_ignored(self):
        handler = Handler.__new__(Handler)
        with patch.object(handler, 'handle_one_request', side_effect=ConnectionResetError):
            handler.handle()
        with patch.object(handler, 'handle_one_request', side_effect=RuntimeError):
            with self.assertRaises(RuntimeError):
                handler.handle()

    def test_http_origins_paths_and_durable_actions(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory) / 'project'
            root.mkdir()
            initialize(root, 'test-project')
            add_records(root, 'reports/round.md', [task('normal')])
            service = Service(Path(directory) / 'data')
            repo = service.register(str(root))['id']
            service.sync()
            with LocalServer(('127.0.0.1', 0), service, startup=False) as server:
                thread = threading.Thread(target=server.serve_forever, daemon=True)
                thread.start()
                self.addCleanup(thread.join, 2)
                base = 'http://127.0.0.1:' + str(server.server_port)
                def request(path, body=None, headers=None):
                    with urlopen(Request(base + '/api/' + path, data=json.dumps(body).encode() if body else None,
                                         headers={'Cookie': server.cookie} | (headers or {})), timeout=5) as response:
                        return json.load(response)
                try:
                    with self.assertRaises(HTTPError) as caught:
                        request('bootstrap', headers={'Host': 'invalid.example'})
                    self.assertEqual(caught.exception.code, 403)
                    caught.exception.close()
                    bootstrap = request('bootstrap')
                    csrf = bootstrap['csrf']
                    self.assertEqual(bootstrap['colors'], {repo: PALETTE[0]})
                    self.assertEqual(request('tasks?limit=1')['total'], 1)
                    for route in ('tasks?limit=0', 'tasks?limit=1&limit=2', f'preview?repo={repo}&path=../secret'):
                        with self.subTest(route=route), self.assertRaises(HTTPError) as caught:
                            request(route)
                        self.assertEqual(caught.exception.code, 400)
                        caught.exception.close()
                    body = {'repo': repo, 'id': 'normal', 'action': 'complete', 'operation_id': 'http-operation'}
                    headers = {'Origin': 'http://invalid.example', 'X-AiagentPM-CSRF': csrf, 'Content-Type': 'application/json'}
                    with self.assertRaises(HTTPError) as caught:
                        request('task/action', body, headers)
                    self.assertEqual(caught.exception.code, 403)
                    caught.exception.close()
                    headers['Origin'] = base
                    with urlopen(Request(base + '/', headers={'Cookie': server.cookie}), timeout=5) as response:
                        self.assertIn(b'data-theme="light"', response.read())
                    self.assertEqual(request('settings/appearance', {'theme': 'dark'}, headers), {'theme': 'dark'})
                    with self.assertRaises(HTTPError) as caught:
                        request('settings/appearance', {'theme': 'sepia'}, headers)
                    self.assertEqual(caught.exception.code, 400)
                    caught.exception.close()
                    with urlopen(Request(base + '/', headers={'Cookie': server.cookie}), timeout=5) as response:
                        self.assertIn(b'data-theme="dark"', response.read())
                    self.assertEqual(Service(service.data).database.setting('theme', 'light'), 'dark')
                    profile = request('repositories/profile', {'repo': repo, 'color': '#abcdef', 'port': 8080, 'links': []}, headers)
                    self.assertEqual((profile['color'], profile['profile']), ('#abcdef', {'port': 8080, 'links': []}))
                    with self.assertRaises(HTTPError) as caught:
                        request('repositories/profile', {'repo': repo, 'color': '#abcdef', 'port': 70000}, headers)
                    self.assertEqual(caught.exception.code, 400)
                    caught.exception.close()
                    with self.assertRaises(HTTPError) as caught:
                        request('task/action', body | {'action': 'bad'}, headers)
                    self.assertEqual(caught.exception.code, 400)
                    caught.exception.close()
                    self.assertEqual(request('task/action', body, headers)['status'], 'pending_sync')
                    def wait(operation):
                        for _ in range(200):
                            result = request('operation?id=' + operation)
                            if result['status'] == 'synced':
                                break
                            time.sleep(.05)
                        self.assertEqual(result['status'], 'synced')
                    wait('http-operation')
                    self.assertEqual(request('tasks')['total'], 0)
                    reopened = request('task/action', body | {'action': 'reopen', 'operation_id': 'http-reopen'}, headers)
                    self.assertEqual(reopened['status'], 'pending_sync')
                    self.assertEqual(request('tasks')['total'], 1)
                    # The worker holds the index until this write finishes.
                    wait('http-reopen')
                finally:
                    server.shutdown()

    @unittest.skipUnless(os.environ.get('AIAGENTPM_TEST_GITHUB'), 'Provide an authorized GitHub fixture explicitly.')
    def test_optional_live_github_read(self):
        with tempfile.TemporaryDirectory() as directory:
            service = Service(directory)
            service.register(os.environ['AIAGENTPM_TEST_GITHUB'], branch=os.environ.get('AIAGENTPM_TEST_GITHUB_BRANCH'))
            result = service.sync()[0]
            self.assertEqual(result['status'], 'synced', result['error'])
            self.assertTrue(result['revision'])


if __name__ == '__main__':
    unittest.main()
