"""Version 1 Markdown protocol, repository scanning and onboarding."""

import fnmatch
import json
import math
import os
import re
from dataclasses import asdict, dataclass
from datetime import UTC, datetime
from functools import lru_cache
from pathlib import Path, PurePosixPath
from urllib.parse import urlsplit
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from .schedules import expressions

FILES = ('project.md', 'agents.md', 'tasks.md', 'decisions.md')
CONTROL = tuple('.aiagentpm/' + name for name in FILES)
LEARNINGS = '.aiagentpm/learnings.md'
SKILLS = '.aiagentpm/skills.md'
OPTIONAL_CONTROL = ('.aiagentpm/tools.md', SKILLS, LEARNINGS)
BRIEFS = '.aiagentpm/briefs/'
SKILL_FILE = re.compile(r'(?:^|/)\.(?:cursor|claude|agents|codex|github)/skills/([^/]+)/SKILL\.md\Z')
FRONT_MATTER_KEY = re.compile(r'([A-Za-z_][A-Za-z0-9_.-]*):(?:[ \t]+(.*))?\Z')
MAX_SKILL_DESCRIPTION = 1024
AGENT_STATUSES = ('active', 'paused', 'retired')
GOAL_STATUSES = ('unknown', 'proposed', 'active', 'achieved', 'paused', 'cancelled')
GOAL_STATUS_ALIASES = {'completed': 'achieved', 'done': 'achieved'}
TYPES = {
    'project': ('name',), 'agent': ('name',), 'task': ('project_id', 'title', 'status'),
    'task_update': ('project_id', 'task_id'), 'decision': ('project_id', 'task_id', 'action', 'resolved_at'),
    'run': ('project_id', 'agent_id', 'status', 'started_at'),
    'artifact': ('project_id', 'title', 'kind'), 'event': ('project_id', 'metric', 'timestamp'),
    'tool': ('project_id', 'name', 'kind'), 'skill': ('project_id', 'name', 'path'),
    'learning': ('project_id', 'title', 'finding', 'evidence', 'scope', 'created_at'),
}
STATUSES = ('todo', 'in_progress', 'needs_human', 'blocked', 'completed', 'cancelled')
ACTIONS = {
    'complete': 'completed', 'approve': 'completed', 'reject': 'completed', 'publish': 'completed',
    'contact': 'completed', 'request_changes': 'completed', 'reopen': 'todo',
    'start': 'in_progress', 'cancel': 'cancelled', 'record': None, 'edit': None,
}
TIMES = ('timestamp', 'created_at', 'due_at', 'handoff_at', 'completed_at',
         'updated_at', 'resolved_at', 'started_at', 'follow_up_at', 'first_expected_at')
AGGREGATIONS = ('count', 'count_distinct_entities', 'sum', 'average', 'rate', 'monetary_total', 'duration')
TIMEZONE = re.compile(r'[A-Za-z][A-Za-z0-9_+-]*(?:/[A-Za-z0-9_+-]+){1,2}')
DEFAULT_SCAN = ('reports/**/*.md', 'research/**/*.md', 'artifacts/**/*.md')
SKIP_DIRS = {'.git', '.hg', '.svn', 'node_modules', '.venv', 'venv', '__pycache__', 'dist', 'build'}
MAX_FILE = 2 * 1024 * 1024
MAX_SCAN = 150_000
# Well-known credential formats. Matching text is never written to a repository by this application
# and is reported as APM-108 when an indexed file contains it.
CREDENTIAL = re.compile(
    r'(?<![A-Za-z0-9_])(?:gh[pousr]_[A-Za-z0-9]{30,}|github_pat_[A-Za-z0-9_]{30,}|(?:sk|rk)_(?:live|test)_[A-Za-z0-9]{16,}|'
    r'whsec_[A-Za-z0-9]{24,}|sk-(?:ant-|proj-|svcacct-)?(?=[A-Za-z_-]*[0-9])[A-Za-z0-9_-]{40,}|AKIA[0-9A-Z]{16}|'
    r'AIza[0-9A-Za-z_-]{35}|ya29\.[0-9A-Za-z_-]{20,}|glpat-[0-9A-Za-z_-]{20,}|npm_[A-Za-z0-9]{36}|hf_[A-Za-z0-9]{30,}|'
    r'xox[abprs]-[0-9A-Za-z-]{10,}|xapp-[0-9A-Za-z-]{10,}|https://hooks\.slack\.com/services/[A-Za-z0-9/]{20,})|'
    r'-----BEGIN [A-Z ]*PRIVATE KEY-----')


def credential_line(text):
    """Return the 1-based line of the first credential-like value, or None."""
    match = CREDENTIAL.search(text) if isinstance(text, str) else None
    return text.count('\n', 0, match.start()) + 1 if match else None


