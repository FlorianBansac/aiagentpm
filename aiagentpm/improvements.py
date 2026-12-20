"""Private experiments, project scorecards and evidence-based suggestions."""

import hashlib
import json
import uuid
from collections import defaultdict
from datetime import datetime, timedelta

from .protocol import now_iso, number, iso, json_dump
from .metrics import configured_metrics, observations


def scorecards(db, projects, stamp):
    """Compare two complete seven-day periods using the project's own aggregations."""
    end = datetime.fromisoformat(stamp).replace(hour=0, minute=0, second=0, microsecond=0)
    week = timedelta(days=7)
    start, middle, stop = (iso(day.isoformat()) for day in (end - 2*week, end - week, end))
    events = defaultdict(lambda: [[], []])
    single_repo = next(iter(projects)) if len(projects) == 1 else None
    for repo, event in observations(db, single_repo, start, stop):
        if repo in projects:
            period = 0 if event['indexed_time'] < middle else 1
            events[repo][period].append(event)
    cards = {}
    for repo, project in projects.items():
        previous, recent = [configured_metrics(project, rows)[0] for rows in events[repo]]
        metrics = {}
        for before, after in zip(previous, recent):
            key = after['id']
            metrics[key] = {k: after[k] for k in ('label', 'unit', 'aggregation', 'value', 'samples')}
            metrics[key].update(previous=before['value'], previous_samples=before['samples'],
                                start=middle[:10], end=(end - timedelta(days=1)).date().isoformat())
        goals = {g['id']: {k: g.get(k) for k in ('id','title','metric','status','target','comparison')}
                 for g in project.get('goals', []) if isinstance(g, dict)}
        cards[repo] = dict(project_id=project['id'], metrics=metrics, goals=goals)
    return cards


def reading(card, details):
    metric = card['metrics'].get(details['metric'])
    if metric and all(metric[k] == details['baseline'][k] for k in ('unit', 'aggregation')):
        return metric
    return None


def overview(database, projects):
    with database.open() as db:
        db.execute('BEGIN')
        cards = scorecards(db, projects, now_iso())
        saved = []
        for row in db.execute('SELECT * FROM improvements ORDER BY updated_at DESC'):
            if row['repo'] not in projects and row['repo'] is not None:
                continue
            item = dict(row)
            details = item['details'] = json.loads(item['details'])
            card = cards.get(item['repo'])
            if card and details.get('project_id') and details['project_id'] != card['project_id']:
                continue
            if card and details.get('metric') and not item['result']:
                details['current'] = reading(card, details)
            saved.append(item)
        learnings = [json.loads(row['payload']) | {'repo': row['repo'], 'line': row['line']}
                     for row in db.execute("SELECT repo,payload,line FROM entities WHERE type='learning' ORDER BY at DESC,id DESC")
                     if row['repo'] in projects]
    for repo, project in projects.items():
        connection = project['repository']
        cards[repo].update(destination=connection['branch'] if connection['kind'] != 'local' else None,
                           writable=bool(connection['write_enabled']))
    return cards, saved, learnings


