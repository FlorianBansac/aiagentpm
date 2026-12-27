"""Git repository adapters. Managed repositories never check out remote content."""

import hashlib
import json
import os
import re
import stat
import subprocess
import tempfile
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import quote, urlsplit
from urllib.request import HTTPRedirectHandler, Request, build_opener

from .protocol import CREDENTIAL, MAX_FILE, relative_path, safe_file, walk_files

TRACKING = 'refs/aiagentpm/source'
# Background runs under pythonw would otherwise open a console window for every Git call.
NO_WINDOW = getattr(subprocess, 'CREATE_NO_WINDOW', 0)
GITHUB = re.compile(r'([A-Za-z0-9][A-Za-z0-9-]{0,38})/([A-Za-z0-9_.-]{1,100})\Z')


class GitError(Exception):
    pass


class Conflict(GitError):
    pass


def clean_message(value):
    value = re.sub(r'https?://[^\s/]+@', 'https://[redacted]@', str(value))
    value = re.sub(r'\b(?:gh[pousr]_[A-Za-z0-9_]+|github_pat_[A-Za-z0-9_]+|(?:sk|rk)_(?:test|live)_[A-Za-z0-9_]+)\b',
                   '[redacted]', value)
    value = CREDENTIAL.sub('[redacted]', value)
    value = re.sub(r'(?i)\b(authorization:\s*(?:bearer|basic|token)\s+)\S+', r'\1[redacted]', value)
    return ''.join(c for c in value if c.isprintable() or c in (' ', '\n')).strip()[:1000]


def git_environment(extra=None):
    env = {key: val for key, val in os.environ.items() if not key.upper().startswith('GIT_')}
    env.update(GIT_TERMINAL_PROMPT='0', GCM_INTERACTIVE='Never', GIT_NO_REPLACE_OBJECTS='1', LC_ALL='C')
    env.update(extra or {})
    return env


def git_args(*args, allow_file=False, directory=None):
    null = 'NUL' if os.name == 'nt' else '/dev/null'
    trusted = ['-c', 'safe.directory=' + Path(directory).resolve().as_posix()] if directory else []
    # Certificate checks stay on even if a user or system configuration disabled them.
    return ['git', '-c', 'core.hooksPath=' + null, '-c', 'core.fsmonitor=false',
            '-c', 'commit.gpgSign=false', '-c', 'protocol.allow=never', '-c', 'protocol.https.allow=always',
            '-c', 'protocol.file.allow=' + ('always' if allow_file else 'never'),
            '-c', 'http.followRedirects=false', '-c', 'http.sslVerify=true', *trusted, *args]


def git(path, *args, data=None, extra=None, allow_file=False, optional=False, timeout=60):
    if path is None:
        # Run outside every repository, so no repository-local configuration (for example a credential
        # helper in an untrusted .git/config) applies. Only user and system configuration are read.
        with tempfile.TemporaryDirectory(prefix='aiagentpm-git-') as neutral:
            ceiling = {'GIT_CEILING_DIRECTORIES': str(Path(neutral).resolve().parent)}
            return git(Path(neutral), *args, data=data, extra=ceiling | (extra or {}), allow_file=allow_file,
                       optional=optional, timeout=timeout)
    try:
        reply = subprocess.run(git_args(*args, allow_file=allow_file, directory=path), cwd=path, input=data,
                               capture_output=True, timeout=timeout, env=git_environment(extra), creationflags=NO_WINDOW)
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise GitError('Git could not run or timed out. Check Git installation and connectivity.') from exc
    if reply.returncode:
        if optional:
            return None
        message = clean_message(reply.stderr.decode('utf-8', 'replace'))
        diagnostics = (message + '\n' + reply.stdout.decode('utf-8', 'replace')).lower() if 'push' in args else message.lower()
        if any(word in diagnostics for word in ('non-fast-forward', 'fetch first', 'stale info', 'cannot lock ref')):
            raise Conflict('Remote branch changed during write. Refresh and retry. ' + message)
        raise GitError(message or 'Git command failed. Check credentials, connectivity and branch permissions.')
    return reply.stdout


def github_url(value):
    if '://' in value:
        parsed = urlsplit(value)
        if parsed.scheme != 'https' or parsed.netloc.lower() != 'github.com' or parsed.query or parsed.fragment:
            raise ValueError('Use an owner/repository identifier or a GitHub HTTPS repository URL.')
        value = parsed.path.strip('/')
    value = value.removesuffix('.git')
    match = GITHUB.fullmatch(value)
    if not match or match[2] in ('.', '..'):
        raise ValueError('Use an owner/repository identifier or a GitHub HTTPS repository URL.')
    return f'https://github.com/{match[1]}/{match[2]}.git'


class NoMetadataRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        raise GitError('GitHub repository moved. Reconnect it using its current GitHub URL.')


