"""SQLite migrations, source provenance, incremental derivation and indexed reads."""

import json
import os
import sqlite3
from collections import defaultdict
from contextlib import contextmanager
from pathlib import Path

from .profiles import next_color
from . import followups
from .protocol import ACTIONS, TASK_FIELDS, iso, json_dump, now_iso, record_time

V1 = """
CREATE TABLE repositories (
    id TEXT PRIMARY KEY, kind TEXT NOT NULL, path TEXT NOT NULL, url TEXT, branch TEXT,
    write_enabled INTEGER NOT NULL DEFAULT 0, revision TEXT, synced_at TEXT,
    status TEXT NOT NULL DEFAULT 'new', error TEXT
);
CREATE TABLE settings (key TEXT PRIMARY KEY, value TEXT NOT NULL);
CREATE TABLE sync_history (
    id INTEGER PRIMARY KEY, repo TEXT NOT NULL REFERENCES repositories(id) ON DELETE CASCADE,
    at TEXT NOT NULL, status TEXT NOT NULL, changed INTEGER NOT NULL, error TEXT
);
CREATE TABLE source_files (
    repo TEXT NOT NULL REFERENCES repositories(id) ON DELETE CASCADE, path TEXT NOT NULL,
    signature TEXT NOT NULL, digest TEXT, revision TEXT, indexed_at TEXT NOT NULL,
    title TEXT, diagnostics TEXT NOT NULL, PRIMARY KEY (repo, path)
);
CREATE TABLE source_records (
    repo TEXT NOT NULL, path TEXT NOT NULL, line INTEGER NOT NULL, ordinal INTEGER NOT NULL,
    type TEXT NOT NULL, id TEXT NOT NULL, task_id TEXT, at TEXT NOT NULL, payload TEXT NOT NULL,
    PRIMARY KEY (repo, path, ordinal),
    FOREIGN KEY (repo, path) REFERENCES source_files(repo, path) ON DELETE CASCADE
);
CREATE INDEX source_identity ON source_records(repo, type, id);
CREATE INDEX source_task ON source_records(repo, task_id);
CREATE TABLE ledger (
    repo TEXT NOT NULL REFERENCES repositories(id) ON DELETE CASCADE,
    id TEXT NOT NULL, task_id TEXT NOT NULL, path TEXT NOT NULL, line INTEGER NOT NULL,
    revision TEXT, at TEXT NOT NULL, payload TEXT NOT NULL, PRIMARY KEY (repo, id)
);
CREATE INDEX ledger_task ON ledger(repo, task_id);
CREATE TABLE pending_writes (
    id TEXT PRIMARY KEY, repo TEXT NOT NULL REFERENCES repositories(id),
    task_id TEXT NOT NULL, payload TEXT NOT NULL, status TEXT NOT NULL,
    updated_at TEXT NOT NULL, error TEXT, revision TEXT
);
CREATE INDEX pending_task ON pending_writes(repo, task_id, updated_at);
"""
V2 = """
CREATE TABLE entities (
    repo TEXT NOT NULL REFERENCES repositories(id) ON DELETE CASCADE,
    type TEXT NOT NULL, id TEXT NOT NULL, project TEXT, name TEXT NOT NULL,
    status TEXT, priority TEXT, kind TEXT, agent TEXT, model TEXT, event_type TEXT,
    created TEXT, due TEXT, handoff TEXT, at TEXT NOT NULL, human INTEGER NOT NULL,
    path TEXT NOT NULL, line INTEGER NOT NULL, revision TEXT, payload TEXT NOT NULL,
    PRIMARY KEY (repo, type, id)
);
CREATE INDEX entity_status ON entities(type, status, priority, due, repo, id);
CREATE INDEX entity_project ON entities(repo, type, project, at);
CREATE INDEX entity_kind ON entities(type, kind, created);
CREATE INDEX entity_agent ON entities(type, agent, repo, at);
CREATE INDEX entity_at ON entities(type, at);
CREATE INDEX entity_model ON entities(type, model);
CREATE INDEX entity_event_type ON entities(type, event_type);
CREATE INDEX entity_due ON entities(type, due);
CREATE INDEX entity_handoff ON entities(type, handoff);
CREATE INDEX entity_created ON entities(type, created);
CREATE TABLE derivation_issues (
    repo TEXT NOT NULL REFERENCES repositories(id) ON DELETE CASCADE, type TEXT NOT NULL,
    id TEXT NOT NULL, issues TEXT NOT NULL, PRIMARY KEY (repo, type, id)
);
"""


