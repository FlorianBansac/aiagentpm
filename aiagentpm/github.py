"""Open pull requests, branches and failing workflow runs for connected GitHub repositories. Read-only."""

import json
from datetime import UTC, datetime, timedelta
from urllib.error import HTTPError
from urllib.parse import quote
from urllib.request import Request, build_opener

from .protocol import iso, now_iso
from .repositories import GitError, NoMetadataRedirect, git, github_token, github_url

LIMIT = 4 * 1024 * 1024
MAX_PULLS = 15
# Unauthenticated requests are limited to 60 an hour, so fewer pull requests get their checks read.
MAX_PULLS_PUBLIC = 5
RECHECK = timedelta(minutes=30)
FAILED = {'failure', 'timed_out', 'startup_failure', 'action_required'}
PASSED = {'success', 'neutral', 'skipped'}
DENIED = 'GitHub did not allow reading {}. Give your token read access to it.'


class RateLimited(GitError):
    pass


def api(path, token):
    headers = {'Accept': 'application/vnd.github+json', 'User-Agent': 'aiagent.pm'}
    if token:
        headers['Authorization'] = 'Bearer ' + token
    try:
        with build_opener(NoMetadataRedirect()).open(Request('https://api.github.com/' + path, headers=headers), timeout=8) as response:
            payload = response.read(LIMIT + 1)
    except HTTPError as exc:
        exc.close()
        if exc.code == 429 or exc.code == 403 and (exc.headers.get('x-ratelimit-remaining') == '0' or exc.headers.get('retry-after')):
            raise RateLimited('GitHub request limit reached. Pull requests and CI may be out of date until it resets.') from exc
        raise
    if len(payload) > LIMIT:
        raise GitError('GitHub response exceeds the size limit.')
    return json.loads(payload)


def text(value, limit=200):
    return value[:limit] if isinstance(value, str) else ''


def link(value):
    return value if isinstance(value, str) and value.startswith('https://github.com/') and len(value) < 500 else ''


def check_state(runs, statuses):
    results = [run.get('conclusion') if run.get('status') == 'completed' else 'pending' for run in runs]
    results += [{'success': 'success', 'pending': 'pending'}.get(item.get('state'), 'failure') for item in statuses]
    if any(result in FAILED for result in results):
        return 'failing'
    if 'pending' in results:
        return 'pending'
    # A cancelled or stale check proves nothing either way.
    return 'passing' if results and all(result in PASSED for result in results) else 'none'


def settled(cached, entry, now):
    """Reuse a recent pass. A later re-run can fail without changing the pull request, so it expires."""
    return (cached and cached.get('checks') == 'passing' and cached.get('checked_at')
            and all(cached.get(field) == entry[field] for field in ('sha', 'updated_at'))
            and now - datetime.fromisoformat(cached['checked_at']) < RECHECK)


def fetch(url, branch, previous, token):
    """Return the activity and a message for any part GitHub refused."""
    name = github_url(url).removeprefix('https://github.com/').removesuffix('.git')
    old = {item['number']: item for item in previous.get('pulls', [])}
    output, problems, now = {'pulls': [], 'runs': []}, [], datetime.now(UTC)

    def read(path, part):
        try:
            return api(f'repos/{name}/{path}', token)
        except HTTPError as exc:
            if exc.code not in (403, 404):
                raise
            exc.close()
            problems.append(DENIED.format(part))
            return None

    readable = True
    pulls = read(f'pulls?state=open&sort=updated&direction=desc&per_page={MAX_PULLS}', 'pull requests') or []
    for index, item in enumerate(pulls[:MAX_PULLS]):
        sha = text(item.get('head', {}).get('sha'), 64)
        entry = {'number': int(item['number']), 'title': text(item.get('title')), 'url': link(item.get('html_url')),
                 'author': text((item.get('user') or {}).get('login'), 80), 'draft': bool(item.get('draft')),
                 'sha': sha, 'updated_at': text(item.get('updated_at'), 40), 'checks': 'unknown'}
        cached = old.get(entry['number'])
        if settled(cached, entry, now):
            entry.update(checks='passing', checked_at=cached['checked_at'])
        elif readable and sha.isalnum() and (token or index < MAX_PULLS_PUBLIC):
            runs = read(f'commits/{sha}/check-runs?per_page=100', 'check results')
            statuses = read(f'commits/{sha}/status?per_page=100', 'commit statuses') if runs is not None else None
            # One refusal applies to every pull request, so stop asking.
            readable = runs is not None and statuses is not None
            if readable:
                checks, states = runs.get('check_runs', []), statuses.get('statuses', [])
                entry['checks'] = check_state(checks, states)
                if runs.get('total_count', 0) > len(checks) or statuses.get('total_count', 0) > len(states):
                    if entry['checks'] != 'failing':
                        entry['checks'] = 'unknown'
                    problems.append('Only the first 100 checks or statuses were available for some pull requests.')
                if entry['checks'] == 'passing':
                    entry['checked_at'] = now.isoformat()
        output['pulls'].append(entry)
    if not branch:
        problems.append('No branch selected. Workflow results are unavailable.')
    else:
        found = read(f'actions/runs?branch={quote(branch, safe="")}&per_page=50', 'workflow runs') or {}
        latest = {}
        for run in found.get('workflow_runs', []):
            # Runs for a fork's pull request carry the fork's branch name, which can match the tracked branch.
            if (run.get('status') == 'completed' and run.get('conclusion') not in ('skipped', 'cancelled')
                    and run.get('event') not in ('pull_request', 'pull_request_target')):
                latest.setdefault(run.get('workflow_id'), run)
        output['runs'] = [{'name': text(run.get('name')), 'url': link(run.get('html_url')), 'branch': branch[:100],
                           'at': text(run.get('updated_at'), 40)}
                          for run in latest.values() if run.get('conclusion') in FAILED]
    return output, ' '.join(dict.fromkeys(problems)) or None


