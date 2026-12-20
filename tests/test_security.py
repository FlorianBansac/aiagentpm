"""Connection integrity, credential handling and browser request isolation."""

import http.client
import json
import threading
import unittest
from unittest.mock import patch

from aiagentpm.protocol import credential_line, reject_credentials
from aiagentpm.repositories import ManagedRepository, clean_message, git
from aiagentpm.server import LocalServer
from aiagentpm.sync import IDENTITY_CHANGED, REWRITTEN

from test_privacy import Workspace

# Built at run time so the public-safety check never sees a literal credential in this file.
SAMPLES = {
    'GitHub classic token': 'ghp_' + 'A1b2' * 9,
    'GitHub fine-grained token': 'github_pat_' + 'a1B2' * 10,
    'Stripe live key': 'sk_' + 'live_' + 'x9' * 12,
    'AWS access key': 'AKIA' + 'ABCDEFGHIJKLMNOP',
    'Anthropic key': 'sk-ant-' + 'api03-' + 'q7' * 30,
    'private key': '-----BEGIN ' + 'RSA PRIVATE KEY-----',
}


class CredentialTests(unittest.TestCase):
    def test_common_formats_are_detected_and_redacted(self):
        for label, value in SAMPLES.items():
            with self.subTest(label):
                self.assertEqual(credential_line('First line\nKey: ' + value + '\n'), 2)
                self.assertNotIn(value, clean_message('Git failed for ' + value))
                with self.assertRaises(ValueError):
                    reject_credentials('fine', 'Use ' + value)
        self.assertNotIn('opaque-value', clean_message('Authorization: Bearer opaque-value'))

    def test_ordinary_text_is_not_mistaken_for_a_credential(self):
        for text in ('Use the sk-learn compatible estimator.', 'Task ghp-12 is done', 'AKIA keys rotate monthly',
                     'secret: ${STRIPE_KEY}', 'Store it in the vault reference prod/stripe/read-only'):
            with self.subTest(text):
                self.assertIsNone(credential_line(text))
        reject_credentials('Approved. Ship it.', None, 'null')


class ConnectionTests(Workspace):
    """A GitHub-style connection against a disposable remote. Lookups report self.ident as the repository ID."""

    def setUp(self):
        super().setUp()
        self.token = SAMPLES['GitHub classic token']
        self.root = self.project('alpha', 'SECRETALPHA')
        self.remote = self.base / 'remote.git'
        self.remote.mkdir()
        git(self.remote, 'init', '--bare', '-b', 'main')
        git(self.root, 'init', '-b', 'main')
        self.commit('Initial')
        self.repo = 'example/alpha'
        self.service._register(self.repo, 'github', str(self.base / 'managed.git'), str(self.remote), 'main', True)
        adapter = patch.object(self.service, 'adapter', lambda repo: ManagedRepository(
            repo['path'], repo['url'], repo['branch'], allow_file=True))
        adapter.start()
        self.addCleanup(adapter.stop)
        self.ident = 1
        lookup = patch('aiagentpm.sync.github_metadata', side_effect=lambda *_: ('', 'private', self.ident))
        lookup.start()
        self.addCleanup(lookup.stop)
        self.assertEqual(self.service.sync()[0]['status'], 'synced')
        git(self.base / 'managed.git', 'config', 'user.name', 'Tester')
        git(self.base / 'managed.git', 'config', 'user.email', 'tester@example.org')

    def commit(self, message, *, amend=False):
        git(self.root, 'add', '--', '.')
        git(self.root, '-c', 'user.name=Fixture', '-c', 'user.email=fixture@example.org', 'commit',
            *(['--amend'] if amend else []), '-m', message)
        git(self.root, 'push', *(['--force'] if amend else []), '--', str(self.remote), 'HEAD:refs/heads/main', allow_file=True)

    def head(self):
        return git(self.remote, 'rev-parse', 'main').decode().strip()

    def issues(self, code):
        return [issue for issue in self.service.diagnostics()['issues'] if issue['code'] == code]

    def test_first_verified_repository_is_pinned_and_a_replacement_is_refused(self):
        self.assertEqual(self.service.repository(self.repo)['github_id'], 1)
        operation = self.service.queue_action(self.repo, 'ask', {'action': 'approve', 'response': 'Go ahead'})
        start = self.head()
        self.ident = 2
        result = self.service.flush(operation['id'])[0]
        self.assertEqual(result['status'], 'pending_sync')
        self.assertIn('different repository', result['error'])
        self.assertEqual(self.head(), start)
        synced = self.service.sync(self.repo)[0]
        self.assertEqual((synced['status'], synced['error']), ('unavailable', IDENTITY_CHANGED))
        self.assertEqual([issue['message'] for issue in self.issues('APM-205')], [IDENTITY_CHANGED])
        # The same repository answering again does not lift the block; reconnecting does.
        self.ident = 1
        self.assertEqual(self.service.sync(self.repo)[0]['status'], 'unavailable')

    def test_force_push_is_recorded_and_reported(self):
        self.assertEqual(self.issues('APM-205'), [])
        self.records(self.root, 'reports/two.md', dict(type='task', id='later', project_id='alpha', title='Later',
                                                       status='todo', created_at='2026-01-02T10:00:00Z'))
        self.commit('Second')
        self.service.sync(self.repo)
        self.assertIsNone(self.service.repository(self.repo)['history_rewritten_at'])
        self.commit('Second, rewritten', amend=True)
        self.assertEqual(self.service.sync(self.repo)[0]['status'], 'synced')
        self.assertIsNotNone(self.service.repository(self.repo)['history_rewritten_at'])
        self.assertEqual(self.service.diagnostics()['history'][0]['error'], REWRITTEN)
        self.assertEqual([issue['message'] for issue in self.issues('APM-205')], [REWRITTEN])

    def test_credentials_are_flagged_and_never_written_back(self):
        self.records(self.root, 'reports/leak.md', dict(type='task', id='leaky', project_id='alpha', title='Rotate ' + self.token,
                                                        status='todo', requested_by='scout', assigned_to='scout',
                                                        created_at='2026-01-02T10:00:00Z'))
        self.commit('Leak')
        self.service.sync(self.repo)
        found = self.issues('APM-108')
        self.assertEqual([issue['path'] for issue in found], ['reports/leak.md'])
        line = (self.root / 'reports/leak.md').read_text(encoding='utf-8').splitlines()[found[0]['line'] - 1]
        self.assertIn(self.token, line)
        with self.assertRaises(ValueError):
            self.service.queue_action(self.repo, 'ask', {'action': 'approve', 'response': 'Use ' + self.token})
        start = self.head()
        self.service.set_briefs(self.repo, True)
        brief = self.service.publish_briefs(self.repo)[0]
        self.assertEqual(brief['status'], 'failed')
        self.assertIn('credential', brief['error'])
        self.assertNotIn(self.token, brief['error'])
        self.assertEqual(self.head(), start)