def reject_credentials(*values):
    if any(credential_line(value) for value in values):
        raise ValueError('This text appears to contain a credential such as an API key or token. '
                         'Remove it, and rotate the credential if it was shared, before saving.')
ID = re.compile(r'[A-Za-z0-9][A-Za-z0-9_.:-]{0,159}\Z')
RESERVED = re.compile(r'(?:CON|PRN|AUX|NUL|CONIN\$|CONOUT\$|(?:COM|LPT)[0-9¹²³])(?:\s*\..*)?\Z', re.IGNORECASE)
FENCE = re.compile(r'^ {0,3}(`{3,}|~{3,})(.*)$')
TASK_FIELDS = {'title', 'description', 'kind', 'priority', 'status', 'due_at', 'handoff_at',
               'owner_type', 'requested_by', 'assigned_to', 'action_type', 'links',
               'action_targets', 'instructions', 'stage', 'related_task_ids', 'prepared_text'}


@dataclass(frozen=True)
class Diagnostic:
    code: str
    path: str
    line: int
    message: str
    record_id: str | None = None

    def as_dict(self):
        return asdict(self)


def iso(value):
    if not isinstance(value, str) or not re.match(r'^\d{4}-\d{2}-\d{2}T', value):
        raise ValueError('Use an ISO 8601 date and time with a timezone.')
    parsed = datetime.fromisoformat(value)
    if parsed.utcoffset() is None:
        raise ValueError('Include a timezone offset or Z.')
    return parsed.astimezone(UTC).isoformat(timespec='microseconds').replace('+00:00', 'Z')


def now_iso():
    return iso(datetime.now(UTC).isoformat())


def record_time(record):
    for key in ('resolved_at', 'updated_at', 'completed_at', 'timestamp', 'handoff_at', 'created_at', 'started_at'):
        if record.get(key):
            return iso(record[key])
    return ''


def relative_path(value):
    if not isinstance(value, str) or not value or '\\' in value or any(ord(c) < 32 for c in value):
        raise ValueError('Use a repository-relative path with forward slashes.')
    parts = value.split('/')
    if any(part in ('', '.', '..') or part.casefold() in {'.git', '.hg', '.svn'} or
           any(c in part for c in ':<>|?*"') or part.endswith(('.', ' ')) or RESERVED.fullmatch(part) for part in parts):
        raise ValueError('Path contains an unsafe component.')
    return PurePosixPath(value).as_posix()


def external_url(value):
    if not isinstance(value, str) or any(c.isspace() or ord(c) < 32 or c == '\\' for c in value):
        raise ValueError('Use a valid HTTP or HTTPS URL.')
    parts = urlsplit(value)
    if parts.scheme not in ('http', 'https') or not parts.hostname or parts.username is not None or parts.password is not None:
        raise ValueError('Use an HTTP or HTTPS URL without embedded credentials.')
    _ = parts.port
    return value


def number(value):
    try:
        return type(value) in (int, float) and math.isfinite(value) and abs(value) <= 1e100
    except OverflowError:
        return False


