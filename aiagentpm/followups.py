"""Follow-up tasks for review decisions that send work back.

Requesting changes closes the review and names a new task inside the same ledger decision, so one
file changes. The index derives that task. A task with the same ID in the repository takes precedence.
"""

import json
from collections import defaultdict

from .protocol import ID, json_dump

MARK = '"follow_up_task"'


def proposal(task_id, operation, response):
    """The follow-up to record with a request for changes."""
    suffix = '-changes-' + (operation.removeprefix('decision-').replace('-', '')[:8] or operation[:8])
    title = next((line.strip() for line in response.splitlines() if line.strip()), 'Make the requested changes')
    return {'id': task_id[:160 - len(suffix)] + suffix, 'title': title[:160]}


def read(decision):
    """Return (new ID, title) for a valid follow-up in a decision, else None. Repository data is untrusted."""
    item = decision.get('follow_up_task')
    if decision.get('action') != 'request_changes' or not isinstance(item, dict):
        return None
    key, title = item.get('id'), item.get('title')
    if not isinstance(key, str) or not ID.fullmatch(key) or not isinstance(title, str) or not title.strip():
        return None
    return None if key == decision.get('task_id') else (key, title.strip()[:160])


def widen(db, repo, dirty):
    """Keep an incremental rebuild consistent between a decision, the reviewed task and its follow-up."""
    rows = db.execute("""SELECT id,payload FROM ledger WHERE repo=? AND instr(payload,?)
        UNION ALL SELECT id,payload FROM pending_writes WHERE repo=? AND instr(payload,?)""",
                      (repo, MARK, repo, MARK)).fetchall()
    neighbors = defaultdict(set)
    for row in rows:
        data = json.loads(row['payload'])
        if found := read(data):
            linked = {('decision', row['id']), ('task', data['task_id']), ('task', found[0])}
            for key in linked:
                neighbors[key].update(linked)
    result = set(dirty)
    todo = list(result)
    while todo:
        for key in neighbors.get(todo.pop(), ()):
            if key not in result:
                result.add(key)
                todo.append(key)
    return result


def derive(chosen, events, state):
    """Add missing tasks from canonical decisions. Explicit task definitions always win."""
    decisions = [row for rows in events.values() for row in rows
                 if row['data']['type'] == 'decision' and read(row['data'])]
    # Oldest first, so a follow-up to a follow-up finds the task it continues.
    for row in sorted(decisions, key=lambda row: (row['at'], row['id'])):
        data, (key, title) = row['data'], read(row['data'])
        if ('task', key) in chosen:
            continue
        base = chosen.get(('task', data['task_id']))
        if base and base['data']['project_id'] != data['project_id']:
            continue
        prior = [event for event in events[data['task_id']] if event['at'] <= row['at']
                 and event['data']['project_id'] == data['project_id']]
        original = state(base, prior) if base else {}
        task = {'type': 'task', 'id': key, 'project_id': data['project_id'], 'title': title,
                'status': 'todo', 'priority': original.get('priority') or 'P2',
                'description': data.get('response', ''), 'created_at': data['resolved_at'],
                'related_task_ids': [data['task_id']]}
        for field in ('assigned_to', 'requested_by'):
            if original.get(field):
                task[field] = original[field]
        chosen[('task', key)] = dict(row) | {'type': 'task', 'id': key, 'task_id': None,
                                             'data': task, 'payload': json_dump(task)}