class BrowserIsolationTests(Workspace):
    def setUp(self):
        super().setUp()
        self.server = LocalServer(('127.0.0.1', 0), self.service, startup=False)
        thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        thread.start()
        self.addCleanup(thread.join, 2)
        self.addCleanup(self.server.server_close)
        self.addCleanup(self.server.shutdown)
        self.host = f'127.0.0.1:{self.server.server_port}'

    def request(self, method, path, headers=None, body=None, *, cookie=True):
        connection = http.client.HTTPConnection(self.host, timeout=5)
        self.addCleanup(connection.close)
        connection.request(method, path, body=body, headers=({'Cookie': self.server.cookie} if cookie else {}) | (headers or {}))
        response = connection.getresponse()
        response.read()
        return response

    def test_only_the_launch_link_opens_the_dashboard(self):
        for path in ('/', '/projects', '/app.js', '/api/bootstrap', '/projects?key=wrong'):
            with self.subTest(path):
                self.assertEqual(self.request('GET', path, cookie=False).status, 401)
        other = f'aiagentpm-{self.server.server_port + 1}={self.server.key}'
        self.assertEqual(self.request('GET', '/api/bootstrap', {'Cookie': other}, cookie=False).status, 401)
        opened = self.request('GET', f'/projects?repo=a%2Fb&key={self.server.key}', cookie=False)
        self.assertEqual((opened.status, opened.getheader('Location')), (303, '/projects?repo=a%2Fb'))
        self.assertEqual(opened.getheader('Set-Cookie'), self.server.cookie + '; Path=/; HttpOnly; SameSite=Strict')
        self.assertEqual(self.request('GET', '/api/bootstrap').status, 200)
        self.assertEqual(self.request('POST', '/api/settings', {'Origin': 'http://' + self.host, 'Content-Type': 'application/json',
                                                                'X-AiagentPM-CSRF': self.server.csrf},
                                      json.dumps({'sync_interval': 0}).encode(), cookie=False).status, 401)
        self.assertEqual(self.server.launch_url, f'http://{self.host}/?key={self.server.key}')

    def test_other_sites_cannot_read_the_api_but_people_can_open_the_dashboard(self):
        for site in ('cross-site', 'same-site'):
            with self.subTest(site):
                self.assertEqual(self.request('GET', '/api/bootstrap', {'Sec-Fetch-Site': site}).status, 403)
                self.assertEqual(self.request('GET', '/app.js', {'Sec-Fetch-Site': site, 'Sec-Fetch-Mode': 'no-cors',
                                                                 'Sec-Fetch-Dest': 'script'}).status, 403)
                self.assertEqual(self.request('GET', '/api/report', {'Sec-Fetch-Site': site, 'Sec-Fetch-Mode': 'navigate',
                                                                     'Sec-Fetch-Dest': 'document'}).status, 403)
        opened = self.request('GET', '/projects', {'Sec-Fetch-Site': 'cross-site', 'Sec-Fetch-Mode': 'navigate',
                                                   'Sec-Fetch-Dest': 'document'})
        self.assertEqual(opened.status, 200)
        own = self.request('GET', '/api/bootstrap', {'Sec-Fetch-Site': 'same-origin'})
        self.assertEqual(own.status, 200)
        self.assertEqual(own.getheader('Cross-Origin-Resource-Policy'), 'same-origin')
        self.assertEqual(own.getheader('Cross-Origin-Opener-Policy'), 'same-origin')

    def test_rejected_writes_are_answered_and_unreadable_ones_close_the_connection(self):
        body = json.dumps({'theme': 'dark'}).encode()
        headers = {'Origin': 'http://' + self.host, 'X-AiagentPM-CSRF': 'wrong', 'Content-Type': 'application/json'}
        self.assertEqual(self.request('POST', '/api/settings/appearance', headers, body).status, 403)
        self.assertEqual(self.service.database.setting('theme', 'light'), 'light')
        headers |= {'X-AiagentPM-CSRF': self.server.csrf, 'Sec-Fetch-Site': 'cross-site'}
        self.assertEqual(self.request('POST', '/api/settings/appearance', headers, body).status, 403)
        malformed = self.request('POST', '/api/settings/appearance', headers | {'Content-Length': 'many'})
        self.assertEqual((malformed.status, malformed.getheader('Connection')), (400, 'close'))
        headers['Sec-Fetch-Site'] = 'same-origin'
        self.assertEqual(self.request('POST', '/api/settings/appearance', headers, body).status, 200)
        self.assertEqual(self.service.database.setting('theme', 'light'), 'dark')

if __name__ == '__main__':
    unittest.main()