def github_token(url):
    """Return a GitHub token for one repository, or None. It is used for requests and never stored."""
    identifier = github_url(url).removeprefix('https://github.com/').removesuffix('.git')
    token = os.environ.get('GH_TOKEN') or os.environ.get('GITHUB_TOKEN')
    if not token:
        # Ask the existing user or system helper noninteractively, scoped to the repository's GitHub path.
        raw = git(None, 'credential', 'fill', optional=True, timeout=8,
                  data=f'protocol=https\nhost=github.com\npath={identifier}.git\n\n'.encode())
        if raw:
            parts = dict(line.split(b'=', 1) for line in raw.splitlines() if b'=' in line)
            token = parts.get(b'password', b'').decode('utf-8', 'strict')
    if token and any(ord(c) < 33 or ord(c) > 126 for c in token):
        raise GitError('GitHub authentication is unavailable. Check the configured token or credential helper.')
    return token or None


def github_metadata(url):
    """Return the description, visibility and numeric repository ID. Never persist provider responses or credentials.

    The ID identifies the repository behind the URL: it changes if the repository is deleted or its
    name is later claimed by another account, even when the URL stays the same."""
    canonical = github_url(url)
    identifier = canonical.removeprefix('https://github.com/').removesuffix('.git')
    token = github_token(canonical)
    headers = {'Accept': 'application/vnd.github+json', 'User-Agent': 'aiagent.pm',
               'X-GitHub-Api-Version': '2026-03-10'}
    if token:
        headers['Authorization'] = 'Bearer ' + token
    request = Request('https://api.github.com/repos/' + identifier, headers=headers)
    with build_opener(NoMetadataRedirect()).open(request, timeout=8) as response:
        payload = response.read(262145)
    if len(payload) > 262144:
        raise GitError('GitHub metadata response exceeds the size limit.')
    data = json.loads(payload)
    if not isinstance(data, dict) or 'description' not in data or data['description'] is not None and not isinstance(data['description'], str):
        raise GitError('GitHub returned an invalid repository description.')
    visibility = data.get('visibility')
    if visibility not in ('public', 'private', 'internal'):
        # Older GitHub servers report only the private flag. Anything else stays unverified.
        visibility = {True: 'private', False: 'public'}.get(data['private']) if type(data.get('private')) is bool else None
    ident = data.get('id')
    if type(ident) is not int or ident <= 0:
        raise GitError('GitHub returned an invalid repository identity.')
    return (data['description'] or '')[:10000], visibility, ident


def branch_ref(branch):
    if not branch or branch.startswith('-') or git(None, 'check-ref-format', 'refs/heads/' + branch, optional=True) is None:
        raise ValueError('Provide a valid Git branch name.')
    return 'refs/heads/' + branch


@dataclass
class Entry:
    signature: str
    size: int | None
    token: str


class LocalRepository:
    def __init__(self, path, url=None):
        self.root = Path(path)
        self.url = url
        self.revision = None

    def __enter__(self):
        if not self.root.is_dir() or self.root.is_symlink() or (hasattr(self.root, 'is_junction') and self.root.is_junction()):
            raise GitError('Local repository directory is unavailable. Check the path or reconnect the drive.')
        head = git(self.root, 'rev-parse', '--verify', 'HEAD', optional=True)
        if head:
            self.revision = head.decode().strip()
        return self

    def __exit__(self, *_):
        pass

    def paths(self):
        return walk_files(self.root)

    def entry(self, path, entry=None):
        if entry is not None:
            relative_path(path)
            status = entry.stat(follow_symlinks=False)
        else:
            status = safe_file(self.root, path).stat()
        attributes = getattr(status, 'st_file_attributes', 0)
        if not stat.S_ISREG(status.st_mode) or attributes & getattr(stat, 'FILE_ATTRIBUTE_REPARSE_POINT', 0):
            raise ValueError('Only regular files can be read.')
        return Entry(f'{status.st_mtime_ns}:{status.st_ctime_ns}:{status.st_size}', status.st_size, path)

    def read(self, entry, limit=MAX_FILE):
        with safe_file(self.root, entry.token).open('rb') as stream:
            return stream.read(limit + 1)


