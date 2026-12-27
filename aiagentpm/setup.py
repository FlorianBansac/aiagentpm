"""Prepare a connected repository for aiagent.pm: preview the files, then add them in one step."""

import json
import os
import re
from hashlib import sha256

from .protocol import CONTROL, control_files, safe_file
from .repositories import Conflict, GitError, ManagedRepository

PROJECT = '.aiagentpm/project.md'
INSTRUCTIONS = 'AGENTS.md'
LINE = ('This repository tracks tasks, handoffs and decisions in `.aiagentpm/`. When you report work, '
        'follow the record format already used there.')
REPORT_FOLDERS = ('reports', 'research', 'artifacts')
MESSAGE = 'Set up aiagent.pm'


def _open(service, key):
    service.repository(key)
    result = service.sync(key, enrich=False)[0]
    if result['status'] != 'synced':
        hint = ' A new GitHub repository needs a first commit, such as a README.' if result['kind'] == 'github' else ''
        raise GitError('This repository could not be read. ' + (result['error'] or '') + hint)
    return service.adapter(service.repository(key))


def _occupied(adapter, paths):
    """Return a function telling whether something other than an indexed file already holds a path.

    Adapters list only regular files, so a symbolic link or submodule looks missing and would be replaced.
    Names that differ only by case collide on Windows and macOS."""
    if isinstance(adapter, ManagedRepository):
        raw = adapter.command('ls-tree', '-rz', '--full-tree', '--name-only', adapter.revision)
        entries = {name for name in raw.decode('utf-8', 'replace').split('\0') if name}
    else:
        entries = paths
    # Include parent directories, even when no file has the proposed name.
    names = {name.casefold() for name in entries}
    folders = set()
    for name in entries:
        # Only the root and the control folder contain setup targets.
        parts = name.split('/', 2)
        if len(parts) > 1:
            folders.add(parts[0])
        if len(parts) > 2:
            folders.add('/'.join(parts[:2]))
    folded = {folder.casefold() for folder in folders}

    def occupied(path):
        parent = path.partition('/')[0]
        if path.casefold() in folded or (path not in paths and path.casefold() in names):
            return True
        if '/' in path and (parent.casefold() in names or any(
                folder != parent and folder.casefold() == parent.casefold() for folder in folders)):
            return True
        if not isinstance(adapter, ManagedRepository):
            try:
                target = safe_file(adapter.root, path)
                return path not in paths and os.path.lexists(target)
            except ValueError:
                return True
        return False
    return occupied


def _instructions(adapter, paths, occupied):
    """Return the current AGENTS.md, or a reason to leave it alone."""
    if occupied(INSTRUCTIONS):
        return None, 'An existing path conflicts with AGENTS.md, so it is left unchanged. Add this line yourself: ' + LINE
    if INSTRUCTIONS not in paths:
        return b'', None
    try:
        current = adapter.read(adapter.entry(INSTRUCTIONS))
        current.decode('utf-8')
    except ValueError:
        return None, 'AGENTS.md is a link or is not UTF-8 text, so it is left unchanged. Add this line yourself: ' + LINE
    if len(current) > 200_000:
        return None, 'AGENTS.md is too large to edit here. Add this line yourself: ' + LINE
    return current, None


def _plan(service, key, adapter, instructions):
    repo = service.repository(key)
    paths = {path for path, _ in adapter.paths()}
    if PROJECT in paths:
        return {'needed': False}, {}
    name = repo['url'].rsplit('/', 1)[-1].removesuffix('.git') if repo['kind'] != 'local' and repo['url'] else adapter.root.name
    ident = re.sub(r'[^A-Za-z0-9_.-]+', '-', name.lower()).strip('.-_') or 'project'
    folders = [folder for folder in REPORT_FOLDERS if any(path.startswith(folder + '/') for path in paths)]
    # Keep the same Markdown-only scan as the CLI, including folders added after setup.
    changes = {path: content.encode('utf-8') for path, content in control_files(ident[:100], name)
               if path not in paths}
    occupied = _occupied(adapter, paths)
    for path in changes:
        if occupied(path):
            raise Conflict(f'{path} or its folder conflicts with an existing path. Review the names and links before setup.')
    files = [{'path': path, 'action': 'create', 'content': content.decode('utf-8')} for path, content in changes.items()]
    note = None
    if instructions:
        current, note = _instructions(adapter, paths, occupied)
        if current is not None and LINE.encode() not in current:
            gap = b'' if not current else b'\n' if current.endswith(b'\n') else b'\n\n'
            changes[INSTRUCTIONS] = current + gap + LINE.encode() + b'\n'
            files.append({'path': INSTRUCTIONS, 'action': 'append' if current else 'create', 'content': LINE + '\n'})
    found = [label for label, present in (
        ('AGENTS.md', 'AGENTS.md' in paths), ('CLAUDE.md', 'CLAUDE.md' in paths),
        ('skill files', any(path.endswith('/SKILL.md') for path in paths)),
        *((folder + '/', True) for folder in folders)) if present]
    target = 'working tree' if repo['kind'] == 'local' else 'branch ' + adapter.branch
    metadata = service.metadata(key)
    public = repo['kind'] == 'github' and (bool(metadata['error']) or metadata['visibility'] != 'private')
    # Confirming applies to exactly these bytes on this revision and branch.
    digest = sha256(json.dumps([adapter.revision, target, sorted((path, sha256(content).hexdigest())
                                                                for path, content in changes.items())]).encode()).hexdigest()
    return {'needed': True, 'name': name, 'files': files, 'found': found, 'target': target, 'public': public,
            'note': note, 'digest': digest}, changes


def _write_local(root, changes):
    targets = {path: safe_file(root, path) for path in changes}
    # The project file marks the repository as set up, so an interrupted setup can simply be repeated.
    for path in sorted(changes, key=lambda path: path == PROJECT):
        target, content = targets[path], changes[path]
        target.parent.mkdir(exist_ok=True)
        if path == INSTRUCTIONS and target.exists():
            current = target.read_bytes()
            if not content.startswith(current):
                raise Conflict('AGENTS.md changed while saving. Review it again.')
            with target.open('ab') as stream:
                stream.write(content[len(current):])
        else:
            with target.open('xb') as stream:
                stream.write(content)


def preview(service, key, *, instructions=False):
    with service.lock:
        adapter = _open(service, key)
        if service.repository(key)['kind'] == 'github':
            service.refresh_metadata(key, force=True)
        with adapter:
            return _plan(service, key, adapter, instructions)[0]


def apply(service, key, *, instructions=False, digest=None, allow_public=False):
    """Add exactly the previewed files. Never overwrites a file and never turns on decision write-back."""
    with service.lock:
        adapter = _open(service, key)
        repo = service.repository(key)
        with adapter:
            plan, changes = _plan(service, key, adapter, instructions)
            if not plan['needed']:
                raise Conflict('This repository is already set up.')
            if plan['digest'] != digest:
                raise Conflict('The repository changed since the preview. Review it again.')
            if isinstance(adapter, ManagedRepository):
                blocked = service.check_destination(repo)
                if blocked and (not allow_public or service.repository(key)['identity_error']):
                    raise Conflict(blocked)
                adapter.write_files(changes, adapter.revision, MESSAGE)
            else:
                _write_local(adapter.root, changes)
        service.sync(key)
        return {'created': sorted(changes), 'control': [path for path in CONTROL if path in changes]}
