"""Exercise the live dashboard. Optional screenshot capture covers the four target viewports."""

import argparse
import os
import subprocess
import sys
import tempfile
from contextlib import contextmanager
from pathlib import Path
from urllib.parse import parse_qs, urlencode, urlsplit
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from aiagentpm.examples import create_examples
from aiagentpm.protocol import block, initialize, now_iso, parse
from aiagentpm.queries import Queries
from aiagentpm.repositories import LocalRepository, git
from aiagentpm.sync import Service
from playwright.sync_api import expect, sync_playwright

# Session cookies for running dashboards, keyed by cookie name. Each dashboard opens only with its launch key.
COOKIES = {}
VIEWPORTS = {'desktop': (1440, 900), 'laptop': (1280, 800), 'tablet': (768, 1024), 'mobile': (390, 844)}


@contextmanager
def server(executable, data):
    process = subprocess.Popen([executable, '-m', 'aiagentpm', '--data-dir', str(data), 'serve',
                                '--port', '0', '--no-startup-sync'], cwd=ROOT,
                               stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
    try:
        line = process.stdout.readline()
        if 'http://127.0.0.1:' not in line:
            raise RuntimeError('Server did not start. ' + line + process.stdout.read())
        assert process.stdout.readline().startswith('Data: ')
        assert process.stdout.readline().strip() == 'Press Ctrl+C to stop.'
        launch = urlsplit(line.partition(' at ')[2].strip())
        key = parse_qs(launch.query)['key'][0]
        name = f'aiagentpm-{launch.port}'
        COOKIES[name] = {'name': name, 'value': key, 'url': f'http://{launch.netloc}', 'httpOnly': True, 'sameSite': 'Strict'}
        yield f'http://{launch.netloc}'
    finally:
        if process.poll() is None:
            process.terminate()
        process.wait(timeout=10)
        remainder = process.stdout.read()
        process.stdout.close()
        if remainder:
            raise AssertionError('Unexpected application log: ' + remainder)


class KeyedBrowser:
    """Give every new browser context the cookies a person gets by opening each dashboard's launch link."""

    def __init__(self, browser):
        self.browser = browser

    def new_context(self, **options):
        context = self.browser.new_context(**options)
        context.add_cookies(list(COOKIES.values()))
        return context

    def new_page(self, **options):
        # The context closes with the browser.
        return self.new_context(**options).new_page()

    def __getattr__(self, name):
        return getattr(self.browser, name)


def check_launch_link(browser, base):
    """Without the cookie the dashboard stays locked; its launch link opens it and drops the key from the address."""
    context = browser.browser.new_context()
    page = context.new_page()
    page.goto(base + '/projects')
    expect(page.get_by_role('heading', name='Open aiagent.pm from its link')).to_be_visible()
    cookie = next(item for item in COOKIES.values() if item['url'] == base)
    page.goto(base + '/projects?key=' + cookie['value'])
    expect(page.get_by_role('heading', name='Projects', exact=True)).to_be_visible()
    assert page.url == base + '/projects', page.url
    context.close()


def inspect_layout(page):
    assert page.evaluate('document.documentElement.scrollWidth <= innerWidth + 1'), page.url
    for selector in ('main', '.drawer[open]', '.search-dialog[open]'):
        if page.locator(selector).count():
            assert page.locator(selector).evaluate('(node) => node.scrollWidth <= node.clientWidth + 1'), (selector, page.url)
    assert page.locator('main h1').count() == 1
    expect(page.locator('[aria-busy="true"]')).to_have_count(0)


def route(page, base, route_name, heading):
    page.goto(base + '/' + ('' if route_name == 'home' else route_name))
    try:
        expect(page.get_by_role('heading', name=heading, exact=True).first).to_be_visible()
    except AssertionError as exc:
        raise AssertionError(f'{page.url} body: {page.locator("body").inner_text()[:900]}') from exc
    expect(page.locator('main')).to_have_attribute('aria-busy', 'false')


def capture(page, folder, viewport, key):
    inspect_layout(page)
    if folder:
        page.mouse.move(0, 0)
        page.screenshot(path=folder / (viewport + '-' + key + '.png'), animations='disabled')


def open_artifacts(page):
    page.get_by_role('link', name='Artifacts', exact=True).first.click()
    expect(page.get_by_role('heading', name='Artifact directory')).to_be_visible()
    artifacts = page.locator('#list-artifacts')
    expect(artifacts.get_by_role('columnheader')).to_have_text(['Artifact', 'Project', 'Type', 'Agent', 'Date', 'Status'])
    expect(artifacts.get_by_role('button', name='Research post draft')).to_be_visible()


def verify_views(browser, base, empty_base, service, projects, folder):
    atlas = projects['atlas-research']
    for name, (width, height) in VIEWPORTS.items():
        page = browser.new_page(viewport={'width': width, 'height': height}, locale='en-GB', timezone_id='Asia/Bangkok')
        errors = monitor(page)
        route(page, base, 'home', 'Home')
        expect(page.get_by_role('link', name='Home', exact=True)).to_have_attribute('aria-current', 'page')
        expect(page).to_have_title('Home · aiagent.pm')
        task = page.get_by_role('listitem').filter(has_text='Review qualified infrastructure buyers')
        expect(task.locator('.task-status').get_by_text('Human action', exact=True)).to_be_visible()
        expect(task.locator('.task-context')).to_contain_text('Market Scout')
        expect(page.get_by_label('Task status')).to_have_value('attention')
        expect(page.get_by_role('heading', name='Important artifacts')).to_be_visible()
        checks = page.locator('#agent-checks').get_by_role('listitem')
        expect(checks).to_have_count(2)
        expect(checks.filter(has_text='Integration Runner')).to_contain_text('The last run reported a failure.')
        expect(checks.filter(has_text='Editorial Agent')).to_contain_text('scheduled runs')
        expect(page.locator('.attention-bar a').filter(has_text='Agent issues').locator('strong')).to_have_text('2')
        home_goals = page.locator('#home-goals')
        expect(home_goals.locator('.goal-project')).to_have_count(3)
        home_goal = home_goals.locator('.goal-items li').filter(has_text='Qualify ten infrastructure buyers')
        expect(home_goal).to_contain_text('70%')
        expect(home_goal).to_contain_text('Market Scout')
        expect(page.get_by_role('button',name='Agent instructions')).to_have_count(0)
        expect(page.locator('.sidebar [data-view]:visible')).to_have_count(8)
        assert page.locator('.nav').evaluate('n => n.scrollWidth <= n.clientWidth + 1')
        capture(page, folder, name, 'todo-list')
        home_goal.get_by_role('button').click()
        goal_dialog = page.get_by_role('dialog', name='Qualify ten infrastructure buyers', exact=True)
        expect(goal_dialog).to_be_visible()
        page.keyboard.press('Escape')
        expect(goal_dialog).to_be_hidden()
        task.get_by_role('button', name='Review qualified infrastructure buyers').click()
        dialog = page.get_by_role('dialog', name='Review qualified infrastructure buyers')
        expect(dialog.get_by_text('Market Scout', exact=True)).to_be_visible()
        capture(page, folder, name, 'task-detail')
        page.keyboard.press('Escape')
        route(page, base, 'projects', 'Projects')
        project_list = page.locator('#list-projects')
        atlas_row = project_list.get_by_role('link', name='Atlas Research')
        expect(atlas_row).to_be_visible()
        expect(project_list.get_by_role('columnheader')).to_have_text(
            ['Project', 'Open tasks', 'Human actions', 'Agents', 'Scheduled agents', 'Agent issues',
             'Important artifacts', 'Recent activity', 'Sync status', 'Last sync'])
        atlas_status = project_list.get_by_role('row').filter(has_text='Atlas Research')
        expect(atlas_status.locator('[data-label="Open tasks"]')).to_have_text('3')
        expect(atlas_status.locator('[data-label="Sync status"]')).to_have_text('Synced')
        expect(project_list.get_by_text('Qualify ten infrastructure buyers', exact=True)).to_have_count(0)
        capture(page, folder, name, 'projects')
        if width <= 560:
            scroller = project_list.get_by_role('region', name='Project overview')
            scroller.press('ArrowRight')
            expect(scroller).not_to_have_js_property('scrollLeft', 0)
            assert atlas_row.bounding_box()['x'] < width
        atlas_row.click()
        expect(page.get_by_role('heading', name='Atlas Research', exact=True)).to_be_visible()
        expect(page.get_by_role('heading', name='Project status', exact=True)).to_be_visible()
        capture(page, folder, name, 'project-detail')
        page.get_by_role('link', name='All goals', exact=True).click()
        expect(page.get_by_role('heading', name='Project goals', exact=True)).to_be_visible()
        goals = page.locator('#list-goals')
        expect(goals.locator('tbody tr')).to_have_count(3)
        expect(goals.get_by_role('columnheader')).to_have_text(['Goal', 'Status', 'Progress', 'Owner', 'Target date'])
        expect(goals.locator('[data-label="Progress"]').get_by_text('70%', exact=True)).to_be_visible()
        expect(page.get_by_role('progressbar')).to_have_count(0)
        capture(page, folder, name, 'project-goals')
        route(page, base, 'agents', 'Agents')
        menu = page.get_by_role('complementary',name='Workspace navigation')
        menu.get_by_role('link',name='Skills',exact=True).click()
        expect(page.get_by_role('heading',name='Skill library')).to_be_visible()
        capture(page,folder,name,'skills')
        page.get_by_role('button',name='Verify sources').click()
        expect(page.locator('.drawer [data-preview=formatted]')).to_contain_text('primary source')
        page.keyboard.press('Escape')
        menu.get_by_role('link',name='Agents',exact=True).click()
        agents = page.locator('#list-agents')
        expect(agents.get_by_role('columnheader')).to_have_text(['Agent', 'Project', 'Runtime', 'Last run', 'Trigger', 'Reporting'])
        builder = agents.get_by_role('row').filter(has_text='Atlas Research').filter(has_text='Codex Builder')
        expect(builder.locator('[data-label="Runtime"]')).to_have_text('Codex · Local')
        expect(builder.locator('[data-label="Trigger"]')).to_have_text('Manual')
        scout = agents.get_by_role('row').filter(has_text='Market Scout')
        expect(scout.locator('[data-label="Last run"]')).not_to_have_text('—')
        expect(scout.locator('[data-label="Runtime"]')).to_have_text('OpenAI')
        expect(scout.locator('[data-label="Trigger"]')).to_have_text('Scheduled')
        expect(page.get_by_text('Next expected', exact=True)).to_have_count(0)
        capture(page, folder, name, 'agents')
        builder.get_by_role('link', name='Codex Builder').click()
        expect(page.get_by_role('heading', name='Codex Builder')).to_be_visible()
        expect(page.locator('#list-assignments details[open]').get_by_text('Next expected', exact=True)).to_be_visible()
        expect(page.locator('#list-assignments details[open]').get_by_text('Codex · Herdr · Local', exact=True)).to_be_visible()
        capture(page, folder, name, 'agent-detail')
        page.get_by_role('link', name='Access', exact=True).click()
        expect(page.locator('[data-action="open-tool"]')).to_have_count(3)
        expect(page.get_by_text('REPORTING_DATABASE_URL', exact=True)).to_have_count(0)
        capture(page, folder, name, 'agent-access')
        tools = page.locator('#list-tools')
        expect(tools.get_by_role('columnheader')).to_have_text(['Tool', 'Project', 'Type', 'Environment', 'Account'])
        tools.get_by_role('row').filter(has_text='Atlas Research').get_by_role('button', name='Reporting database').click()
        dialog = page.get_by_role('dialog', name='Reporting database')
        expect(dialog.get_by_text('REPORTING_DATABASE_URL', exact=True)).to_be_visible()
        expect(dialog.get_by_role('link', name='Codex Builder')).to_be_visible()
        page.keyboard.press('Escape')
        if name == 'desktop':
            route(page, base, 'project?repo=' + atlas['repo'] + '&tab=agents', 'Atlas Research')
            expect(scout.locator('[data-label="Trigger"]')).to_have_text('Scheduled')
            scout.get_by_role('link', name='Market Scout').click()
            expect(page.locator('#list-assignments details[open]').get_by_text('Daily at 08:00', exact=True)).to_be_visible()
        route(page, base, 'tools', 'Tools & access')
        expect(page.locator('[data-action="open-tool"]')).to_have_count(6)
        capture(page, folder, name, 'tools')
        route(page, base, 'project?repo=' + atlas['repo'] + '&tab=tools', 'Atlas Research')
        expect(page.locator('[data-action="open-tool"]')).to_have_count(2)
        capture(page, folder, name, 'project-tools')
        page.get_by_role('button', name='Project mailbox').click()
        dialog = page.get_by_role('dialog', name='Project mailbox')
        expect(dialog.get_by_text('Unknown — no agent access recorded.')).to_be_visible()
        page.keyboard.press('Escape')
        open_artifacts(page)
        capture(page, folder, name, 'artifacts')
        menu.get_by_role('link',name='Improve',exact=True).click()
        expect(page.get_by_role('heading',name='Self-improvement & performance')).to_be_visible()
        checks = page.locator('#idea-checks summary')
        expect(checks).to_be_visible()
        expect(page.get_by_text('Check reporting for Editorial Agent')).not_to_be_visible()
        checks.click()
        expect(page.get_by_text('Check reporting for Editorial Agent')).to_be_visible()
        checks.click()
        expect(page.get_by_role('heading', name='Project comparison')).to_be_visible()
        expect(page.get_by_role('heading', name='Prospect pipeline')).not_to_be_visible()
        capture(page, folder, name, 'performance')
        page.get_by_text('Project outcomes', exact=True).click()
        page.get_by_role('heading', name='Prospect pipeline').scroll_into_view_if_needed()
        capture(page, folder, name, 'funnel')
        page.locator('#list-comparison').get_by_role('link', name='Atlas Research').click()
        expect(page.get_by_role('heading', name='Atlas Research', exact=True)).to_be_visible()
        expect(page.get_by_role('heading', name='Prospect pipeline')).to_be_visible()
        expect(page.get_by_text('Failed runs', exact=True)).not_to_be_visible()
        page.get_by_text('Operating metrics', exact=True).click()
        expect(page.get_by_text('Failed runs', exact=True)).to_be_visible()
        route(page, empty_base, 'home', 'Home')
        expect(page.get_by_role('heading', name='Your workspace is empty')).to_be_visible()
        capture(page, folder, name, 'empty')
        root = Path(atlas['path'])
        offline = root.with_name(root.name + '-offline')
        root.rename(offline)
        try:
            assert service.sync(atlas['repo'])[0]['status'] == 'unavailable'
            route(page, base, 'settings', 'Settings')
            expect(page.get_by_role('link', name='Sync issue')).to_be_visible()
            expect(page.get_by_text('Unavailable', exact=True).first).to_be_visible()
            capture(page, folder, name, 'sync-issue')
        finally:
            offline.rename(root)
            assert service.sync(atlas['repo'])[0]['status'] == 'synced'
        assert not errors, errors
        page.close()
        print(f'Validated 10 {name} views and funnel layout ({width} x {height}).', flush=True)


def monitor(page):
    errors = []
    page.on('pageerror', lambda error: errors.append(str(error)))
    page.on('console', lambda message: errors.append(message.text) if message.type == 'error' else None)
    def request_failed(request):
        # Downloads cancel navigation; full-page route changes can cancel background status/catalog polls and the
        # icon sprite, which SVG <use> elements fetch only after the page renders.
        expected_abort = '/api/report?' in request.url or request.url.endswith(('/api/status', '/api/bootstrap', '/icons.svg'))
        if not expected_abort or request.failure != 'net::ERR_ABORTED':
            errors.append(f'{request.url} {request.failure}')
    page.on('requestfailed', request_failed)
    return errors


def check_project_setup(browser, base, service, root, folder):
    root.mkdir()
    git(root, 'init', '-b', 'main')
    local = service.register(str(root))
    github = service.register('example/setup-pending', branch='release')
    # Use the local fixture as the fetched contents of the GitHub connection.
    source = LocalRepository(root)
    source.branch = github['branch']
    with patch.object(service, 'adapter', return_value=source), patch('aiagentpm.sync.github_metadata', return_value=('Setup fixture', 'private', 1)):
        assert service.sync(github['id'])[0]['status'] == 'synced'
    assert service.sync(local['id'])[0]['status'] == 'synced'

    context = browser.new_context(viewport={'width': 390, 'height': 844},
                                  permissions=['clipboard-read', 'clipboard-write'])
    page = context.new_page()
    errors = monitor(page)
    route(page, base, 'projects', 'Projects')
    expect(page.get_by_role('heading', name='Connected repositories needing attention')).to_be_visible()
    expect(page.locator('.setup-record')).to_have_count(2)
    remote_card = page.locator('.setup-record').filter(has_text='example/setup-pending')
    expect(remote_card).to_contain_text('Missing .aiagentpm/project.md.')
    expect(remote_card).to_contain_text('Tracked branch release.')
    remote_card.get_by_text('What to tell your project agent', exact=True).click()
    expect(remote_card.locator('pre')).to_be_visible()
    remote_card.get_by_role('button', name='Copy agent prompt').click()
    expect(page.get_by_text('Agent setup prompt copied.', exact=True)).to_be_visible()
    prompt = page.evaluate('navigator.clipboard.readText()')
    records, diagnostics = parse(prompt)
    assert 'example/setup-pending' in prompt and 'branch "release"' in prompt
    samples = {record['type']: record for _, record in records}
    assert set(samples) == {'project', 'agent', 'run', 'artifact', 'task', 'event'} and not diagnostics
    assert samples['project']['scan'] == {'include': []}
    assert 'get my approval for any new sources' in prompt
    assert 'Preserve the prompts each scheduled or cron job actually reads' in prompt and 'type "report" wrapper' in prompt
    capture(page, folder, 'mobile', 'project-setup')

    page.locator('.setup-record').filter(has_text=root.name).get_by_role('button', name='Set up', exact=True).click()
    setup = page.locator('#setup-form')
    expect(setup.locator('details')).to_have_count(4)
    setup.locator('[name=instructions]').check()
    expect(setup.locator('details')).to_have_count(5)
    assert not (root / '.aiagentpm').exists()
    setup.get_by_role('button', name='Set up', exact=True).click()
    expect(setup).to_be_hidden()
    expect(page.get_by_role('link', name=root.name, exact=True)).to_be_visible()
    assert '.aiagentpm/' in (root / 'AGENTS.md').read_text(encoding='utf-8')
    project = samples['project'] | {'id': 'configured-fixture', 'name': 'Configured fixture',
                                    'scan': {'include': ['reports/*.md']}}
    (root / '.aiagentpm/project.md').write_text(block([project]), encoding='utf-8')
    (root / '.aiagentpm/agents.md').write_text(block([samples['agent']]), encoding='utf-8')
    report = root / samples['artifact']['path']
    report.parent.mkdir()
    report.write_text(block([samples[kind] | {'project_id': project['id']} for kind in ('run', 'artifact', 'task', 'event')]),
                      encoding='utf-8')
    assert service.sync(local['id'])[0]['status'] == 'synced'
    route(page, base, 'projects', 'Projects')
    expect(page.get_by_role('link', name='Configured fixture')).to_be_visible(timeout=10_000)
    expect(page.locator('.setup-record')).to_have_count(1)
    page.locator('#list-projects').get_by_role('link', name='Configured fixture').click()
    page.get_by_role('link', name='All goals', exact=True).click()
    expect(page.get_by_role('heading',name='Project goals',exact=True)).to_be_visible()
    expect(page.get_by_role('heading',name='No goals recorded',exact=True)).to_be_visible()
    route(page,base,'projects','Projects')
    dialog = open_guide(page,'goals',local['id'])
    dialog.get_by_role('button',name='Copy instructions').click()
    expect(dialog.get_by_text('Instructions copied.',exact=True)).to_be_visible()
    rows, issues = parse(page.evaluate('navigator.clipboard.readText()'))
    assert not issues and rows[0][1]['id'] == 'configured-fixture'
    page.keyboard.press('Escape')
    route(page,base,'projects','Projects')
    page.get_by_role('searchbox', name='Search projects').fill('no matches')
    expect(page.get_by_text('No projects match this search')).to_be_visible()
    expect(remote_card).to_be_visible()
    assignment = Queries(service).agent(samples['agent']['id'])['assignments'][0]
    assert assignment['last_success']['id'] == samples['run']['id']
    assert assignment['next_report'] and assignment['latest_artifact']['id'] == samples['artifact']['id']
    route(page, base, 'agents', 'Agents')
    agent = page.get_by_role('link', name='Research agent')
    expect(agent).not_to_contain_text('Reviewed the records.')
    agent.click()
    expect(page.locator('#list-assignments').get_by_role('button', name='Reviewed the records.')).to_be_visible()
    route(page, base, 'artifacts', 'Artifacts')
    expect(page.get_by_role('button', name='Research findings')).to_be_visible()
    assert not errors, errors
    context.close()


def check_pagination(browser, base, service, root, folder):
    root.mkdir()
    git(root, 'init', '-b', 'main')
    project_id = 'pagination-fixture'
    initialize(root, project_id, 'Pagination fixture', include=['reports/*.md'])
    agents = [{'type': 'agent', 'id': f'pager-{i:03}', 'name': f'Pagination agent {i:03}'} for i in range(25)]
    (root / '.aiagentpm/agents.md').write_text(block(agents), encoding='utf-8')
    tasks = [
        {'type': 'task', 'id': f'pager-task-{i:03}', 'project_id': project_id, 'title': f'Pagination task {i:03}',
         'kind': 'review', 'status': 'todo', 'priority': 'P1' if i < 55 else 'P2'}
        for i in range(105)
    ]
    report = 'reports/pagination.md'
    artifacts = [
        {'type': 'artifact', 'id': f'pager-artifact-{i:03}', 'project_id': project_id,
         'title': f'Pagination artifact {i:03}', 'kind': 'report', 'path': report, 'status': 'needs_review'}
        for i in range(105)
    ]
    (root / report).parent.mkdir()
    (root / report).write_text(block(tasks + artifacts), encoding='utf-8')
    repo = service.register(str(root))['id']
    assert service.sync(repo)[0]['status'] == 'synced'

    page = browser.new_page(viewport={'width': 390, 'height': 844}, locale='en-GB')
    errors = monitor(page)
    route(page, base, f'project?repo={repo}&tab=tasks', 'Pagination fixture')
    task_list = page.locator('#list-tasks')
    size = task_list.get_by_label('Items per page for tasks')
    expect(size.locator('option')).to_have_text(['20', '50', '100'])
    expect(size).to_have_value('20')
    expect(task_list.get_by_role('listitem')).to_have_count(20)
    task_list.get_by_role('button', name='Next').click()
    expect(task_list.get_by_text('21–40 of 105', exact=True)).to_be_visible()
    size.select_option('50')
    expect(task_list.get_by_text('1–50 of 105', exact=True)).to_be_visible()
    expect(task_list.get_by_role('listitem')).to_have_count(50)
    task_list.get_by_role('button', name='Next').click()
    expect(task_list.get_by_text('51–100 of 105', exact=True)).to_be_visible()
    page.get_by_text('More filters', exact=True).click()
    page.get_by_label('Priority', exact=True).select_option('P1')
    expect(task_list.get_by_text('1–50 of 55', exact=True)).to_be_visible()
    expect(size).to_have_value('50')
    task_list.get_by_role('button', name='Next').click()
    expect(task_list.get_by_role('listitem')).to_have_count(5)
    capture(page, folder, 'mobile', 'pagination')

    route(page, base, f'project?repo={repo}&tab=artifacts', 'Pagination fixture')
    artifact_list = page.locator('#list-artifacts')
    expect(artifact_list.locator('tbody tr')).to_have_count(20)
    artifact_list.get_by_label('Items per page for artifacts').select_option('100')
    expect(artifact_list.locator('tbody tr')).to_have_count(100)
    artifact_list.get_by_role('button', name='Next').click()
    expect(artifact_list.get_by_text('101–105 of 105', exact=True)).to_be_visible()
    artifact_list.get_by_role('button', name='Previous').click()
    expect(artifact_list.get_by_text('1–100 of 105', exact=True)).to_be_visible()

    route(page, base, f'project?repo={repo}&tab=agents', 'Pagination fixture')
    agent_list = page.locator('#list-agents')
    expect(agent_list.locator('tbody tr')).to_have_count(20)
    agent_list.get_by_role('button', name='Next').click()
    expect(agent_list.locator('tbody tr')).to_have_count(5)
    agent_list.get_by_label('Items per page for agent directory').select_option('50')
    expect(agent_list.locator('tbody tr')).to_have_count(25)
    expect(agent_list.get_by_role('button', name='Previous')).to_have_count(0)

    page.locator('#global-search').click()
    page.get_by_role('searchbox', name='Search workspace').fill('Pagination agent')
    search_results = page.locator('#list-search')
    expect(search_results.get_by_role('listitem')).to_have_count(20)
    search_results.get_by_role('button', name='Next').click()
    expect(search_results.get_by_role('listitem')).to_have_count(5)
    assert not errors, errors
    page.close()


def open_guide(page,topic,repo=None,record=None):
    page.get_by_role('button',name='Agent instructions',exact=True).click()
    dialog = page.get_by_role('dialog',name='Agent instructions')
    if repo:
        dialog.get_by_label('Project',exact=True).select_option(repo)
    dialog.get_by_label('Topic',exact=True).select_option(topic)
    if record:
        dialog.locator('select[name="record"]').select_option(record)
    expect(dialog.get_by_role('button',name='Copy instructions')).to_be_enabled()
    return dialog


def check_panel_instructions(browser, base, projects, folder):
    context = browser.new_context(viewport={'width': 390, 'height': 844},
                                  permissions=['clipboard-read', 'clipboard-write'])
    page = context.new_page()
    errors = monitor(page)
    samples_by_view = (
        ('home', 'Home', 'Tasks and handoffs', {'task'}),
        ('projects', 'Projects', 'Repository setup instructions', {'project', 'agent', 'run', 'artifact', 'task', 'event'}),
        ('agents', 'Agents', 'Agent activity and schedules', {'agent', 'run', 'artifact', 'task'}),
        ('tools', 'Tools & access', 'Tools, access and credential storage', {'tool'}),
        ('artifacts', 'Artifacts', 'Artifacts and provenance', {'artifact', 'task'}),
        ('performance', 'Self-improvement & performance', 'Outcomes and usage', {'event'}),
    )
    for view, heading, title, expected_types in samples_by_view:
        route(page, base, view, heading)
        if view!='projects':
            expect(page.get_by_role('button',name='Agent instructions')).to_have_count(0)
            route(page, base, 'projects', 'Projects')
        topic = {'home':'tasks','projects':'setup'}.get(view,view)
        dialog = open_guide(page,topic,projects['atlas-research']['repo'] if view!='projects' else None)
        expect(dialog).to_be_visible()
        dialog.get_by_role('button', name='Copy instructions').click()
        expect(dialog.get_by_text('Instructions copied.', exact=True)).to_be_visible()
        prompt = page.evaluate('navigator.clipboard.readText()')
        records, diagnostics = parse(prompt)
        samples = {record['type']: record for _, record in records}
        assert set(samples) == expected_types and not diagnostics
        if 'artifact' in samples:
            assert 'Register an artifact only when the output is intended for human review' in prompt
            assert samples['artifact']['status'] == 'needs_review'
            assert samples['artifact']['task_ids'] == [samples['task']['id']]
            assert samples['task']['status'] == 'needs_human'
        if view == 'tools':
            assert samples['tool']['project_id'] == 'atlas-research'
            assert 'For EVERY credential' in prompt and 'Never open secret files' in prompt
        if view == 'agents':
            assert {record['project_id'] for _, record in records if 'project_id' in record} == {'atlas-research'}
            capture(page, folder, 'mobile', 'agent-instructions')
        if view == 'projects':
            assert 'Security baseline' in prompt and 'Never open, print, copy, move or commit secret values' in prompt
        page.keyboard.press('Escape')
        expect(dialog).not_to_be_visible()
    dialog = open_guide(page,'security',projects['atlas-research']['repo'])
    dialog.get_by_role('button', name='Copy instructions').click()
    expect(dialog.get_by_text('Instructions copied.', exact=True)).to_be_visible()
    prompt = page.evaluate('navigator.clipboard.readText()')
    assert 'review and harden security' in prompt and 'Committed secrets' in prompt and 'local checkout' in prompt, prompt[:300]
    assert parse(prompt) == ([], [])
    page.keyboard.press('Escape')
    assert not errors, errors
    context.close()


def check_dark_mode(browser, base, empty_base, folder):
    context = browser.new_context(viewport={'width': 1440, 'height': 900})
    page = context.new_page()
    errors = monitor(page)
    route(page, base, 'settings', 'Settings')
    toggle = page.get_by_role('switch', name='Dark mode')
    root = page.locator('html')
    expect(toggle).not_to_be_checked()
    toggle.press('Space')
    expect(root).to_have_attribute('data-theme', 'dark')
    expect(root).to_have_css('color-scheme', 'dark')
    expect(toggle).to_be_checked()

    page.reload()
    expect(toggle).to_be_checked()
    for view, heading in (('projects', 'Projects'), ('agents', 'Agents'), ('artifacts', 'Artifacts')):
        route(page, base, view, heading)
        expect(root).to_have_attribute('data-theme', 'dark')
        inspect_layout(page)

    route(page, base, 'performance', 'Self-improvement & performance')
    page.get_by_text('Activity trends', exact=True).click()
    chart = page.get_by_role('img', name='Daily reported runs and completed tasks')
    expect(chart).to_be_visible()
    assert chart.locator('polyline.run-series').evaluate('(node) => getComputedStyle(node).stroke') == chart.locator(
        'circle.run-series').first.evaluate('(node) => getComputedStyle(node).fill')
    capture(page, folder, 'desktop', 'dark-performance')

    route(page, base, 'home', 'Home')
    capture(page, folder, 'desktop', 'dark-home')
    surface = page.locator('.panel').first.evaluate('(node) => getComputedStyle(node).backgroundColor')
    page.get_by_role('button', name='Review qualified infrastructure buyers').click()
    drawer = page.get_by_role('dialog', name='Review qualified infrastructure buyers')
    expect(drawer).to_have_css('background-color', surface)
    capture(page, folder, 'desktop', 'dark-task-detail')
    page.keyboard.press('Escape')
    page.keyboard.press('/')
    expect(page.get_by_role('dialog', name='Search workspace')).to_have_css('background-color', surface)
    page.keyboard.press('Escape')

    fresh = browser.new_page(viewport={'width': 390, 'height': 844})
    route(fresh, empty_base, 'home', 'Home')
    expect(fresh.locator('html')).to_have_attribute('data-theme', 'light')
    route(fresh, base, 'settings', 'Settings')
    expect(fresh.get_by_role('switch', name='Dark mode')).to_be_checked()
    capture(fresh, folder, 'mobile', 'dark-settings')
    fresh.get_by_role('switch', name='Dark mode').press('Space')
    expect(fresh.locator('html')).to_have_attribute('data-theme', 'light')
    fresh.reload()
    expect(fresh.get_by_role('switch', name='Dark mode')).not_to_be_checked()
    fresh.close()
    assert not errors, errors
    context.close()


def check_observation(browser, base, folder):
    page = browser.new_page(viewport=dict(width=390,height=844))
    errors = monitor(page)
    page.set_default_timeout(6000)
    route(page, base, 'home','Home')
    expect(page.locator('#sync-status')).to_contain_text('Manual sync')
    page.locator('#task-list').evaluate("node => node.dataset.preserved='yes'")
    with page.expect_response(lambda r:r.url.endswith('/api/status')):
        page.get_by_role('button', name='Sync now',exact=True).click()
    expect(page.locator('#sync-status')).to_contain_text('Manual sync',timeout=12000)
    expect(page.locator('#task-list')).to_have_attribute('data-preserved','yes')
    page.get_by_role('link', name='Needs me',exact=False).click()
    expect(page.locator('.task-row')).to_have_count(4)
    page.get_by_role('button', name='Review qualified infrastructure buyers').click()
    page.get_by_role('button', name='Bookmark',exact=True).click()
    expect(page.get_by_role('button', name='Remove bookmark')).to_be_visible()
    page.get_by_text('Remind me',exact=True).click()
    page.get_by_label('Personal reminder',exact=True).fill('2020-01-01T12:00')
    page.get_by_role('button', name='Set reminder').click()
    expect(page.get_by_text('Follow-ups · 1 due of 1')).to_be_visible()
    page.keyboard.press('Escape')
    page.get_by_role('button',name='Dismiss',exact=True).click()
    expect(page.locator('.reminders')).to_have_count(0)
    route(page,base,'activity?mode=bookmarks','Activity')
    page.get_by_role('button',name='Review qualified infrastructure buyers').click()
    page.get_by_role('button',name='Remove bookmark').click()
    expect(page.get_by_role('button',name='Bookmark',exact=True)).to_be_visible()
    page.keyboard.press('Escape')
    page.get_by_label('Activity type').select_option('changes')
    expect(page.get_by_text('New or updated records include',exact=False)).to_be_visible()
    page.get_by_role('button',name='Mark all files reviewed').click()
    expect(page.get_by_text('No activity in this view')).to_be_visible()
    page.get_by_label('Activity type').select_option('timeline')
    expect(page.locator('#list-activity tbody tr').first).to_be_visible()
    capture(page,folder,'mobile','timeline')
    route(page,base,'settings','Settings')
    expect(page.get_by_role('heading',name='Local storage')).to_be_visible()
    page.get_by_role('link',name='Monitoring health',exact=True).click()
    expect(page.get_by_role('heading',name='Monitoring health')).to_be_visible()
    expect(page.get_by_text('Market research',exact=True).first).to_be_visible()
    capture(page,folder,'mobile','tracking')
    route(page,base,'goals','Goals')
    page.get_by_role('button',name='Qualify ten infrastructure buyers').click()
    expect(page.get_by_role('progressbar')).to_have_attribute('value','70')
    page.keyboard.press('Escape')
    route(page,base,'agents','Agents')
    page.get_by_label('Team or swarm').select_option(label='Team · Engineering')
    expect(page.locator('#list-agents tbody tr')).to_have_count(2)
    page.get_by_role('link',name='Codex Builder').first.click()
    page.get_by_role('button',name='Preview brief').first.click()
    expect(page.get_by_role('dialog',name='Agent brief')).to_contain_text('codex-builder')
    assert not errors,errors
    page.close()


def check_improvements(browser,base,projects,folder):
    page=browser.new_page(viewport={'width':390,'height':844})
    errors=monitor(page)
    page.set_default_timeout(6500)
    route(page,base,'performance','Self-improvement & performance')
    page.get_by_label('Project', exact=True).select_option(projects['atlas-research']['repo'])
    expect(page.locator('#list-comparison tbody tr')).to_have_count(1)
    page.get_by_text('Monitoring checks ·',exact=False).click()
    idea = page.locator('.idea').filter(has_text='Check missing outcome data')
    idea.get_by_role('button',name='Track',exact=True).click()
    expect(page.get_by_label('Starting point (optional)')).to_have_value('No matching observations for Conversions.')
    page.get_by_role('button',name='Save idea',exact=True).click()
    expect(page.locator('#idea-form')).not_to_be_visible()
    expect(idea.get_by_role('button',name='Record result')).to_be_visible()
    page.reload()
    idea.get_by_role('button',name='Record result').click()
    page.get_by_label('What changed?', exact=False).fill('Verified source coverage for the next reporting period.')
    page.get_by_role('button',name='Save result').click()
    expect(page.get_by_text('Recorded results · 1')).to_be_visible()
    expect(idea).to_contain_text('Verified source coverage')
    page.get_by_role('button',name='Add idea').click()
    page.locator('#idea-form').get_by_label('Project',exact=True).select_option(projects['atlas-research']['repo'])
    page.get_by_label('Goal (optional)').select_option('qualified-buyers')
    expect(page.get_by_label('Metric (optional)')).to_have_value('qualified')
    page.get_by_label('What could improve?').fill('Reduce repetitive checks')
    page.get_by_label('Change to try',exact=False).fill('Sample one week of checks and compare duplicate alerts.')
    page.get_by_role('button',name='Save idea',exact=True).click()
    expect(page.get_by_text('Reduce repetitive checks',exact=True)).to_be_visible()
    capture(page,folder,'mobile','improvement-followup')
    experiment = page.locator('.idea').filter(has_text='Reduce repetitive checks')
    expect(experiment).to_contain_text('At start')
    experiment.get_by_role('button',name='Record result').click()
    page.get_by_label('What changed?', exact=False).fill('A smaller checklist helped.')
    page.get_by_role('button',name='Save result').click()
    experiment.get_by_role('button',name='Share learning').click()
    page.get_by_label('Where does it apply?',exact=False).fill('Only for the pilot cohort.')
    page.get_by_role('button',name='Save learning to checkout').click()
    expect(page.get_by_role('heading',name='Shared learnings')).to_be_visible()
    page.reload()
    expect(page.get_by_text('Applies to · Only for the pilot cohort.')).to_be_visible()
    assert page.evaluate('document.documentElement.scrollWidth <= innerWidth')
    assert not errors, errors
    page.close()


def check_workflow(browser, base, service, projects, screenshot_folder):
    context = browser.new_context(viewport={'width': 1280, 'height': 800}, locale='en-GB', timezone_id='Asia/Bangkok',
                                  permissions=['clipboard-read', 'clipboard-write'], accept_downloads=True)
    page = context.new_page()
    errors = monitor(page)
    atlas = projects['atlas-research']['repo']
    signal = projects['signal-studio']['repo']
    north = projects['northstar']['repo']
    route(page, base, 'home', 'Home')
    page.get_by_role('link',name='All open tasks').click()
    expect(page.get_by_label('Task status')).to_have_value('open')
    page.get_by_label('Project', exact=True).select_option(atlas)
    expect(page.locator('.task-row')).to_have_count(3)
    page.get_by_label('Sort tasks').select_option('priority')
    expect(page.locator('.task-row').first).to_contain_text('Review qualified infrastructure buyers')
    page.get_by_label('Sort tasks').select_option('due')
    expect(page.locator('.task-row').first).to_contain_text('Review qualified infrastructure buyers')
    page.get_by_label('Search tasks').fill('Estimates')
    expect(page.locator('.task-row')).to_have_count(1)
    page.get_by_label('Search tasks').fill('')
    expect(page.locator('.task-row')).to_have_count(3)
    page.get_by_role('button', name='Review qualified infrastructure buyers').click()
    page.locator('#decision-form [name=action]').select_option('request_changes')
    expect(page.locator('#follow-up-hint')).to_be_visible()
    page.get_by_label('Response', exact=True).fill('Draft while checking evidence')
    page.get_by_role('button', name='Open shortlist').click()
    expect(page.locator('.drawer [data-preview=formatted], .drawer .drawer-body > pre:visible')).to_contain_text('Prospect A')
    page.get_by_role('button', name='Back to details').click()
    expect(page.get_by_role('heading', name='Review qualified infrastructure buyers')).to_be_visible()
    expect(page.get_by_label('Response', exact=True)).to_have_value('Draft while checking evidence')
    expect(page.locator('#follow-up-hint')).to_be_visible()
    page.keyboard.press('Escape')

    page.get_by_label('Project', exact=True).select_option(north)
    expect(page.get_by_role('checkbox', name='Complete Update the integration guide')).to_be_visible()
    page.get_by_role('checkbox', name='Complete Update the integration guide').click()
    expect(page.get_by_role('button', name='Update the integration guide')).to_have_count(0)
    expect(page.get_by_text('Decision synchronized.', exact=True)).to_be_visible()
    page.get_by_label('Task status').select_option('completed')
    expect(page.get_by_role('button', name='Update the integration guide')).to_be_visible()
    page.get_by_role('button', name='Update the integration guide').click()
    expect(page.get_by_role('heading', name='Decision history')).to_be_visible()
    page.get_by_role('button', name='Save action').click()
    expect(page.get_by_role('button', name='Update the integration guide')).to_have_count(0)
    expect(page.get_by_role('dialog').get_by_text('To do', exact=True)).to_be_visible()
    page.get_by_text('Change priority or due date', exact=True).click()
    page.get_by_role('dialog').get_by_label('Priority', exact=True).select_option('P3')
    page.get_by_role('dialog').get_by_label('Due date', exact=True).fill('2026-12-01T15:30')
    page.get_by_role('button', name='Save changes').click()
    expect(page.get_by_role('dialog').locator('.badge.p3')).to_be_visible()
    expect(page.get_by_role('dialog').get_by_text('Synced', exact=True)).to_be_visible()
    assert Queries(service).detail('task', north, 'NS-087')['due_at'] == '2026-12-01T08:30:00.000Z'
    page.keyboard.press('Escape')
    page.get_by_label('Task status').select_option('open')
    page.get_by_label('Project', exact=True).select_option(signal)
    expect(page.get_by_role('button', name='Publish prepared research post')).to_be_visible()

    # Pause write-back in this isolated fixture to make the pending state observable.
    with service.database.open(write=True) as db:
        db.execute('UPDATE repositories SET write_enabled=0 WHERE id=?', (signal,))
    page.get_by_role('button', name='Publish prepared research post').click()
    expect(page.get_by_role('dialog', name='Publish prepared research post')).to_be_visible()
    page.get_by_role('button', name='Copy', exact=True).click()
    assert 'benchmarks' in page.evaluate('navigator.clipboard.readText()')
    page.get_by_label('Response', exact=True).fill('Published with the final attribution.')
    page.get_by_label('Published URL (optional)').fill('https://example.org/published/verified')
    page.get_by_label('Human minutes (optional)').fill('7')
    page.get_by_role('button', name='Save action').click()
    expect(page.get_by_text('Pending sync.', exact=False).first).to_be_visible()
    expect(page.get_by_role('dialog').get_by_text('Unconfirmed', exact=True)).to_be_visible()
    expect(page.locator('#home-pending .sync-notice')).to_contain_text('Publish prepared research post')
    page.locator('.drawer').evaluate('(node) => node.scrollTop = 0')
    capture(page, screenshot_folder, 'laptop', 'pending-decision')
    with service.database.open(write=True) as db:
        db.execute('UPDATE repositories SET write_enabled=1 WHERE id=?', (signal,))
    page.get_by_role('button', name='Retry', exact=True).click()
    expect(page.get_by_role('dialog').get_by_text('Synced', exact=True)).to_be_visible()
    page.wait_for_load_state('networkidle')
    expect(page.get_by_role('link', name='Open result')).to_have_attribute('href', 'https://example.org/published/verified')
    page.keyboard.press('Escape')

    route(page, base, 'agents', 'Agents')
    page.get_by_role('link', name='Codex Builder').first.click()
    expect(page.get_by_role('heading', name='Codex Builder')).to_be_visible()
    assignments = page.locator('#list-assignments summary')
    expect(assignments.get_by_text('Atlas Research', exact=True)).to_be_visible()
    expect(assignments.get_by_text('Northstar SDK', exact=True)).to_be_visible()
    page.get_by_role('link', name='All agents').click()
    page.get_by_label('Reporting status').select_option('missed')
    expect(page.get_by_role('link', name='Editorial Agent')).to_be_visible()
    expect(page.get_by_role('link', name='Integration Runner')).to_have_count(0)

    open_artifacts(page)
    page.get_by_label('Artifact type').select_option('social_draft')
    expect(page.locator('#list-artifacts tbody tr')).to_have_count(1)
    page.get_by_role('button', name='Research post draft').click()
    expect(page.get_by_role('dialog', name='Research post draft').get_by_text('Source', exact=False).first).to_be_visible()
    page.get_by_role('button', name='Preview file').click()
    expect(page.locator('.drawer [data-preview=formatted], .drawer .drawer-body > pre:visible')).to_contain_text('benchmarks')
    page.keyboard.press('Escape')

    route(page, base, 'performance', 'Self-improvement & performance')
    page.get_by_text('Project outcomes', exact=True).click()
    expect(page.get_by_role('heading', name='Prospect pipeline')).to_be_visible()
    page.get_by_label('Project', exact=True).select_option(atlas)
    expect(page.locator('.data-table').first.locator('tbody tr')).to_have_count(1)
    expect(page.get_by_text('Some stages or conversions have insufficient evidence.')).to_be_visible()
    with page.expect_download() as file:
        page.get_by_role('link', name='Export HTML').click()
    assert file.value.suggested_filename == 'aiagentpm-performance.html'
    assert 'Atlas Research' in Path(file.value.path()).read_text(encoding='utf-8')
    page.keyboard.press('/')
    expect(page.get_by_role('dialog', name='Search workspace')).to_be_visible()
    expect(page.get_by_role('searchbox', name='Search workspace')).to_be_focused()
    assert page.get_by_role('searchbox', name='Search workspace').evaluate('(node) => node.matches(":focus-visible")')
    page.get_by_role('searchbox', name='Search workspace').fill('editorial handoff')
    expect(page.get_by_role('button', name='Editorial handoff', exact=False)).to_be_visible()
    page.keyboard.press('Escape')
    page.reload()
    expect(page.get_by_role('heading', name='Self-improvement & performance', exact=True)).to_be_visible()
    inspect_layout(page)
    page.get_by_label('From', exact=True).fill('2000-01-01')
    atlas_results = page.locator('#list-comparison').get_by_role('link', name='Atlas Research')
    expect(atlas_results).to_have_attribute('href', f'/project?repo={atlas}&tab=results&from=2000-01-01')
    atlas_results.click()
    expect(page.get_by_role('heading', name='Atlas Research', exact=True)).to_be_visible()
    expect(page.get_by_label('From', exact=True)).to_have_value('2000-01-01')
    expect(page.get_by_role('heading', name='Prospect pipeline')).to_be_visible()
    route(page, base, 'settings', 'Settings')
    page.get_by_role('button', name='Save interval').click()
    expect(page.get_by_text('Sync interval saved.', exact=True)).to_be_visible()
    page.get_by_role('button', name='Sync now', exact=True).click()
    expect(page.get_by_text('Synchronization queued.', exact=True)).to_be_visible()
    expect(page.get_by_role('link', name='Manual sync')).to_be_visible()
    # Ticking a handoff on Home completes it, with a response that says how it was closed.
    route(page, base, 'home', 'Home')
    handoff = page.get_by_role('checkbox', name='Complete Contact the shortlisted providers')
    handoff.click()
    expect(page.locator('#task-list').get_by_role('button', name='Contact the shortlisted providers')).to_have_count(0)
    expect(page.get_by_role('dialog')).to_have_count(0)
    page.get_by_label('Task status').select_option('completed')
    completed = page.get_by_role('checkbox', name='Reopen Contact the shortlisted providers')
    expect(completed).to_be_checked()
    page.locator('#task-list').get_by_role('button', name='Contact the shortlisted providers').click()
    expect(page.get_by_role('dialog').get_by_text('Marked complete from the task list.')).to_be_visible()
    page.keyboard.press('Escape')
    completed.click()
    expect(page.get_by_role('checkbox', name='Reopen Contact the shortlisted providers')).to_have_count(0)
    # Follow the new task directly from the review that created it.
    page.get_by_label('Task status').select_option('open')
    page.get_by_role('button', name='Review qualified infrastructure buyers').click()
    page.locator('#decision-form [name=action]').select_option('request_changes')
    page.get_by_label('Response', exact=True).fill('Recheck the buyer list\nVerify each source.')
    page.get_by_role('button', name='Save action').click()
    expect(page.get_by_role('dialog').get_by_text('Synced', exact=True)).to_be_visible()
    page.get_by_role('button', name='Open follow-up').click()
    expect(page.get_by_role('heading', name='Recheck the buyer list')).to_be_visible()
    expect(page.get_by_role('dialog')).to_contain_text('Verify each source.')
    assert not errors, errors
    context.close()
    return signal


def check_notifications(browser, base):
    # Exercise the real module with a fake notification surface. No OS permission or alerts.
    page = browser.new_page()
    page.add_init_script("""window.sent = [];
        window.Notification = class {
          static permission = "granted";
          static async requestPermission() { return "granted"; }
          constructor(title, options) { window.sent.push(title); }
        };""")
    route(page, base, 'settings', 'Settings')
    sent = page.evaluate("""async () => {
        const notify = await import('/notify.js');
        const existing = {key:'existing', title:'Old request'};
        await notify.setEnabled(true, async () => [existing]);
        const pull = {key:'pull', title:'New pull request'};
        const failure = {key:'failure', title:'Failed checks', replaces:'pull'};
        await notify.check(async () => [existing,pull,failure], 'failed');
        await notify.check(async () => [existing,pull], 'recovered');
        let finish;
        const pending = notify.check(() => new Promise(resolve => { finish = resolve; }), 'late');
        await notify.setEnabled(false);
        finish([{key:'late', title:'After opt-out'}]);
        await pending;
        return window.sent;
    }""")
    assert sent == ['Failed checks'], sent
    page.close()


def check_tools_workflow(browser, base, empty_base, projects, folder):
    context = browser.new_context(viewport={'width': 390, 'height': 844}, permissions=['clipboard-read', 'clipboard-write'])
    page = context.new_page()
    errors = monitor(page)
    atlas = projects['atlas-research']['repo']
    route(page, base, 'tools', 'Tools & access')
    page.get_by_label('Project', exact=True).select_option(atlas)
    tools = page.locator('[data-action="open-tool"]')
    expect(tools).to_have_count(2)
    page.get_by_label('Agent', exact=True).select_option('codex-builder')
    expect(tools).to_have_count(1)
    expect(page.get_by_text('GitHub Actions secrets / atlas-research', exact=True)).to_have_count(0)
    expect(page.get_by_text('Read reporting tables', exact=True)).to_have_count(0)
    tool = page.get_by_role('button', name='Reporting database')
    tool.focus()
    page.keyboard.press('Enter')
    tool_dialog = page.get_by_role('dialog', name='Reporting database')
    expect(tool_dialog.get_by_text('Reporting reader', exact=True)).to_be_visible()
    expect(tool_dialog.get_by_text('GitHub Actions secrets / atlas-research', exact=True)).to_be_visible()
    expect(tool_dialog.get_by_text('Read reporting tables', exact=True)).to_be_visible()
    capture(page, folder, 'mobile', 'tool-detail')
    expect(tool_dialog.get_by_role('button',name='Agent instructions')).to_have_count(0)
    tool_dialog.get_by_role('button', name='Open source', exact=True).click()
    expect(page.locator('.drawer [data-preview=formatted], .drawer .drawer-body > pre:visible')).to_contain_text('REPORTING_DATABASE_URL')
    page.get_by_role('button', name='Back to details').click()
    expect(tool_dialog).to_be_visible()
    page.keyboard.press('Escape')
    expect(tool).to_be_focused()
    page.get_by_role('searchbox', name='Search tools, accounts, or credential locations').fill('missing-location')
    expect(page.get_by_role('heading', name='No tools recorded')).to_be_visible()
    page.get_by_role('searchbox', name='Search tools, accounts, or credential locations').fill('reporting_database_url')
    expect(tools).to_have_count(1)
    page.reload()
    expect(tools).to_have_count(6)
    route(page,base,'projects','Projects')
    dialog = open_guide(page,'tools',atlas,'reporting-database')
    dialog.get_by_role('button', name='Copy instructions').click()
    expect(dialog.get_by_text('Instructions copied.', exact=True)).to_be_visible()
    prompt = page.evaluate('navigator.clipboard.readText()')
    records, issues = parse(prompt)
    assert not issues and len(records) == 1
    record = records[0][1]
    assert record['id'] == 'reporting-database' and record['project_id'] == 'atlas-research'
    assert record['credentials'][0]['reference'] == 'REPORTING_DATABASE_URL'
    assert 'agent_name' not in record['access'][0] and 'source' not in record
    assert 'project lead agent' in prompt and 'storage describing exactly where it is stored' in prompt
    capture(page, folder, 'mobile', 'tool-instructions')
    page.keyboard.press('Escape')
    route(page, empty_base, 'tools', 'Tools & access')
    expect(page.get_by_role('heading', name='No tools recorded')).to_be_visible()
    capture(page, folder, 'mobile', 'tools-empty')
    assert not errors, errors
    context.close()


def check_goal_workflow(browser, base, service, projects, folder):
    context = browser.new_context(viewport={'width': 390, 'height': 844}, permissions=['clipboard-read', 'clipboard-write'])
    page = context.new_page()
    errors = monitor(page)
    atlas = projects['atlas-research']
    project_route = 'project?repo=' + atlas['repo']
    route(page, base, project_route + '&tab=goals', 'Atlas Research')
    goal_row = page.get_by_role('button', name='Qualify ten infrastructure buyers')
    expect(goal_row).to_be_visible()
    expect(page.locator('#list-goals [data-label="Owner"]').get_by_text('Market Scout', exact=True)).to_be_visible()
    expect(page.locator('#list-goals').get_by_text('Buyer qualification evidence', exact=True)).to_have_count(0)
    goal_row.press('Enter')
    goal = page.get_by_role('dialog', name='Qualify ten infrastructure buyers', exact=True)
    expect(goal.get_by_text('70%', exact=True)).to_be_visible()
    expect(goal.get_by_text('Market Scout', exact=True)).to_be_visible()
    capture(page, folder, 'mobile', 'goal-detail')
    expect(goal.get_by_role('button',name='Agent instructions')).to_have_count(0)
    goal.get_by_role('button', name='Review qualified infrastructure buyers', exact=True).click()
    task = page.get_by_role('dialog', name='Review qualified infrastructure buyers')
    expect(task).to_be_visible()
    task.get_by_role('button', name='Back to details').click()
    goal.get_by_role('button', name='Qualified buyer shortlist', exact=True).click()
    artifact = page.get_by_role('dialog', name='Qualified buyer shortlist')
    expect(artifact).to_be_visible()
    artifact.get_by_role('button', name='Back to details').click()
    goal.get_by_role('button', name='Buyer qualification evidence', exact=True).click()
    page.get_by_role('button', name='Markdown source', exact=True).click()
    expect(page.locator('.drawer [data-preview=source]:visible')).to_contain_text('aiagentpm')
    page.get_by_role('button', name='Back to details').click()
    expect(goal).to_be_visible()
    page.keyboard.press('Escape')
    expect(goal_row).to_be_focused()
    route(page,base,'projects','Projects')
    dialog = open_guide(page,'goals',atlas['repo'],'qualified-buyers')
    dialog.get_by_role('button', name='Copy instructions').click()
    expect(dialog.get_by_text('Instructions copied.', exact=True)).to_be_visible()
    prompt = page.evaluate('navigator.clipboard.readText()')
    rows, issues = parse(prompt)
    assert not issues and rows[0][1]['id'] == 'atlas-research', (rows, issues)
    assert rows[0][1]['goals'][0]['id'] == 'qualified-buyers'
    assert 'current_value' not in rows[0][1]['goals'][0]
    assert 'proposed for human review' in prompt and 'preserve' in prompt.lower()
    capture(page, folder, 'mobile', 'goal-instructions')
    dialog.get_by_label('Goal',exact=True).select_option('')
    page.get_by_role('button', name='Copy instructions').click()
    prompt = page.evaluate('navigator.clipboard.readText()')
    rows, issues = parse(prompt)
    assert not issues and rows[0][1]['goals'][0]['status'] == 'proposed'
    page.keyboard.press('Escape')
    # Seed a cached API result, with no network or credentials needed in browser checks.
    project_file = Path(atlas['path']) / '.aiagentpm/project.md'
    original = project_file.read_text(encoding='utf-8')
    records, _ = parse(original)
    project = records[0][1]
    project.pop('description', None)
    project_file.write_text(block([project]), encoding='utf-8')
    service.sync(atlas['repo'])
    with service.database.open(write=True) as db:
        db.execute('INSERT OR REPLACE INTO repository_metadata(repo,description,fetched_at,attempted_at,error) VALUES (?,?,?,?,?)',
                   (atlas['repo'], 'Cached GitHub project purpose <script>untrusted</script>', '2026-11-23T01:00:00Z', now_iso(), None))
        db.execute('UPDATE repositories SET url=? WHERE id=?', ('https://github.com/example/browser-fixture.git',atlas['repo']))
    route(page, base, project_route, 'Atlas Research')
    expect(page.get_by_text('Cached GitHub project purpose <script>untrusted</script>', exact=True)).to_be_visible()
    page.get_by_role('navigation', name='Project sections').get_by_role('link', name='Settings', exact=True).click()
    expect(page.get_by_text('Description source: GitHub About', exact=False)).to_be_visible()
    expect(page.get_by_role('button',name='Refresh GitHub description')).to_be_visible()
    expect(page.get_by_text('GitHub last refreshed:',exact=False)).to_be_visible()
    assert page.locator('main script').count() == 0
    capture(page, folder, 'mobile', 'github-description')
    project_file.write_text(original, encoding='utf-8')
    with service.database.open(write=True) as db:
        db.execute('UPDATE repositories SET url=NULL WHERE id=?',(atlas['repo'],))
    service.sync(atlas['repo'])
    route(page, base, project_route + '&tab=resources', 'Atlas Research')
    expect(page.get_by_text('Description source: .aiagentpm/project.md', exact=False)).to_be_visible()
    page.get_by_role('navigation', name='Project sections').get_by_role('link', name='Goals', exact=True).click()
    expect(goal_row).to_be_visible()
    page.reload()
    goal_row.click()
    expect(page.get_by_role('progressbar')).to_have_attribute('value', '70')
    assert not errors, errors
    context.close()


def check_project_profile(browser, base, service, projects, folder):
    """Each project's color marks its rows. Color, port and links are saved locally from the project panel."""
    def rgb(color):
        return 'rgb(' + ', '.join(str(int(color[i:i + 2], 16)) for i in (1, 3, 5)) + ')'

    atlas = projects['atlas-research']
    colors = {service.repository(p['repo'])['color'] for p in projects.values()}
    assert len(colors) == len(projects), colors
    for name in ('desktop', 'mobile'):
        width, height = VIEWPORTS[name]
        page = browser.new_page(viewport={'width': width, 'height': height}, locale='en-GB', timezone_id='Asia/Bangkok')
        errors = monitor(page)
        route(page, base, 'home', 'Home')
        dot = page.locator('.task-project').filter(has_text='Atlas Research').first.locator('.repo-dot')
        expect(dot).to_have_css('background-color', rgb(service.repository(atlas['repo'])['color']))
        route(page, base, 'project?' + urlencode({'repo': atlas['repo']}), 'Atlas Research')
        page.locator('.quick-links').get_by_role('link', name='Add server port, websites, social profiles and other links').click()
        form = page.locator('#profile-form')
        expect(form.get_by_label('Local dev server port')).to_be_focused()
        expect(page.get_by_role('heading', name='Name, color and links')).to_be_visible()
        form.get_by_label('Display name').fill('Atlas Lab')
        form.get_by_role('button', name='Use #ff9a3c').click()
        expect(form.get_by_label('Color', exact=True)).to_have_value('#ff9a3c')
        expect(form.get_by_role('button', name='Use #ff9a3c')).to_have_attribute('aria-pressed', 'true')
        form.get_by_label('Color', exact=True).fill('#123abc')
        form.get_by_label('Local dev server port').fill('4321')
        form.get_by_role('button', name='Add link').click()
        form.get_by_label('Label').last.fill('Website')
        form.get_by_label('Address').last.fill('https://example.org/')
        form.get_by_role('button', name='Add link').click()
        form.get_by_label('Address').last.fill('https://example.org/social')
        capture(page, folder, name, 'project-profile')
        form.get_by_role('button', name='Save').click()
        expect(page.locator('#feedback')).to_have_text('Project settings saved.')
        expect(page.get_by_role('heading', level=1)).to_have_text('Atlas Lab')
        resources = page.locator('.facts')
        expect(resources.get_by_role('link', name='localhost:4321')).to_have_attribute('href', 'http://localhost:4321/')
        expect(resources.get_by_role('link', name='Website', exact=True)).to_have_attribute('href', 'https://example.org/')
        expect(resources.get_by_role('link', name='example.org', exact=True)).to_be_visible()
        expect(page.locator('main h1 .repo-dot')).to_have_css('background-color', rgb('#123abc'))
        assert service.repository(atlas['repo'])['profile'] == {'name': 'Atlas Lab', 'port': 4321, 'links': [
            {'label': 'Website', 'url': 'https://example.org/'}, {'label': 'example.org', 'url': 'https://example.org/social'}]}
        page.get_by_role('navigation', name='Project sections').get_by_role('link', name='Overview').click()
        quick = page.locator('.quick-links')
        expect(quick.get_by_role('listitem')).to_have_count(3)
        expect(quick.get_by_role('link', name='localhost:4321')).to_be_visible()
        capture(page, folder, name, 'project-links')
        quick.get_by_role('link', name='Edit links').click()
        # Removing every link and the port restores an empty profile. The color remains a choice.
        page.locator('#profile-form').get_by_role('button', name='Remove link').first.click()
        page.locator('#profile-form').get_by_role('button', name='Remove link').first.click()
        page.locator('#profile-form').get_by_label('Local dev server port').fill('')
        page.locator('#profile-form').get_by_label('Color', exact=True).fill('#ff9a3c')
        page.locator('#profile-form').get_by_label('Display name').fill('')
        page.locator('#profile-form').get_by_role('button', name='Save').click()
        expect(page.locator('.facts').get_by_role('link', name='Website', exact=True)).to_have_count(0)
        expect(page.get_by_role('heading', level=1)).to_have_text('Atlas Research')
        assert service.repository(atlas['repo'])['profile'] == {'links': []}
        route(page, base, 'projects', 'Projects')
        expect(page.locator('#list-projects').get_by_role('link', name='Atlas Research').locator('.repo-dot')).to_have_css('background-color', rgb('#ff9a3c'))
        assert not errors, errors
        page.close()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--capture', type=Path)
    parser.add_argument('--browser-executable', default=os.environ.get('AIAGENTPM_CHROMIUM'))
    parser.add_argument('--server-python', default=sys.executable)
    args = parser.parse_args()
    folder = args.capture.resolve() if args.capture else None
    if folder:
        folder.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix='aiagentpm-browser-') as directory, sync_playwright() as playwright:
        fixture = Path(directory)
        service = Service(fixture / 'data')
        for path in create_examples(fixture / 'projects', commits=True):
            service.register(str(path))
        service.database.set_setting('sync_interval', 0)
        empty_service = Service(fixture / 'empty')
        empty_service.database.set_setting('sync_interval', 0)
        synced = service.sync()
        assert all(item['status'] == 'synced' for item in synced), synced
        projects = {p['id']: p | {'path': p['repository']['path']} for p in Queries(service).projects()}
        browser = KeyedBrowser(playwright.chromium.launch(executable_path=args.browser_executable))
        try:
            with server(args.server_python, service.data) as endpoint, server(args.server_python, empty_service.data) as empty:
                check_launch_link(browser, endpoint)
                verify_views(browser, endpoint, empty, service, projects, folder)
                check_observation(browser, endpoint, folder)
                check_improvements(browser,endpoint,projects,folder)
                check_dark_mode(browser, endpoint, empty, folder)
                check_project_setup(browser, empty, empty_service, fixture / 'unconfigured-local', folder)
                check_pagination(browser, empty, empty_service, fixture / 'pagination', folder)
                check_panel_instructions(browser, endpoint, projects, folder)
                check_tools_workflow(browser, endpoint, empty, projects, folder)
                check_goal_workflow(browser, endpoint, service, projects, folder)
                check_project_profile(browser, endpoint, service, projects, folder)
                check_notifications(browser, endpoint)
                signal = check_workflow(browser, endpoint, service, projects, folder)
            with server(args.server_python, service.data) as endpoint:
                page = browser.new_page(locale='en-GB', timezone_id='Asia/Bangkok')
                route(page, endpoint, 'home', 'Home')
                page.get_by_label('Project', exact=True).select_option(signal)
                page.get_by_label('Task status').select_option('completed')
                page.get_by_role('button', name='Publish prepared research post').click()
                expect(page.get_by_text('Published with the final attribution.')).to_be_visible()
                page.close()
        finally:
            browser.close()
    print('Playwright workflows passed, including local pending sync, retry, and restart persistence.')


if __name__ == '__main__':
    main()
