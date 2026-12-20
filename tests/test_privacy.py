import importlib.util
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from zoneinfo import ZoneInfoNotFoundError

from aiagentpm.briefs import COMMIT, MARK, OVERVIEW
from aiagentpm.export import report_html
from aiagentpm.improvements import save as save_improvement
from aiagentpm.publication import publish_learning
from aiagentpm.protocol import block, initialize, parse, validate_record
from aiagentpm.queries import Queries
from aiagentpm.repositories import GitError, ManagedRepository, git
from aiagentpm.sync import LEDGER, Service

STAMP = '2026-01-01T10:00:00Z'
SPEC = importlib.util.spec_from_file_location('check_public', Path(__file__).resolve().parents[1] / 'scripts/check_public.py')
check_public = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(check_public)


class Workspace(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(temp.cleanup)
        self.base = Path(temp.name)
        self.service = Service(self.base / 'data')
        self.query = Queries(self.service)

    def project(self, name, secret):
        root = self.base / name
        root.mkdir()
        initialize(root, name, name.title())
        self.records(root, '.aiagentpm/project.md', dict(type='project', id=name, name=name.title(), metrics=[
            dict(id=name + '-count', label='Count', aggregation='sum'), dict(id=name + '-rate', aggregation='rate',
            numerator=name + '-count', denominator=name + '-count')]))
        # Both projects deliberately share agent and task IDs.
        self.records(root, '.aiagentpm/agents.md', dict(type='agent', id='scout', name='Scout'))
        self.records(root, 'reports/one.md',
            dict(type='task', id='ask', project_id=name, title='Ask ' + secret, status='needs_human', requested_by='scout', created_at=STAMP),
            dict(type='run', id='run', project_id=name, agent_id='scout', status='partial', started_at=STAMP,
                 summary='Found ' + secret, next_steps='Decide about ' + secret),
            dict(type='event', id='seen', project_id=name, metric=name + '-count', timestamp=STAMP, value=3, agent_id='scout'))
        return root

    def records(self, root, path, *records):
        target = root / path
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(block(records), encoding='utf-8')


class IsolationTests(Workspace):
    def test_records_never_cross_into_another_repository(self):
        roots = {name: self.project(name, secret) for name, secret in (('alpha', 'SECRETALPHA'), ('beta', 'SECRETBETA'))}
        keys = {name: self.service.register(str(root))['id'] for name, root in roots.items()}
        self.service.sync()
        for key in keys.values():
            self.service.set_briefs(key, True)
        operation = self.service.queue_action(keys['alpha'], 'ask', {'action': 'approve', 'response': 'REPLYALPHA'})
        self.assertEqual(self.service.flush(operation['id'])[0]['status'], 'synced')
        self.assertEqual({r['status'] for r in self.service.publish_briefs(automatic=True)}, {'published'})
        for name, other in (('alpha', 'BETA'), ('beta', 'ALPHA')):
            files = [p for p in roots[name].rglob('*') if p.is_file()]
            self.assertIn(roots[name] / OVERVIEW, files)
            for file in files:
                body = file.read_text(encoding='utf-8')
                for leak in ('SECRET' + other, 'REPLY' + other, other.lower()):
                    self.assertNotIn(leak, body, file)
            scoped = report_html(self.query, {'repo': keys[name]})
            self.assertNotIn(other.title(), scoped)
        self.assertIn('REPLYALPHA', (roots['alpha'] / LEDGER).read_text(encoding='utf-8'))
        self.assertIn('Contains data from 2 projects', report_html(self.query))

    def test_data_directory_excludes_itself_from_git(self):
        checkout = self.base / 'checkout'
        checkout.mkdir()
        git(checkout, 'init')
        Service(checkout / 'workspace')
        self.assertEqual(git(checkout, 'status', '--porcelain', '--untracked-files=all'), b'')
        Service(checkout)
        self.assertFalse((checkout / '.gitignore').exists())


class DestinationTests(Workspace):
    def setUp(self):
        super().setUp()
        root = self.project('alpha', 'SECRETALPHA')
        self.remote = self.base / 'remote.git'
        self.remote.mkdir()
        self.root = root
        git(self.remote, 'init', '--bare', '-b', 'main')
        git(root, 'init', '-b', 'main')
        self.push('Initial')
        # Exercise the GitHub rules against a disposable remote.
        self.repo = 'example/alpha'
        self.service._register(self.repo, 'github', str(self.base / 'managed.git'), str(self.remote), 'main', True)
        adapter = patch.object(self.service, 'adapter', lambda repo: ManagedRepository(
            repo['path'], repo['url'], repo['branch'], allow_file=True))
        adapter.start()
        self.addCleanup(adapter.stop)
        self.visibility = 'private'
        lookup = patch('aiagentpm.sync.github_metadata', side_effect=lambda *_: ('', self.reply(), 1))
        lookup.start()
        self.addCleanup(lookup.stop)
        self.assertEqual(self.service.sync()[0]['status'], 'synced')
        git(self.base / 'managed.git', 'config', 'user.name', 'Tester')
        git(self.base / 'managed.git', 'config', 'user.email', 'tester@example.org')

    def reply(self):
        if isinstance(self.visibility, Exception):
            raise self.visibility
        return self.visibility

    def push(self, message):
        git(self.root, 'add', '--', '.')
        git(self.root, '-c', 'user.name=Fixture', '-c', 'user.email=fixture@example.org', 'commit', '-m', message)
        git(self.root, 'push', '--', str(self.remote), 'HEAD:refs/heads/main', allow_file=True)

    def head(self):
        return git(self.remote, 'rev-parse', 'main').decode().strip()

    def test_learning_checks_visibility_and_publishes_only_reviewed_fields(self):
        key = save_improvement(self.service.database,dict(action='track',repo=self.repo,area='Research',
            title='Private trial',plan='Private hypothesis'))['id']
        save_improvement(self.service.database,dict(action='finish',id=key,result='Private result'))
        share = dict(repo=self.repo,id=key,destination='main',project_id='alpha',title='Public summary',
                     scope='First cohort',finding='Verify sources',evidence='Report one')
        start = self.head()
        self.service.authorize(self.repo,False)
        with self.assertRaises(GitError):
            publish_learning(self.service,share)
        self.service.authorize(self.repo,True)
        for self.visibility in ('public', None):
            with self.assertRaises(GitError):
                publish_learning(self.service,share)
            self.assertEqual(self.head(),start)
        self.visibility = 'private'
        publish_learning(self.service,share)
        first = self.head()
        self.assertNotEqual(start,first)
        self.assertEqual(git(self.remote,'diff','--name-only',start,first).decode().strip(),'.aiagentpm/learnings.md')
        self.assertNotIn('Private',git(self.remote,'show','main:.aiagentpm/learnings.md').decode())
        publish_learning(self.service,share)
        self.assertEqual(first,self.head())

    def test_nothing_is_pushed_until_the_repository_is_confirmed_private(self):
        start = self.head()
        operation = self.service.queue_action(self.repo, 'ask', {'action': 'approve', 'response': 'Private answer'})
        for state, reason in (('public', 'is public'), (None, 'could not confirm'), (GitError('offline'), 'could not confirm')):
            with self.subTest(state=state):
                self.visibility = state
                result = self.service.flush(operation['id'])[0]
                self.assertEqual(result['status'], 'pending_sync')
                self.assertIn(reason, result['error'])
                self.assertIn(reason, self.service.publish_briefs(self.repo)[0]['error'])
                self.assertEqual(self.head(), start)
        self.visibility = 'private'
        self.assertEqual(self.service.flush(repo=self.repo)[0]['status'], 'synced')
        self.assertNotEqual(self.head(), start)

    def test_public_writes_need_a_separate_choice_that_turning_write_back_off_clears(self):
        self.visibility = 'public'
        self.service.authorize(self.repo, True, public=True)
        self.assertEqual(self.service.publish_briefs(self.repo)[0]['status'], 'published')
        self.service.authorize(self.repo, False)
        self.service.authorize(self.repo, True)
        self.assertFalse(self.service.repository(self.repo)['public_writes'])

    def brief(self, text, message):
        target = self.root / OVERVIEW
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(text, encoding='utf-8')
        self.push(message)
        self.service.sync()

    def test_resumes_briefs_from_an_earlier_version_but_keeps_edits(self):
        old = f'# Agent briefs: Alpha\n\n{MARK} Do not edit; the next sync replaces this file.\n\nOld\n'
        self.brief(old, COMMIT)
        self.assertEqual(self.service.publish_briefs(self.repo)[0]['status'], 'published')
        self.assertNotIn('Old', git(self.remote, 'show', 'main:' + OVERVIEW).decode())
        git(self.root, 'pull', '--', str(self.remote), 'main', allow_file=True)
        self.brief(old + 'My notes\n', 'Add notes')
        result = self.service.publish_briefs(self.repo)[0]
        self.assertEqual(result['status'], 'failed')
        self.assertIn('Preserved', result['error'])
        self.assertIn('My notes', git(self.remote, 'show', 'main:' + OVERVIEW).decode())


class GuidanceTests(Workspace):
    def test_brief_shows_metric_ids_and_errors_name_the_fix(self):
        key = self.service.register(str(self.project('alpha', 'x')))['id']
        self.service.sync()
        self.service.publish_briefs(key)
        brief = (self.base / 'alpha/.aiagentpm/briefs/scout.md').read_text(encoding='utf-8')
        self.assertIn('Metric IDs: `alpha-count`.', brief)
        self.assertIn('"metric":"alpha-count"', brief)
        messages = [message for _, message in validate_record(dict(type='event', id='e', project_id='alpha', metric_id='alpha-count'))]
        self.assertEqual(messages[0], 'Rename metric_id to metric.')
        self.assertIn('Add timestamp', messages[1])

    def test_a_missing_timezone_package_does_not_hide_a_project(self):
        project = dict(type='project', id='alpha', name='Alpha', timezone='Asia/Bangkok')
        for installed in (True, False):
            unavailable = patch('aiagentpm.protocol.ZoneInfo', side_effect=ZoneInfoNotFoundError)
            known = patch('aiagentpm.protocol.ZoneInfo', side_effect=self.zone)
            with self.subTest(installed=installed), known if installed else unavailable:
                self.assertEqual(validate_record(project), [])
                self.assertEqual(validate_record(project | {'timezone': 'not a zone'})[0][0], 'APM-105')
        with patch('aiagentpm.protocol.ZoneInfo', side_effect=self.zone):
            self.assertEqual(validate_record(project | {'timezone': 'Mars/Base'})[0][0], 'APM-105')

    @staticmethod
    def zone(name):
        if name not in ('Asia/Bangkok', 'Europe/Paris'):
            raise ZoneInfoNotFoundError(name)

    def test_home_quotes_reports_and_counts_rejected_records(self):
        root = self.project('alpha', 'the offer')
        self.records(root, 'reports/two.md', dict(type='event', id='a', project_id='alpha', metric_id='alpha-count', value=1),
                     dict(type='event', id='b', project_id='alpha', metric_id='alpha-count', value=2))
        self.service.register(str(root))
        self.service.sync()
        home = self.query.home()
        self.assertEqual([r['next_steps'] for r in home['reports']], ['Decide about the offer'])
        self.assertEqual(home['totals']['human'], 1)
        self.assertEqual((home['rejected'][0]['records'], home['rejected'][0]['files']), (2, 1))
        self.assertIn('Rename metric_id to metric.', home['rejected'][0]['fixes'])


class PublicCheckTests(Workspace):
    def test_finds_private_names_and_credentials(self):
        root = self.project('hidden-venture', 'x')
        self.service.register(str(root))
        self.service.sync()
        terms = check_public.private_terms(self.service.data)
        for text in ('hidden-venture', 'Hidden Venture', 'see hidden.venture now'):
            self.assertEqual(check_public.scan('docs/a.md', text.encode(), terms), ['name from a connected private project'])
        self.assertEqual(check_public.scan('docs/a.md', b'An ordinary sentence.', terms), [])
        token = b'ghp_' + b'a' * 36
        self.assertEqual(check_public.scan('a.md', token, {}), ['credential'])
        self.assertEqual(check_public.scan('.local/index.sqlite3', b'', {}), ['local data or credential file'])
        self.assertEqual(check_public.private_terms(self.base / 'missing'), {})


if __name__ == '__main__':
    unittest.main()