def suggestions(database, projects, roster, data, agent_filter=None):
    """Reuse the exact runs and metric samples in the visible performance report."""
    ideas = []
    assignments = {(a['repo'],agent['id']):a for agent in roster['items'] for a in agent['assignments']}

    def suggest(area, key, title, evidence, plan, page, agent=None, task=None):
        ident = json.dumps([repo,key,agent])
        ideas.append({'id':hashlib.sha256(ident.encode()).hexdigest(), 'repo':repo,
                      'area':area, 'title':title[:300], 'evidence':evidence[:2000], 'plan':plan[:2000],
                      'page':page, 'agent':agent, 'task':task})

    for project in projects:
        repo = project['repo']
        for task in data[repo].get('improvement_tasks',()):
            suggest('Project idea','task:'+task['id'],task['title'],
                    'Open improvement task '+task['id']+'.',
                    str(task.get('description') or 'Agree on a baseline and a measurable change to try.'),
                    'task',task=task['id'])
        for (source,agent), assignment in assignments.items():
            if source!=repo or agent_filter and agent_filter!=agent or assignment['health'] in ('retired','paused'):
                continue
            schedule = assignment.get('schedule') or {}
            scheduled = schedule.get('type')=='scheduled'
            hours = schedule.get('expected_interval_hours')
            name = assignment['name']
            recent = sorted(data[repo]['agent_runs'].get(agent,()), key=lambda r:iso(r['started_at']), reverse=True)[:10]
            failures = sum(run['status'] in ('failed','error') for run in recent)
            if failures>=2:
                suggest('Scheduled jobs' if scheduled else 'Agents','failures','Review repeated failures for '+name,
                        f'{failures} of the latest {len(recent)} matching runs reported a failure.',
                        'Compare the failed runs with the last success. Test one change and compare the next ten runs.',
                        'agent',agent)
            if not scheduled:
                continue
            long_runs = sum(1 for run in recent if hours and number(run.get('duration_seconds'))
                            and run['duration_seconds']>=hours*3600)
            if long_runs>=2:
                suggest('Scheduled jobs','interval','Check the interval for '+name,
                        f'{long_runs} runs lasted at least the reporting interval of {hours:g} hours.',
                        'Check actual start times for overlap. Test smaller batches or a longer interval if jobs compete.',
                        'agent',agent)
            if assignment['missed']:
                suggest('Scheduled jobs','late','Check reporting for '+name,
                        'The expected report is overdue. Execution status is unknown.',
                        'Check the job history, time zone and report path before changing the schedule.',
                        'agent',agent)
            elif not hours and not assignment['report_basis'] and schedule.get('detect_missing', True):
                suggest('Scheduled jobs','schedule','Clarify the cadence for '+name,
                        'The job is scheduled without an expected reporting interval.',
                        'Compare its cron schedule with reporting frequency. Set an interval only for regular reports.',
                        'agent',agent)
        for agent in roster['items']:
            key = agent['id']
            if agent['identity_conflict'] and (repo,key) in assignments and (not agent_filter or key==agent_filter):
                suggest('Agents','identity','Review the shared identity for '+key,
                        'Connected repositories disagree about this agent’s name or platform.',
                        'Compare the assignments. Align the registry if they refer to the same agent, or separate the IDs.',
                        'agent',key)
        orphaned = [i for i in roster['issues'] if i['code']=='APM-204' and i['repo']==repo]
        if orphaned and not agent_filter:
            suggest('Agents','succession','Clarify responsibility for open work',
                    'Retired agents have open tasks without a successor, including '+orphaned[0]['record_id']+'.',
                    'Review the remaining work and identify a successor or reassign the tasks.',
                    'settings')
        for agent,runs in data[repo]['agent_runs'].items():
            if agent and runs and (repo,agent) not in assignments:
                suggest('Agents','unknown','Clarify who owns '+agent,
                        f'{len(runs)} matching runs reference an unregistered agent ID.',
                        'Verify the identity and document its role or correct the ID in the runtime export.',
                        'tracking',agent)
        if agent_filter:
            continue
        costs = project['usage']['coverage'].get('cost',0)
        if project['runs']>=2 and costs<project['runs']:
            suggest('Data collection','cost','Check cost coverage',
                    f"Cost reported for {costs} of {project['runs']} matching runs.",
                    'If cost matters, include the existing provider cost and currency in the runtime export.',
                    'tracking')
        gaps = [m['label'] for m in project['metrics'] if not m['samples'] and m['aggregation']!='rate']
        if gaps:
            suggest('Data collection','metrics','Check missing outcome data',
                    'No matching observations for '+', '.join(gaps[:5])+'.',
                    'Check the selected period, source coverage, field names and units before interpreting the result.',
                    'project')

    with database.open() as db:
        if not agent_filter:
            for row in db.execute("""SELECT p.repo,j.value AS path FROM entities p,
                    json_each(p.payload,'$.scan.run_logs') j WHERE p.type='project'
                    AND NOT EXISTS (SELECT 1 FROM source_files f WHERE f.repo=p.repo
                    AND f.path=j.value AND f.digest IS NOT NULL) ORDER BY p.repo,j.value"""):
                repo = row['repo']
                if repo in data:
                    suggest('Repository','path:'+row['path'],'Check a configured run log',
                            row['path']+' is configured but was not indexed.',
                            'Compare the export location with the scan paths and exclusions. Check log rotation and size.',
                            'tracking')
            groups = defaultdict(list)
            for row in db.execute("""SELECT repo,path,diagnostics FROM source_files
                    WHERE diagnostics!='[]' ORDER BY repo,path"""):
                if row['repo'] in data:
                    groups[row['repo']].append(row)
            for repo,files in groups.items():
                first = files[0]
                issue = json.loads(first['diagnostics'])[0]
                location = first['path']
                count = len(files)
                plan = ('Fix the invalid JSON at the reported line, then validate the project.' if issue['code']=='APM-001'
                        else issue['message'])
                suggest('Repository','diagnostics','Review repository evidence',
                        f"{count} {'file' if count==1 else 'files'} with diagnostics. First finding in {location} ({issue['code']}).",
                        plan, 'settings')
    priority = {'Project idea':0, 'Scheduled jobs':1, 'Agents':2, 'Repository':3}
    ideas.sort(key=lambda idea:priority.get(idea['area'],4))
    return ideas