def restrict(path, mode):
    """Limit an existing file or folder you own to your account on macOS and Linux. Windows relies on profile ACLs."""
    if os.name == 'nt' or path.is_symlink():
        return
    try:
        status = path.stat(follow_symlinks=False)
        if status.st_uid == os.getuid() and status.st_mode & 0o777 & ~mode:
            path.chmod(mode)
    except FileNotFoundError:
        pass


class Database:
    def __init__(self, path):
        self.path = Path(path)
        self.path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        restrict(self.path.parent, 0o700)
        with self.open() as db:
            db.execute('PRAGMA journal_mode=WAL')
            db.execute('BEGIN IMMEDIATE')
            version = db.execute('PRAGMA user_version').fetchone()[0]
            if version > 14:
                raise ValueError(f'Database schema {version} requires a newer aiagent.pm.')
            for target, migration in ((1, V1), (2, V2)):
                if version < target:
                    for statement in migration.strip().split(';'):
                        if statement.strip():
                            db.execute(statement)
                    db.execute(f'PRAGMA user_version={target}')
            had_fts = bool(db.execute("SELECT 1 FROM sqlite_master WHERE name='search_index'").fetchone())
            try:
                db.execute('CREATE VIRTUAL TABLE IF NOT EXISTS search_index USING fts5(repo UNINDEXED, type UNINDEXED, id UNINDEXED, body)')
                self.fts = True
            except sqlite3.OperationalError as exc:
                if 'no such module' not in str(exc):
                    raise
                self.fts = False
            db.execute('CREATE TABLE IF NOT EXISTS search_keys (rowid INTEGER PRIMARY KEY, repo TEXT, type TEXT, id TEXT, UNIQUE(repo,type,id))')
            if version < 3:
                db.execute('PRAGMA user_version=3')
                if self.fts:
                    db.execute('DELETE FROM search_index')
            if version < 3 or self.fts and not had_fts:
                for row in db.execute('SELECT id FROM repositories').fetchall():
                    rebuild(db, row['id'], None, self.fts)
                if self.fts:
                    for row in db.execute('SELECT repo,path,title FROM source_files WHERE title IS NOT NULL').fetchall():
                        add_report_search(db, row['repo'], row['path'], row['title'], self.fts)
            if version < 4:
                db.execute("""CREATE TABLE connector_events (
                    repo TEXT NOT NULL REFERENCES repositories(id) ON DELETE CASCADE,
                    id TEXT NOT NULL, connector TEXT NOT NULL, at TEXT NOT NULL, payload TEXT NOT NULL,
                    PRIMARY KEY (repo,id))""")
                db.execute('CREATE INDEX connector_event_time ON connector_events(repo,at)')
                db.execute('PRAGMA user_version=4')
            if version < 5:
                db.execute("""CREATE TABLE repository_metadata (
                    repo TEXT PRIMARY KEY REFERENCES repositories(id) ON DELETE CASCADE,
                    description TEXT, fetched_at TEXT, attempted_at TEXT NOT NULL, error TEXT)""")
                db.execute('PRAGMA user_version=5')
            if version < 6:
                db.execute('ALTER TABLE repositories ADD COLUMN index_format INTEGER NOT NULL DEFAULT 0')
                db.execute('PRAGMA user_version=6')
            if version < 7:
                db.execute("ALTER TABLE repositories ADD COLUMN auto_briefs INTEGER NOT NULL DEFAULT 0")
                db.execute("ALTER TABLE repositories ADD COLUMN brief_error TEXT")
                db.execute("""CREATE TABLE brief_files (
                    repo TEXT REFERENCES repositories(id) ON DELETE CASCADE,
                    path TEXT, digest TEXT NOT NULL, PRIMARY KEY(repo,path))""")
                db.execute("""CREATE TABLE personal (
                    repo TEXT REFERENCES repositories(id) ON DELETE CASCADE,
                    type TEXT, id TEXT, pinned INTEGER DEFAULT 0, seen_at TEXT, remind_at TEXT,
                    PRIMARY KEY(repo,type,id))""")
                db.execute("CREATE INDEX source_indexed ON source_files(indexed_at DESC)")
                db.execute('PRAGMA user_version=7')
            if version < 8:
                db.execute("ALTER TABLE repositories ADD COLUMN generation INTEGER NOT NULL DEFAULT 0")
                db.execute("ALTER TABLE repositories ADD COLUMN reviewed_at TEXT NOT NULL DEFAULT ''")
                db.execute("""UPDATE repositories SET reviewed_at=COALESCE(
                    (SELECT json_extract(value,'$') FROM settings WHERE key='reviewed'),'')""")
                # NULL inherits the file time. Store an override only for unchanged
                # records that survived a later edit to the same file.
                db.execute('ALTER TABLE source_records ADD COLUMN observed_at TEXT')
                # Sparse indexes omit rows with no relevant value. SQLite reuses
                # released pages on future writes without requiring a VACUUM.
                for table, index, columns, field in (
                    ('source_records','source_task','repo,task_id','task_id'),
                    ('entities','entity_status','type,status,priority,due,repo,id','status'),
                    ('entities','entity_kind','type,kind,created','kind'),
                    ('entities','entity_agent','type,agent,repo,at','agent'),
                    ('entities','entity_model','type,model','model'),
                    ('entities','entity_event_type','type,event_type','event_type'),
                    ('entities','entity_due','type,due','due'),
                    ('entities','entity_handoff','type,handoff','handoff'),
                    ('entities','entity_created','type,created','created'),
                ):
                    db.execute(f'DROP INDEX IF EXISTS {index}')
                    db.execute(f'CREATE INDEX {index} ON {table}({columns}) WHERE {field} IS NOT NULL')
                db.execute('PRAGMA user_version=8')
            if version < 9:
                db.execute("""CREATE TABLE improvements (
                    id TEXT PRIMARY KEY, repo TEXT REFERENCES repositories(id) ON DELETE CASCADE,
                    area TEXT NOT NULL, title TEXT NOT NULL, evidence TEXT NOT NULL,
                    plan TEXT NOT NULL, result TEXT, updated_at TEXT NOT NULL)""")
                db.execute('PRAGMA user_version=9')
            if version < 10:
                db.execute('ALTER TABLE repository_metadata ADD COLUMN visibility TEXT')
                # Look up visibility on the next sync instead of waiting for the hourly refresh.
                db.execute("UPDATE repository_metadata SET attempted_at=''")
                db.execute('ALTER TABLE repositories ADD COLUMN public_writes INTEGER NOT NULL DEFAULT 0')
                db.execute('PRAGMA user_version=10')
            if version < 11:
                db.execute("ALTER TABLE improvements ADD COLUMN details TEXT NOT NULL DEFAULT '{}'")
                db.execute("""UPDATE improvements SET details=json_object(
                    'learning_id','learning-' || lower(hex(randomblob(16))),
                    'project_id',(SELECT id FROM entities WHERE type='project' AND repo=improvements.repo))
                    WHERE repo IS NOT NULL""")
                db.execute('PRAGMA user_version=11')
            if version < 12:
                # Pin the GitHub repository behind each URL and remember force pushes the index observed.
                db.execute('ALTER TABLE repositories ADD COLUMN github_id INTEGER')
                db.execute('ALTER TABLE repositories ADD COLUMN identity_error TEXT')
                db.execute('ALTER TABLE repositories ADD COLUMN history_rewritten_at TEXT')
                db.execute('PRAGMA user_version=12')
            if version < 13:
                # Local display preferences. Existing connections take palette colors in the order they were added.
                db.execute('ALTER TABLE repositories ADD COLUMN color TEXT')
                db.execute("ALTER TABLE repositories ADD COLUMN profile TEXT NOT NULL DEFAULT '{}'")
                for row in db.execute('SELECT id FROM repositories ORDER BY rowid').fetchall():
                    db.execute('UPDATE repositories SET color=? WHERE id=?', (next_color(db), row['id']))
                db.execute('PRAGMA user_version=13')
            if version < 14:
                db.execute("""CREATE TABLE github_activity (
                    repo TEXT PRIMARY KEY REFERENCES repositories(id) ON DELETE CASCADE,
                    payload TEXT NOT NULL, attempted_at TEXT NOT NULL, error TEXT)""")
                db.execute('PRAGMA user_version=14')
        for suffix in ('', '-wal', '-shm'):
            restrict(self.path.with_name(self.path.name + suffix), 0o600)

    @contextmanager
    def open(self, write=False):
        db = sqlite3.connect(self.path, timeout=15)
        db.row_factory = sqlite3.Row
        try:
            db.execute('PRAGMA foreign_keys=ON')
            if write:
                db.execute('BEGIN IMMEDIATE')
            with db:
                yield db
        finally:
            db.close()

    def storage(self):
        """Measure just our database files. Never traverse connected checkouts."""
        def size(path):
            try:
                return path.stat().st_size
            except FileNotFoundError:
                return 0

        auxiliary = sum(size(Path(str(self.path) + suffix)) for suffix in ('-wal','-shm'))
        with self.open() as db:
            page = db.execute('PRAGMA page_size').fetchone()[0]
            reusable = db.execute('PRAGMA freelist_count').fetchone()[0] * page
        return {'file':size(self.path), 'auxiliary':auxiliary, 'reusable':reusable}

    def setting(self, key, default):
        with self.open() as db:
            row = db.execute('SELECT value FROM settings WHERE key=?', (key,)).fetchone()
        return json.loads(row['value']) if row else default

    def set_setting(self, key, value):
        with self.open(write=True) as db:
            db.execute('INSERT OR REPLACE INTO settings VALUES (?,?)', (key, json_dump(value)))