def validate_record(record):
    """Return stable diagnostic code and actionable message pairs."""
    if not isinstance(record, dict):
        return [('APM-003', 'Record must be a JSON object.')]
    kind = record.get('type')
    if not isinstance(kind, str) or kind not in TYPES:
        return [('APM-003', 'Set type to one of: ' + ', '.join(TYPES) + '.')]
    issues = []
    key = record.get('id')
    if not isinstance(key, str) or not ID.fullmatch(key):
        issues.append(('APM-004', 'Set id to a stable identifier, using letters, digits, dots, underscores, colons or hyphens.'))
    for field in TYPES[kind] + (('updated_at',) if kind == 'task_update' else ()):
        if not isinstance(record.get(field), str) or not record[field].strip():
            if field == 'metric' and record.get('metric_id'):
                message = 'Rename metric_id to metric.'
            elif field in TIMES:
                message = f'Add {field} as a date and time with a timezone, such as 2026-01-31T09:00:00+07:00.'
            else:
                message = f'Provide a nonempty {field} string.'
            issues.append(('APM-003', message))
    for field in ('project_id', 'task_id', 'agent_id', 'source_run_id', 'run_id', 'requested_by',
                  'assigned_to', 'created_by', 'metric'):
        if record.get(field) is not None and (not isinstance(record[field], str) or not ID.fullmatch(record[field])):
            issues.append(('APM-004', f'Use a stable identifier for {field}.'))
    for field in ('path', 'url', 'website', 'result_url'):
        if record.get(field) is not None:
            try:
                (relative_path if field == 'path' else external_url)(record[field])
            except ValueError as exc:
                issues.append(('APM-006', f'{field}: {exc}'))
    for field in ('related_task_ids', 'task_ids', 'dashboard_metrics'):
        if field in record and (not isinstance(record[field], list) or
                                not all(isinstance(item, str) for item in record[field])):
            issues.append(('APM-003', f'{field} must be an array of strings.'))
    for field in ('links', 'action_targets', 'resources'):
        if field in record:
            entries = record[field]
            if not isinstance(entries, list):
                issues.append(('APM-003', f'{field} must be an array of target objects.'))
                continue
            for target in entries:
                if not isinstance(target, dict) or not isinstance(target.get('type'), str):
                    issues.append(('APM-003', f'Each {field} entry needs an explicit type.'))
                    continue
                for attr, validator in [('path', relative_path), ('url', external_url)]:
                    if target.get(attr) is not None:
                        try:
                            validator(target[attr])
                        except ValueError as exc:
                            issues.append(('APM-006', f'{field}.{attr}: {exc}'))
    fields = [record]
    if kind == 'task_update' or kind == 'decision' and record.get('action') == 'edit':
        changes = record.get('changes') if kind == 'decision' else record.get('changes', {k: v for k, v in record.items() if k in TASK_FIELDS})
        if not isinstance(changes, dict) or not changes or changes.keys() - TASK_FIELDS:
            issues.append(('APM-003', 'Provide changes with one or more supported task fields.'))
        else:
            fields.append(changes)
            issues.extend(validate_task_changes(changes))
    for data in fields:
        for field in TIMES:
            if data.get(field) is not None:
                try:
                    iso(data[field])
                except (ValueError, OverflowError):
                    issues.append(('APM-005', f'{field} must be an ISO 8601 date and time with an explicit timezone.'))
        status = data.get('status')
        if kind in ('task', 'task_update', 'decision') and status is not None and status not in STATUSES:
            issues.append(('APM-003', 'Choose a supported task status.'))
        if data.get('priority') is not None and data['priority'] not in ('P0', 'P1', 'P2', 'P3'):
            issues.append(('APM-003', 'Choose priority P0, P1, P2 or P3.'))
        if 'title' in data and (not isinstance(data['title'], str) or not data['title'].strip()):
            issues.append(('APM-003', 'Provide a nonempty title string.'))
        for field in ('description', 'kind', 'owner_type', 'action_type', 'stage', 'instructions', 'prepared_text'):
            if data.get(field) is not None and not isinstance(data[field], str):
                issues.append(('APM-003', f'{field} must be a string.'))
    if kind == 'decision':
        action = record.get('action')
        status = record.get('resulting_status')
        if not isinstance(action, str) or action not in ACTIONS:
            issues.append(('APM-003', 'Choose a supported decision action.'))
        elif status is not None and status != ACTIONS[action]:
            issues.append(('APM-003', 'resulting_status must agree with the decision action.'))
        if 'follow_up_task' in record:
            item = record['follow_up_task']
            if (action != 'request_changes' or not isinstance(item, dict)
                    or not isinstance(item.get('id'), str) or not ID.fullmatch(item['id'])
                    or item['id'] == record.get('task_id')
                    or not isinstance(item.get('title'), str) or not item['title'].strip()):
                issues.append(('APM-003', 'Use follow_up_task only with request_changes and give it a new ID and title.'))
        if record.get('human_minutes') is not None and (
            not number(record['human_minutes']) or record['human_minutes'] < 0
        ):
            issues.append(('APM-003', 'Provide a nonnegative human_minutes value.'))
    if kind == 'artifact' and not (record.get('path') or record.get('url')):
        issues.append(('APM-006', 'Provide a repository-relative path or an HTTP(S) URL.'))
    if kind == 'tool':
        issues.extend(validate_tool(record))
    if kind == 'skill':
        issues.extend(validate_skill(record))
    if kind == 'event' and record.get('value') is not None and not number(record['value']):
        issues.append(('APM-003', 'Event value must be a supported finite number.'))
    if kind == 'run':
        if record.get('status') not in ('completed', 'success', 'succeeded', 'failed', 'error',
                                        'running', 'in_progress', 'partial', 'cancelled', 'unknown'):
            issues.append(('APM-003', 'Choose a supported run status.'))
        if record.get('next_steps') is not None and not isinstance(record['next_steps'], str):
            issues.append(('APM-003', 'next_steps must be a string.'))
        usage = record.get('usage')
        if usage is not None and not isinstance(usage, dict):
            issues.append(('APM-003', 'usage must be an object.'))
        if isinstance(usage, dict):
            for field in ('input_tokens', 'output_tokens', 'cached_input_tokens', 'reasoning_tokens', 'cost_usd', 'cost', 'tool_cost'):
                if usage.get(field) is not None and (not number(usage[field]) or usage[field] < 0):
                    issues.append(('APM-003', f'usage.{field} must be a nonnegative finite number.'))
    if kind == 'agent':
        if record.get('status', 'active') not in AGENT_STATUSES:
            issues.append(('APM-003', 'Agent status must be active, paused or retired.'))
        for field in ('teams', 'swarms'):
            values = record.get(field, [])
            if not isinstance(values, list) or any(not isinstance(v,str) or not v.strip() or len(v)>160 for v in values):
                issues.append(('APM-003', f'{field} must be an array of nonempty names up to 160 characters.'))
        skills = record.get('skills')
        if skills is not None and (not isinstance(skills, list) or any(not isinstance(v, str) or not v.strip() for v in skills)):
            issues.append(('APM-003', 'Agent skills must be an array of skill names or paths.'))
        succeeds = record.get('succeeds')
        if succeeds is not None and (not isinstance(succeeds, list) or any(
                not isinstance(value, str) or not ID.fullmatch(value) or value == key for value in succeeds)):
            issues.append(('APM-004', 'succeeds must be an array of other agent IDs.'))
        location = record.get('location')
        if location is not None and not isinstance(location, dict):
            issues.append(('APM-003', 'Agent location must be an object.'))
        elif location and location.get('url') is not None:
            try:
                external_url(location['url'])
            except ValueError as exc:
                issues.append(('APM-006', f'location.url: {exc}'))
        paths = record.get('paths')
        if paths is not None:
            try:
                if not isinstance(paths, list):
                    raise ValueError('Agent paths must be an array.')
                for value in paths:
                    relative_path(value)
            except ValueError as exc:
                issues.append(('APM-006', str(exc)))
        schedule = record.get('schedule', {})
        if not isinstance(schedule, dict) or schedule.get('type', 'manual') not in ('manual', 'scheduled'):
            issues.append(('APM-102', 'Use a manual or scheduled schedule object.'))
        elif schedule.get('type') == 'scheduled':
            interval, grace = schedule.get('expected_interval_hours'), schedule.get('grace_minutes', 0)
            if (interval is None and not expressions(schedule) and schedule.get('detect_missing', True) is not False or
                interval is not None and (not number(interval) or not 0 < interval <= 87600) or
                not number(grace) or not 0 <= grace <= 5256000):
                issues.append(('APM-102', 'Set a cron expression or a positive expected_interval_hours, with a nonnegative grace_minutes, or disable missing-report detection.'))
            if schedule.get('first_expected_at') is not None:
                try:
                    iso(schedule['first_expected_at'])
                except (ValueError, OverflowError):
                    issues.append(('APM-005', 'first_expected_at needs an explicit timezone.'))
        if isinstance(schedule, dict):
            issues.extend(timezone_issue(schedule.get('timezone')))
    if kind == 'project':
        issues.extend(validate_goals(record))
        issues.extend(timezone_issue(record.get('timezone')))
        scan = record.get('scan', {})
        if not isinstance(scan, dict) or any(not isinstance(scan.get(k, []), list) or any(
            not isinstance(glob, str) or not glob or len(glob) > 300 or glob.startswith('/') or
            '\\' in glob or '..' in glob.split('/') for glob in scan.get(k, [])
        ) for k in ('include', 'exclude')):
            issues.append(('APM-101', 'scan.include and scan.exclude must contain repository-relative glob strings.'))
        if isinstance(scan, dict) and 'run_logs' in scan:
            logs = scan['run_logs']
            if not isinstance(logs, list) or len(logs) > 100:
                issues.append(('APM-101', 'List up to 100 dedicated JSONL run logs.'))
            else:
                for path in logs:
                    try:
                        relative_path(path)
                        if not path.lower().endswith('.jsonl') or any(p.startswith('.') for p in path.split('/')):
                            raise ValueError()
                    except ValueError:
                        issues.append(('APM-101', 'Use explicit, visible repository-relative .jsonl paths for run logs.'))
        if 'project_group' in record and (not isinstance(record['project_group'],str) or not ID.fullmatch(record['project_group'])):
            issues.append(('APM-004', 'Use a stable project_group ID to connect related repositories.'))
        metrics = record.get('metrics', [])
        if not isinstance(metrics, list) or any(
            not isinstance(m, dict) or not isinstance(m.get('id'), str) or not ID.fullmatch(m['id']) or
            m.get('aggregation', 'count') not in AGGREGATIONS for m in metrics
        ):
            issues.append(('APM-103', 'Define each metric with a stable id and a supported aggregation.'))
        elif len({m['id'] for m in metrics}) != len(metrics):
            issues.append(('APM-103', 'Define each metric ID only once.'))
        funnels = record.get('funnels', [])
        if not isinstance(funnels, list) or any(
            not isinstance(f, dict) or not isinstance(f.get('stages'), list) or
            any(not isinstance(stage, str) and (not isinstance(stage, dict) or
                not isinstance(stage.get('metric'), str)) for stage in f['stages']) for f in funnels
        ):
            issues.append(('APM-103', 'Define funnels as objects with ordered metric IDs in stages.'))
    return issues


