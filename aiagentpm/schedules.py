"""When a scheduled agent's next report is due, from its record and its own reporting history.

A quiet agent may have run without reporting. Nothing here claims that a run failed, and
schedule descriptions written in prose are never interpreted.
"""

from datetime import UTC, datetime, timedelta, timezone
from itertools import islice
from zoneinfo import ZoneInfo

FIELDS = ((0, 59), (0, 23), (1, 31), (1, 12), (0, 7))
MONTHS = {name: i for i, name in enumerate('jan feb mar apr may jun jul aug sep oct nov dec'.split(), 1)}
WEEKDAYS = {name: i for i, name in enumerate('sun mon tue wed thu fri sat'.split())}
EARLY = timedelta(minutes=10)
CRON_GRACE = 120
LISTED = 50


def cron(value):
    """Parse a five-field cron expression. Return None for anything else."""
    parts = value.lower().split() if isinstance(value, str) and len(value) < 200 else ()
    if len(parts) != 5:
        return None
    fields = []
    try:
        for part, (low, high), names in zip(parts, FIELDS, ({}, {}, {}, MONTHS, WEEKDAYS)):
            chosen = set()
            for item in part.split(','):
                span, _, step = item.partition('/')
                first, dash, last = span.partition('-')
                if span == '*':
                    start, stop = low, high
                else:
                    start = names[first] if first in names else int(first)
                    stop = (names[last] if last in names else int(last)) if dash else high if step else start
                step = int(step) if '/' in item else 1
                if not low <= start <= stop <= high or step < 1:
                    return None
                chosen.update(range(start, stop + 1, step))
            fields.append(chosen)
    except ValueError:
        return None
    minutes, hours, days, months, weekdays = fields
    # Cron matches either day field when both are restricted.
    either = not parts[2].startswith('*') and not parts[4].startswith('*')
    return sorted(minutes), sorted(hours), days, months, {day % 7 for day in weekdays}, either


def expressions(schedule):
    """Read schedule.cron and the cron of each named mode."""
    modes = schedule.get('modes')
    values = [schedule.get('cron')] + [mode.get('cron') for mode in modes if isinstance(mode, dict)] \
        if isinstance(modes, list) else [schedule.get('cron')]
    return [parsed for parsed in map(cron, values) if parsed]


def zone(schedule, runs):
    """Use the declared zone, or the offset the agent reports in when this computer lacks zone data."""
    name = schedule.get('timezone')
    if name in ('UTC', 'Etc/UTC', 'GMT', 'Etc/GMT'):
        return UTC
    try:
        if name:
            return ZoneInfo(name)
    except (TypeError, ValueError, OSError, LookupError):
        pass
    for run in runs:
        offset = datetime.fromisoformat(run['started_at']).utcoffset()
        if offset:
            return timezone(offset)
    return None


def slots(parsed, start, zone_info):
    """Yield scheduled times after start, oldest first, for up to 400 days."""
    first = start.astimezone(zone_info).date()
    for offset in range(400):
        day = first + timedelta(days=offset)
        times = set()
        for minutes, hours, days, months, weekdays, either in parsed:
            in_month, in_week = day.day in days, day.isoweekday() % 7 in weekdays
            if day.month in months and ((in_month or in_week) if either else (in_month and in_week)):
                times.update((hour, minute) for hour in hours for minute in minutes)
        for hour, minute in sorted(times):
            found = datetime(day.year, day.month, day.day, hour, minute, tzinfo=zone_info).astimezone(UTC)
            if found > start:
                yield found


def usual_gap(runs):
    """Longest recent gap between days with a report, once there is enough history."""
    days = sorted({datetime.fromisoformat(run['indexed_time']).date() for run in runs})[-11:]
    return max((b - a).days for a, b in zip(days, days[1:])) if len(days) >= 5 else None


def expectation(schedule, runs, now):
    """Return the next report time with its basis, or None. Runs are newest first.

    detect_missing turns off interval checks only. A declared cron time is a fact about the job,
    and a long silence is measured against the agent's own history.
    """
    if schedule.get('type') != 'scheduled':
        return None
    latest = datetime.fromisoformat(runs[0]['indexed_time']) if runs else None
    grace = timedelta(minutes=schedule.get('grace_minutes', 0))
    hours = schedule.get('expected_interval_hours')
    if hours and schedule.get('detect_missing', True):
        first = schedule.get('first_expected_at')
        expected = latest + timedelta(hours=hours) if latest else datetime.fromisoformat(first) if first else None
        return {'basis': 'interval', 'expected': expected, 'due': expected + grace} if expected else None
    if not latest:
        return None
    parsed = expressions(schedule)
    zone_info = zone(schedule, runs) if parsed else None
    if zone_info:
        grace = timedelta(minutes=schedule.get('grace_minutes', CRON_GRACE))
        upcoming = slots(parsed, latest + EARLY, zone_info)
        expected = next(upcoming, None)
        if expected is None:
            return None
        unreported = [expected] if now > expected + grace else []
        if unreported:
            for found in islice(upcoming, LISTED - 1):
                if now <= found + grace:
                    break
                unreported.append(found)
        return {'basis': 'cron', 'expected': expected, 'due': expected + grace, 'unreported': unreported}
    gap = usual_gap(runs)
    if gap is None:
        return None
    due = latest + timedelta(days=max(2, gap * 1.5))
    return {'basis': 'history', 'expected': due, 'due': due, 'usual_gap_days': gap}


def streak(runs, statuses):
    """Count the latest consecutive runs with one of these statuses."""
    count = 0
    for run in runs:
        if run['status'] not in statuses:
            break
        count += 1
    return count