def entity(row):
    result = json.loads(row['payload'])
    result.update(repo=row['repo'], source={'path': row['path'], 'line': row['line'], 'revision': row['revision']})
    if row['at']:
        result['indexed_time'] = row['at']
    if row['type'] == 'task':
        result['human_action'] = bool(row['human'])
        # Only local proposals use line zero in the decision ledger.
        result['pending_follow_up'] = row['path'] == '.aiagentpm/decisions.md' and row['line'] == 0
    return result


def unpack(row):
    return dict(row) | {'data': json.loads(row['payload'])}


def conflict(row, message):
    return {'code': 'APM-201', 'path': row['path'], 'line': row['line'],
            'record_id': row['id'], 'message': message}


def preferred(rows, kind):
    if kind == 'task':
        curated = '.aiagentpm/tasks.md'
    elif kind in ('project', 'agent'):
        curated = '.aiagentpm/' + ('agents' if kind == 'agent' else 'project') + '.md'
    else:
        curated = '.aiagentpm/decisions.md' if kind == 'decision' else None
    return max(rows, key=lambda row: (row['path'] == curated, row['at'], row['path'], row['line'], row['payload']))


def task_state(base, events):
    result = dict(base['data'])
    result['kind'] = result.get('kind') or 'task'
    result['priority'] = result.get('priority') or 'P2'
    # A handoff can recur in old reports. Only an explicit reopening decision clears a terminal status.
    for row in sorted(events, key=lambda event: (event['at'], event['data']['type'] == 'decision', event['id'])):
        data = row['data']
        if data['type'] == 'task_update':
            changes = data.get('changes', {k: v for k, v in data.items() if k in TASK_FIELDS}).copy()
            if result['status'] in ('completed', 'cancelled') and changes.get('status') not in ('completed', 'cancelled'):
                changes.pop('status', None)
        else:
            action = data['action']
            changes = data.get('changes', {}).copy() if action == 'edit' else {}
            changes.pop('status', None)
            status = ACTIONS[action]
            if status and (action == 'reopen' or result['status'] not in ('completed', 'cancelled') or
                           status in ('completed', 'cancelled')):
                changes['status'] = status
        result.update(changes)
        result['updated_at'] = max(row['at'], iso(result['updated_at']) if result.get('updated_at') else '')
        if changes.get('status') == 'completed':
            result['completed_at'] = row['at']
        elif changes.get('status') in ('todo', 'cancelled'):
            result.pop('completed_at', None)
    return result


