import io
import json
import os
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest.mock import Mock, patch
from urllib.request import Request, urlopen

from aiagentpm.protocol import block, initialize, parse, validate_record
from aiagentpm.queries import Queries
from aiagentpm.repositories import GitError, NoMetadataRedirect, github_metadata
from aiagentpm.sync import Service
from aiagentpm.server import LocalServer


class GoalValidationTests(unittest.TestCase):
    def test_legacy_structured_goals_and_invalid_configuration(self):
        goal = {'id': 'buyers', 'title': 'Qualify buyers', 'status': 'active', 'metric': 'buyers',
                'target': 10, 'baseline': 0, 'task_ids': ['review'],
                'evidence': [{'type': 'report', 'path': 'reports/buyers.md'}]}
        project = {'type': 'project', 'id': 'example', 'name': 'Example',
                   'metrics': [{'id': 'buyers', 'aggregation': 'count_distinct_entities'}],
                   'goals': ['Existing text goal', goal]}
        self.assertEqual(validate_record(project), [])
        for changes in ({'id': 'bad id'}, {'title': ''}, {'status': 'made-up'}, {'metric': 'missing'},
                        {'target': True}, {'baseline': 11}, {'due_at': '2026-12-31'},
                        {'task_ids': ['bad id']}, {'artifact_ids': 'artifact'},
                        {'evidence': [{'type': 'report', 'path': '../secret'}]},
                        {'evidence': [{'type': 'website', 'url': 'https://user:password@example.org'}]}):
            with self.subTest(changes=changes):
                self.assertTrue(validate_record(project | {'goals': [goal | changes]}))
        self.assertTrue(validate_record(project | {'goals': [goal, goal]}))
        self.assertTrue(validate_record(project | {'goals': {}}))
        self.assertTrue(validate_record(project | {'goals': [goal | {'metric': None}]}))
        self.assertEqual(validate_record(project | {'goals': [goal | {'comparison': 'at_most', 'baseline': 20}]}), [])
        rows, issues = parse(block([project, {'type': 'agent', 'id': 'agent', 'name': 'Agent'}]))
        self.assertFalse(issues)
        self.assertEqual(len(rows), 2)

    def test_one_bad_goal_does_not_hide_the_project(self):
        project = {'type': 'project', 'id': 'example', 'name': 'Example', 'goals': [
            {'id': 'done', 'title': 'Finished goal', 'status': 'completed'},
            {'id': 'bad', 'title': 'Unsupported goal', 'status': 'blocked'},
            {'id': 'live', 'title': 'Live goal', 'status': 'active'}]}
        [(_, record)], issues = parse(block([project]))
        self.assertEqual([(g['id'], g['status']) for g in record['goals']], [('done', 'achieved'), ('live', 'active')])
        self.assertEqual([(i.code, i.record_id) for i in issues], [('APM-003', 'example')])
        self.assertIn('Goal bad was skipped', issues[0].message)


class ProjectGoalTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name) / 'project'
        self.root.mkdir()
        initialize(self.root, 'example', 'Example')
        self.service = Service(Path(self.temp.name) / 'data')
        self.repo = self.service.register(str(self.root))['id']
        self.query = Queries(self.service)

    def project(self, **fields):
        payload = {'type': 'project', 'id': 'example', 'name': 'Example'} | fields
        (self.root / '.aiagentpm/project.md').write_text(block([payload]), encoding='utf-8')

    def test_observed_progress_zero_unknown_and_project_scoped_links(self):
        self.project(metrics=[{'id': 'buyers', 'aggregation': 'count_distinct_entities'},
                              {'id': 'latency', 'aggregation': 'sum', 'unit': 'ms'},
                              {'id': 'revenue', 'aggregation': 'sum'}], goals=[
            'Existing objective',
            {'id': 'buyers-goal', 'title': 'Qualify ten buyers', 'metric': 'buyers', 'target': 10, 'baseline': 0,
             'task_ids': ['review', 'missing'], 'artifact_ids': ['brief'],
             'evidence': [{'type': 'report', 'path': 'evidence/approval.md'}]},
            {'id': 'latency-goal', 'title': 'Reduce latency', 'metric': 'latency', 'target': 0,
             'baseline': 10, 'comparison': 'at_most', 'status': 'active'},
            {'id': 'unmeasured', 'title': 'Grow revenue', 'metric': 'revenue', 'target': 10, 'baseline': 0},
            {'id': 'no-baseline', 'title': 'Qualify buyers without baseline', 'metric': 'buyers', 'target': 1},
            {'id': 'maintain', 'title': 'Maintain buyer count', 'metric': 'buyers', 'target': 2, 'baseline': 2}
        ])
        report = self.root / 'reports/results.md'
        report.parent.mkdir()
        report.write_text(block([
            {'type': 'event', 'id': 'buyer-a', 'project_id': 'example', 'metric': 'buyers', 'entity_id': 'a', 'timestamp': '2026-11-23T00:00:00Z'},
            {'type': 'event', 'id': 'buyer-b', 'project_id': 'example', 'metric': 'buyers', 'entity_id': 'b', 'timestamp': '2026-11-23T00:00:00Z'},
            {'type': 'event', 'id': 'latency-old', 'project_id': 'example', 'metric': 'latency', 'value': 5, 'unit': 'ms',
             'measurement': 'snapshot', 'timestamp': '2026-11-22T00:00:00Z'},
            {'type': 'event', 'id': 'latency-zero', 'project_id': 'example', 'metric': 'latency', 'value': 0, 'unit': 'ms',
             'measurement': 'snapshot', 'timestamp': '2026-11-23T00:00:00Z'},
            {'type': 'task', 'id': 'review', 'project_id': 'example', 'title': 'Review the buyers', 'status': 'completed'},
            {'type': 'artifact', 'id': 'brief', 'project_id': 'example', 'title': 'Buyer brief', 'kind': 'report', 'path': 'reports/results.md'}
        ]), encoding='utf-8')
        evidence = self.root / 'evidence/approval.md'
        evidence.parent.mkdir()
        evidence.write_text('Approved evidence', encoding='utf-8')
        self.service.sync()
        goals = self.query.goals(self.repo)['items']
        self.assertTrue(goals[0]['legacy'])
        self.assertIsNone(goals[0]['progress_percent'])
        self.assertEqual(goals[1]['current_value'], 2)
        self.assertEqual(goals[1]['progress_percent'], 20)
        self.assertEqual(goals[1]['tasks'][0]['title'], 'Review the buyers')
        self.assertTrue(goals[1]['tasks'][1]['missing'])
        self.assertEqual(goals[1]['artifacts'][0]['title'], 'Buyer brief')
        self.assertEqual(goals[2]['current_value'], 0)
        self.assertEqual(goals[2]['progress_percent'], 100)
        self.assertTrue(goals[2]['target_met'])
        self.assertEqual(goals[2]['status'], 'active')
        self.assertIsNone(goals[3]['current_value'])
        self.assertIsNone(goals[3]['target_met'])
        self.assertIsNone(goals[4]['progress_percent'])
        self.assertTrue(goals[4]['target_met'])
        self.assertIsNone(goals[5]['progress_percent'])
        self.assertTrue(goals[5]['target_met'])
        self.assertEqual(self.service.preview(self.repo, 'evidence/approval.md')[0], b'Approved evidence')
        with self.assertRaises(LookupError):
            self.query.goals('other')

    def test_home_shows_current_goals_in_order(self):
        self.project(goals=[
            {'id': 'done', 'title': 'Finished', 'status': 'achieved'},
            {'id': 'idea', 'title': 'Proposed idea', 'status': 'proposed'},
            'Text objective',
            {'id': 'later', 'title': 'Later goal', 'status': 'active', 'due_at': '2027-03-01T00:00:00Z'},
            {'id': 'held', 'title': 'Paused goal', 'status': 'paused'},
            {'id': 'open', 'title': 'Open-ended goal', 'status': 'active'},
            {'id': 'soon', 'title': 'Sooner goal', 'status': 'active', 'due_at': '2027-01-15T09:00:00+01:00'}])
        self.service.sync()
        [project] = self.query.home()['goals']
        self.assertEqual((project['name'], project['total'], project['achieved']), ('Example', 7, 1))
        self.assertEqual([g['title'] for g in project['items']],
                         ['Sooner goal', 'Later goal', 'Open-ended goal', 'Text objective', 'Proposed idea'])
        self.project()
        self.service.sync()
        self.assertEqual(self.query.home()['goals'][0]['items'], [])

    def test_github_cache_precedence_refresh_failure_and_restart(self):
        with self.service.database.open(write=True) as db:
            db.execute('UPDATE repositories SET url=? WHERE id=?', ('https://github.com/example/project.git', self.repo))
        with patch('aiagentpm.sync.github_metadata', return_value=('GitHub project purpose', 'private', 1)) as fetch:
            self.service.sync()
            self.service.sync()
            self.assertEqual(fetch.call_count, 1)
        first = self.service.metadata(self.repo)
        self.assertEqual(self.query.detail('project', self.repo)['description_source'], 'github')
        self.assertEqual(self.query.projects()[0]['description'], 'GitHub project purpose')
        self.project(description='Explicit project purpose')
        self.service.sync()
        self.assertEqual(self.query.detail('project', self.repo)['description'], 'Explicit project purpose')
        self.assertEqual(self.query.projects()[0]['description_source'], 'project')
        with patch('aiagentpm.sync.github_metadata', side_effect=OSError('sensitive provider response')):
            failed = self.service.refresh_metadata(self.repo, force=True)
        self.assertEqual(failed['description'], first['description'])
        self.assertEqual(failed['fetched_at'], first['fetched_at'])
        self.assertNotIn('sensitive', failed['error'])
        restarted = Service(self.service.data)
        self.assertEqual(restarted.metadata(self.repo)['description'], first['description'])
        with patch('aiagentpm.sync.github_metadata', return_value=('', 'private', 1)):
            restarted.refresh_metadata(self.repo, force=True)
        self.project()
        restarted.sync()
        self.assertEqual(Queries(restarted).detail('project', self.repo)['description_source'], 'unavailable')

    def test_http_goals_and_explicit_metadata_refresh(self):
        self.project(goals=[{'id': 'launch', 'title': 'Launch the project', 'status': 'proposed'}])
        self.service.sync()
        with self.service.database.open(write=True) as db:
            db.execute('UPDATE repositories SET url=? WHERE id=?', ('https://github.com/example/project.git', self.repo))
        with LocalServer(('127.0.0.1', 0), self.service, startup=False) as server:
            thread = threading.Thread(target=server.serve_forever, daemon=True)
            thread.start()
            base = 'http://127.0.0.1:' + str(server.server_port)
            try:
                with urlopen(Request(base + '/api/goals?repo=' + self.repo, headers={'Cookie': server.cookie}), timeout=5) as response:
                    self.assertEqual(json.load(response)['items'][0]['status'], 'proposed')
                with patch('aiagentpm.sync.github_metadata', return_value=('Purpose from GitHub', 'private', 1)):
                    request = Request(base + '/api/repository/metadata', method='POST', data=json.dumps({'repo': self.repo}).encode(),
                                      headers={'Content-Type': 'application/json', 'Origin': base, 'X-AiagentPM-CSRF': server.csrf,
                                               'Cookie': server.cookie})
                    with urlopen(request, timeout=5) as response:
                        self.assertEqual(response.status, 202)
                    deadline = time.monotonic() + 5
                    while self.service.metadata(self.repo)['fetched_at'] is None and time.monotonic() < deadline:
                        time.sleep(.02)
                    self.assertEqual(self.service.metadata(self.repo)['description'], 'Purpose from GitHub')
                with urlopen(Request(base + '/api/project?repo=' + self.repo, headers={'Cookie': server.cookie}), timeout=5) as response:
                    self.assertEqual(json.load(response)['description_source'], 'github')
            finally:
                server.shutdown()
                thread.join(timeout=2)


