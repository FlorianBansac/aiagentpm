"""Stop private data from being committed to this public repository.

Generic checks cover credentials, home folders, personal email addresses and local data files.
When a local aiagent.pm workspace exists, the names of its connected repositories, projects and
agents are also searched for. Those names are read at run time and never stored here.
"""

import argparse
import re
import sqlite3
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from aiagentpm.cli import default_data

from aiagentpm.protocol import CREDENTIAL

# The application's credential formats, plus shorter key formats that only this stricter check flags.
SECRET = re.compile(CREDENTIAL.pattern.encode() + rb'|\bsk-(?:ant-|proj-)?[A-Za-z0-9_-]{24,}|'
                    rb'(?i:(?:password|passwd|secret|api[_-]?key|access[_-]?token)\s*[:=]\s*["\']?)(?![<{$%])[A-Za-z0-9+/_.-]{20,}')
HOME = re.compile(rb'(?i)(?:[a-z]:[\\/]+Users|/Users|/home)[\\/]+(?!you\b|user\b|example\b|runner\b)[a-z0-9._-]+')
EMAIL = re.compile(rb'[A-Za-z0-9._%+-]+@(?:gmail|outlook|hotmail|yahoo|icloud|proton|protonmail|live)\.[a-z.]{2,}', re.I)
BLOCKED = re.compile(r'(?i)(?:^|/)(?:\.local|\.env(?:\.[^/]*)?|repos)(?:/|$)|\.(?:sqlite3?(?:-\w+)?|db|pyz|pem|key|jsonl)$|aiagentpm-performance[^/]*\.html$')
DEMO = {'atlas-research', 'northstar-sdk', 'signal-studio'}


def git(*args):
    return subprocess.run(['git', *args], cwd=ROOT, check=True, capture_output=True).stdout


def private_terms(data):
    """Names from connected projects. Short and fictional names are skipped to avoid false matches."""
    index = Path(data) / 'index.sqlite3'
    if not index.is_file():
        return {}
    db = sqlite3.connect(index.resolve().as_uri() + '?mode=ro', uri=True)
    try:
        terms = {}
        for key, kind in db.execute('SELECT id,kind FROM repositories'):
            project = [row for row in db.execute("SELECT id,name FROM entities WHERE repo=? AND type='project'", (key,))]
            if any(row[0] in DEMO for row in project) or any(row[0] == 'aiagentpm' for row in project):
                continue
            names = [value for row in project for value in row]
            names += [row[0] for row in db.execute("SELECT id FROM entities WHERE repo=? AND type='agent'", (key,))]
            if kind == 'github':
                names += [key, key.split('/')[-1]]
            for name in names:
                if name and len(name) >= 5:
                    # Match spelling variants such as my-app, My App and my.app.
                    parts = [re.escape(part) for part in re.split(r'[\s._-]+', name) if part]
                    terms[name.casefold()] = re.compile((r'(?i)(?<![a-z0-9])' + r'[\s._-]*'.join(parts) + r'(?![a-z0-9])').encode())
        return terms
    finally:
        db.close()


def scan(path, content, terms):
    found = []
    if BLOCKED.search(path):
        found.append('local data or credential file')
    for label, pattern in (('credential', SECRET), ('home folder path', HOME), ('personal email address', EMAIL)):
        if pattern.search(content):
            found.append(label)
    target = path.encode() + b'\n' + content
    if any(pattern.search(target) for pattern in terms.values()):
        found.append('name from a connected private project')
    return found


def versions(history):
    """Yield (label, path, content) for staged files, or for every file version and message in the history."""
    if not history:
        for path in git('ls-files', '-z').decode().split('\0'):
            if path:
                yield path, path, git('show', ':' + path)
        return
    seen = set()
    for commit in git('rev-list', '--all').decode().split():
        yield f'commit {commit[:9]}', '', git('show', '-s', '--format=%an %ae%n%cn %ce%n%B', commit)
        for line in git('ls-tree', '-rz', commit).split(b'\0'):
            if line:
                info, _, path = line.partition(b'\t')
                oid = info.split()[2].decode()
                if (oid, path) not in seen:
                    seen.add((oid, path))
                    yield f'{path.decode()} in {commit[:9]}', path.decode(), git('cat-file', 'blob', oid)


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('--history', action='store_true', help='Check every commit, not only the staged files')
    parser.add_argument('--data-dir', type=Path, default=default_data())
    args = parser.parse_args()
    terms = private_terms(args.data_dir)
    problems = [f'{label}: {reason}' for label, path, content in versions(args.history) for reason in scan(path, content, terms)]
    for problem in problems:
        print(problem, file=sys.stderr)
    if problems:
        print(f'{len(problems)} finding(s). Remove the private data before publishing.', file=sys.stderr)
        return 1
    print(f'No private data found. Checked {len(terms)} local project names.' if terms else
          'No private data found. No local workspace was available, so project names were not checked.')
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
