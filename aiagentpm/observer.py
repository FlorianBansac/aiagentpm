"""Local attention, cross-repository evidence, and tracking coverage."""

import json
from collections import defaultdict

from .protocol import SKILL_FILE, iso, now_iso
from .queries import page_opts

# Codes raised when a block or record is left out of the index.
SKIPPED = {'APM-001','APM-002','APM-003','APM-004','APM-005','APM-006','APM-104'}


def personal(database, body):
    """Keep personal review choices local, independent of shared task state."""
    repo, kind, key = (body.get(f) for f in ('repo','type','id'))
    if kind not in ('task','artifact','decision') or not all(isinstance(v,str) and v for v in (repo,key)):
        raise ValueError('Select a task, artifact or follow-up.')
    with database.open(write=True) as db:
        if not db.execute("SELECT 1 FROM entities WHERE repo=? AND type=? AND id=?", (repo,kind,key)).fetchone():
            raise LookupError('Record is no longer indexed.')
        db.execute('INSERT OR IGNORE INTO personal(repo,type,id) VALUES (?,?,?)', (repo,kind,key))
        if kind == 'decision':
            field, value = 'seen_at', now_iso()
        elif 'pinned' in body and type(body['pinned']) is bool:
            field, value = 'pinned', int(body['pinned'])
        elif 'remind_at' in body:
            field = 'remind_at'
            value = iso(body[field]) if body[field] is not None else None
        else:
            raise ValueError('Choose a bookmark or reminder.')
        db.execute(f'UPDATE personal SET {field}=? WHERE repo=? AND type=? AND id=?', (value,repo,kind,key))
    return {field:value}


def review_window(db, repo=None):
    row = db.execute("""SELECT count(*) AS changes,max(f.indexed_at) AS until
        FROM source_files f JOIN repositories r ON f.repo=r.id
        WHERE f.digest IS NOT NULL AND f.indexed_at>r.reviewed_at AND (? IS NULL OR r.id=?)""",
        (repo,repo)).fetchone()
    since = db.execute("SELECT max(reviewed_at) FROM repositories WHERE ? IS NULL OR id=?",
                       (repo,repo)).fetchone()[0]
    return dict(row) | {'since':since or ''}


def attention_summary(db, repo=None):
    now = now_iso()
    reminders = [dict(r) for r in db.execute("""SELECT p.repo,p.type,p.id,e.name,p.remind_at AS due
        FROM personal p JOIN entities e USING(repo,type,id) WHERE p.remind_at IS NOT NULL""")]
    for r in db.execute("""SELECT l.repo,l.id,l.task_id,t.name,json_extract(l.payload,'$.follow_up_at') AS due
        FROM ledger l JOIN entities t ON t.repo=l.repo AND t.type='task' AND l.task_id=t.id
        AND t.project=json_extract(l.payload,'$.project_id')
        LEFT JOIN personal p ON p.repo=l.repo AND p.type='decision' AND p.id=l.id
        WHERE p.seen_at IS NULL AND json_extract(l.payload,'$.follow_up_at') IS NOT NULL"""):
        reminders.append({'repo':r['repo'], 'id':r['task_id'], 'name':r['name'], 'type':'task',
                          'decision':r['id'], 'due':iso(r['due'])})
    reminders.sort(key=lambda item:item['due'])
    if repo:
        reminders = [item for item in reminders if item['repo']==repo]
    return review_window(db,repo) | {'reminders':reminders, 'due':sum(r['due']<=now for r in reminders), 'now':now}


def rejected_records(db):
    """Count records skipped by validation, with the most recent correction to make."""
    found = {}
    for row in db.execute("""SELECT repo,path,indexed_at,diagnostics FROM source_files
            WHERE diagnostics!='[]' ORDER BY indexed_at DESC,path DESC"""):
        issues = [i for i in json.loads(row['diagnostics']) if i['code'] in SKIPPED]
        if not issues:
            continue
        item = found.setdefault(row['repo'], {'repo':row['repo'], 'records':0, 'files':0, 'path':row['path'],
                                              'fixes':list(dict.fromkeys(i['message'] for i in issues))[:3]})
        item['records'] += len({(i['line'],i['record_id']) for i in issues})
        item['files'] += 1
    return list(found.values())


