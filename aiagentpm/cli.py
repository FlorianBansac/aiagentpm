"""Command-line entry point."""

import argparse
import json
import logging
import os
import shutil
import socket
import sys
import tempfile
import time
import webbrowser
from contextlib import contextmanager
from pathlib import Path

from . import __version__
from .briefs import OVERVIEW, brief_path
from .briefs import render as render_briefs
from .database import restrict
from .examples import create_examples
from .export import report_html
from .protocol import CONTROL, initialize
from .queries import Queries
from .repositories import GitError, clean_message
from .server import LocalServer
from .sync import Service

DEFAULT_PORT = 8765
DASHBOARD = 'dashboard.url'
LOCK_WAIT = 60


def user_setting(name):
    # Programs started before `setx` or a Settings change keep a stale environment; read the saved value.
    if os.name != 'nt':
        return None
    import winreg
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, 'Environment') as key:
            value, _ = winreg.QueryValueEx(key, name)
    except OSError:
        return None
    return os.path.expandvars(value) if isinstance(value, str) and value.strip() else None


def default_data():
    configured = os.environ.get('AIAGENTPM_DATA') or user_setting('AIAGENTPM_DATA')
    if configured:
        return Path(configured)
    if os.name == 'nt' and 'LOCALAPPDATA' in os.environ:
        return Path(os.environ['LOCALAPPDATA']) / 'aiagentpm'
    if sys.platform == 'darwin':
        return Path.home() / 'Library' / 'Application Support' / 'aiagentpm'
    return Path(os.environ.get('XDG_DATA_HOME', Path.home() / '.local' / 'share')) / 'aiagentpm'