class GitHubMetadataTests(unittest.TestCase):
    def test_fixed_endpoint_token_and_credential_helper(self):
        opener = Mock()
        opener.open.return_value = io.BytesIO(b'{"id":7,"description":"Project purpose","visibility":"private"}')
        with patch.dict(os.environ, {'GH_TOKEN': 'test-only-token'}, clear=True), patch('aiagentpm.repositories.build_opener', return_value=opener):
            self.assertEqual(github_metadata('owner/repo'), ('Project purpose', 'private', 7))
        request = opener.open.call_args.args[0]
        self.assertEqual(request.full_url, 'https://api.github.com/repos/owner/repo')
        self.assertEqual(request.get_header('Authorization'), 'Bearer test-only-token')
        opener.open.return_value = io.BytesIO(b'{"id":7,"description":null,"private":false}')
        with patch.dict(os.environ, {}, clear=True), patch('aiagentpm.repositories.git', return_value=b'username=example\npassword=helper-token\n') as helper, patch('aiagentpm.repositories.build_opener', return_value=opener):
            self.assertEqual(github_metadata('owner/repo'), ('', 'public', 7))
            self.assertIn(b'path=owner/repo.git', helper.call_args.kwargs['data'])
        self.assertEqual(opener.open.call_args.args[0].get_header('Authorization'), 'Bearer helper-token')

    def test_rejects_invalid_payloads_redirects_and_non_github_hosts(self):
        for payload in (b'{}', b'{"description":7}', b'[]', b'x' * 262145, b'{"description":""}', b'{"id":"7","description":""}'):
            opener = Mock()
            opener.open.return_value = io.BytesIO(payload)
            with self.subTest(payload=payload[:30]), patch.dict(os.environ, {'GH_TOKEN': 'test-token'}), patch('aiagentpm.repositories.build_opener', return_value=opener):
                with self.assertRaises((GitError, ValueError)):
                    github_metadata('owner/repo')
        with self.assertRaises(ValueError):
            github_metadata('https://example.org/owner/repo')
        with self.assertRaises(GitError):
            NoMetadataRedirect().redirect_request(None, None, 302, '', {}, 'https://another.example/')