def normalize(repo, row, data):
    kind = data['type']
    agent = next((data.get(k) for k in ('assigned_to', 'requested_by', 'agent_id', 'created_by')
                  if data.get(k)), None)
    if not isinstance(agent, str):
        agent = None
    name = next((data[k] for k in ('title', 'name') if isinstance(data.get(k), str) and data[k]), data['id'])
    created = data.get('created_at') or data.get('started_at') or data.get('timestamp')
    status = data.get('status')
    human = kind == 'task' and human_action(data)
    def text(value):
        return value if isinstance(value, str) else None
    return (repo, kind, data['id'], data.get('project_id'), name, text(status), text(data.get('priority')),
            text(data.get('kind')), agent, text(data.get('model')), text(data.get('event_type')),
            iso(created) if created else None, iso(data['due_at']) if data.get('due_at') else None,
            iso(data['handoff_at']) if data.get('handoff_at') else None, record_time(data), int(human),
            row['path'], row['line'], row['revision'], json_dump(data))


def rebuild(db, repo, dirty, fts):
    """Materialize only affected identities. None rebuilds a repository from all sources."""
    if dirty is not None and not dirty:
        return
    if dirty is not None:
        dirty = followups.widen(db, repo, dirty)
    db.execute('CREATE TEMP TABLE IF NOT EXISTS dirty(type TEXT,id TEXT,PRIMARY KEY(type,id)) WITHOUT ROWID')
    db.execute('DELETE FROM dirty')
    if dirty is not None:
        db.executemany('INSERT OR IGNORE INTO dirty VALUES (?,?)', sorted(dirty))
    source_where = '' if dirty is None else (
        " AND ((s.type,s.id) IN (SELECT type,id FROM dirty) OR s.task_id IN (SELECT id FROM dirty WHERE type='task'))")
    candidates = defaultdict(list)
    for row in db.execute('SELECT s.*,f.revision FROM source_records s JOIN source_files f USING(repo,path) WHERE s.repo=?' + source_where, (repo,)):
        candidates[(row['type'], row['id'])].append(unpack(row))
    ledger_where = '' if dirty is None else (
        " AND (id IN (SELECT id FROM dirty WHERE type='decision') OR task_id IN (SELECT id FROM dirty WHERE type='task'))")
    for row in db.execute("SELECT *, 'decision' AS type FROM ledger WHERE repo=?" + ledger_where, (repo,)):
        candidates[('decision', row['id'])].append(unpack(row))
    for row in db.execute("""SELECT id,task_id,payload,revision, '.aiagentpm/decisions.md' AS path,
                             0 AS line FROM pending_writes WHERE repo=? AND status!='synced'""" + ledger_where, (repo,)):
        if candidates.get(('decision', row['id'])):
            continue
        data = json.loads(row['payload'])
        candidates[('decision', row['id'])].append(dict(row) | {'data': data, 'at': record_time(data)})

    chosen = {}
    events = defaultdict(list)
    issues = defaultdict(list)
    for (kind, key), rows in candidates.items():
        # Decisions in reports remain discoverable through diagnostics but cannot resolve work.
        eligible = [row for row in rows if row['path'] == '.aiagentpm/decisions.md'] if kind == 'decision' else rows
        if not eligible:
            issues[(kind, key)].append(conflict(rows[0], 'Move human decisions into .aiagentpm/decisions.md.'))
            continue
        saved = preferred(eligible, kind)
        chosen[(kind, key)] = saved
        if len({row['payload'] for row in eligible}) > 1 and kind != 'task':
            issues[(kind, key)].append(conflict(saved, 'Different records share this ID. Give distinct records unique IDs.'))
        if kind in ('decision', 'task_update'):
            events[saved['data']['task_id']].append(saved)

    followups.derive(chosen, events, task_state)
    selection = '' if dirty is None else ' AND (type,id) IN (SELECT type,id FROM dirty)'
    db.execute('DELETE FROM entities WHERE repo=?' + selection, (repo,))
    db.execute('DELETE FROM derivation_issues WHERE repo=?' + selection, (repo,))
    if fts:
        remove_search(db, "repo=? AND type!='report'" + selection, (repo,))
    normalized, indexed = [], []
    for (kind, key), row in chosen.items():
        if dirty is not None and (kind, key) not in dirty:
            continue
        data = row['data']
        if kind == 'task':
            matches = [event for event in events[key] if event['data'].get('project_id') == data['project_id']]
            if len(matches) != len(events[key]):
                issues[(kind, key)].append(conflict(row, 'A task update or decision refers to a different project.'))
            seen = {}
            for event in matches:
                if event['data']['type'] == 'task_update':
                    for field, value in event['data'].get('changes', {k: v for k, v in event['data'].items() if k in TASK_FIELDS}).items():
                        slot = (event['at'], field)
                        if slot in seen and seen[slot] != value:
                            issues[(kind, key)].append(conflict(event, f'Conflicting simultaneous updates to {field}.'))
                        seen[slot] = value
            data = task_state(row, matches)
        normalized.append(normalize(repo, row, data))
        if fts and kind in ('task', 'agent', 'artifact', 'project'):
            indexed.append((repo, kind, key, ' '.join(str(part) for part in (
                data.get('name', data.get('title', '')), data.get('description', ''), row['path'], key))))
    db.executemany('INSERT INTO entities VALUES (' + ','.join(['?'] * 20) + ')', normalized)
    if fts:
        insert_search(db, indexed)
    db.executemany('INSERT INTO derivation_issues VALUES (?,?,?,?)',
                   ((repo, kind, key, json_dump(messages)) for (kind, key), messages in issues.items()
                    if dirty is None or (kind, key) in dirty))