def branches(url):
    """Count the branches on GitHub with the same Git access that syncs the repository."""
    found = git(None, 'ls-remote', '--heads', '--', github_url(url), optional=True, timeout=20)
    return None if found is None else len(found.splitlines())


def refresh(service, key):
    """Update one repository's cached activity. Never persists credentials or raw responses."""
    repo = service.repository(key)
    if not (repo['url'] or '').startswith('https://github.com/') or repo['kind'] == 'test' or repo['identity_error']:
        return
    with service.database.open() as db:
        row = db.execute('SELECT * FROM github_activity WHERE repo=?', (key,)).fetchone()
    age = datetime.now(UTC) - datetime.fromisoformat(iso(row['attempted_at'])) if row else None
    if row and age < timedelta(minutes=4):
        return
    previous, attempted, token = json.loads(row['payload']) if row else {}, now_iso(), None
    try:
        token = github_token(repo['url'])
        if row and not token and age < timedelta(hours=1):
            return
        branch = repo['branch']
        if not branch and repo['kind'] == 'local':
            head = git(repo['path'], 'symbolic-ref', '--quiet', '--short', 'HEAD', optional=True)
            branch = head.decode('utf-8', 'replace').strip() if head else None
        activity, error = fetch(repo['url'], branch, previous, token)
    except RateLimited as exc:
        activity, error = dict(previous), str(exc)
    except (GitError, OSError, ValueError, KeyError, TypeError, AttributeError):
        activity, error = dict(previous), 'Pull requests and CI are unavailable. Check connectivity and GitHub credentials.'
    try:
        count = branches(repo['url'])
    except (GitError, OSError):
        count = None
    activity['branches'] = previous.get('branches') if count is None else count
    payload = json.dumps(activity)
    with service.database.open(write=True) as db:
        # The repository can be disconnected while GitHub answers.
        if not db.execute('''SELECT 1 FROM repositories WHERE id=? AND url=? AND branch IS ?
                             AND github_id IS ? AND identity_error IS NULL''',
                          (key, repo['url'], repo['branch'], repo['github_id'])).fetchone():
            return
        db.execute('INSERT OR REPLACE INTO github_activity(repo,payload,attempted_at,error) VALUES (?,?,?,?)',
                   (key, payload, attempted, error))
        if not row or row['payload'] != payload or row['error'] != error:
            db.execute('UPDATE repositories SET generation=generation+1 WHERE id=?', (key,))


def activity(db):
    """What Home shows: pull requests that are not drafts, and workflows failing on the tracked branch.

    Access problems alone appear in Project status. Here an error only marks what is listed as possibly old."""
    output = []
    for row in db.execute("""SELECT a.* FROM github_activity a JOIN repositories r ON r.id=a.repo
                             WHERE r.identity_error IS NULL ORDER BY a.repo"""):
        data = json.loads(row['payload'])
        pulls = [item for item in data.get('pulls', []) if not item['draft']]
        if pulls or data.get('runs'):
            output.append({'repo': row['repo'], 'pulls': pulls, 'runs': data.get('runs', []), 'error': row['error']})
    return output