def latest_reports(agents):
    """Quote each active assignment's last run. Prose is never read as a request or a decision."""
    reports = []
    for agent in agents:
        for a in agent['assignments']:
            run = a['latest_run']
            if run and a['health'] not in ('paused','retired'):
                reports.append({'repo':a['repo'], 'agent':agent['id'], 'name':agent['name'], 'project':a['project_name'],
                                'run':run['id'], 'at':run['indexed_time'], 'status':run['status'],
                                'next_steps':(run.get('next_steps') or '').strip()[:1500]})
    return sorted(reports, key=lambda r:r['at'], reverse=True)


def agent_checks(agents):
    """List assignments whose reports deserve a look, longest silence first."""
    checks = [a['check'] | {'repo':a['repo'], 'agent':agent['id'], 'name':agent['name'], 'project':a['project_name'],
                            'run':a['latest_run']['id'] if a['latest_run'] else None}
              for agent in agents for a in agent['assignments'] if a['check']]
    return sorted(checks, key=lambda c:(not c['failed'], not c['missed'], c['last_report'] or ''))


def mark_reviewed(database, through, repo=None):
    """Advance only the visible scope, never clearing changes indexed after the snapshot."""
    through = iso(through)
    with database.open(write=True) as db:
        limit = db.execute("""SELECT max(indexed_at) FROM source_files
            WHERE digest IS NOT NULL AND (? IS NULL OR repo=?)""", (repo,repo)).fetchone()[0]
        if not limit or through > limit:
            raise ValueError('Refresh to review the latest observations.')
        db.execute("""UPDATE repositories SET reviewed_at=? WHERE reviewed_at<?
                      AND (? IS NULL OR id=?)""", (through,through,repo,repo))
    return {'through':through, 'repo':repo}


def change_counts(db, repo):
    """Count distinct records with changed content, even when a log is rewritten."""
    counts = {}
    for row in db.execute("""SELECT type,count(*) AS n FROM (
        SELECT DISTINCT s.repo,s.type,s.id
        FROM repositories r JOIN source_files f ON f.repo=r.id
        JOIN source_records s ON s.repo=f.repo AND s.path=f.path
        WHERE (? IS NULL OR r.id=?) AND f.indexed_at>r.reviewed_at
        AND coalesce(s.observed_at,f.indexed_at)>r.reviewed_at
        AND s.type IN ('task','task_update','run','artifact','decision')
        AND (s.type!='decision' OR EXISTS (SELECT 1 FROM ledger l
            WHERE l.repo=s.repo AND l.id=s.id AND l.payload=s.payload))
    ) GROUP BY type""", (repo,repo)):
        counts[row['type']] = row['n']
    return counts


def activity(database, opts):
    """Use observed changes for catching up and reported times for the timeline."""
    mode = opts.get('mode','changes')
    limit,page = page_opts(opts)
    with database.open() as db:
        db.execute('BEGIN')
        repo = opts.get('repo') or None
        summary = attention_summary(db,repo)
        params, filters = [], []
        if opts.get('repo'):
            filters.append('e.repo=?')
            params.append(opts['repo'])
        if mode in ('changes','files'):
            source = 'source_files e'
            fields = """e.repo,e.path AS id,e.indexed_at AS at,coalesce(e.title,e.path) AS name,
                        'file' AS type,e.path, NULL AS status,NULL AS task_id"""
            filters.append('e.digest IS NOT NULL')
            if mode == 'changes':
                source += ' JOIN repositories r ON r.id=e.repo'
                filters.append('e.indexed_at>r.reviewed_at')
                if summary['changes'] and not opts.get('q'):
                    summary['counts'] = change_counts(db,repo)
        else:
            source = 'entities e'
            fields = """e.repo,e.id,e.at,e.name,e.type,e.path,e.status,
                        json_extract(e.payload,'$.task_id') AS task_id"""
            if mode == 'bookmarks':
                source += ' JOIN personal p USING(repo,type,id)'
                filters.append('p.pinned=1')
            elif mode == 'decisions':
                filters.append("e.type='decision'")
            elif mode == 'timeline':
                filters.append("e.type IN ('task','run','artifact','decision','event','task_update')")
            else:
                raise ValueError('Unknown activity type.')
            filters.append("""(e.type!='decision' OR EXISTS
                    (SELECT 1 FROM ledger l WHERE l.repo=e.repo AND l.id=e.id))""")
            fields += """,CASE WHEN e.type='decision' THEN json_extract(e.payload,'$.action')
                               WHEN e.type='event' THEN json_extract(e.payload,'$.metric')
                               WHEN e.type='run' THEN json_extract(e.payload,'$.summary') END AS description"""
        if opts.get('q'):
            filters.append("instr(lower(e.path || ' ' || " +
                           ("coalesce(e.title,'')" if mode in ('changes','files') else "e.payload") + "),lower(?))>0")
            params.append(opts['q'][:300])
        clause = ' FROM ' + source + ' WHERE ' + ' AND '.join(filters)
        total = db.execute('SELECT count(*)' + clause,params).fetchone()[0]
        rows = db.execute('SELECT ' + fields + clause + ' ORDER BY at DESC,e.repo,id LIMIT ? OFFSET ?',
                          [*params, limit,(page-1)*limit])
        items = [dict(row) for row in rows]
    return {'items':items, 'limit':limit,'page':page,'total':total,'review':summary}


