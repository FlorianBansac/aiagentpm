"""Loopback HTTP API, background synchronization and packaged static assets."""

import hmac
import json
import logging
import queue
import secrets
import threading
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from importlib.resources import files
from urllib.parse import parse_qs, quote, urlencode, urlsplit

from .export import report_html
from . import github, observer, setup
from .alerts import alerts
from .metrics import performance
from .queries import Queries
from .profiles import PALETTE
from .repositories import Conflict, GitError, clean_message

LOG = logging.getLogger(__name__)
ASSETS = {'/notify.js': ('notify.js', 'text/javascript'), '/improve.js': ('improve.js', 'text/javascript'), '/sync.js': ('sync.js', 'text/javascript'), '/ui.js': ('ui.js', 'text/javascript'), '/oversight.js': ('oversight.js', 'text/javascript'),
          '/': ('index.html', 'text/html'), '/style.css': ('style.css', 'text/css'),
          '/app.js': ('app.js', 'text/javascript'), '/instructions.js': ('instructions.js', 'text/javascript'),
          '/markdown.js': ('markdown.js', 'text/javascript'),
          '/icons.svg': ('icons.svg', 'image/svg+xml'), '/logo.svg': ('logo.svg', 'image/svg+xml')}
PAGES = {'/projects', '/project', '/agents', '/agent', '/tools', '/skills', '/activity', '/goals', '/tracking', '/artifacts', '/performance', '/settings'}
TEXT_SUFFIXES = {'.md', '.markdown', '.txt', '.csv', '.tsv', '.json', '.log', '.py', '.js', '.css', '.yml', '.yaml', '.toml', '.html', '.xml', '.rst'}
LOCKED = ('<!doctype html><html lang="en"><head><meta charset="utf-8"><title>aiagent.pm</title></head><body>'
          '<h1>Open aiagent.pm from its link</h1><p>For your privacy, this dashboard opens only from the link that the '
          '<code>aiagentpm</code> command printed or opened. Run <code>aiagentpm</code> again on this computer to open it.</p>'
          '</body></html>').encode('utf-8')
CSP = "default-src 'none'; script-src 'self'; style-src 'self'; img-src 'self'; font-src 'self'; connect-src 'self'; base-uri 'none'; form-action 'self'; frame-ancestors 'none'"


class Unauthorized(PermissionError):
    pass


class Worker:
    def __init__(self, service, startup=True):
        self.service = service
        self.jobs = queue.Queue(maxsize=250)
        self.stop = threading.Event()
        self.synced = threading.Event()
        self.activity_repos = set()
        self.active = False
        self.sync_queued = False
        self.guard = threading.Lock()
        if startup:
            self.submit('sync')
        self.thread = threading.Thread(target=self.run, name='aiagentpm-sync', daemon=True)
        self.thread.start()
        # Slow GitHub answers must not hold up syncing or saving decisions, so they have their own thread.
        self.watcher = threading.Thread(target=self.watch, name='aiagentpm-github', daemon=True)
        self.watcher.start()

    def watch(self):
        """After each sync, read pull requests and CI for repositories GitHub has confirmed."""
        while not self.stop.is_set():
            if not self.synced.wait(1):
                continue
            with self.guard:
                self.synced.clear()
                keys, self.activity_repos = self.activity_repos, set()
            for key in sorted(keys):
                if self.stop.is_set():
                    return
                try:
                    metadata = self.service.metadata(key)
                    if metadata['visibility'] and not metadata.get('error'):
                        github.refresh(self.service, key)
                except Exception as exc:
                    LOG.error('Reading GitHub activity failed (%s).', type(exc).__name__)

    def submit(self, mode, key=None, confirm=False):
        with self.guard:
            if mode == 'sync' and not key:
                if self.sync_queued:
                    return
                self.jobs.put_nowait((mode, key, confirm))
                self.sync_queued = True
            else:
                self.jobs.put_nowait((mode, key, confirm))

    def run(self):
        from time import monotonic
        last = monotonic()
        while not self.stop.is_set():
            try:
                mode, key, confirm = self.jobs.get(timeout=1)
            except queue.Empty:
                seconds = self.service.database.setting('sync_interval', 300)
                if not seconds or monotonic() - last < seconds:
                    continue
                mode, key, confirm = 'sync', None, False
            self.active = True
            try:
                if mode == 'sync':
                    results = self.service.sync(key)
                    with self.guard:
                        self.activity_repos.update(row['id'] for row in results if row['status'] == 'synced')
                        self.synced.set()
                    self.service.flush(repo=key)
                    self.service.publish_briefs(key, automatic=True)
                    last = monotonic()
                elif mode == 'metadata':
                    self.service.refresh_metadata(key, force=True)
                else:
                    for result in self.service.flush(key, confirm=confirm):
                        if result['status'] == 'synced':
                            self.service.publish_briefs(result['repo'], automatic=True)
            except Exception as exc:
                LOG.error('Background job %s failed (%s).', mode, type(exc).__name__)
            finally:
                with self.guard:
                    if mode == 'sync' and not key:
                        self.sync_queued = False
                    self.active = False

    def busy(self):
        return self.active or not self.jobs.empty()