@contextmanager
def data_lock(data):
    """Yield whether this process holds the data folder's lock; the OS releases it if the process exits."""
    data.mkdir(mode=0o700, parents=True, exist_ok=True)
    stream = open(data / 'aiagentpm.lock', 'a+b')
    try:
        if os.name == 'nt':
            import msvcrt
            stream.seek(0)
            msvcrt.locking(stream.fileno(), msvcrt.LK_NBLCK, 1)
        else:
            import fcntl
            fcntl.flock(stream.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        held = True
    except OSError:
        held = False
    try:
        yield held
    finally:
        stream.close()


@contextmanager
def workspace_lock(data, wait=0):
    """Wait for a short background job. Yield whether the lock is held and the URL of a running dashboard."""
    note = data / DASHBOARD
    deadline = time.monotonic() + wait
    told = False
    while True:
        with data_lock(data) as held:
            if held:
                # A note left by a dashboard that was killed is stale once the lock is free.
                note.unlink(missing_ok=True)
                yield True, None
                return
        url = note.read_text(encoding='utf-8') if note.is_file() else None
        if url or time.monotonic() >= deadline:
            yield False, url
            return
        if not told:
            print('Waiting for a background sync to finish...', file=sys.stderr, flush=True)
            told = True
        time.sleep(.25)


def free_port():
    # Probe by connecting: Windows lets a second server bind a port that is already listening.
    for port in range(DEFAULT_PORT, DEFAULT_PORT + 20):
        with socket.socket() as probe:
            probe.settimeout(0.3)
            if probe.connect_ex(('127.0.0.1', port)) != 0:
                return port
    return 0


def default_command(parser, argv):
    """Insert serve after the global options when no command is given."""
    args = list(argv)
    if set(args) & {'-h', '--help', '--version', *parser.commands}:
        return args
    index = 0
    while index < len(args) and args[index].startswith('--data-dir'):
        index += 1 if '=' in args[index] else 2
    return args[:index] + ['serve'] + args[index:]


def emit(value):
    print(json.dumps(value, ensure_ascii=True, indent=2))


def arguments():
    parser = argparse.ArgumentParser(prog='aiagentpm', description='Local operations dashboard for AI agent work. '
                                     'Run without a command to start the dashboard and open it in your browser.')
    parser.add_argument('--version', action='version', version=__version__)
    parser.add_argument('--data-dir', type=Path, default=default_data())
    sub = parser.add_subparsers(dest='command', required=True)
    parser.commands = sub.choices
    setup = sub.add_parser('init', help='Create missing protocol files in an existing project directory')
    setup.add_argument('path', type=Path, nargs='?', default=Path.cwd())
    setup.add_argument('--id')
    setup.add_argument('--name')
    setup.add_argument('--scan', action='append', metavar='GLOB')
    add = sub.add_parser('add', help='Register a Git checkout or GitHub repository')
    add.add_argument('repository')
    add.add_argument('--branch')
    add.add_argument('--write', action='store_true', help='Authorize GitHub decision commits to the selected branch')
    add.add_argument('--no-sync', action='store_true')
    sub.add_parser('repos', help='List connected repositories and sync state')
    sync = sub.add_parser('sync', help='Update the index and flush pending decisions')
    sync.add_argument('repo', nargs='?')
    sync.add_argument('--rebuild', action='store_true')
    sync.add_argument('--skip-if-busy', action='store_true',
                      help='Exit quietly while a dashboard or another sync uses this data folder (for scheduled runs)')
    serve = sub.add_parser('serve', help='Start the dashboard on 127.0.0.1')
    serve.add_argument('--port', type=int, help=f'Default: {DEFAULT_PORT}, or the next free port')
    serve.add_argument('--no-startup-sync', action='store_true', help='Serve the existing index immediately')
    serve.add_argument('--no-browser', action='store_true', help='Do not open the dashboard in a browser')
    brief = sub.add_parser('brief', help='Print an agent brief, or the agent overview, from the index')
    brief.add_argument('agent', nargs='?')
    brief.add_argument('--repo')
    tasks = sub.add_parser('tasks', help='List indexed tasks')
    tasks.add_argument('--repo')
    tasks.add_argument('--status', default='open')
    tasks.add_argument('--priority')
    tasks.add_argument('--q', default='')
    tasks.add_argument('--page', type=int, default=1)
    agents = sub.add_parser('agents', help='List agents and reporting status')
    agents.add_argument('--repo')
    agents.add_argument('--health')
    validate = sub.add_parser('validate', help='Validate protocol files without changing the inspected project')
    validate.add_argument('path', type=Path, nargs='?', default=Path.cwd())
    validate.add_argument('--json', action='store_true')
    sub.add_parser('doctor', help='Inspect runtime, indexed diagnostics, and repository sync')
    report = sub.add_parser('report', help='Export an HTML performance report')
    report.add_argument('--html', default='aiagentpm-performance.html', metavar='PATH')
    report.add_argument('--repo')
    report.add_argument('--from', dest='start')
    report.add_argument('--to', dest='end')
    demo = sub.add_parser('demo', help='Open a temporary dashboard with three sample projects',
                          description='Run aiagentpm demo to open a temporary dashboard. With --data-dir, '
                                      '--fixtures or --commits, generate and index samples only, then exit.')
    demo.add_argument('--fixtures', type=Path, default=Path('.local/example-repositories'))
    demo.add_argument('--commits', action='store_true', help='Create Git commits in newly created sample projects')
    retry = sub.add_parser('retry', help='Retry a locally saved decision')
    retry.add_argument('operation')
    retry.add_argument('--confirm', action='store_true', help='Apply the decision after a newer repository decision')
    remove = sub.add_parser('remove', help='Disconnect a local index entry')
    remove.add_argument('repo')
    authorize = sub.add_parser('authorize', help='Set GitHub decision write-back preference')
    authorize.add_argument('repo')
    authorize.add_argument('state', choices=['on', 'off'])
    authorize.add_argument('--allow-public', action='store_true',
                           help='Also allow commits when the repository is public or its visibility cannot be checked')
    briefs = sub.add_parser('briefs', help='Opt in or out of automatic brief publication for this connection')
    briefs.add_argument('repo')
    briefs.add_argument('state', choices=['on', 'off'])
    from .connectors import configure_cli
    configure_cli(sub)
    return parser


def validate_folder(path):
    path = path.resolve(strict=True)
    missing = [{'code': 'APM-101', 'path': file, 'line': 0, 'message': 'Run aiagentpm init to create the missing protocol file.'}
               for file in CONTROL if not (path / file).is_file()]
    if not (path / '.git').exists() and not (path / CONTROL[0]).exists():
        return missing
    with tempfile.TemporaryDirectory(prefix='aiagentpm-validate-') as directory:
        service = Service(directory)
        repo = service.register(str(path))
        result = service.sync(repo['id'], enrich=False)[0]
        findings = service.diagnostics()['issues']
        if result['status'] != 'synced':
            findings.append({'code': 'APM-007', 'path': str(path), 'line': 0, 'message': result['error']})
        return missing + findings


def seed_demo(service, fixtures, *, commits):
    paths = create_examples(fixtures, commits=commits)
    repos = [service.register(str(path)) for path in paths]
    return [service.sync(repo['id'])[0] for repo in repos]


def run_demo(parser):
    with tempfile.TemporaryDirectory(prefix='aiagentpm-demo-') as directory:
        root = Path(directory)
        data = root / 'data'
        print('Preparing three sample projects. Demo changes are discarded when you stop.', flush=True)
        results = seed_demo(Service(data), root / 'projects', commits=True)
        for result in results:
            if result['status'] != 'synced':
                raise ValueError(result['error'])
        return run(parser.parse_args(['--data-dir', str(data), 'serve', '--no-startup-sync']))


def run(options):
    action = options.command
    if action == 'init':
        emit({'created': initialize(options.path, options.id, options.name, options.scan)})
        return 0
    if action == 'validate':
        diagnostics = validate_folder(options.path)
        if options.json:
            emit(diagnostics)
        elif diagnostics:
            for entry in diagnostics:
                print(f'{entry["code"]} {entry["path"]}:{entry["line"]} {entry["message"]}')
        else:
            print('Protocol validation passed.')
        return int(bool(diagnostics))
    if action in ('serve', 'sync', 'retry', 'demo', 'add', 'remove', 'authorize', 'briefs') or action.startswith('import-'):
        skip = getattr(options, 'skip_if_busy', False)
        with workspace_lock(options.data_dir, 0 if skip else LOCK_WAIT) as (held, url):
            if skip and not held:
                emit({'skipped': 'Another aiagent.pm process is using this data folder.'})
                return 0
            if url and action == 'serve':
                print(f'aiagent.pm is already running at {url}')
                if not options.no_browser and sys.stdout.isatty():
                    webbrowser.open(url)
                return 0
            if url:
                raise ValueError(f'The dashboard at {url} is using this workspace. Make the change there, or stop it first.')
            if not held:
                raise ValueError('Another aiagent.pm command is still using this workspace. Try again when it finishes.')
            return run_workspace(options)
    return run_workspace(options)


def run_workspace(options):
    action = options.command
    service = Service(options.data_dir)
    query = Queries(service)
    if action == 'add':
        repo = service.register(options.repository, branch=options.branch, write=options.write)
        result = repo if options.no_sync else service.sync(repo['id'])[0]
        emit(result)
        return int(result['status'] == 'unavailable')
    if action == 'repos':
        emit(service.repositories())
    elif action == 'sync':
        results = service.sync(options.repo, rebuild_index=options.rebuild)
        writes = service.flush(repo=options.repo)
        briefs = service.publish_briefs(options.repo, automatic=True)
        emit({'repositories': results, 'operations': writes, 'briefs': briefs})
        return int(any(item['status'] == 'unavailable' for item in results) or
                   any(item['status'] in ('failed', 'conflict') for item in writes + briefs))
    elif action == 'serve':
        port = free_port() if options.port is None else options.port
        if not 0 <= port <= 65535:
            raise ValueError('Port must be between 0 and 65535.')
        with LocalServer(('127.0.0.1', port), service, startup=not options.no_startup_sync) as server:
            # The link carries this launch's private key. The note lives in the owner-only data folder.
            url = server.launch_url
            note = service.data / DASHBOARD
            note.write_text(url, encoding='utf-8')
            restrict(note, 0o600)
            print(f'aiagent.pm is running at {url}\nData: {service.data}\nPress Ctrl+C to stop.', flush=True)
            if not options.no_browser and sys.stdout.isatty():
                webbrowser.open(url)
            try:
                server.serve_forever()
            except KeyboardInterrupt:
                print('\nDashboard stopped.')
            finally:
                note.unlink(missing_ok=True)
    elif action == 'brief':
        path = brief_path(options.agent) if options.agent else OVERVIEW
        repos = [service.repository(options.repo)] if options.repo else service.repositories()
        with service.database.open() as db:
            found = [text for repo in repos if (text := render_briefs(db, repo['id']).get(path))]
        if not found:
            raise LookupError('No brief found. Sync the repository and check the agent ID.')
        print('\n\n'.join(found), end='')
    elif action == 'tasks':
        emit(query.list('task', {k: v for k, v in vars(options).items() if v is not None}))
    elif action == 'agents':
        emit(query.agents(vars(options)))
    elif action == 'doctor':
        emit({'python': sys.version.split()[0], 'git': shutil.which('git'), 'data': str(service.data),
              **service.diagnostics(), 'global_agent_issues': query.agents()['issues']})
    elif action == 'report':
        target = Path(options.html)
        target.write_text(report_html(query, {'repo': options.repo, 'from': options.start, 'to': options.end}), encoding='utf-8')
        print(target.resolve())
    elif action == 'demo':
        emit(seed_demo(service, options.fixtures, commits=options.commits))
    elif action == 'retry':
        results = service.flush(options.operation, confirm=options.confirm)
        emit(results)
        if results[0]['status'] == 'synced':
            service.publish_briefs(results[0]['repo'], automatic=True)
        return int(any(item['status'] != 'synced' for item in results))
    elif action == 'remove':
        service.remove(options.repo)
        emit({'removed': True})
    elif action == 'briefs':
        emit(service.set_briefs(options.repo, options.state == 'on'))
    elif action == 'authorize':
        emit(service.authorize(options.repo, options.state == 'on', public=options.allow_public))
    elif action.startswith('import-'):
        from .connectors import run_cli
        return run_cli(service, options)
    return 0


def main(argv=None):
    logging.basicConfig(level=logging.INFO, format='%(levelname)s %(message)s')
    if hasattr(sys.stdout, 'reconfigure'):
        sys.stdout.reconfigure(errors='backslashreplace')
    try:
        parser = arguments()
        args = default_command(parser, sys.argv[1:] if argv is None else argv)
        if args == ['demo']:
            return run_demo(parser)
        return run(parser.parse_args(args))
    except (GitError, LookupError, ValueError, OSError) as exc:
        print('aiagentpm: ' + clean_message(exc), file=sys.stderr)
        return 1
