"""Publish owned briefs or explicitly reviewed project findings."""

import json
from hashlib import sha256

from .briefs import COMMIT, MARK, render
from .protocol import LEARNINGS, MAX_FILE, block, credential_line, json_dump, parse, reject_credentials, safe_file
from .repositories import Conflict, GitError, ManagedRepository, clean_message


def publish_learning(service, body):
    """Append only the reviewed fields. Private plans and notes never go into the record."""
    with service.lock:
        with service.database.open() as db:
            row = db.execute('SELECT * FROM improvements WHERE id=? AND repo=? AND result IS NOT NULL',
                             (body.get('id'), body.get('repo'))).fetchone()
        if not row:
            raise LookupError('Select a completed experiment in this project.')
        details = json.loads(row['details'])
        repo = service.repository(row['repo'])
        if not repo['write_enabled'] or repo['status'] != 'synced':
            raise Conflict('Enable write-back and sync the repository before publishing.')
        if not details.get('project_id') or body.get('project_id') != details['project_id']:
            raise Conflict('Review the destination project before sharing.')
        destination = 'local' if repo['kind'] == 'local' else repo['branch']
        if not destination or body.get('destination') != destination:
            raise Conflict('The destination changed. Refresh and review the project.')
        record = dict(type='learning', id=details['learning_id'], project_id=details['project_id'],
                      created_at=row['updated_at'])
        for field in ('title', 'finding', 'evidence', 'scope'):
            value = body.get(field)
            if not isinstance(value, str) or not value.strip() or len(value) > (300 if field == 'title' else 2000):
                raise ValueError(f'Check the {field} before publishing.')
            record[field] = value.strip()
        reject_credentials(*(record[field] for field in ('title', 'finding', 'evidence', 'scope')))
        adapter = service.adapter(repo)
        managed = isinstance(adapter, ManagedRepository)
        if managed:
            adapter.fetch()
        with adapter:
            projects, _ = service._read_project(adapter)
            if not projects or projects[0][1]['id'] != record['project_id']:
                raise Conflict('The project changed. Check the connection before publishing.')
            try:
                original = adapter.read(adapter.entry(LEARNINGS))
            except FileNotFoundError:
                original = b''
            heading = b'# Project learnings\n'
            addition = ('\n\n' + block([record])).encode('utf-8')
            proposed = (original or heading) + addition
            if len(proposed) > MAX_FILE:
                raise Conflict('The learnings file would exceed 2 MiB.')
            rows, issues = parse(proposed.decode('utf-8-sig'), LEARNINGS)
            scoped = service._scope(rows, LEARNINGS, record['project_id'], issues)
            matches = [item for _, item in scoped if item['id'] == record['id']]
            if issues or not matches or any(item != record for item in matches):
                raise Conflict('Check the learnings file for invalid records or a conflicting finding.')
            if len(matches) == 1:
                if managed:
                    tree = adapter.command('ls-tree', adapter.revision, '--', LEARNINGS)
                    if tree and not tree.startswith((b'100644 blob ', b'100755 blob ')):
                        raise Conflict('The learnings file must be a regular file.')
                    exposed = service.check_destination(repo)
                    if exposed:
                        raise Conflict(exposed)
                    adapter.write_files({LEARNINGS: proposed}, adapter.revision, 'Record aiagent.pm project learning')
                else:
                    service._append_local(adapter, original, addition, LEARNINGS, heading)
        synced = service._sync(repo, enrich=False)
        with service.database.open() as db:
            verified = db.execute("""SELECT 1 FROM entities WHERE repo=? AND type='learning'
                AND id=? AND path=? AND payload=?""", (row['repo'], record['id'], LEARNINGS, json_dump(record))).fetchone()
        if synced['status'] != 'synced' or not verified:
            raise Conflict('Could not verify the learning. Sync and check the repository before retrying.')
        if repo['auto_briefs']:
            service.publish_briefs(row['repo'], automatic=True)
        return {'id': record['id'], 'local': not managed}


