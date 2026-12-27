"""Index synchronization and retryable human write-back."""

import hashlib
import json
import os
import re
import threading
import uuid
from datetime import UTC, datetime, timedelta
from pathlib import Path

from . import followups
from .database import Database, add_report_search, dirty_records, rebuild, remove_search
from .profiles import clean as clean_profile, decoded, next_color
from .protocol import (ACTIONS, CONTROL, OPTIONAL_CONTROL, ID, LEARNINGS, MAX_FILE, MAX_SCAN, SKILL_FILE, SKILLS, Diagnostic, block,
                       credential_line, included, iso, json_dump, now_iso, parse, parse_run_log, record_time,
                       reject_credentials, safe_file, skill_from_file, validate_record)
from .repositories import (Conflict, GitError, LocalRepository, ManagedRepository, branch_ref, clean_message,
                           git, github_metadata, github_file, github_url, managed_path)

LEDGER = '.aiagentpm/decisions.md'
PROJECT = '.aiagentpm/project.md'
# Bump when parsing or validation changes, so unchanged files are re-read on the next sync.
INDEX_FORMAT = 10
REPOSITORIES = 'SELECT r.*,m.visibility FROM repositories r LEFT JOIN repository_metadata m ON m.repo=r.id'
IDENTITY_CHANGED = ('GitHub now serves a different repository at this address than the one first connected. '
                    'Nothing is read or written. If you recreated or transferred it yourself, disconnect and reconnect it.')
REWRITE_NOTICE_DAYS = 14
REWRITTEN = ('The branch history was rewritten since the last sync (a force push). Commits this index had observed '
             'are gone from the branch. Review recent changes and the decision ledger.')