def tracking(queries):
    """Show what was actually reported. Never auto-register an inferred identity."""
    with queries.database.open() as db:
        db.execute('BEGIN')
        projects = {r['repo']:json.loads(r['payload']) for r in db.execute("SELECT repo,payload FROM entities WHERE type='project'")}
        agents = {(r['repo'],r['id']):json.loads(r['payload']) for r in db.execute("SELECT repo,id,payload FROM entities WHERE type='agent'")}
        stats = defaultdict(dict)
        for r in db.execute("""SELECT repo,agent,type,count(*) AS n,max(at) AS latest,
                sum(CASE WHEN type='run' AND json_type(payload,'$.usage')='object'
                    AND EXISTS(SELECT 1 FROM json_each(payload,'$.usage') WHERE type IN ('integer','real')) THEN 1 ELSE 0 END) AS usage
                FROM entities WHERE type IN ('run','task','artifact') AND agent IS NOT NULL GROUP BY repo,agent,type"""):
            stats[r['repo'],r['agent']][r['type']] = dict(r)
        sources = {r['repo']:dict(r) for r in db.execute("""SELECT repo,count(*) AS files,max(indexed_at) AS observed
                      FROM source_files WHERE digest IS NOT NULL GROUP BY repo""")}
        paths = {(r['repo'],r['path']) for r in db.execute("SELECT repo,path FROM source_files WHERE digest IS NOT NULL")}
        skills = {(r['repo'],r['path']) for r in db.execute("""SELECT repo,json_extract(payload,'$.path') AS path
                      FROM entities WHERE type='skill'""")}
        storage = db.execute('PRAGMA page_size').fetchone()[0] * db.execute('PRAGMA page_count').fetchone()[0]
        repos = []
        for repo in db.execute('SELECT * FROM repositories ORDER BY id'):
            key = repo['id']
            project = projects.get(key,{})
            logs = project.get('scan',{}).get('run_logs',[])
            repos.append({'repo':key, 'group':project.get('project_group'), 'status':repo['status'],
                          'synced_at':repo['synced_at'], 'revision':repo['revision'], **sources.get(key,{}),
                          'missing_logs':[path for path in logs if (key,path) not in paths]})
    assignments = []
    for scope in sorted(agents.keys() | stats.keys()):
        repo, key = scope
        agent, evidence = agents.get(scope,{}), stats[scope]
        runs = evidence.get('run',{})
        assignments.append({'id':key,'repo':repo,'name':agent.get('name',key),'registered':bool(agent),
                            'teams':agent.get('teams',[]),'swarms':agent.get('swarms',[]),
                            'latest':runs.get('latest'),'usage':runs.get('usage',0),
                            **{kind:evidence.get(kind,{}).get('n',0) for kind in ('run','task','artifact')}})
    return {'repositories':repos, 'assignments':assignments, 'storage':storage,
            'skills':[{'repo':repo, 'path':path, 'missing':(repo,path) not in paths}
                      for repo,path in sorted(paths ^ skills) if SKILL_FILE.search(path)]}