def validate_task_changes(changes):
    issues = []
    if any(key in changes and not isinstance(changes[key], str)
           for key in ('title', 'kind', 'priority', 'status')):
        issues.append(('APM-003', 'Task title, kind, priority and status cannot be cleared.'))
    for key in ('assigned_to', 'requested_by'):
        value = changes.get(key)
        if value is not None and (not isinstance(value, str) or not ID.fullmatch(value)):
            issues.append(('APM-004', f'Use a stable agent ID for {key}.'))
    for key in ('links', 'action_targets', 'related_task_ids'):
        if key in changes:
            examples = {'type': 'task', 'id': 'validation', 'project_id': 'validation',
                        'title': 'Validation', 'status': 'todo', key: changes[key]}
            issues.extend(validate_record(examples))
    return issues


def has_timezones():
    """Windows has no IANA database unless the optional tzdata package is installed."""
    try:
        ZoneInfo('Europe/Paris')
        return True
    except ZoneInfoNotFoundError:
        return False


def timezone_issue(value):
    if value not in (None, 'UTC', 'Etc/UTC', 'GMT', 'Etc/GMT'):
        try:
            ZoneInfo(value)
        except (TypeError, ValueError, ZoneInfoNotFoundError):
            # A package missing on this computer says nothing about the record. Accept a plausible name.
            if isinstance(value, str) and TIMEZONE.fullmatch(value) and not has_timezones():
                return []
            return [('APM-105', 'Use an IANA timezone name, such as Europe/Paris.')]
    return []