class Service:
    def __init__(self, data):
        self.data = Path(data).resolve()
        self.database = Database(self.data / 'index.sqlite3')
        # The index holds records from private repositories. Keep it out of any surrounding checkout.
        if not (self.data / '.git').exists():
            try:
                with (self.data / '.gitignore').open('x', encoding='utf-8') as stream:
                    stream.write('*\n')
            except FileExistsError:
                pass
        self.lock = threading.RLock()

    def repositories(self):
        with self.database.open() as db:
            return [decoded(row) for row in db.execute(REPOSITORIES + ' ORDER BY r.id')]

    def repository(self, repo):
        with self.database.open() as db:
            row = db.execute(REPOSITORIES + ' WHERE r.id=?', (repo,)).fetchone()
        if row is None:
            raise LookupError('Repository is not connected.')
        return decoded(row)

    def adapter(self, repo):
        if repo['kind'] == 'local':
            return LocalRepository(repo['path'], repo['url'])
        return ManagedRepository(repo['path'], repo['url'], repo['branch'], allow_file=repo['kind'] == 'test')

    def metadata(self, key):
        with self.database.open() as db:
            row = db.execute('SELECT * FROM repository_metadata WHERE repo=?', (key,)).fetchone()
        return dict(row) if row else {'repo': key, 'description': None, 'fetched_at': None, 'attempted_at': None, 'error': None, 'visibility': None}

    def refresh_metadata(self, key, *, force=False):
        with self.lock:
            repo = self.repository(key)
            cached = self.metadata(key)
            if not repo['url'] or repo['kind'] == 'test':
                return cached
            if not force and cached['attempted_at'] and datetime.now(UTC) - datetime.fromisoformat(iso(cached['attempted_at'])) < timedelta(hours=1):
                return cached
            attempted = now_iso()
            ident = None
            try:
                description, visibility, ident = github_metadata(repo['url'])
                fetched, error = attempted, None
            except (GitError, OSError, ValueError, UnicodeError):
                description, fetched, visibility = cached['description'], cached['fetched_at'], cached['visibility']
                error = 'GitHub description unavailable. Check connectivity and GitHub API credentials; private repositories need metadata read access.'
            with self.database.open(write=True) as db:
                db.execute('INSERT OR REPLACE INTO repository_metadata(repo,description,fetched_at,attempted_at,error,visibility) VALUES (?,?,?,?,?,?)',
                           (key, description, fetched, attempted, error, visibility))
                if ident is not None:
                    # Trust the first verified repository; afterwards a different ID means the URL now
                    # names another repository, for example after a deletion and a reused name.
                    pinned = repo['github_id']
                    if pinned is None:
                        db.execute('UPDATE repositories SET github_id=? WHERE id=?', (ident, key))
                    elif pinned != ident and not repo['identity_error']:
                        db.execute('UPDATE repositories SET identity_error=? WHERE id=?', (IDENTITY_CHANGED, key))
            return self.metadata(key)

    def register(self, location, *, branch=None, write=False):
        if not isinstance(location, str) or not location.strip() or len(location) > 2048:
            raise ValueError('Provide a local directory or GitHub repository.')
        location = location.strip()
        candidate = Path(location).expanduser()
        if '://' not in location and candidate.is_dir():
            path = candidate.resolve()
            if self.data == path or path.is_relative_to(self.data):
                raise ValueError('Choose a project outside the application data directory.')
            if not (path / '.git').exists() and not (path / PROJECT).is_file():
                raise ValueError('Choose a Git checkout root or initialize a protocol directory first.')
            raw = git(path, 'config', '--local', '--get', 'remote.origin.url', optional=True)
            url = None
            if raw:
                origin = raw.decode('utf-8', 'replace').strip()
                if origin.startswith('git@github.com:'):
                    origin = origin.removeprefix('git@github.com:')
                elif origin.startswith('ssh://git@github.com/'):
                    origin = origin.removeprefix('ssh://git@github.com/')
                try:
                    url = github_url(origin)
                except ValueError:
                    pass
            key = 'local-' + hashlib.sha256(os.path.normcase(str(path)).encode()).hexdigest()[:16]
            return self._register(key, 'local', str(path), url, None, True)
        url = github_url(location)
        if branch:
            branch_ref(branch)
        key = url.removeprefix('https://github.com/').removesuffix('.git').casefold()
        return self._register(key, 'github', str(managed_path(self.data, key)), url, branch, write)

    def _register(self, key, kind, path, url, branch, write):
        with self.lock, self.database.open(write=True) as db:
            previous = db.execute('SELECT branch FROM repositories WHERE id=?', (key,)).fetchone()
            if previous and branch and previous['branch'] not in (None, branch):
                raise ValueError('This repository already tracks a different branch. Remove the connection first.')
            if not previous:
                db.execute('INSERT INTO repositories(id,kind,path,url,branch,write_enabled,color) VALUES (?,?,?,?,?,?,?)',
                           (key, kind, path, url, branch, int(write), next_color(db)))
        return self.repository(key)

    def authorize(self, key, enabled, *, public=False):
        repo = self.repository(key)
        if repo['kind'] == 'local':
            raise ValueError('Local repositories use their working tree for decisions.')
        with self.lock, self.database.open(write=True) as db:
            db.execute('UPDATE repositories SET write_enabled=?,public_writes=? WHERE id=?',
                       (int(enabled), int(enabled and public), key))
        return self.repository(key)

    def check_destination(self, repo):
        """Explain why a push could expose or misdirect data, or return None. Check identity and visibility for each push."""
        if repo['kind'] != 'github':
            return None
        current = self.refresh_metadata(repo['id'], force=True)
        if self.repository(repo['id'])['identity_error']:
            return 'Nothing was written. ' + IDENTITY_CHANGED
        if repo['public_writes']:
            return None
        if current['error'] or not current['visibility']:
            return 'Nothing was written because GitHub could not confirm that this repository is private. Retry, or allow it in Settings.'
        if current['visibility'] == 'public':
            return 'Nothing was written because this repository is public. Allow public writes in Settings if anyone may read them.'
        return None

    def remove(self, key):
        self.repository(key)
        with self.lock, self.database.open(write=True) as db:
            if db.execute("SELECT 1 FROM pending_writes WHERE repo=? AND status!='synced'", (key,)).fetchone():
                raise Conflict('Synchronize pending decisions before removing this repository.')
            db.execute('DELETE FROM pending_writes WHERE repo=?', (key,))
            if self.database.fts:
                remove_search(db, 'repo=?', (key,))
            db.execute('DELETE FROM repositories WHERE id=?', (key,))

    def sync(self, key=None, *, rebuild_index=False, enrich=True):
        with self.lock:
            repos = [self.repository(key)] if key else self.repositories()
            return [self._sync(repo, rebuild_index, enrich=enrich) for repo in repos]

    def _sync(self, repo, force=False, *, enrich=True):
        key = repo['id']
        force = force or repo['index_format'] != INDEX_FORMAT
        rewritten = None
        try:
            if repo['identity_error']:
                raise GitError(repo['identity_error'])
            adapter = self.adapter(repo)
            if isinstance(adapter, ManagedRepository):
                adapter.fetch()
                if adapter.rewritten_since(repo['revision']):
                    rewritten = now_iso()
                if not force and repo['revision'] == adapter.revision:
                    changed = 0
                else:
                    with adapter:
                        changed = self._index(key, adapter, force)
            else:
                with adapter:
                    changed = self._index(key, adapter, force)
            info = (adapter.revision, getattr(adapter, 'branch', None), 'synced', now_iso(), None, INDEX_FORMAT)
        except (GitError, OSError, ValueError) as exc:
            changed = 0
            rewritten = None
            info = (repo['revision'], repo['branch'], 'unavailable', repo['synced_at'], clean_message(exc), repo['index_format'])
        with self.database.open(write=True) as db:
            db.execute('UPDATE repositories SET revision=?,branch=?,status=?,synced_at=?,error=?,index_format=?,generation=generation+? WHERE id=?', (*info, int(changed>0), key))
            if rewritten:
                db.execute('UPDATE repositories SET history_rewritten_at=? WHERE id=?', (rewritten, key))
            db.execute('INSERT INTO sync_history(repo,at,status,changed,error) VALUES (?,?,?,?,?)',
                       (key, now_iso(), info[2], changed, info[4] or (REWRITTEN if rewritten else None)))
            db.execute("""DELETE FROM sync_history WHERE repo=? AND id NOT IN
                          (SELECT id FROM sync_history WHERE repo=? ORDER BY id DESC LIMIT 250)""", (key, key))
        if enrich:
            self.refresh_metadata(key)
        return self.repository(key) | {'changed': changed}

    def _index(self, repo, adapter, force):
        with self.database.open(write=True) as db:
            existing = {row['path']: dict(row) for row in db.execute('SELECT * FROM source_files WHERE repo=?', (repo,))}
            project_rows, project_issues = self._read_project(adapter)
            project = project_rows[0][1] if project_rows else {}
            project_id = project.get('id')
            scan = project.get('scan', {})
            previous_project = db.execute("SELECT payload FROM entities WHERE repo=? AND type='project'", (repo,)).fetchone()
            previous_id = json.loads(previous_project['payload'])['id'] if previous_project else None
            old_logs = json.loads(previous_project['payload']).get('scan', {}).get('run_logs', []) if previous_project else []
            force = force or previous_id != project_id or old_logs != scan.get('run_logs', [])
            seen = set()
            dirty = set()
            changed = 0
            new_repo = not existing
            for path, candidate in adapter.paths():
                if not included(path, scan):
                    continue
                if len(seen) >= MAX_SCAN:
                    raise ValueError(f'Scan limit of {MAX_SCAN:,} matching files exceeded. Narrow project scan rules.')
                seen.add(path)
                old = existing.get(path)
                try:
                    entry = adapter.entry(path, candidate)
                except (OSError, ValueError) as exc:
                    signature = 'unreadable:' + str(exc)
                    if not force and old and old['signature'] == signature:
                        continue
                    diagnostics = [Diagnostic('APM-007', path, 0, 'Cannot read file: ' + clean_message(exc))]
                    changed += self._replace(db, repo, path, signature, None, None, [], diagnostics, adapter.revision, dirty)
                    continue
                if not force and old and old['signature'] == entry.signature:
                    continue
                payload = adapter.read(entry) if entry.size is None or entry.size <= MAX_FILE else b''
                oversized = (entry.size or 0) > MAX_FILE or len(payload) > MAX_FILE
                digest = None if oversized else hashlib.sha256(payload).hexdigest()
                if not force and old and digest is not None and old['digest'] == digest:
                    db.execute('UPDATE source_files SET signature=? WHERE repo=? AND path=?', (entry.signature, repo, path))
                    continue
                title, rows, diagnostics = None, [], []
                if oversized:
                    diagnostics.append(Diagnostic('APM-007', path, 0, f'File exceeds the {MAX_FILE // 1_048_576} MiB index limit.'))
                elif path in scan.get('run_logs', []):
                    try:
                        rows, diagnostics = parse_run_log(payload.decode('utf-8-sig'), path, project_id)
                    except UnicodeDecodeError:
                        diagnostics.append(Diagnostic('APM-007', path, 0, 'Save the run log as UTF-8.'))
                elif path.lower().endswith(('.md', '.markdown')):
                    try:
                        body = payload.decode('utf-8-sig')
                        title = next((line.lstrip('# ').strip()[:200] for line in body.splitlines()[:30]
                                      if line.startswith('# ')), Path(path).stem)
                        rows, diagnostics = parse(body, path)
                    except UnicodeDecodeError:
                        diagnostics.append(Diagnostic('APM-007', path, 0, 'Save the Markdown file as UTF-8.'))
                    if path == PROJECT:
                        diagnostics.extend(project_issues)
                    rows = self._scope(rows, path, project_id, diagnostics)
                    if path == LEDGER:
                        rows = self._archive(db, repo, rows, adapter.revision, diagnostics)
                if not oversized and (line := credential_line(payload.decode('utf-8', 'replace'))):
                    diagnostics.append(Diagnostic('APM-108', path, line, 'This file appears to contain a credential value. '
                                                  'Remove it from the repository and its history, then rotate the credential.'))
                changed += self._replace(db, repo, path, entry.signature, digest, title, rows, diagnostics,
                                         adapter.revision, dirty, old['indexed_at'] if old and digest and old['digest']==digest else None)
            if PROJECT not in seen:
                # A synthetic tracked diagnostic also disappears as soon as the real file appears.
                seen.add(PROJECT)
                diagnostics = [Diagnostic('APM-101', PROJECT, 0, 'Initialize a project definition in .aiagentpm/project.md.')]
                if PROJECT not in existing or existing[PROJECT]['signature'] != 'missing':
                    changed += self._replace(db, repo, PROJECT, 'missing', None, None, [], diagnostics, adapter.revision, dirty)
            for path in existing.keys() - seen:
                dirty.update(self._old_records(db, repo, path))
                db.execute('DELETE FROM source_files WHERE repo=? AND path=?', (repo, path))
                add_report_search(db, repo, path, None, self.database.fts)
                changed += 1
            changed += self._discover_skills(db, repo, adapter, seen, project_id, dirty)
            rebuild(db, repo, None if new_repo or force else dirty, self.database.fts)
        return changed

    @staticmethod
    def _discover_skills(db, repo, adapter, seen, project_id, dirty):
        """Describe each SKILL.md from its own front matter unless .aiagentpm/skills.md registers its path.

        The derived record lives with the SKILL.md source and is recomputed when the file, its
        registration or its ID changes. Runs on every sync because registrations can change alone."""
        registered = {}
        for row in db.execute("SELECT id,payload FROM source_records WHERE repo=? AND path=? AND type='skill'", (repo, SKILLS)):
            registered.setdefault(json.loads(row['payload']).get('path'), row['id'])
        taken = set(registered.values())
        changed = 0
        for path in sorted(p for p in seen if SKILL_FILE.search(p)):
            row = db.execute('SELECT diagnostics FROM source_files WHERE repo=? AND path=?', (repo, path)).fetchone()
            if not row:
                continue
            issues = json.loads(row['diagnostics'] or '[]')
            found = db.execute("SELECT id FROM source_records WHERE repo=? AND path=? AND type='skill'", (repo, path)).fetchall()
            wanted = None
            if path not in registered and project_id:
                folder = SKILL_FILE.search(path)[1]
                wanted = folder if ID.fullmatch(folder) and folder not in taken else (
                    'skill:' + hashlib.sha256(path.encode()).hexdigest()[:12])
            current = len(found) == 1 and found[0]['id'] == wanted
            described = current
            if found and not current:
                db.execute("DELETE FROM source_records WHERE repo=? AND path=? AND type='skill'", (repo, path))
                dirty.update(('skill', item['id']) for item in found)
                changed += 1
            # A file already known to lack a description is read again only after it changes.
            known_bare = not found and any(d.get('code') == 'APM-107' for d in issues)
            if wanted and not current and not known_bare:
                record = None
                try:
                    payload = adapter.read(adapter.entry(path), limit=MAX_FILE)
                    if len(payload) <= MAX_FILE:
                        record = skill_from_file(payload.decode('utf-8-sig'), path, project_id, wanted)
                except (OSError, ValueError, UnicodeDecodeError):
                    pass
                if record:
                    ordinal = db.execute('SELECT coalesce(max(ordinal),-1)+1 FROM source_records WHERE repo=? AND path=?',
                                         (repo, path)).fetchone()[0]
                    db.execute('INSERT INTO source_records VALUES (?,?,?,?,?,?,?,?,?,?)',
                               (repo, path, 1, ordinal, 'skill', wanted, None, record_time(record), json_dump(record), None))
                    dirty.add(('skill', wanted))
                    described = True
                    changed += 1
            if described:
                # Only a described file holds its ID, so a bare file never pushes another skill to a hashed ID.
                taken.add(wanted)
            updated = [d for d in issues if d.get('code') != 'APM-107']
            if path not in registered and not described:
                updated.append(Diagnostic('APM-107', path, 0, 'This SKILL.md has no front matter description. Register it in '
                                          '.aiagentpm/skills.md with a description of when to load it.').as_dict())
            if issues != updated:
                db.execute('UPDATE source_files SET diagnostics=? WHERE repo=? AND path=?', (json_dump(updated), repo, path))
                changed += 1
        return changed

    @staticmethod
    def _read_project(adapter):
        try:
            payload = adapter.read(adapter.entry(PROJECT))
            if len(payload) > MAX_FILE:
                return [], []
            rows, _ = parse(payload.decode('utf-8-sig'), PROJECT)
        except (OSError, ValueError):
            return [], []
        projects = [(line, data) for line, data in rows if data['type'] == 'project']
        if len(projects) != 1:
            return [], [Diagnostic('APM-101', PROJECT, 0, 'Define exactly one valid project record.')]
        return projects, []

    @staticmethod
    def _scope(rows, path, project, issues):
        result = []
        for line, value in rows:
            kind = value['type']
            message = None
            if not project:
                message = 'Define a valid project in .aiagentpm/project.md before indexing records.'
            elif kind == 'project' and path != PROJECT:
                message = 'Define the project only in .aiagentpm/project.md.'
            elif kind == 'agent' and path != '.aiagentpm/agents.md':
                message = 'Declare the agent in .aiagentpm/agents.md.'
            elif kind == 'tool' and path != '.aiagentpm/tools.md':
                message = 'Declare tools and access in .aiagentpm/tools.md.'
            elif kind == 'skill' and path != SKILLS:
                message = 'Declare skills in .aiagentpm/skills.md or in the SKILL.md front matter.'
            elif (kind == 'learning') != (path == LEARNINGS):
                message = 'Use .aiagentpm/learnings.md for learning records only.'
            elif value.get('project_id', project) != project:
                message = 'Use the project_id defined by this repository.'
            if message:
                issues.append(Diagnostic('APM-104', path, line, message, value['id']))
            else:
                result.append((line, value))
        return result

    @staticmethod
    def _archive(db, repo, rows, revision, diagnostics):
        result = []
        for line, value in rows:
            if value['type'] != 'decision':
                result.append((line, value))
                continue
            payload = json_dump(value)
            db.execute('INSERT OR IGNORE INTO ledger VALUES (?,?,?,?,?,?,?,?)',
                       (repo, value['id'], value['task_id'], LEDGER, line, revision, record_time(value), payload))
            saved = db.execute('SELECT payload FROM ledger WHERE repo=? AND id=?', (repo, value['id'])).fetchone()
            if saved['payload'] != payload:
                diagnostics.append(Diagnostic('APM-201', LEDGER, line, 'An existing decision ID changed. Restore it and append a new decision.', value['id']))
            else:
                result.append((line, value))
        return result

    @staticmethod
    def _old_records(db, repo, path):
        return dirty_records(db.execute('SELECT type,id,task_id FROM source_records WHERE repo=? AND path=?', (repo, path)))

    def _replace(self, db, repo, path, signature, digest, title, rows, diagnostics, revision, dirty, indexed_at=None):
        previous = {}
        for old in db.execute("""SELECT s.type,s.id,s.task_id,s.payload,coalesce(s.observed_at,f.indexed_at) AS seen
                FROM source_records s JOIN source_files f USING(repo,path) WHERE s.repo=? AND s.path=?""", (repo,path)):
            if old['seen'] != indexed_at:
                previous[old['payload']] = old['seen']
            dirty.update(dirty_records([old]))
        db.execute('DELETE FROM source_files WHERE repo=? AND path=?', (repo, path))
        db.execute('INSERT INTO source_files VALUES (?,?,?,?,?,?,?,?)', (repo, path, signature, digest, revision,
                   indexed_at or now_iso(), title, json_dump([issue.as_dict() for issue in diagnostics])))
        data = [(repo, path, line, ordinal, value['type'], value['id'], value.get('task_id'),
                 record_time(value), json_dump(value)) for ordinal, (line, value) in enumerate(rows)]
        db.executemany('INSERT INTO source_records VALUES (?,?,?,?,?,?,?,?,?,?)',
                       (entry + (previous.get(entry[-1]),) for entry in data))
        dirty.update(dirty_records({'type': entry[4], 'id': entry[5], 'task_id': entry[6]} for entry in data))
        add_report_search(db, repo, path, title, self.database.fts)
        return 1

    def preview(self, key, path, limit=MAX_FILE):
        from .protocol import relative_path
        path = relative_path(path)
        repo = self.repository(key)
        with self.database.open() as db:
            project = db.execute("SELECT payload FROM entities WHERE repo=? AND type='project'", (key,)).fetchone()
        if not project:
            raise LookupError('Sync a valid project before opening repository files.')
        # Explicit references may point to files outside the scan patterns.
        with self.database.open() as db:
            registered = bool(db.execute('SELECT 1 FROM source_files WHERE repo=? AND path=?', (key, path)).fetchone())
            if not registered:
                registered = bool(db.execute("""SELECT 1 FROM entities e WHERE repo=? AND type in ('artifact','task','project','skill')
                    AND (json_extract(payload,'$.path')=? OR EXISTS (SELECT 1 FROM json_each(payload,'$.links')
                         WHERE json_extract(value,'$.path')=?) OR EXISTS (SELECT 1 FROM json_each(payload,'$.action_targets')
                         WHERE json_extract(value,'$.path')=?) OR EXISTS (SELECT 1 FROM json_each(payload,'$.resources')
                         WHERE json_extract(value,'$.path')=?)) LIMIT 1""", (key, path, path, path, path)).fetchone())
        if not registered:
            project_data = json.loads(project['payload'])
            registered = any(target.get('path') == path for goal in project_data.get('goals', []) if isinstance(goal, dict)
                             for target in goal.get('evidence', []))
        if path in json.loads(project['payload']).get('scan', {}).get('run_logs', []):
            raise LookupError('Dedicated run logs are available as normalized run details only.')
        if not registered:
            raise LookupError('This repository file is outside the configured scan and indexed references.')
        if any(part.startswith('.') for part in path.split('/')) and path not in CONTROL + OPTIONAL_CONTROL and not SKILL_FILE.search(path):
            raise LookupError('Hidden repository files are unavailable in previews.')
        adapter = self.adapter(repo)
        if isinstance(adapter, ManagedRepository) and repo['revision']:
            adapter.revision = repo['revision']
        with adapter:
            try:
                content = adapter.read(adapter.entry(path), limit=limit)
            except FileNotFoundError as exc:
                raise LookupError('The linked repository file could not be found.') from exc
            if len(content) > limit:
                raise ValueError('This file exceeds the local preview and download size limit.')
        return content, github_file(repo['url'], repo['revision'], path)

    def queue_action(self, repo, task, body):
        if not isinstance(body, dict):
            raise ValueError('Action details must be an object.')
        key = body.get('operation_id') or 'decision-' + uuid.uuid4().hex
        if not isinstance(key, str) or not ID.fullmatch(key):
            raise ValueError('Provide a valid stable operation_id.')
        action = body.get('action')
        if not isinstance(action, str) or action not in ACTIONS:
            raise ValueError('Choose a supported action.')
        response = body.get('response', '')
        if not isinstance(response, str) or len(response) > 20_000:
            raise ValueError('Keep the response under 20,000 characters.')
        response = response.strip()
        reject_credentials(response, json.dumps(body.get('changes'), ensure_ascii=False), body.get('result_url'))
        if action in ('approve', 'reject', 'request_changes', 'record') and not response:
            raise ValueError('Enter a response before recording this decision.')
        with self.lock:
            with self.database.open(write=True) as db:
                prior = db.execute('SELECT * FROM pending_writes WHERE id=?', (key,)).fetchone()
                if prior:
                    original = json.loads(prior['payload'])
                    if (prior['repo'], prior['task_id'], original['action'], original['response']) != (repo, task, action, response):
                        raise Conflict('This operation ID is already in use.')
                    if any(original.get(field) != body.get(field) for field in
                           ('result_url', 'human_minutes', 'follow_up_at', 'changes')):
                        raise Conflict('This operation ID is already in use.')
                    return self.operation(dict(prior))
                row = db.execute("SELECT payload,human,path,line FROM entities WHERE repo=? AND type='task' AND id=?", (repo, task)).fetchone()
                if not row:
                    raise LookupError('Task not found.')
                if row['path'] == LEDGER and row['line'] == 0:
                    raise Conflict('Sync the original review before recording an action on its follow-up.')
                if db.execute("SELECT 1 FROM ledger WHERE repo=? AND id=?", (repo, key)).fetchone():
                    raise Conflict('This operation ID already belongs to a ledger decision.')
                current = json.loads(row['payload'])
                if action == 'complete' and row['human'] and not response:
                    raise ValueError('Enter a response for this human handoff.')
                if action in ('complete', 'start', 'approve', 'reject', 'request_changes', 'publish', 'contact', 'cancel') and current['status'] in ('completed', 'cancelled'):
                    raise Conflict('This task is already closed. Reopen it before acting again.')
                if action == 'reopen' and current['status'] not in ('completed', 'cancelled'):
                    raise Conflict('Only closed tasks can be reopened.')
                decisions = [item['id'] for item in db.execute('SELECT id FROM ledger WHERE repo=? AND task_id=?', (repo, task))]
                resolved_at = now_iso()
                # Ensure a local explicit resolution sorts after already-known decisions, including clock skew.
                latest_decision = db.execute("SELECT max(at) FROM ledger WHERE repo=? AND task_id=?", (repo, task)).fetchone()[0]
                latest = max(latest_decision or '', record_time(current))
                if latest and latest >= resolved_at:
                    from datetime import datetime, timedelta
                    resolved_at = iso((datetime.fromisoformat(latest) + timedelta(microseconds=1)).isoformat())
                payload = {'type': 'decision', 'id': key, 'project_id': current['project_id'], 'task_id': task,
                           'action': action, 'response': response, 'resolved_at': resolved_at, 'resolved_by': 'human',
                           'resolution_source': 'local_ui', 'resulting_status': ACTIONS[action]}
                if action == 'request_changes':
                    follow_up = followups.proposal(task, key, response)
                    if db.execute("SELECT 1 FROM entities WHERE repo=? AND type='task' AND id=?", (repo, follow_up['id'])).fetchone():
                        follow_up = followups.proposal(task, uuid.uuid4().hex, response)
                    payload['follow_up_task'] = follow_up
                for field in ('result_url', 'human_minutes', 'follow_up_at', 'changes'):
                    if body.get(field) is not None:
                        payload[field] = body[field]
                if action == 'edit' and (not isinstance(payload.get('changes'), dict) or
                                         not payload['changes'] or payload['changes'].keys() - {'priority', 'due_at'}):
                    raise ValueError('An edit can set priority or due date.')
                from .protocol import external_url
                if payload.get('result_url') is not None:
                    external_url(payload['result_url'])
                issues = validate_record(payload)
                if issues:
                    raise ValueError(issues[0][1])
                payload['observed_decisions'] = decisions
                db.execute('INSERT INTO pending_writes VALUES (?,?,?,?,?,?,?,?)',
                           (key, repo, task, json_dump(payload), 'pending_sync', now_iso(), None, None))
                rebuild(db, repo, {('task', task), ('decision', key)}, self.database.fts)
            return self.operation_id(key)

    @staticmethod
    def operation(row):
        return {key: row[key] for key in ('id', 'repo', 'task_id', 'status', 'error', 'updated_at', 'revision')}

    def operation_id(self, key):
        with self.database.open() as db:
            row = db.execute('SELECT * FROM pending_writes WHERE id=?', (key,)).fetchone()
        if row is None:
            raise LookupError('Decision operation not found.')
        return self.operation(dict(row))

    def flush(self, key=None, *, confirm=False, repo=None):
        with self.lock:
            with self.database.open() as db:
                if key:
                    rows = db.execute("SELECT * FROM pending_writes WHERE id=? AND status!='synced'", (key,)).fetchall()
                elif repo:
                    rows = db.execute("SELECT * FROM pending_writes WHERE repo=? AND status IN ('pending_sync','saving') ORDER BY updated_at,id", (repo,)).fetchall()
                else:
                    rows = db.execute("SELECT * FROM pending_writes WHERE status IN ('pending_sync','saving') ORDER BY updated_at,id").fetchall()
            if key and not rows:
                return [self.operation_id(key)]
            return [self._flush(dict(row), confirm) for row in rows]

    def _flush(self, row, confirm):
        key = row['id']
        repo = self.repository(row['repo'])
        payload = json.loads(row['payload'])
        if not repo['write_enabled']:
            return self._write_status(key, 'pending_sync', 'Authorize write-back in repository settings, then retry.')
        exposed = self.check_destination(repo)
        if exposed:
            return self._write_status(key, 'pending_sync', exposed)
        self._write_status(key, 'saving')
        try:
            adapter = self.adapter(repo)
            if isinstance(adapter, ManagedRepository):
                adapter.fetch()
            with adapter:
                try:
                    original = adapter.read(adapter.entry(LEDGER))
                    if len(original) > MAX_FILE:
                        raise Conflict('The decision ledger is too large to append safely. Review it in the repository.')
                    text = original.decode('utf-8-sig')
                except FileNotFoundError:
                    original, text = b'', ''
                projects, _ = self._read_project(adapter)
                if not projects or projects[0][1]['id'] != payload['project_id']:
                    raise Conflict('The project changed or is unavailable. Check the project before retrying.')
                saved, issues = parse(text, LEDGER)
                if issues:
                    raise Conflict('Repair the decision ledger diagnostics before retrying.')
                existing = {data['id']: data for _, data in saved if data['type'] == 'decision'}
                published = {k: v for k, v in payload.items() if k != 'observed_decisions'}
                if any(item['id'] == key and item != published for _, item in saved):
                    raise Conflict('The ledger contains a different decision with this ID.')
                revision = adapter.revision
                if key not in existing:
                    new_ids = {event for event, data in existing.items() if data['task_id'] == row['task_id'] and
                               event not in payload.get('observed_decisions', []) and
                               record_time(data) >= record_time(published)}
                    if new_ids and not confirm:
                        raise Conflict('The repository has a newer decision for this task. Review it before applying your saved response.')
                    if new_ids:
                        from datetime import datetime, timedelta
                        observed = max(record_time(existing[event]) for event in new_ids)
                        published['resolved_at'] = iso((datetime.fromisoformat(observed) + timedelta(microseconds=1)).isoformat())
                        payload.update(published)
                        payload['observed_decisions'] = sorted(set(payload.get('observed_decisions', [])) | new_ids)
                        with self.database.open(write=True) as db:
                            db.execute('UPDATE pending_writes SET payload=? WHERE id=?', (json_dump(payload), key))
                            rebuild(db, row['repo'], {('decision', key), ('task', row['task_id'])}, self.database.fts)
                    addition = ('\n\n' + block([published])).encode('utf-8')
                    proposed = (original or b'# Human decisions\n') + addition
                    if len(proposed) > MAX_FILE:
                        raise Conflict('This decision would exceed the 2 MiB ledger limit. Preserve the ledger and review its size before retrying.')
                    parsed, issues = parse(proposed.decode('utf-8-sig'), LEDGER)
                    if issues or not any(item == published for _, item in parsed):
                        raise Conflict('The proposed ledger cannot be indexed. Check its Markdown fences.')
                    if isinstance(adapter, ManagedRepository):
                        raw_tree = adapter.command('ls-tree', adapter.revision, '--', LEDGER)
                        if raw_tree and not raw_tree.startswith((b'100644 blob ', b'100755 blob ')):
                            raise Conflict('The decision ledger must be a regular file.')
                        revision = adapter.write(LEDGER, proposed, adapter.revision)
                    else:
                        self._append_local(adapter, original, addition)
            status = self._sync(repo)
            if status['status'] != 'synced':
                raise GitError(status['error'])
            with self.database.open() as db:
                verified = db.execute("""SELECT 1 FROM ledger l JOIN source_records s
                    ON s.repo=l.repo AND s.id=l.id AND s.path=l.path AND s.payload=l.payload
                    WHERE l.repo=? AND l.id=? AND l.payload=? AND s.type='decision'""",
                    (row['repo'], key, json_dump(published))).fetchone()
            if not verified:
                raise Conflict('The saved decision was not found in the indexed ledger. Check diagnostics and retry.')
            return self._write_status(key, 'synced', revision=revision)
        except Conflict as exc:
            # Preserve the newly fetched records, if available, while keeping the proposed response.
            self._sync(repo)
            return self._write_status(key, 'conflict', clean_message(exc))
        except (OSError, GitError, ValueError) as exc:
            return self._write_status(key, 'failed', clean_message(exc))

    def set_profile(self, key, body):
        """Save local display preferences. They are never written to the repository."""
        self.repository(key)
        color, profile = clean_profile(body)
        with self.lock, self.database.open(write=True) as db:
            db.execute('UPDATE repositories SET color=?,profile=? WHERE id=?', (color, json_dump(profile), key))
        return self.repository(key)

    def set_briefs(self, key, enabled):
        with self.lock, self.database.open(write=True) as db:
            db.execute("UPDATE repositories SET auto_briefs=?,brief_error=NULL WHERE id=?", (int(enabled), key))
        return self.repository(key)

    def publish_briefs(self, key=None, *, automatic=False):
        from .publication import publish
        with self.lock:
            repos = [self.repository(key)] if key else self.repositories()
            results = []
            for repo in repos:
                if automatic and not repo['auto_briefs']:
                    continue
                result = publish(self, repo)
                if result.get('error') != repo['brief_error']:
                    with self.database.open(write=True) as db:
                        db.execute("UPDATE repositories SET brief_error=? WHERE id=?", (result.get('error'),repo['id']))
                results.append(result)
            return results

    @staticmethod
    def _append_local(adapter, original, addition, target=LEDGER, heading=b'# Human decisions\n'):
        path = safe_file(adapter.root, target)
        with path.open('a+b') as stream:
            stream.seek(0)
            if stream.read(MAX_FILE + 1) != original:
                raise Conflict('The local file changed while saving. Refresh and retry.')
            stream.write((b'' if original else heading) + addition)
            stream.flush()
            os.fsync(stream.fileno())

    def _write_status(self, key, status, error=None, revision=None):
        with self.database.open(write=True) as db:
            db.execute('UPDATE pending_writes SET status=?,updated_at=?,error=?,revision=? WHERE id=?',
                       (status, now_iso(), error, revision, key))
        return self.operation_id(key)

    def status(self):
        """Keep the idle poll small. A successful check alone does not change content."""
        with self.database.open() as db:
            repos = [dict(r) for r in db.execute("""SELECT r.id,r.status,r.synced_at,r.generation,
                r.revision,r.auto_briefs,r.write_enabled,r.brief_error,r.reviewed_at,m.attempted_at
                FROM repositories r LEFT JOIN repository_metadata m ON m.repo=r.id ORDER BY r.id""")]
            interval = db.execute("SELECT value FROM settings WHERE key='sync_interval'").fetchone()
            writes = db.execute("SELECT max(updated_at) FROM pending_writes").fetchone()[0]
        return {'repositories':repos, 'interval':json.loads(interval[0]) if interval else 300, 'writes':writes}

    def diagnostics(self):
        outputs = []
        with self.database.open() as db:
            for row in db.execute("""SELECT repo,diagnostics AS issues FROM source_files WHERE diagnostics!='[]'
                                     UNION ALL SELECT repo,issues FROM derivation_issues LIMIT 1000"""):
                outputs.extend(dict(issue, repo=row['repo']) for issue in json.loads(row['issues']))
            pending = [self.operation(dict(row)) for row in db.execute("SELECT * FROM pending_writes WHERE status!='synced' ORDER BY updated_at DESC")]
            history = [dict(row) for row in db.execute('SELECT * FROM sync_history ORDER BY id DESC LIMIT 30')]
            projects = db.execute("SELECT repo,id,path,line FROM entities WHERE type='project'").fetchall()
            artifacts = db.execute("""SELECT repo,id,path,line,json_extract(payload,'$.path') AS target
                FROM entities WHERE type='artifact' AND json_type(payload,'$.path')='text' AND NOT EXISTS(
                SELECT 1 FROM source_files f WHERE f.repo=entities.repo AND f.path=json_extract(entities.payload,'$.path'))
                LIMIT 2000""").fetchall()
        known_projects = {}
        for project in projects:
            if project['id'] in known_projects:
                outputs.append(Diagnostic('APM-203', project['path'], project['line'],
                    'Project ID also registered in ' + known_projects[project['id']] + '. Verify the workspace connections.',
                    project['id']).as_dict() | {'repo': project['repo']})
            known_projects[project['id']] = project['repo']
        repos = self.repositories()
        recent = iso((datetime.now(UTC) - timedelta(days=REWRITE_NOTICE_DAYS)).isoformat())
        for repo in repos:
            message = repo['identity_error'] or (REWRITTEN if (repo['history_rewritten_at'] or '') >= recent else None)
            if message:
                outputs.append(Diagnostic('APM-205', PROJECT, 0, message).as_dict() | {'repo': repo['id']})
        by_key = {row['id']: row for row in repos}
        paths = {}
        for artifact in artifacts:
            repo = by_key[artifact['repo']]
            if repo['status'] != 'synced':
                continue
            adapter = paths.setdefault(repo['id'], self.adapter(repo))
            adapter.revision = repo['revision']
            try:
                adapter.entry(artifact['target'])
            except (FileNotFoundError, ValueError):
                outputs.append(Diagnostic('APM-106', artifact['path'], artifact['line'],
                    'Artifact file is missing or unsafe: ' + artifact['target'], artifact['id']).as_dict() | {'repo': repo['id']})
            except (OSError, GitError):
                continue
        return {'storage': self.database.storage(), 'issues': outputs, 'pending': pending, 'repositories': repos, 'history': history,
                'periodic_seconds': self.database.setting('sync_interval', 300), 'fts': self.database.fts,
                'connectors': self.database.setting('connectors', {})}