def dirty_records(rows):
    result = set()
    for row in rows:
        result.add((row['type'], row['id']))
        if row['task_id']:
            result.add(('task', row['task_id']))
    return result


def add_report_search(db, repo, path, title, fts):
    if fts:
        remove_search(db, "repo=? AND type='report' AND id=?", (repo, path))
        if title is not None:
            insert_search(db, [(repo, 'report', path, title + ' ' + path)])


def remove_search(db, where, params):
    db.execute('DELETE FROM search_index WHERE rowid IN (SELECT rowid FROM search_keys WHERE ' + where + ')', params)
    db.execute('DELETE FROM search_keys WHERE ' + where, params)


def insert_search(db, rows):
    values = []
    for repo, kind, key, body in rows:
        cursor = db.execute('INSERT INTO search_keys(repo,type,id) VALUES (?,?,?)', (repo, kind, key))
        values.append((cursor.lastrowid, repo, kind, key, body))
    db.executemany('INSERT INTO search_index(rowid,repo,type,id,body) VALUES (?,?,?,?,?)', values)


def confirmed_tasks(db, repo, dirty):
    """Rebuild affected task chains without local proposals, including tasks defined only in the ledger."""
    keys = [key for kind, key in followups.widen(db, repo, dirty) if kind == 'task']
    params = (repo, json_dump(keys))
    sources, events = defaultdict(list), defaultdict(list)
    for row in db.execute("""SELECT * FROM source_records WHERE repo=? AND type='task'
                             AND id IN (SELECT value FROM json_each(?))""", params):
        sources['task', row['id']].append(unpack(row))
    chosen = {key: preferred(rows, 'task') for key, rows in sources.items()}
    for row in db.execute("""SELECT * FROM entities WHERE repo=? AND type IN ('decision','task_update')
            AND json_extract(payload,'$.task_id') IN (SELECT value FROM json_each(?))
            AND (type='task_update' OR EXISTS (SELECT 1 FROM ledger l WHERE l.repo=entities.repo AND l.id=entities.id))""", params):
        event = unpack(row)
        events[event['data']['task_id']].append(event)
    followups.derive(chosen, events, task_state)
    for key in keys:
        base = chosen.get(('task', key))
        if base is None:
            yield (repo, key), None
            continue
        matches = [event for event in events[key] if event['data']['project_id'] == base['data']['project_id']]
        yield (repo, key), task_state(base, matches)