def written_here(adapter, path, content):
    """Recognize a brief from an earlier version or another computer. Any later edit changes its last commit."""
    head = content[:2000].decode('utf-8', 'replace').splitlines()[:5]
    return (any(line.startswith(MARK) for line in head) and
            adapter.command('log', '-1', '--format=%s', adapter.revision, '--', path).decode('utf-8', 'replace').strip() == COMMIT)


def publish(service, repo):
    key = repo['id']
    result = {'repo': key, 'changed': 0}
    if repo['status'] != 'synced' or not repo['write_enabled']:
        return result | {'status': 'skipped'}
    with service.database.open() as db:
        db.execute('BEGIN')
        files = {path: text.encode('utf-8') for path, text in render(db, key).items()}
        owned = dict(db.execute("SELECT path,digest FROM brief_files WHERE repo=?", (key,)))
        invalid = db.execute("""SELECT 1 FROM source_files WHERE repo=? AND path='.aiagentpm/agents.md'
                                AND diagnostics='[]'""", (key,)).fetchone() is None
    if not files:
        return result | {'status': 'skipped'}
    try:
        if invalid:
            raise Conflict('Repair the agent registry before updating briefs.')
        if len({name.casefold() for name in files}) != len(files):
            raise Conflict('Two agents would share a brief filename. Review agent IDs.')
        leaking = sorted(path for path, content in files.items() if credential_line(content.decode('utf-8')))
        if leaking:
            raise Conflict('A brief would copy a value that looks like a credential. Remove it from the source records '
                           'and rotate it: ' + leaking[0])
        adapter = service.adapter(repo)
        managed = isinstance(adapter, ManagedRepository)
        if managed:
            adapter.revision = repo['revision']
        changes = {}
        with adapter:
            for path in sorted(files.keys() | owned.keys()):
                try:
                    current = adapter.read(adapter.entry(path))
                except FileNotFoundError:
                    current = None
                wanted = files.get(path)
                if wanted is not None and len(wanted) > MAX_FILE:
                    raise Conflict('Generated brief exceeds the file limit.')
                if managed and current is None and adapter.command('ls-tree', adapter.revision, '--', path):
                    raise Conflict('Brief path is not a regular file: ' + path)
                if current is not None and sha256(current).hexdigest() != owned.get(path):
                    if current == wanted and path not in owned:
                        continue
                    if not (managed and written_here(adapter, path, current)):
                        raise Conflict('Preserved an unrecognized or edited brief. Move or delete it to resume publishing: ' + path)
                if current != wanted:
                    changes[path] = wanted
            if changes and managed:
                exposed = service.check_destination(repo)
                if exposed:
                    raise Conflict(exposed)
                adapter.write_files(changes, repo['revision'], COMMIT)
            elif changes:
                for path, content in changes.items():
                    target = safe_file(adapter.root, path)
                    if path in owned and target.exists():
                        if sha256(adapter.read(adapter.entry(path))).hexdigest() != owned[path]:
                            raise Conflict('Brief changed while publishing: ' + path)
                        if content is None:
                            target.unlink()
                        else:
                            target.write_bytes(content)
                    elif content is not None:
                        target.parent.mkdir(parents=True, exist_ok=True)
                        with target.open('xb') as stream:
                            stream.write(content)
        if changes:
            with service.database.open(write=True) as db:
                for path, content in changes.items():
                    if content is None:
                        db.execute('DELETE FROM brief_files WHERE repo=? AND path=?', (key,path))
                    else:
                        db.execute('INSERT OR REPLACE INTO brief_files VALUES (?,?,?)',
                                   (key,path,sha256(content).hexdigest()))
            if managed:
                service._sync(repo)
        return result | {'status': 'published' if changes else 'unchanged', 'changed': len(changes)}
    except (OSError, GitError, ValueError) as exc:
        return result | {'status': 'failed', 'error': clean_message(exc)}