def json_dump(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, allow_nan=False, separators=(',', ':'))


def unique_object(pairs):
    obj = {}
    for key, value in pairs:
        if key in obj:
            raise ValueError(f'Duplicate JSON key {key!r}.')
        obj[key] = value
    return obj


def parse(text, path='<memory>'):
    """Return (line, record) pairs and diagnostics from top-level Markdown fences."""
    records, diagnostics = [], []
    opening = None
    content = []
    for line_no, line in enumerate(text.split('\n'), 1):
        match = FENCE.match(line)
        if opening is None:
            if match and not (match[1][0] == '`' and '`' in match[2]):
                opening = (line_no, match[1], match[2].strip() == 'aiagentpm')
            continue
        start, marker, target = opening
        if match and match[1][0] == marker[0] and len(match[1]) >= len(marker) and not match[2].strip():
            opening = None
            if target:
                read_block('\n'.join(content), path, start, records, diagnostics)
                content.clear()
        elif target:
            content.append(line)
    if opening and opening[2]:
        diagnostics.append(Diagnostic('APM-001', path, opening[0], 'Close the aiagentpm fence.'))
    return records, diagnostics


def read_block(text, path, line, records, diagnostics):
    try:
        block = json.loads(text, object_pairs_hook=unique_object)
        json_dump(block).encode('utf-8')
    except (ValueError, UnicodeError, RecursionError) as exc:
        diagnostics.append(Diagnostic('APM-001', path, line + getattr(exc, 'lineno', 0), 'Invalid JSON: ' + str(exc)))
        return
    if not isinstance(block, dict) or type(block.get('schema_version')) is not int or block['schema_version'] != 1:
        diagnostics.append(Diagnostic('APM-002', path, line, 'Use a supported integer schema_version (currently 1).'))
        return
    if not isinstance(block.get('records'), list):
        diagnostics.append(Diagnostic('APM-003', path, line, 'Set records to an array.'))
        return
    for record in block['records']:
        if isinstance(record, dict) and record.get('type') == 'project':
            record, skipped = usable_goals(record)
            key = record.get('id') if isinstance(record.get('id'), str) else None
            diagnostics.extend(Diagnostic(code, path, line, message, key) for code, message in skipped)
        issues = validate_record(record)
        if not issues:
            records.append((line, record))
        else:
            key = record.get('id') if isinstance(record, dict) else None
            diagnostics.extend(Diagnostic(code, path, line, message, key if isinstance(key, str) else None)
                               for code, message in issues)


def project_metrics(project):
    metrics = project.get('metrics', [])
    return {m.get('id') for m in metrics if isinstance(m, dict) and isinstance(m.get('id'), str)} if isinstance(metrics, list) else set()