def confirmed_rows(db, rows, repo=None):
    """Remove the dashboard's optimistic overlay for reporting and publishing."""
    pending, dirty = set(), defaultdict(set)
    for op in db.execute("""SELECT p.repo,p.task_id,p.id FROM pending_writes p
            WHERE p.status!='synced' AND (? IS NULL OR p.repo=?)
            AND NOT EXISTS (SELECT 1 FROM ledger l WHERE l.repo=p.repo AND l.id=p.id)""", (repo, repo)):
        pending.add((op['repo'], op['id']))
        dirty[op['repo']].add(('task', op['task_id']))
    confirmed = {}
    for name, keys in dirty.items():
        confirmed.update(confirmed_tasks(db, name, keys))
    for row in rows:
        key = row['repo'], row['id']
        if row['type'] == 'decision' and key in pending:
            continue
        if row['type'] != 'task' or key not in confirmed:
            yield row
            continue
        task = confirmed[key]
        if task is None:
            continue
        agent = task.get('assigned_to') or task.get('requested_by')
        yield dict(row) | {'payload': json_dump(task), 'status': task['status'], 'agent': agent,
                           'human': int(human_action(task)), 'at': record_time(task)}


def human_action(data):
    status = data.get('status')
    return (status == 'needs_human' or data.get('owner_type') == 'human' and
            bool(data.get('action_type'))) and status not in ('completed', 'cancelled')
