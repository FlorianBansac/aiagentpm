"""Generate and time 10 repositories, 10,000 files and 100,000 canonical work records."""

import argparse
import json
import subprocess
import sys
import tempfile
import threading
from datetime import UTC, datetime
from pathlib import Path
from time import perf_counter

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from aiagentpm.metrics import performance
from aiagentpm.observer import activity, tracking
from aiagentpm.protocol import block, initialize
from aiagentpm.queries import Queries
from aiagentpm.server import LocalServer
from aiagentpm.sync import Service


def generate(root, projects=10, per_project=1000):
    for i in range(projects):
        project = f'benchmark-{i:02}'
        repo = root / project
        repo.mkdir(parents=True)
        initialize(repo, project, f'Benchmark {i + 1}')
        agents = [{'type': 'agent', 'id': f'agent-{i:02}-{j:02}', 'name': f'Scout {i + 1}.{j + 1}',
                   'platform': 'Fixture', 'schedule': {'type': 'manual'}} for j in range(10)]
        (repo / '.aiagentpm/agents.md').write_text('# Agents\n' + block(agents), encoding='utf-8')
        reports = repo / 'reports'
        reports.mkdir()
        for j in range(per_project):
            prefix = f'{i:02}-{j:04}'
            agent = agents[j % 10]['id']
            stamp = f'2026-11-{1 + j % 18:02}T10:00:00Z'
            base = {'project_id': project}
            task_id = 'task-' + prefix
            rows = [
                base | {'type': 'task', 'id': task_id, 'title': f'Review atlas observation {prefix}',
                        'priority': f'P{j % 4}', 'status': 'needs_human' if j % 4 == 0 else 'todo',
                        'requested_by': agent, 'created_at': stamp, 'kind': 'research'},
                base | {'type': 'run', 'id': 'run-' + prefix, 'agent_id': agent, 'started_at': stamp,
                        'status': 'completed', 'usage': {'input_tokens': 1800, 'output_tokens': 260, 'cost_usd': 0.02}},
                base | {'type': 'artifact', 'id': 'artifact-' + prefix, 'title': f'Index evidence {prefix}',
                        'kind': 'report', 'path': f'reports/{prefix}.md', 'created_at': stamp,
                        'created_by': agent, 'task_ids': [task_id]},
            ]
            rows.extend(base | {'type': 'event', 'id': f'event-{prefix}-{k}', 'metric': 'observations',
                               'agent_id': agent, 'timestamp': stamp, 'entity_id': f'{prefix}-{k}', 'value': 1}
                        for k in range(7))
            (reports / f'{prefix}.md').write_text('# Atlas research results\n\n' + block(rows), encoding='utf-8')
        yield repo


def peak_megabytes():
    if sys.platform == 'win32':
        import ctypes
        from ctypes import wintypes
        class Counters(ctypes.Structure):
            _fields_ = [('cb', wintypes.DWORD), ('faults', wintypes.DWORD)] + [
                (field, ctypes.c_size_t) for field in ('peak', 'working', 'peak_paged', 'paged',
                 'peak_nonpaged', 'nonpaged', 'page', 'peak_page')]
        counters = Counters()
        counters.cb = ctypes.sizeof(counters)
        kernel = ctypes.windll.kernel32
        kernel.GetCurrentProcess.restype = wintypes.HANDLE
        if ctypes.windll.psapi.GetProcessMemoryInfo(wintypes.HANDLE(kernel.GetCurrentProcess()),
                                                    ctypes.byref(counters), counters.cb):
            return round(counters.peak / (1024 * 1024), 2)
        return None
    import resource
    peak = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
    return round(peak / (1024 * 1024 if sys.platform == 'darwin' else 1024), 2)


def measure(action):
    start = perf_counter()
    result = action()
    return result, round(perf_counter() - start, 4)