def usable_goals(project):
    """Normalize goal status aliases and drop invalid goals so one bad goal cannot hide the whole project."""
    goals = project.get('goals')
    if not isinstance(goals, list):
        return project, []
    kept, skipped, ids, metrics = [], [], set(), project_metrics(project)
    for position, goal in enumerate(goals, 1):
        if isinstance(goal, dict) and isinstance(goal.get('status'), str) and goal.get('status') in GOAL_STATUS_ALIASES:
            goal = {**goal, 'status': GOAL_STATUS_ALIASES[goal['status']]}
        issues = goal_issues(goal, metrics, ids)
        if not issues:
            kept.append(goal)
            continue
        name = goal.get('id') if isinstance(goal, dict) and isinstance(goal.get('id'), str) else f'#{position}'
        skipped.extend((code, f'Goal {name} was skipped: {message}') for code, message in issues)
    return {**project, 'goals': kept}, skipped


def validate_goals(project):
    goals = project.get('goals', [])
    if not isinstance(goals, list):
        return [('APM-003', 'goals must be an array of text goals or goal objects.')]
    issues, ids, metrics = [], set(), project_metrics(project)
    for goal in goals:
        issues.extend(goal_issues(goal, metrics, ids))
    return issues


def goal_issues(goal, metrics, ids):
    issues = []
    if isinstance(goal, str):
        return issues
    if not isinstance(goal, dict):
        return [('APM-003', 'Each goal must be text or an object with id and title.')]
    key = goal.get('id')
    if not isinstance(key, str) or not ID.fullmatch(key) or key in ids:
        issues.append(('APM-004', 'Give each structured goal a unique stable id within the project.'))
    else:
        ids.add(key)
    if not isinstance(goal.get('title'), str) or not goal['title'].strip():
        issues.append(('APM-003', 'Each structured goal needs a nonempty title.'))
    for field in ('description', 'success_criteria', 'owner'):
        if field in goal and not isinstance(goal[field], str):
            issues.append(('APM-003', f'Goal {field} must be a string.'))
    if goal.get('status', 'unknown') not in GOAL_STATUSES:
        issues.append(('APM-003', 'Goal status must be unknown, proposed, active, achieved, paused or cancelled.'))
    if 'metric' in goal and (not isinstance(goal['metric'], str) or goal['metric'] not in metrics):
        issues.append(('APM-103', 'Goal metric must reference a metric defined on this project.'))
    for field in ('target', 'baseline'):
        if field in goal and not number(goal[field]):
            issues.append(('APM-003', f'Goal {field} must be a finite number.'))
    if 'target' in goal and 'metric' not in goal:
        issues.append(('APM-103', 'A numeric goal target needs a project metric.'))
    if goal.get('comparison', 'at_least') not in ('at_least', 'at_most'):
        issues.append(('APM-003', 'Goal comparison must be at_least or at_most.'))
    if number(goal.get('baseline')) and number(goal.get('target')) and (
        goal['target'] < goal['baseline'] if goal.get('comparison', 'at_least') == 'at_least' else goal['target'] > goal['baseline']
    ):
        issues.append(('APM-003', 'Goal target must not run opposite to its baseline in the chosen comparison direction.'))
    for field in ('due_at', 'updated_at'):
        if field in goal:
            try:
                iso(goal[field])
            except (ValueError, TypeError, OverflowError):
                issues.append(('APM-005', f'Goal {field} needs a timestamp with a timezone.'))
    for field in ('task_ids', 'artifact_ids'):
        if field in goal and (not isinstance(goal[field], list) or any(not isinstance(v, str) or not ID.fullmatch(v) for v in goal[field])):
            issues.append(('APM-004', f'Goal {field} must be an array of stable IDs in this project.'))
    # Reuse target validation for links to existing evidence; no URLs or paths are inferred.
    if 'evidence' in goal:
        issues.extend(validate_record({'type': 'agent', 'id': 'goal-evidence', 'name': 'Evidence', 'links': goal['evidence']}))
    return issues