class LocalServer(ThreadingHTTPServer):
    daemon_threads = True
    request_queue_size = 32

    def __init__(self, address, service, *, startup=True):
        if address[0] not in ('127.0.0.1', 'localhost'):
            raise ValueError('The application serves only on the local loopback interface.')
        super().__init__(address, Handler)
        self.service = service
        self.queries = Queries(service)
        self.csrf = secrets.token_urlsafe(32)
        # Loopback is shared by every account on this computer. Only someone given this launch's link gets in.
        self.key = secrets.token_urlsafe(32)
        self.worker = Worker(service, startup)
        self.assets = {url: (files('aiagentpm').joinpath('web', filename).read_bytes(), mime)
                       for url, (filename, mime) in ASSETS.items()}

    @property
    def cookie_name(self):
        # Browsers share cookies across ports, so each dashboard port keeps its own.
        return f'aiagentpm-{self.server_port}'

    @property
    def cookie(self):
        return f'{self.cookie_name}={self.key}'

    @property
    def launch_url(self):
        return f'http://127.0.0.1:{self.server_port}/?key={self.key}'

    def server_close(self):
        if hasattr(self, 'worker'):
            self.worker.stop.set()
            self.worker.thread.join(timeout=2)
            self.worker.watcher.join(timeout=2)
        super().server_close()