class ManagedRepository:
    def __init__(self, path, url, branch, *, allow_file=False):
        self.root = Path(path)
        self.url = url
        self.branch = branch
        self.allow_file = allow_file
        self.revision = None
        self._entries = None
        self._reader = None

    def command(self, *args, **kwargs):
        return git(self.root, *args, allow_file=self.allow_file, **kwargs)

    def fetch(self):
        if not (self.root / 'HEAD').is_file():
            self.root.mkdir(parents=True, exist_ok=True)
            self.command('init', '--bare')
        if not self.branch:
            remote_head = self.command('ls-remote', '--symref', '--', self.url, 'HEAD').decode('utf-8')
            line = next((line for line in remote_head.splitlines() if line.startswith('ref: refs/heads/')), '')
            self.branch = line.removeprefix('ref: refs/heads/').partition('\t')[0]
        ref = branch_ref(self.branch)
        self.command('fetch', '--no-tags', '--no-recurse-submodules', '--', self.url, f'+{ref}:{TRACKING}')
        self.revision = self.command('rev-parse', TRACKING).decode().strip()
        self._entries = None
        return self.revision

    def rewritten_since(self, previous):
        """True when the fetched branch no longer contains a commit this index already observed (a force push)."""
        if not previous or previous == self.revision or not re.fullmatch(r'[0-9a-f]{40,64}', previous):
            return False
        if self.command('cat-file', '-e', previous + '^{commit}', optional=True) is None:
            return False
        return self.command('merge-base', '--is-ancestor', previous, self.revision, optional=True) is None

    def __enter__(self):
        if self.revision is None:
            value = self.command('rev-parse', '--verify', TRACKING, optional=True) if self.root.is_dir() else None
            if not value:
                raise GitError('No cached revision yet. Sync this repository first.')
            self.revision = value.decode().strip()
        return self

    def __exit__(self, *_):
        if self._reader is not None:
            reader, self._reader = self._reader, None
            reader.stdin.close()
            reader.stdout.close()
            try:
                reader.wait(timeout=5)
            except subprocess.TimeoutExpired:
                reader.kill()
                reader.wait()

    def paths(self):
        return self.entries().items()

    def entries(self):
        if self._entries is None:
            raw = self.command('ls-tree', '-rz', '--full-tree', self.revision)
            self._entries = {}
            for item in raw.split(b'\0'):
                if not item:
                    continue
                info, _, encoded_path = item.partition(b'\t')
                mode, kind, oid = info.split()
                if kind != b'blob' or mode not in (b'100644', b'100755'):
                    continue
                try:
                    path = relative_path(encoded_path.decode('utf-8'))
                except (ValueError, UnicodeError):
                    continue
                key = oid.decode('ascii')
                self._entries[path] = Entry(key, None, key)
        return self._entries

    def entry(self, path, entry=None):
        if entry is not None:
            return entry
        try:
            return self.entries()[relative_path(path)]
        except KeyError as exc:
            raise FileNotFoundError(path) from exc

    def read(self, entry, limit=MAX_FILE):
        if self._reader is None:
            self._reader = subprocess.Popen(git_args('cat-file', '--batch', directory=self.root), cwd=self.root,
                                            stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                            stderr=subprocess.DEVNULL, env=git_environment(), creationflags=NO_WINDOW)
        reader = self._reader
        if reader.poll() is not None:
            raise GitError('Git object reader stopped. Re-sync the repository.')
        reader.stdin.write(entry.token.encode('ascii') + b'\n')
        reader.stdin.flush()
        header = reader.stdout.readline().split()
        if len(header) != 3 or header[1] != b'blob':
            raise GitError('Git could not read the expected blob.')
        size = int(header[2])
        if size > limit:
            # Stop this reader instead of streaming an arbitrarily large untrusted object.
            reader.kill()
            self.__exit__()
            return b' ' * (limit + 1)
        result = reader.stdout.read(size)
        if len(result) != size or reader.stdout.read(1) != b'\n':
            raise GitError('Git object read ended unexpectedly.')
        return result

    def write(self, path, content, parent):
        """Create exactly one path change and use a regular fast-forward push."""
        return self.write_files({path: content}, parent, 'Record aiagent.pm human decision')

    def write_files(self, changes, parent, message):
        """Commit the given path contents (None removes a path) and use a regular fast-forward push."""
        with tempfile.TemporaryDirectory(dir=self.root) as directory:
            extra = {'GIT_INDEX_FILE': str(Path(directory).resolve() / 'index')}
            self.command('read-tree', parent, extra=extra)
            for path, content in sorted(changes.items()):
                if content is None:
                    self.command('update-index', '--force-remove', '--', relative_path(path), extra=extra)
                    continue
                oid = self.command('hash-object', '-w', '--stdin', data=content).decode().strip()
                self.command('update-index', '--add', '--cacheinfo', '100644', oid, relative_path(path), extra=extra)
            tree = self.command('write-tree', extra=extra).decode().strip()
            commit = self.command('commit-tree', tree, '-p', parent, '-m', message).decode().strip()
        self.command('push', '--porcelain', '--', self.url, f'{commit}:{branch_ref(self.branch)}')
        observed = self.fetch()
        if self.command('merge-base', '--is-ancestor', commit, observed, optional=True) is None:
            raise Conflict('The remote no longer contains the aiagent.pm commit. Refresh and retry.')
        return commit


def local_branches(path):
    if not (Path(path) / '.git').exists():
        return None
    try:
        found = git(path, 'for-each-ref', '--format=%(refname)', 'refs/heads', optional=True)
    except GitError:
        return None
    return None if found is None else len(found.splitlines())


def managed_path(data, key):
    return Path(data) / 'repos' / hashlib.sha256(key.encode()).hexdigest()[:24]


def github_file(url, revision, path):
    if url and revision and url.startswith('https://github.com/'):
        return url.removesuffix('.git') + '/blob/' + quote(revision, safe='') + '/' + quote(relative_path(path))
    return None