def validate_tool(record):
    """Validate access metadata; credential locations are opaque references, never files to read."""
    issues = []
    for field in ('account', 'environment', 'description'):
        if field in record and not isinstance(record[field], str):
            issues.append(('APM-003', f'{field} must be a string.'))
    credentials = record.get('credentials', [])
    access = record.get('access', [])
    if not isinstance(credentials, list) or not isinstance(access, list):
        return issues + [('APM-003', 'credentials and access must be arrays.')]
    ids = set()
    for credential in credentials:
        if not isinstance(credential, dict):
            issues.append(('APM-003', 'Each credential must be a reference object.'))
            continue
        key = credential.get('id')
        if not isinstance(key, str) or not ID.fullmatch(key) or key in ids:
            issues.append(('APM-004', 'Each credential needs a unique stable id within its tool.'))
        else:
            ids.add(key)
        for field in ('storage', 'reference'):
            if not isinstance(credential.get(field), str) or not credential[field].strip():
                issues.append(('APM-003', f'Credential {field} must describe its location; use Unknown when unavailable.'))
        # Keep the credential object deliberately closed: no value/password/token fields.
        if credential.keys() - {'id', 'label', 'storage', 'reference'}:
            issues.append(('APM-003', 'Credential objects accept only id, label, storage and reference; never include secret values.'))
        if 'label' in credential and not isinstance(credential['label'], str):
            issues.append(('APM-003', 'Credential label must be a string.'))
    for grant in access:
        if not isinstance(grant, dict):
            issues.append(('APM-003', 'Each access entry must be an object.'))
            continue
        if not isinstance(grant.get('agent_id'), str) or not ID.fullmatch(grant['agent_id']):
            issues.append(('APM-004', 'Access needs a registered agent_id.'))
        if not isinstance(grant.get('runtime'), str) or not grant['runtime'].strip():
            issues.append(('APM-003', 'Access needs a runtime description; use Unknown when unavailable.'))
        for field in ('permissions', 'credential_ids'):
            values = grant.get(field, [])
            if not isinstance(values, list) or any(not isinstance(v, str) or not v.strip() for v in values):
                issues.append(('APM-003', f'Access {field} must be an array of nonempty strings.'))
            elif field == 'credential_ids' and any(v not in ids for v in values):
                issues.append(('APM-003', 'Access credential_ids must refer to credentials on this tool.'))
        verification = grant.get('verification', 'unknown')
        if verification not in ('unknown', 'documented', 'verified', 'revoked'):
            issues.append(('APM-003', 'Access verification must be unknown, documented, verified or revoked.'))
        if grant.get('last_verified_at') is not None:
            try:
                iso(grant['last_verified_at'])
            except (ValueError, TypeError, OverflowError):
                issues.append(('APM-005', 'last_verified_at needs an ISO 8601 timestamp with a timezone.'))
        elif verification == 'verified':
            issues.append(('APM-005', 'Verified access needs last_verified_at.'))
    return issues


def block(records):
    return '```aiagentpm\n' + json.dumps({'schema_version': 1, 'records': records}, indent=2,
                                             ensure_ascii=False, allow_nan=False) + '\n```\n'


@lru_cache(maxsize=256)
def glob_parts(pattern):
    return tuple(pattern.split('/'))


def matches(path, pattern):
    # Match individual segments so * cannot consume slashes. ** can consume zero segments.
    parts = path.split('/')
    patterns = glob_parts(pattern)
    reachable = {0}
    for segment in patterns:
        if segment == '**':
            reachable = set(range(min(reachable), len(parts) + 1))
        else:
            reachable = {i + 1 for i in reachable if i < len(parts) and fnmatch.fnmatchcase(parts[i], segment)}
        if not reachable:
            return False
    return len(parts) in reachable


def included(path, scan):
    if path in CONTROL + OPTIONAL_CONTROL:
        return True
    if path.startswith(BRIEFS):
        return False
    if any(part.casefold() in SKIP_DIRS for part in path.split('/')[:-1]):
        return False
    if SKILL_FILE.search(path):
        return True
    return ((path in scan.get('run_logs', []) or any(matches(path, pattern) for pattern in scan.get('include', DEFAULT_SCAN)))
            and not any(matches(path, pattern) for pattern in scan.get('exclude', ())))


def parse_run_log(text, path, project):
    """Opt-in JSONL observations. A bad line never suppresses adjacent executions."""
    records, issues = [], []
    allowed = ('id', 'agent_id', 'started_at', 'completed_at', 'status', 'model', 'platform',
               'summary', 'next_steps', 'workflow', 'channel', 'duration_seconds')
    usage = ('input_tokens', 'output_tokens', 'cached_input_tokens', 'reasoning_tokens',
             'cost_usd', 'cost', 'cost_currency', 'cost_source', 'tool_cost')
    for line, raw in enumerate(text.splitlines(), 1):
        if not raw.strip():
            continue
        try:
            item = json.loads(raw, object_pairs_hook=unique_object)
            if (not isinstance(item, dict) or item.get('type','run') != 'run'
                    or item.get('project_id',project) != project
                    or type(item.get('schema_version', 1)) is not int or item.get('schema_version', 1) != 1):
                raise ValueError()
            data = {k: item[k] for k in allowed if k in item}
            data.update(type='run', project_id=project)
            if 'usage' in item:
                if not isinstance(item['usage'], dict):
                    raise ValueError()
                data['usage'] = {k: item['usage'][k] for k in usage if k in item['usage']}
            if any(isinstance(v, (dict, list)) for k, v in data.items() if k != 'usage') or any(
                    isinstance(v, (dict, list)) for v in data.get('usage', {}).values()):
                raise ValueError()
            json_dump(data).encode('utf-8')
            errors = validate_record(data)
        except (ValueError, RecursionError, TypeError):
            errors = [('APM-001', 'Use one valid v1 run per JSON line for this project.')]
        if errors:
            issues.extend(Diagnostic(code,path,line,message) for code,message in errors)
        else:
            records.append((line, data))
    return records, issues