def project_card(db, repo, stamp):
    row = db.execute("SELECT payload FROM entities WHERE repo=? AND type='project'", (repo,)).fetchone()
    if not row:
        raise LookupError('Sync this project before tracking an experiment.')
    return scorecards(db, {repo: json.loads(row[0])}, stamp)[repo]


def save(database, body):
    """Save an experiment baseline once. Outcomes are explicit local notes."""
    def field(name, limit, required=True):
        value = body.get(name,'')
        if not isinstance(value,str) or len(value)>limit or (required and not value.strip()):
            raise ValueError(f'Check {name} (up to {limit} characters).')
        return value.strip()

    with database.open(write=True) as db:
        mode = body.get('action')
        stamp = now_iso()
        if mode=='track':
            key = field('id',64,False) or uuid.uuid4().hex
            repo = body.get('repo') or None
            details = {'started_at': stamp, 'learning_id': 'learning-' + uuid.uuid4().hex}
            metric, goal = field('metric',160,False), field('goal',160,False)
            if repo:
                card = project_card(db, repo, stamp)
                details['project_id'] = card['project_id']
                if goal:
                    if goal not in card['goals']:
                        raise ValueError('Choose a goal from this project.')
                    details.update(goal=goal, goal_title=card['goals'][goal]['title'])
                if metric:
                    if metric not in card['metrics']:
                        raise ValueError('Choose a metric from this project.')
                    details.update(metric=metric, baseline=card['metrics'][metric])
            elif metric or goal:
                raise ValueError('Select a project to track a goal or metric.')
            db.execute("""INSERT INTO improvements (id,repo,area,title,evidence,plan,result,updated_at,details)
                VALUES (?,?,?,?,?,?,NULL,?,?)
                ON CONFLICT(id) DO NOTHING""",
                (key, repo, field('area',80), field('title',300),field('evidence',2000,False),
                 field('plan',2000), stamp, json_dump(details)))
        elif mode=='finish':
            key = field('id',64)
            result = field('result',2000)
            row = db.execute('SELECT * FROM improvements WHERE id=?', (key,)).fetchone()
            if not row:
                raise LookupError('Improvement not found.')
            if row['result']:
                raise ValueError('This result was already recorded.')
            details = json.loads(row['details'])
            if row['repo']:
                card = project_card(db, row['repo'], stamp)
                if details.get('project_id') and details['project_id'] != card['project_id']:
                    raise ValueError('The project has changed. Check the connection.')
                if details.get('metric'):
                    details['current'] = reading(card, details)
            db.execute('UPDATE improvements SET result=?,updated_at=?,details=? WHERE id=?',
                       (result,stamp,json_dump(details),key))
        else:
            raise ValueError('Unknown improvement action.')
    return {'id':key}