def browser_measurement(service, browser_python, executable):
    script = """
import sys
from time import perf_counter
from playwright.sync_api import sync_playwright
with sync_playwright() as playwright:
    browser = playwright.chromium.launch(executable_path=sys.argv[2] or None)
    page = browser.new_page(viewport={'width': 1440, 'height': 900})
    start = perf_counter()
    page.goto(sys.argv[1])
    page.locator('.task-row').first.wait_for()
    print(round(perf_counter() - start, 4))
    browser.close()
"""
    with LocalServer(('127.0.0.1', 0), service, startup=False) as server:
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            output = subprocess.check_output([browser_python, '-c', script,
                       f'http://127.0.0.1:{server.server_port}', executable or ''], text=True, timeout=60)
            return float(output.strip())
        finally:
            server.shutdown()
            thread.join()


def run(root, projects, files, browser_python=None, executable=None):
    sources, generation = measure(lambda: list(generate(root / 'repositories', projects, files)))
    service = Service(root / 'data')
    for path in sources:
        service.register(str(path))
    indexes, initial = measure(service.sync)
    if any(row['status'] != 'synced' for row in indexes):
        raise RuntimeError(indexes)
    query = Queries(service)
    with service.database.open() as db:
        counts = dict(db.execute('SELECT type,count(*) FROM entities GROUP BY type').fetchall())
    assert sum(counts.values()) == projects * files * 10 + projects * 11, counts
    _, startup = measure(lambda: Service(service.data))
    home, dashboard = measure(query.home)
    assert home['totals']['open'] == projects * files
    _, tracking_seconds = measure(lambda: tracking(query))
    _, activity_seconds = measure(lambda: activity(service.database, {'mode':'timeline'}))
    _, performance_seconds = measure(lambda: performance(query))
    result, filter_time = measure(lambda: query.list('task', {'priority':'P0', 'q':'atlas observation', 'limit':50}))
    assert result['total'] == projects * ((files + 3) // 4), result['total']
    search, search_time = measure(lambda: query.search('research results'))
    assert len(search) == min(60, projects * files), search
    updates = [path for repo in sources for path in sorted((repo / 'reports').glob('*.md'))[: min(10, files)]]
    for path in updates:
        content = path.read_text(encoding='utf-8').replace('Review atlas observation', 'Review revised atlas observation')
        path.write_text(content, encoding='utf-8')
    changed, incremental = measure(service.sync)
    assert sum(row['changed'] for row in changed) == len(updates), changed
    _, noop = measure(service.sync)
    browser = browser_measurement(service, browser_python, executable) if browser_python else None
    return {'python': sys.version.split()[0], 'platform': sys.platform, 'projects': projects,
            'report_files': projects * files, 'records': counts, 'record_total': sum(counts.values()),
            'generation_seconds': generation, 'initial_index_seconds': initial, 'warm_start_seconds': startup,
            'dashboard_query_seconds': dashboard, 'filtered_task_query_seconds': filter_time,
            'dashboard_browser_seconds': browser, 'tracking_seconds': tracking_seconds,
            'activity_seconds': activity_seconds, 'performance_seconds': performance_seconds,
            'search_seconds': search_time, 'incremental_changed_files': len(updates),
            'incremental_sync_seconds': incremental, 'unchanged_sync_seconds': noop,
            'peak_process_mib': peak_megabytes(),
            'sqlite_mib': round((service.data / 'index.sqlite3').stat().st_size / (1024 * 1024), 2)}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--projects', type=int, default=10)
    parser.add_argument('--files-per-project', type=int, default=1000)
    parser.add_argument('--output', type=Path)
    parser.add_argument('--browser-python', help='Optional Python interpreter with Playwright')
    parser.add_argument('--browser-executable', help='Optional Chromium executable')
    args = parser.parse_args()
    with tempfile.TemporaryDirectory(prefix='aiagentpm-benchmark-') as directory:
        result = run(Path(directory), args.projects, args.files_per_project, args.browser_python, args.browser_executable)
    text = json.dumps(result, indent=2)
    print(text)
    if args.output:
        args.output.write_text(text + '\n', encoding='utf-8')


if __name__ == '__main__':
    main()