def validate_skill(record):
    """Skills are registered in .aiagentpm/skills.md and point at the platform SKILL.md body agents load."""
    issues = []
    if 'description' in record and not isinstance(record['description'], str):
        issues.append(('APM-003', 'Skill description must be a string.'))
    elif not isinstance(record.get('description'), str) or not record['description'].strip():
        issues.append(('APM-107', 'Add a one-or-two-sentence description of when an agent should load this skill.'))
    path = record.get('path')
    if isinstance(path, str) and path.strip() and not SKILL_FILE.search(path):
        issues.append(('APM-006', 'Skill path should point to a SKILL.md under .cursor/skills, .claude/skills, .agents/skills, .codex/skills or .github/skills.'))
    return issues


def skill_front_matter(text):
    """Return the top-level name and description of a SKILL.md front matter block.

    Reads the small YAML subset skill files use (plain, quoted and block scalars) without a YAML
    dependency. Whitespace is collapsed to one line. Anything unreadable is left out."""
    lines = text.lstrip('﻿').splitlines()
    if not lines or lines[0].rstrip() != '---':
        return {}
    entries, current = {}, None
    for line in lines[1:]:
        if line.rstrip() in ('---', '...'):
            break
        match = FRONT_MATTER_KEY.match(line)
        if match:
            current = match[1]
            entries[current] = [(match[2] or '').strip()]
        elif current and (not line.strip() or line[:1] in ' \t'):
            entries[current].append(line.strip())
        else:
            current = None
    else:
        return {}
    result = {}
    for key in ('name', 'description'):
        if key not in entries:
            continue
        head, rest = entries[key][0], entries[key][1:]
        if head[:1] in ('|', '>'):
            value = ' '.join(rest)
        elif head[:1] in ('"', "'"):
            quote, raw = head[0], ' '.join([head, *rest]).strip()
            end = raw.rfind(quote)
            if end < 1:
                continue
            raw = raw[:end + 1]
            if quote == "'":
                value = raw[1:-1].replace("''", "'")
            else:
                try:
                    value = json.loads(raw)
                except ValueError:
                    value = raw[1:-1]
        else:
            value = ' '.join([head.split(' #')[0], *(part for part in rest if not part.startswith('#'))])
        value = ' '.join(str(value).split())
        if value and value not in ('~', 'null'):
            result[key] = value
    return result


def skill_from_file(text, path, project_id, record_id):
    """A skill record described by its own SKILL.md, or None when it has no usable description."""
    folder = SKILL_FILE.search(path)
    meta = skill_front_matter(text)
    if not folder or not meta.get('description'):
        return None
    record = {'type': 'skill', 'id': record_id, 'project_id': project_id,
              'name': meta.get('name', folder[1])[:200], 'path': path,
              'description': meta['description'][:MAX_SKILL_DESCRIPTION]}
    return None if validate_record(record) else record


def safe_file(root, path):
    relative = relative_path(path)
    root = root.resolve()
    candidate = root / relative
    resolved = candidate.resolve()
    if resolved != candidate or not resolved.is_relative_to(root):
        raise ValueError('Symbolic links and paths outside the repository cannot be read.')
    return resolved


def walk_files(root):
    pending = [(root, '')]
    while pending:
        directory, prefix = pending.pop()
        with os.scandir(directory) as entries:
            for item in entries:
                relative = prefix + item.name
                if item.is_dir(follow_symlinks=False):
                    if item.name.casefold() not in SKIP_DIRS and not (
                        hasattr(item, 'is_junction') and item.is_junction()
                    ):
                        pending.append((item.path, relative + '/'))
                else:
                    yield relative, item


def control_files(project_id, name, include=None):
    """The starter protocol files for a project, as (path, text) pairs."""
    project = {'type': 'project', 'id': project_id, 'name': name}
    if include is not None:
        project['scan'] = {'include': include}
    issues = validate_record(project)
    if issues:
        raise ValueError(issues[0][1])
    return list(zip(CONTROL, ('# Project\n\n' + block([project]), '# Project agents\n', '# Priority tasks\n', '# Human decisions\n')))


def initialize(root, project_id=None, name=None, include=None):
    root = Path(root).resolve(strict=True)
    if not root.is_dir():
        raise ValueError('Choose an existing project directory.')
    key = project_id or re.sub(r'[^A-Za-z0-9_.-]+', '-', root.name.lower()).strip('.-_') or 'project'
    files = control_files(key, name or root.name, include)
    folder = safe_file(root, '.aiagentpm')
    folder.mkdir(exist_ok=True)
    created = []
    for path, content in files:
        target = safe_file(root, path)
        try:
            with target.open('x', encoding='utf-8', newline='\n') as stream:
                stream.write(content)
            created.append(path)
        except FileExistsError:
            pass
    return created