class Handler(BaseHTTPRequestHandler):
    server_version = 'aiagentpm'
    sys_version = ''
    protocol_version = 'HTTP/1.1'

    def handle(self):
        # The client can disconnect while the base handler waits for a request line.
        try:
            super().handle()
        except (BrokenPipeError, ConnectionResetError):
            self.close_connection = True

    def log_message(self, *_):
        pass

    def _full(self, status, data=b'', mime='application/json', *, disposition=None, report=False, extra=()):
        self.send_response(status)
        for name, value in extra:
            self.send_header(name, value)
        self.send_header('Content-Type', mime + ('; charset=utf-8' if mime.startswith('text/') or mime == 'application/json' else ''))
        self.send_header('Content-Length', str(len(data)))
        self.send_header('Cache-Control', 'no-store')
        self.send_header('X-Content-Type-Options', 'nosniff')
        self.send_header('X-Frame-Options', 'DENY')
        self.send_header('Referrer-Policy', 'no-referrer')
        self.send_header('Cross-Origin-Resource-Policy', 'same-origin')
        self.send_header('Cross-Origin-Opener-Policy', 'same-origin')
        self.send_header('Permissions-Policy', 'camera=(), microphone=(), geolocation=(), usb=(), serial=(), payment=()')
        self.send_header('Content-Security-Policy', "sandbox; default-src 'none'; style-src 'unsafe-inline'" if report else CSP)
        if disposition:
            self.send_header('Content-Disposition', disposition)
        if self.close_connection:
            self.send_header('Connection', 'close')
        self.end_headers()
        if data:
            self.wfile.write(data)

    def _json(self, data, code=HTTPStatus.OK):
        self._full(code, json.dumps(data, ensure_ascii=True, allow_nan=False).encode('utf-8'))

    def _validate_host(self):
        hosts = self.headers.get_all('Host', [])
        port = self.server.server_port
        allowed = (f'127.0.0.1:{port}', f'localhost:{port}')
        if len(hosts) != 1 or hosts[0] not in allowed:
            raise PermissionError('Use the server’s localhost URL.')

    def _validate_fetch(self, path, write):
        """Refuse requests that browsers mark as coming from another site.

        Another page on this computer, or one on the web, can still make the browser send requests to
        localhost. Only a person opening the dashboard (a top-level navigation) may arrive from elsewhere;
        API reads and every write must come from the dashboard itself. Clients without these
        headers, such as scripts on this account, keep the Host, Origin and CSRF checks."""
        sites = self.headers.get_all('Sec-Fetch-Site', [])
        if not sites:
            return
        if len(sites) != 1:
            raise PermissionError('This request must originate from the local dashboard.')
        if sites[0] in ('same-origin', 'none'):
            return
        navigation = (self.headers.get('Sec-Fetch-Mode') == 'navigate' and self.headers.get('Sec-Fetch-Dest') == 'document')
        if write or not navigation or path.startswith('/api/'):
            raise PermissionError('This request must originate from the local dashboard.')

    def _authorized(self):
        supplied = [value for header in self.headers.get_all('Cookie', []) for part in header.split(';')
                    for name, _, value in [part.strip().partition('=')] if name == self.server.cookie_name]
        return len(supplied) == 1 and supplied[0].isascii() and hmac.compare_digest(supplied[0], self.server.key)

    def _authorize(self, path, opts, write):
        """Require this launch's cookie. A page link with the launch key sets it, then drops the key from the address."""
        key = opts.get('key')
        opened = not write and (path == '/' or path in PAGES) and key is not None
        if opened and key.isascii() and hmac.compare_digest(key, self.server.key) or opened and self._authorized():
            rest = urlencode({name: value for name, value in opts.items() if name != 'key'})
            cookie = f'{self.server.cookie}; Path=/; HttpOnly; SameSite=Strict'
            self._full(303, extra=(('Location', path + ('?' + rest if rest else '')), ('Set-Cookie', cookie)))
            return False
        if not self._authorized():
            raise Unauthorized('Open the dashboard from the link printed by the aiagentpm command.')
        return True

    def _request(self):
        parsed = urlsplit(self.path)
        if parsed.netloc or parsed.scheme or len(self.path) > 8192:
            raise ValueError('Invalid request target.')
        params = parse_qs(parsed.query, keep_blank_values=True, max_num_fields=60)
        if any(len(values) != 1 for values in params.values()):
            raise ValueError('Provide each query parameter once.')
        return parsed.path, {key: values[0] for key, values in params.items()}

    def _read_body(self):
        """Read the bounded request body before any check, so a rejected write still gets its response."""
        lengths = self.headers.get_all('Content-Length', [])
        if len(lengths) != 1 or not lengths[0].isascii() or not lengths[0].isdigit() or self.headers.get('Transfer-Encoding'):
            raise ValueError('Supply one valid Content-Length.')
        length = int(lengths[0])
        if not 0 < length <= 128_000:
            raise ValueError('Request data exceeds the allowed size.')
        raw = self.rfile.read(length)
        if len(raw) != length:
            raise ValueError('Request data ended early.')
        self.close_connection = self._keep_alive
        return raw

    def _write_body(self, raw):
        origin = self.headers.get_all('Origin', [])
        token = self.headers.get_all('X-AiagentPM-CSRF', [])
        if origin != ['http://' + self.headers['Host']] or len(token) != 1 or not token[0].isascii() or not hmac.compare_digest(token[0], self.server.csrf):
            raise PermissionError('This action must originate from the local dashboard.')
        if self.headers.get_content_type() != 'application/json':
            raise ValueError('Use application/json for write actions.')
        from .protocol import unique_object
        data = json.loads(raw.decode('utf-8'), object_pairs_hook=unique_object)
        if not isinstance(data, dict):
            raise ValueError('Write requests must be JSON objects.')
        return data

    def do_GET(self):
        self._handle(False)

    def do_POST(self):
        self._handle(True)

    def _handle(self, write):
        # A write whose body cannot be read leaves unread bytes, so close that connection.
        self._keep_alive = self.close_connection
        if write:
            self.close_connection = True
        try:
            self.connection.settimeout(20)
            raw = self._read_body() if write else None
            self._validate_host()
            path, opts = self._request()
            self._validate_fetch(path, write)
            if not self._authorize(path, opts, write):
                return
            if path in PAGES:
                path = '/'
            if not write and path in self.server.assets:
                content, mime = self.server.assets[path]
                if path == '/' and self.server.service.database.setting('theme', 'light') == 'dark':
                    content = content.replace(b'data-theme="light"', b'data-theme="dark"', 1)
                self._full(200, content, mime)
            elif path.startswith('/api/'):
                if write:
                    self._post(path, self._write_body(raw))
                else:
                    self._read(path, opts)
            else:
                raise LookupError('Page not found.')
        except Unauthorized as exc:
            if self.path.startswith('/api/'):
                self._json({'error': str(exc)}, 401)
            else:
                self._full(401, LOCKED, 'text/html')
        except PermissionError as exc:
            self._json({'error': str(exc)}, 403)
        except Conflict as exc:
            self._json({'error': clean_message(exc)}, 409)
        except (ValueError, TypeError, OverflowError, RecursionError) as exc:
            self._json({'error': clean_message(exc)}, 400)
        except LookupError as exc:
            self._json({'error': clean_message(exc)}, 404)
        except GitError as exc:
            self._json({'error': clean_message(exc)}, 503)
        except (BrokenPipeError, ConnectionResetError, TimeoutError):
            return
        except queue.Full:
            self._json({'error': 'The sync queue is busy. Retry shortly.'}, 503)
        except Exception as exc:
            LOG.error('Unexpected HTTP error (%s).', type(exc).__name__)
            self._json({'error': 'An internal error occurred. Check the application log.'}, 500)

    def _read(self, path, opts):
        query, service = self.server.queries, self.server.service
        repo, key = opts.get('repo'), opts.get('id')
        if path == '/api/bootstrap':
            output = {'csrf': self.server.csrf, 'facets': query.facets(), 'palette': PALETTE, **query.catalog()}
        elif path == '/api/tracking':
            output = observer.tracking(query)
        elif path == '/api/activity':
            output = observer.activity(service.database, opts)
        elif path == '/api/all-goals':
            output = [{'repo':p['repo'], 'name':p['name'], 'items':query.goals(p['repo'])['items']}
                      for p in query.catalog()['projects'] if not repo or repo == p['repo']]
        elif path == '/api/brief':
            from .briefs import brief_path, render
            with service.database.open() as db:
                db.execute('BEGIN')
                result = render(db, repo).get(brief_path(key)) if repo and key else None
                if not result:
                    raise LookupError('No brief for this assignment.')
                output = {'text':result}
        elif path == '/api/home':
            output = query.home()
        elif path == '/api/projects':
            output = query.projects(opts, include_setup=opts.get('include_setup') == '1')
        elif path == '/api/project':
            output = query.detail('project', repo)
            output['summary'] = next((item for item in query.projects() if item['repo'] == repo), {})
        elif path == '/api/goals':
            output = query.goals(repo)
        elif path in ('/api/tasks', '/api/artifacts', '/api/runs'):
            output = query.list(path[5:-1], opts)
        elif path in ('/api/task', '/api/artifact', '/api/run'):
            if not key:
                raise ValueError('Specify a record ID.')
            output = query.detail(path[5:], repo, key)
        elif path == '/api/agents':
            output = query.agents(opts)
        elif path == '/api/tools':
            output = query.tools(opts)
        elif path == '/api/skills':
            output = query.skills(opts)
        elif path == '/api/agent':
            output = query.agent(key)
        elif path == '/api/search':
            output = query.search(opts.get('q', ''), repo)
        elif path == '/api/performance':
            output = performance(query, opts)
        elif path == '/api/report':
            self._full(200, report_html(query, opts).encode('utf-8'), 'text/html',
                       disposition='attachment; filename="aiagentpm-performance.html"', report=True)
            return
        elif path == '/api/alerts':
            output = alerts(query)
        elif path == '/api/setup':
            output = setup.preview(service, repo, instructions=opts.get('instructions') == '1')
        elif path == '/api/status':
            output = service.status() | {'active':self.server.worker.busy()}
        elif path == '/api/diagnostics':
            output = service.diagnostics()
            output['issues'].extend(query.agents()['issues'])
        elif path == '/api/operation':
            output = service.operation_id(key)
        elif path == '/api/preview':
            self._preview(repo, opts.get('path'), opts.get('download') == '1')
            return
        else:
            raise LookupError('API endpoint not found.')
        self._json(output)

    def _preview(self, repo, path, download):
        from pathlib import PurePosixPath
        content, github = self.server.service.preview(repo, path, limit=12 * 1024 * 1024 if download else 2 * 1024 * 1024)
        if download:
            filename = quote(PurePosixPath(path).name, safe='')
            self._full(200, content, 'application/octet-stream', disposition="attachment; filename*=UTF-8''" + filename)
            return
        text = None
        if PurePosixPath(path).suffix.lower() in TEXT_SUFFIXES and b'\0' not in content:
            text = content[:150_000].decode('utf-8-sig', 'replace')
        self._json({'text': text, 'truncated': text is not None and len(content) > 150_000, 'github': github, 'bytes': len(content)})

    def _post(self, path, body):
        service = self.server.service
        worker = self.server.worker
        repo = body.get('repo')
        if repo is not None and (not isinstance(repo, str) or len(repo) > 160):
            raise ValueError('Invalid repository identifier.')
        if path == '/api/improvements' and body.get('action') == 'publish':
            from .publication import publish_learning
            self._json(publish_learning(service, body))
        elif path == '/api/improvements':
            from .improvements import save
            self._json(save(service.database, body))
        elif path == '/api/personal':
            self._json(observer.personal(service.database, body))
        elif path == '/api/reviewed':
            self._json(observer.mark_reviewed(service.database, body.get('through'), repo))
        elif path == '/api/sync':
            if repo:
                service.repository(repo)
            worker.submit('sync', repo)
            self._json({'status': 'queued'}, 202)
        elif path == '/api/repository/metadata':
            row = service.repository(repo)
            if not row['url']:
                raise ValueError('This project has no GitHub repository URL.')
            worker.submit('metadata', repo)
            self._json({'status': 'queued'}, 202)
        elif path == '/api/repositories':
            if body.get('branch') is not None and not isinstance(body['branch'], str):
                raise ValueError('Branch must be a string.')
            row = service.register(body.get('location'), branch=body.get('branch') or None,
                                   write=body.get('write_enabled') is True)
            worker.submit('sync', row['id'])
            self._json(row, 201)
        elif path == '/api/setup':
            if type(body.get('instructions', False)) is not bool or type(body.get('allow_public', False)) is not bool:
                raise ValueError('Choose the setup options.')
            self._json(setup.apply(service, repo, instructions=body.get('instructions', False),
                                   digest=body.get('digest'), allow_public=body.get('allow_public', False)), 201)
        elif path == '/api/repositories/remove':
            service.remove(repo)
            self._json({'removed': True})
        elif path == '/api/repositories/profile':
            self._json(service.set_profile(repo, body))
        elif path == '/api/repositories/briefs':
            if type(body.get('enabled')) is not bool:
                raise ValueError('Choose whether to publish agent briefs.')
            self._json(service.set_briefs(repo, body['enabled']))
        elif path == '/api/repositories/authorize':
            if type(body.get('write_enabled')) is not bool:
                raise ValueError('Provide a write-back preference.')
            if type(body.get('public', False)) is not bool:
                raise ValueError('Provide a public write preference.')
            self._json(service.authorize(repo, body['write_enabled'], public=body.get('public', False)))
        elif path == '/api/task/action':
            task = body.get('id')
            if not isinstance(task, str) or not task:
                raise ValueError('Specify a task ID.')
            operation = service.queue_action(repo, task, body)
            # The queue is durable even if the in-memory worker queue is temporarily full.
            try:
                worker.submit('flush', operation['id'])
            except queue.Full:
                pass
            self._json(operation, 202)
        elif path == '/api/operation/retry':
            key = body.get('id')
            if not isinstance(key, str) or not key:
                raise ValueError('Specify a saved operation.')
            service.operation_id(key)
            worker.submit('flush', key, body.get('confirm') is True)
            self._json({'status': 'queued'}, 202)
        elif path == '/api/settings':
            interval = body.get('sync_interval')
            if type(interval) is not int or (interval != 0 and not 10 <= interval <= 86400):
                raise ValueError('Use 0 to disable periodic sync or set 10–86400 seconds.')
            service.database.set_setting('sync_interval', interval)
            self._json({'sync_interval': interval})
        elif path == '/api/settings/appearance':
            theme = body.get('theme')
            if theme not in ('light', 'dark'):
                raise ValueError('Choose the light or dark theme.')
            service.database.set_setting('theme', theme)
            self._json({'theme': theme})
        else:
            raise LookupError('API endpoint not found.')
