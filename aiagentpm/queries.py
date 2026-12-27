"""Read models for the dashboard and CLI."""

import json
import re
from collections import defaultdict
from datetime import UTC, date, datetime, timedelta
from pathlib import Path

from .briefs import brief_path, claims, uses
from .briefs import status as agent_status
from .database import entity
from .profiles import custom_names, decoded
from .protocol import CONTROL, STATUSES, iso, now_iso, number
from .repositories import github_file, local_branches
from .schedules import expectation, streak

OPEN = "status NOT IN ('completed','cancelled')"
SUCCESS = ('completed', 'success', 'succeeded')
FAILURE = ('failed', 'error')
PARTIAL_RUNS = 3
# Goals shown on Home, in this order. Text goals have unknown status.
CURRENT_GOALS = ('active', 'unknown', 'proposed')
RECENT_RUNS = 200
HEALTH = {'normal': 'Reporting normally', 'failed': 'Reported failure', 'missed': 'Missing expected report',
          'human': 'Human action required', 'unknown': 'Reporting unknown', 'manual': 'Manual',
          'paused': 'Paused', 'retired': 'Retired'}
TERMINAL = {'completed', 'cancelled'}
FILTERS = {'repo': 'repo', 'project': 'project', 'kind': 'kind', 'agent': 'agent', 'priority': 'priority',
           'status': 'status', 'model': 'model'}
DATES = {'created': 'created', 'due': 'due', 'handoff': 'handoff', 'updated': 'at'}
SORTS = {
    'priority': 'COALESCE(priority,\'P2\'),COALESCE(due,handoff,created,\'9999\')',
    'due': 'due IS NULL,due,handoff',
    'handoff': 'handoff IS NULL,handoff,due',
    'created': 'created IS NULL,created DESC',
    'updated': 'at DESC',
    'title': 'name COLLATE NOCASE',
}
TASK_ORDER = """CASE WHEN human=1 AND priority='P0' THEN 0
    WHEN priority IN ('P0','P1') AND due<? THEN 1
    WHEN priority IN ('P0','P1') THEN 2 ELSE 3 END,
    COALESCE(due,handoff,created,'9999'),COALESCE(priority,'P2')"""


def memberships(agent):
    return [prefix + name for field,prefix in [('teams','Team · '),('swarms','Swarm · ')] for name in agent.get(field, [])]


def checked_date(value):
    if not isinstance(value, str) or not re.fullmatch(r'\d{4}-\d{2}-\d{2}', value):
        raise ValueError('Use calendar dates in YYYY-MM-DD format.')
    return date.fromisoformat(value)


def date_value(value, end=False, offset=0):
    parsed = checked_date(value)
    local = datetime.combine(parsed, datetime.min.time()) + timedelta(minutes=offset)
    if end:
        local += timedelta(days=1)
    return iso(local.replace(tzinfo=UTC).isoformat())


def use_offset(opts):
    try:
        offset = int(opts.get('offset', 0))
    except (ValueError, TypeError) as exc:
        raise ValueError('Invalid timezone offset.') from exc
    if not -840 <= offset <= 840:
        raise ValueError('Invalid timezone offset.')
    return offset


def page_opts(opts):
    try:
        limit = int(opts.get('limit', 50))
        offset = int(opts.get('page', 1))
    except (ValueError, TypeError) as exc:
        raise ValueError('Use integer pagination values.') from exc
    if not 1 <= limit <= 200 or not 1 <= offset <= 1000000:
        raise ValueError('Page must be positive and limit must be between 1 and 200.')
    return limit, offset


def search_phrase(value):
    return ' AND '.join('"' + term + '"*' for term in re.findall(r'[^\W_]+', value, flags=re.UNICODE)[:20])


def temporal_status(agent, runs, *, now=None):
    """Compare the schedule with reported runs, newest first. A missing report is not a failed run."""
    now = now or datetime.now(UTC)
    report = expectation(agent.get('schedule', {}), runs, now)
    missed = bool(report and now > report['due'])
    if runs and runs[0]['status'] in FAILURE:
        state = 'failed'
    elif missed:
        state = 'missed'
    elif agent.get('schedule', {}).get('type') != 'scheduled':
        state = 'manual'
    elif runs and report:
        state = 'normal'
    else:
        state = 'unknown'
    return state, report, missed


def needs_check(runs, report, missed):
    """Say why an agent deserves a look, using only its schedule and reported runs."""
    failed, partial = streak(runs, FAILURE), streak(runs, ('partial',))
    if not (missed or failed or partial >= PARTIAL_RUNS):
        return None
    check = {'failed': failed, 'partial': partial if partial >= PARTIAL_RUNS else 0, 'missed': missed,
             'last_report': runs[0]['indexed_time'] if runs else None}
    if missed:
        check.update(basis=report['basis'], expected=iso(report['expected'].isoformat()),
                     usual_gap_days=report.get('usual_gap_days'),
                     unreported=[iso(time.isoformat()) for time in report.get('unreported', ())])
    return check


def project_description(project, metadata):
    project['github_metadata'] = metadata
    explicit = project.get('description')
    if isinstance(explicit, str) and explicit.strip():
        project['description_source'] = 'project'
    elif metadata.get('description'):
        project['description'] = metadata['description']
        project['description_source'] = 'github'
    else:
        project['description_source'] = 'unavailable'
    return project


class Queries:
    def __init__(self, service):
        self.service = service
        self.database = service.database

    def list(self, kind, opts=None):
        opts = opts or {}
        if kind not in ('task', 'artifact', 'run', 'event'):
            raise ValueError('Unsupported listing.')
        conditions, values = ['e.type=?'], [kind]
        for key, column in FILTERS.items():
            if opts.get(key) and opts[key] != 'all':
                conditions.append(f'e.{column}=?')
                values.append(opts[key])
        if kind == 'task' and opts.get('status', 'all' if opts.get('history') == '1' else 'open') == 'open':
            if 'e.status=?' in conditions:
                index = conditions.index('e.status=?')
                del conditions[index]
                del values[index]
            conditions.append("e." + OPEN)
        if opts.get('pinned') == '1':
            conditions.append("EXISTS(SELECT 1 FROM personal p WHERE p.repo=e.repo AND p.type=e.type AND p.id=e.id AND p.pinned=1)")
        if opts.get('overdue') == '1':
            conditions.extend(['e.due<?', 'e.' + OPEN])
            values.append(now_iso())
        if kind == 'task' and opts.get('attention') == '1':
            conditions.append("(e.human=1 OR e.status='blocked')")
        if opts.get('human') == '1':
            conditions.append('e.human=1')
        if opts.get('important') == '1':
            conditions.append("(json_extract(e.payload,'$.important')=1 OR e.status IN ('important','needs_review'))")
        for key, column in DATES.items():
            for edge, operator in (('from', '>='), ('to', '<')):
                value = opts.get(f'{key}_{edge}')
                if value:
                    conditions.append(f'e.{column}{operator}?')
                    values.append(date_value(value, end=edge == 'to', offset=use_offset(opts)))
        keyword = opts.get('q', '').strip()[:300]
        cte = ''
        cte_values = []
        if keyword:
            phrase = search_phrase(keyword)
            if phrase and self.database.fts and kind in ('task', 'artifact'):
                cte = 'WITH hits AS MATERIALIZED (SELECT repo,type,id FROM search_index WHERE search_index MATCH ?) '
                cte_values = [phrase]
                conditions.append("""((e.repo,e.id) IN (SELECT repo,id FROM hits WHERE type=?)
                    OR (e.repo,e.agent) IN (SELECT repo,id FROM hits WHERE type='agent')
                    OR (e.repo,e.path) IN (SELECT repo,id FROM hits WHERE type='report'))""")
                values.append(kind)
            else:
                like = '%' + keyword.replace('\\', '\\\\').replace('%', '\\%').replace('_', '\\_') + '%'
                conditions.append("""(e.name LIKE ? ESCAPE char(92) OR e.path LIKE ? ESCAPE char(92)
                    OR json_extract(e.payload,'$.description') LIKE ? ESCAPE char(92)
                    OR EXISTS(SELECT 1 FROM entities a WHERE a.repo=e.repo AND a.type='agent' AND a.id=e.agent
                        AND a.name LIKE ? ESCAPE char(92))
                    OR EXISTS(SELECT 1 FROM source_files f WHERE f.repo=e.repo AND f.path=e.path
                        AND f.title LIKE ? ESCAPE char(92)))""")
                values.extend([like] * 5)
        where = ' WHERE ' + ' AND '.join(conditions)
        sort = opts.get('sort')
        if sort and sort not in SORTS:
            raise ValueError('Choose a supported sort order.')
        default_task = kind == 'task' and not sort
        order = TASK_ORDER if default_task else SORTS.get(sort, 'at DESC')
        if default_task and opts.get('attention') == '1':
            order = 'human DESC,' + order
        limit, page = page_opts(opts)
        with self.database.open() as db:
            source = ' FROM entities e' + where
            count_column = ', count(*) OVER () AS total_results' if cte else ''
            rows = db.execute(cte + 'SELECT e.*' + count_column + source + ' ORDER BY ' + order +
                              ',repo,id LIMIT ? OFFSET ?', [*cte_values, *values, *([now_iso()] if default_task else []),
                                                            limit, (page - 1) * limit]).fetchall()
            if cte and rows:
                total = rows[0]['total_results']
            elif cte and page == 1:
                total = 0
            else:
                total = db.execute(cte + 'SELECT count(*)' + source, [*cte_values, *values]).fetchone()[0]
            items = self._enrich(db, rows, operations=kind == 'task')
        return {'items': items, 'total': total, 'page': page, 'limit': limit}

    def tools(self, opts=None):
        """Inventory scoped to a project and optionally an agent/runtime assignment."""
        opts = opts or {}
        conditions, values = ["type='tool'"], []
        if opts.get('repo'):
            conditions.append('repo=?')
            values.append(opts['repo'])
        with self.database.open() as db:
            rows = db.execute('SELECT * FROM entities WHERE ' + ' AND '.join(conditions) +
                              ' ORDER BY name COLLATE NOCASE,repo,id', values).fetchall()
            items = self._enrich(db, rows)
            agents = {(r['repo'], r['id']): r['name'] for r in db.execute("SELECT repo,id,name FROM entities WHERE type='agent'")}
        output = []
        keyword = opts.get('q', '').strip().casefold()
        for item in items:
            item['access'] = [grant | {'agent_name': agents.get((item['repo'], grant['agent_id']), grant['agent_id']),
                                      'registered': (item['repo'], grant['agent_id']) in agents}
                              for grant in item.get('access', [])]
            if opts.get('agent') and not any(g['agent_id'] == opts['agent'] for g in item['access']):
                continue
            if keyword and keyword not in str(item).casefold():
                continue
            output.append(item)
        return {'items': output, 'total': len(output)}

    def skills(self, opts=None):
        """Skill files found in connected repositories, with the agents that list them."""
        opts = opts or {}
        conditions, values = ["type='skill'"], []
        if opts.get('repo'):
            conditions.append('repo=?')
            values.append(opts['repo'])
        with self.database.open() as db:
            rows = db.execute('SELECT * FROM entities WHERE ' + ' AND '.join(conditions) +
                              ' ORDER BY name COLLATE NOCASE,repo,id', values).fetchall()
            items = self._enrich(db, rows)
            agents = defaultdict(list)
            for row in db.execute("SELECT repo,payload FROM entities WHERE type='agent' ORDER BY name COLLATE NOCASE"):
                agents[row['repo']].append(json.loads(row['payload']))
        output = []
        keyword = opts.get('q', '').strip().casefold()
        for item in items:
            users = [agent for agent in agents[item['repo']] if uses(agent, item)]
            item['agents'] = [{'id': agent['id'], 'name': agent.get('name') or agent['id']} for agent in users]
            item['shared'] = not users
            if opts.get('agent') and not (item['shared'] and any(a['id'] == opts['agent'] for a in agents[item['repo']])
                                          or any(a['id'] == opts['agent'] for a in item['agents'])):
                continue
            if keyword and keyword not in ' '.join((item['name'], item.get('description', ''), item['path'])).casefold():
                continue
            output.append(item)
        return {'items': output, 'total': len(output)}

    def search(self, keyword, repo=None):
        keyword = keyword.strip()[:300]
        if not keyword:
            return []
        with self.database.open() as db:
            phrase = search_phrase(keyword)
            filt, vals = (' AND s.repo=?', [repo]) if repo else ('', [])
            if phrase and self.database.fts:
                rows = db.execute("""SELECT s.repo,s.type,s.id,COALESCE(e.name,f.title) AS name,
                    COALESCE(e.path,f.path) AS path FROM search_index s
                    LEFT JOIN entities e ON e.repo=s.repo AND e.type=s.type AND e.id=s.id
                    LEFT JOIN source_files f ON s.type='report' AND f.repo=s.repo AND f.path=s.id
                    WHERE search_index MATCH ?""" + filt + ' ORDER BY rank LIMIT 60', [phrase, *vals]).fetchall()
            else:
                like = '%' + keyword.replace('\\', '\\\\').replace('%', '\\%').replace('_', '\\_') + '%'
                rows = db.execute("""SELECT * FROM (
                    SELECT repo,type,id,name,path FROM entities WHERE type IN ('task','agent','project','artifact')
                    AND (name LIKE ? ESCAPE char(92) OR path LIKE ? ESCAPE char(92) OR json_extract(payload,'$.description') LIKE ? ESCAPE char(92))
                    UNION ALL SELECT repo,'report',path,title,path FROM source_files
                    WHERE title IS NOT NULL AND (title LIKE ? ESCAPE char(92) OR path LIKE ? ESCAPE char(92))
                    ) s WHERE 1=1""" + filt + ' ORDER BY name LIMIT 60', [*[like] * 5, *vals]).fetchall()
            # Context is small relative to work records. Keep responses out of the
            # general full-text index and match only confirmed decisions.
            context = db.execute("""SELECT * FROM (
                SELECT e.repo,e.type,e.id,e.name,e.path,
                    e.name || ' ' || coalesce(json_extract(e.payload,'$.description'),'') AS body
                FROM entities e WHERE e.type IN ('tool','skill')
                UNION ALL
                SELECT e.repo,'goal',e.id,
                    CASE WHEN g.type='text' THEN g.value ELSE json_extract(g.value,'$.title') END,
                    e.path, CASE WHEN g.type='text' THEN g.value ELSE json_extract(g.value,'$.title') END
                FROM entities e,json_each(e.payload,'$.goals') g WHERE e.type='project'
                UNION ALL
                SELECT l.repo,'decision',l.task_id,t.name,l.path,
                    json_extract(l.payload,'$.action') || ' ' || coalesce(json_extract(l.payload,'$.response'),'')
                FROM ledger l JOIN entities t ON t.repo=l.repo AND t.type='task' AND t.id=l.task_id
                    AND t.project=json_extract(l.payload,'$.project_id')
                ) s WHERE instr(lower(body),lower(?))>0""" + filt +
                ' ORDER BY name,repo,id LIMIT 60', [keyword,*vals]).fetchall()
        extra = [{k: row[k] for k in ('repo','type','id','name','path')} for row in context]
        results = ([dict(row) for row in rows[:50]] + extra + [dict(row) for row in rows[50:]])[:60]
        # Local display names replace project names and can be searched too.
        with self.database.open() as db:
            names = custom_names(db)
            renamed = [dict(row) for row in db.execute("SELECT repo,'project' AS type,id,name,path FROM entities WHERE type='project'")
                       if row['repo'] in names and (not repo or row['repo'] == repo)]
        for item in results:
            if item['type'] == 'project' and item['repo'] in names:
                item['name'] = names[item['repo']]
        found = {(item['repo'], item['type'], item['id']) for item in results}
        for item in renamed:
            if keyword.casefold() in names[item['repo']].casefold() and (item['repo'], 'project', item['id']) not in found:
                results.insert(0, item | {'name': names[item['repo']]})
        return results[:60]

    def goals(self, repo):
        from .metrics import configured_metrics, observations
        project = self.detail('project', repo)
        with self.database.open() as db:
            db.execute('BEGIN')
            metrics = {m['id']: m for m in configured_metrics(project, (e for _, e in observations(db, repo)))[0]}
            refs = {(kind, key) for goal in project.get('goals', []) if isinstance(goal, dict)
                    for kind in ('task', 'artifact') for key in goal.get(kind + '_ids', [])}
            related = {}
            for kind, key in refs:
                row = db.execute('SELECT * FROM entities WHERE repo=? AND type=? AND id=?', (repo,kind,key)).fetchone()
                if row:
                    related[kind,key] = entity(row)
        items = []
        for raw in project.get('goals', []):
            goal = {'title': raw, 'legacy': True} if isinstance(raw, str) else dict(raw)
            metric = metrics.get(goal.get('metric'))
            value = metric['value'] if metric else None
            target, baseline = goal.get('target'), goal.get('baseline')
            goal.update(status=goal.get('status', 'unknown'), metric_details=metric, current_value=value,
                        progress_percent=None, target_met=None)
            if number(value) and number(target):
                goal['target_met'] = value <= target if goal.get('comparison') == 'at_most' else value >= target
                if number(baseline) and target != baseline:
                    goal['progress_percent'] = round(max(0, min(1, (value - baseline) / (target - baseline))) * 100, 1)
            goal['observed_at'] = metric['observed_at'] if metric else None
            for kind in ('task', 'artifact'):
                goal[kind + 's'] = [related.get((kind, key), {'id': key, 'title': key, 'missing': True})
                                   for key in goal.get(kind + '_ids', [])]
            items.append(goal)
        return {'items': items, 'total': len(items), 'project_id': project['id']}

    def current_goals(self):
        """Goals still in play for each project, for the big picture on Home."""
        def order(goal):
            due = goal.get('due_at')
            return (CURRENT_GOALS.index(goal['status']), due is None,
                    datetime.fromisoformat(due).timestamp() if due else 0)
        output = []
        for project in self.catalog()['projects']:
            items = self.goals(project['repo'])['items']
            output.append({'repo': project['repo'], 'name': project['name'], 'total': len(items),
                           'items': sorted((g for g in items if g['status'] in CURRENT_GOALS), key=order),
                           'achieved': sum(g['status'] == 'achieved' for g in items)})
        return output

    def _enrich(self, db, rows, *, operations=False):
        if not rows:
            return []
        repos = list(dict.fromkeys(row['repo'] for row in rows))
        scope = 'repo IN (' + ','.join('?' for _ in repos) + ')'
        names = custom_names(db)
        labels = {(row['repo'], row['type'], row['id']): names.get(row['repo'], row['name']) if row['type'] == 'project' else row['name']
                  for row in db.execute(f"SELECT repo,type,id,name FROM entities WHERE type IN ('project','agent') AND {scope}", repos)}
        repository_urls = {row['id']: row['url'] for row in db.execute('SELECT id,url FROM repositories')}
        personal = {(p['repo'],p['type'],p['id']): dict(p) for p in db.execute(
            f"SELECT * FROM personal WHERE {scope} AND (pinned OR remind_at IS NOT NULL)", repos)}
        local_writes = defaultdict(list)
        artifact_refs = defaultdict(set)
        if operations:
            targets = {(row['repo'], row['id']) for row in rows}
            for pending in db.execute(f"SELECT * FROM pending_writes WHERE ({scope}) AND status!='synced' ORDER BY updated_at DESC", repos):
                key = (pending['repo'], pending['task_id'])
                if key in targets:
                    local_writes[key].append(self.service.operation(dict(pending)))
            task_ids = sorted({row['id'] for row in rows})
            placeholders = ','.join('?' for _ in task_ids)
            for entry in db.execute(f"""SELECT e.repo, j.value AS task, e.id,
                COALESCE(json_extract(e.payload,'$.path'),json_extract(e.payload,'$.url')) AS location
                FROM entities e, json_each(e.payload,'$.task_ids') j
                WHERE e.type='artifact' AND {scope} AND j.value IN ({placeholders})""", [*repos, *task_ids]):
                artifact_refs[(entry['repo'], entry['task'])].add(entry['location'] or entry['id'])
        result = []
        for row in rows:
            item = entity(row)
            item['personal'] = personal.get((row['repo'],row['type'],row['id']), {})
            item['project_name'] = labels.get((row['repo'], 'project', row['project']), row['project'])
            item['agent_name'] = labels.get((row['repo'], 'agent', row['agent']), row['agent'])
            item['agent_id'] = row['agent'] if row['type'] not in ('agent', 'project') else item.get('agent_id')
            item['source']['url'] = github_file(repository_urls[row['repo']], row['revision'], row['path'])
            if operations:
                key = (row['repo'], row['id'])
                item['writes'] = local_writes[key]
                links = {link.get('path') or link.get('url') or link.get('id') for link in item.get('links', [])
                         if link.get('type') == 'artifact'}
                item['artifact_count'] = len(artifact_refs[key] | (links - {None}))
            result.append(item)
        return result

    def detail(self, kind, repo, key=None):
        if kind not in ('task', 'project', 'artifact', 'run'):
            raise ValueError('Unsupported detail.')
        if not repo:
            raise ValueError('Specify a repository.')
        with self.database.open() as db:
            row = db.execute("SELECT * FROM entities WHERE type=? AND repo=? AND (? IS NULL OR id=?)",
                             (kind, repo, key, key)).fetchone()
            if not row:
                raise LookupError(f'{kind.capitalize()} not found.')
            item = self._enrich(db, [row], operations=kind == 'task')[0]
            if kind == 'task':
                ids = [key, *item.get('related_task_ids', [])]
                item['decisions'] = [entity(r) for r in db.execute("""SELECT * FROM entities WHERE repo=? AND type='decision'
                    AND json_extract(payload,'$.task_id')=? ORDER BY at DESC,id DESC""", (repo, key))]
                previous_write = db.execute("""SELECT * FROM pending_writes WHERE repo=? AND task_id=?
                    ORDER BY updated_at DESC,id DESC LIMIT 1""", (repo, key)).fetchone()
                item['last_write'] = self.service.operation(dict(previous_write)) if previous_write else None
                item['reports'] = [dict(r) for r in db.execute("""SELECT DISTINCT s.path,s.line,f.revision FROM source_records s
                    JOIN source_files f USING(repo,path) WHERE s.type='task' AND s.repo=? AND s.id=? AND s.path!=?
                    ORDER BY s.at DESC,s.path,s.line LIMIT 15""", (repo, key, row['path']))]
                item['artifacts'] = self._enrich(db, db.execute("""SELECT * FROM entities e WHERE repo=? AND type='artifact'
                    AND EXISTS(SELECT 1 FROM json_each(e.payload,'$.task_ids') WHERE value=?) ORDER BY at DESC""", (repo, key)).fetchall())
                if len(ids) > 1:
                    item['related_tasks'] = self._enrich(db, db.execute(
                        "SELECT * FROM entities WHERE repo=? AND type='task' AND id IN (" +
                        ','.join('?' for _ in ids[1:]) + ')', [repo, *ids[1:]]).fetchall())
            if kind == 'artifact':
                ids = item.get('task_ids', [])
                item['tasks'] = self._enrich(db, db.execute(
                    "SELECT * FROM entities WHERE repo=? AND type='task' AND id IN (" +
                    ','.join('?' for _ in ids) + ')', [repo, *ids]).fetchall()) if ids else []
            if kind == 'project':
                item['repository'] = self.service.repository(repo)
                item['source_name'] = item['name']
                item['name'] = item['repository']['profile'].get('name', item['name'])
                project_description(item, self.service.metadata(repo))
                url = '' if item['repository']['identity_error'] else item['repository']['url'] or ''
                item['github_url'] = url.removesuffix('.git') if url.startswith('https://github.com/') else None
                found = db.execute('SELECT * FROM github_activity WHERE repo=?', (repo,)).fetchone()
                item['github'] = (json.loads(found['payload']) | {'error': found['error'], 'checked_at': found['attempted_at']}) if found and item['github_url'] else None
                item['local_branches'] = local_branches(item['repository']['path']) if item['repository']['kind'] == 'local' else None
        return item

    def projects(self, opts=None, *, agents=None, include_setup=False):
        opts = opts or {}
        with self.database.open() as db:
            db.execute('BEGIN')
            repos = {row['id']: decoded(row) for row in db.execute('SELECT * FROM repositories ORDER BY id')}
            result = {row['repo']: entity(row) | {'repository': repos[row['repo']], 'open_tasks': 0, 'human_tasks': 0,
                       'agents': 0, 'scheduled_agents': 0, 'agent_issues': 0, 'important_artifacts': 0, 'recent_activity': None}
                      for row in db.execute("SELECT * FROM entities WHERE type='project'")}
            metadata = {row['repo']: dict(row) for row in db.execute('SELECT * FROM repository_metadata')}
            for key, item in result.items():
                item['source_name'] = item['name']
                item['name'] = item['repository']['profile'].get('name', item['name'])
                project_description(item, metadata.get(key, {}))
            for row in db.execute("""SELECT repo,sum(status NOT IN ('completed','cancelled')) AS open,
                                     sum(human) AS human,sum(status='completed') AS completed
                                     FROM entities WHERE type='task' GROUP BY repo"""):
                if row['repo'] in result:
                    result[row['repo']].update(open_tasks=row['open'], human_tasks=row['human'], completed_tasks=row['completed'])
            for row in db.execute("""SELECT repo,count(*) AS important FROM entities WHERE type='artifact' AND
                (json_extract(payload,'$.important')=1 OR status IN ('important','needs_review')) GROUP BY repo"""):
                if row['repo'] in result:
                    result[row['repo']]['important_artifacts'] = row['important']
            for repo, item in result.items():
                item['recent_activity'] = max((db.execute("""SELECT max(at) FROM entities
                      WHERE repo=? AND type=? AND project=?""", (repo, kind, item['id'])).fetchone()[0] or ''
                    for kind in ('task', 'run', 'artifact', 'decision', 'event')), default='') or None
            if include_setup:
                control = {row['repo']: row for row in db.execute(
                    'SELECT repo,signature,diagnostics FROM source_files WHERE path=?', (CONTROL[0],))}
                setup = []
                for repo in repos.values():
                    if repo['id'] in result:
                        continue
                    state, problems = repo['status'], []
                    if state == 'synced':
                        row = control.get(repo['id'])
                        state = 'missing_project' if row is None or row['signature'] == 'missing' else 'invalid_project'
                        problems = [f"Line {d['line']}: {d['message']}" if d.get('line') else d['message']
                                    for d in json.loads(row['diagnostics'] or '[]') if d.get('code') != 'APM-101'][:5] if row else []
                    setup.append({key: repo[key] for key in ('id', 'kind', 'url', 'branch')} | {
                        'name': Path(repo['path']).name if repo['kind'] == 'local' else repo['id'],
                        'setup_state': state, 'problems': problems,
                    })
        for agent in (self.agents()['items'] if agents is None else agents):
            for assignment in agent['assignments']:
                project = result.get(assignment['repo'])
                if project:
                    project['agents'] += 1
                    project['scheduled_agents'] += assignment.get('schedule', {}).get('type') == 'scheduled'
                    project['agent_issues'] += bool(assignment['check'])
        rows = list(result.values())
        if opts.get('q'):
            term = opts['q'].casefold()
            rows = [row for row in rows if term in (row['name'] + row['repository']['id']).casefold()]
        sort = opts.get('sort', 'name')
        if sort not in ('name', 'open_tasks', 'recent_activity', 'agents', 'human_tasks'):
            raise ValueError('Invalid project sort.')
        rows.sort(key=lambda row: (row['name'].casefold(), row['repo']))
        rows.sort(key=lambda row: (row[sort] or '') if sort in ('name', 'recent_activity') else row[sort],
                  reverse=sort != 'name')
        return {'projects': rows, 'setup': setup, 'configured_count': len(result)} if include_setup else rows

    def agents(self, opts=None):
        opts = opts or {}
        now = datetime.now(UTC)
        with self.database.open() as db:
            names = custom_names(db)
            projects = {row['repo']: names.get(row['repo'], row['name']) for row in db.execute("SELECT repo,name FROM entities WHERE type='project'")}
            latest = {}
            for kind, status in [('run', ''), ('artifact', ''), ('run', "AND status IN ('completed','success','succeeded')")]:
                latest[(kind, bool(status))] = {(row['repo'], row['agent']): entity(row) for row in db.execute(
                    """SELECT e.* FROM entities a JOIN entities e ON e.rowid=(
                     SELECT candidate.rowid FROM entities candidate WHERE type=? AND agent=a.id AND repo=a.repo """
                    + status + " ORDER BY at DESC,id DESC LIMIT 1) WHERE a.type='agent'", (kind,))}
            recent = {(row['repo'], row['id']): [dict(run) for run in db.execute('''SELECT at AS indexed_time,status,
                    json_extract(payload,'$.started_at') AS started_at FROM entities
                    WHERE type='run' AND repo=? AND agent=? ORDER BY at DESC,id DESC LIMIT ?''',
                    (row['repo'], row['id'], RECENT_RUNS))]
                for row in db.execute("SELECT repo,id FROM entities WHERE type='agent'").fetchall()}
            requests = {(row['repo'], row['agent']): row['n'] for row in db.execute(
                "SELECT repo,agent,count(*) AS n FROM entities WHERE type='task' AND human=1 GROUP BY repo,agent")}
            registrations = db.execute("SELECT * FROM entities WHERE type='agent' ORDER BY repo,id").fetchall()
            open_tasks = db.execute("""SELECT repo,id,path,line,COALESCE(json_extract(payload,'$.assigned_to'),
                json_extract(payload,'$.requested_by')) AS owner FROM entities
                WHERE type='task' AND status NOT IN ('completed','cancelled')""").fetchall()
            published = set(map(tuple, db.execute('SELECT repo,path FROM brief_files')))
            repositories = {row['id']: dict(row) for row in db.execute('SELECT id,kind,url,revision,write_enabled,auto_briefs,brief_error FROM repositories')}
        grouped = defaultdict(list)
        by_repo = defaultdict(dict)
        for row in registrations:
            key = (row['repo'], row['id'])
            item = entity(row)
            by_repo[row['repo']][row['id']] = item
            run = latest[('run', False)].get(key)
            if agent_status(item) in ('paused', 'retired'):
                state, report, missed, check = agent_status(item), None, False, None
            else:
                state, report, missed = temporal_status(item, recent[key], now=now)
                check = needs_check(recent[key], report, missed)
            pending = requests.get(key, 0)
            if pending and state not in ('failed', 'missed', 'paused', 'retired'):
                state = 'human'
            repository = repositories.get(row['repo'], {})
            brief = brief_path(row['id'])
            grouped[item['id']].append(item | {'project_name': projects.get(row['repo']), 'health': state,
                'next_report': iso(report['expected'].isoformat()) if report else None,
                'report_due': iso(report['due'].isoformat()) if report else None,
                'report_basis': report['basis'] if report else None,
                'missed': missed, 'check': check, 'latest_run': run, 'last_success': latest[('run', True)].get(key),
                'latest_artifact': latest[('artifact', False)].get(key), 'human_tasks': pending, 'brief_path': brief,
                'brief_url': github_file(repository.get('url'), repository.get('revision'), brief)
                             if (row['repo'],brief) in published and repository.get('kind') == 'github' and repository.get('auto_briefs') and not repository.get('brief_error') else None})
        result, conflicts = [], []
        held = {repo: claims(agents) for repo, agents in by_repo.items()}
        for task in open_tasks:
            prior = by_repo[task['repo']].get(task['owner'])
            if prior and agent_status(prior) == 'retired' and task['owner'] not in held[task['repo']]:
                conflicts.append({'code': 'APM-204', 'path': task['path'], 'line': task['line'], 'record_id': task['id'],
                                  'repo': task['repo'], 'message': f"Open task belongs to retired agent {task['owner']}. "
                                  'Reassign it with a task_update or list the agent in a successor\'s succeeds.'})
        ranking = {'failed': 0, 'missed': 1, 'human': 2, 'unknown': 3, 'normal': 4, 'manual': 5, 'paused': 6, 'retired': 7}
        for key, assignments in grouped.items():
            identity = {}
            for field in ('name', 'platform'):
                values = sorted({item[field] for item in assignments if isinstance(item.get(field), str) and item[field]})
                identity[field] = values[0] if len(values) == 1 else None
                if len(values) > 1:
                    conflicts.append({'code': 'APM-202', 'path': '.aiagentpm/agents.md', 'line': 0,
                                      'record_id': key, 'message': 'Conflicting ' + field + ' values: ' + ', '.join(values)})
            filtered = [a for a in assignments if
                        (not opts.get('repo') or a['repo'] == opts['repo']) and
                        (not opts.get('group') or opts['group'] in memberships(a)) and
                        (not opts.get('platform') or a.get('platform') == opts['platform']) and
                        (not opts.get('health') or a['health'] == opts['health'] or
                          opts['health'] == 'issues' and a['check'] or opts['health'] == 'missed' and a['missed'])]
            if not filtered:
                continue
            if opts.get('q') and opts['q'].casefold() not in (str(identity['name']) + ' ' + key + ' ' +
                    ' '.join(str(a.get('role', '')) for a in filtered)).casefold():
                continue
            result.append({'id': key, 'name': identity['name'] or key, 'platform': identity['platform'],
                           'identity_conflict': not identity['name'] or any(c['code'] == 'APM-202' and c['record_id'] == key
                                                                            for c in conflicts),
                           'assignments': filtered, 'health': min((a['health'] for a in filtered), key=ranking.get),
                           'human_tasks': sum(a['human_tasks'] for a in filtered)})
        result.sort(key=lambda item: (item['name'].casefold(), item['id']))
        return {'items': result, 'issues': conflicts}

    def agent(self, key):
        from .metrics import usage_totals
        response = self.agents()
        agent = next((agent for agent in response['items'] if agent['id'] == key), None)
        if agent is None:
            raise LookupError('Agent not found.')
        with self.database.open() as db:
            activity = db.execute("""SELECT * FROM entities WHERE agent=? AND type IN ('task','run','artifact')
                    ORDER BY at DESC,id DESC LIMIT 150""", (key,)).fetchall()
            items = self._enrich(db, activity)
            runs = (entity(row) for row in db.execute("SELECT * FROM entities WHERE type='run' AND agent=?", (key,)))
            usage = usage_totals(runs)
        agent.update(activity=items, usage=usage)
        return agent

    def facets(self):
        with self.database.open() as db:
            rows = db.execute("""SELECT type,kind FROM entities WHERE type IN ('task','artifact') AND kind IS NOT NULL
                                 GROUP BY type,kind ORDER BY kind COLLATE NOCASE""").fetchall()
            status = [row[0] for row in db.execute("SELECT DISTINCT status FROM entities WHERE type='artifact' AND status IS NOT NULL ORDER BY status")]
            platforms = [row[0] for row in db.execute("""SELECT DISTINCT json_extract(payload,'$.platform') AS platform
                         FROM entities WHERE type='agent' AND typeof(json_extract(payload,'$.platform'))='text' ORDER BY platform""")]
            groups = sorted({name for row in db.execute("SELECT payload FROM entities WHERE type='agent'")
                             for name in memberships(json.loads(row[0]))})
        return {'groups': groups, 'task_kinds': [row['kind'] for row in rows if row['type'] == 'task'],
                'artifact_kinds': [row['kind'] for row in rows if row['type'] == 'artifact'], 'platforms': platforms,
                'task_statuses': STATUSES, 'artifact_statuses': status, 'health': HEALTH}

    def catalog(self):
        with self.database.open() as db:
            names = custom_names(db)
            projects = sorted(({**row, 'name': names.get(row['repo'], row['name'])} for row in map(dict, db.execute(
                "SELECT repo,id,name FROM entities WHERE type='project'"))), key=lambda p: (p['name'].casefold(), p['repo']))
            agents = [dict(row) for row in db.execute("""SELECT id,CASE WHEN count(DISTINCT name)=1 THEN min(name) ELSE id END AS name
                FROM entities WHERE type='agent' GROUP BY id ORDER BY name COLLATE NOCASE""")]
            colors = {row['id']: row['color'] for row in db.execute('SELECT id,color FROM repositories WHERE color IS NOT NULL')}
        return {'projects': projects, 'agents': agents, 'colors': colors}

    def home(self):
        started = now_iso()
        agents = self.agents()['items']
        with self.database.open() as db:
            totals = db.execute("""SELECT count(*) AS open,COALESCE(sum(human),0) AS human,
                COALESCE(sum(status='blocked'),0) AS blocked,COALESCE(sum(due<?),0) AS overdue,COALESCE(sum(priority IN ('P0','P1')),0) AS high
                FROM entities WHERE type='task' AND status NOT IN ('completed','cancelled')""", (now_iso(),)).fetchone()
            from .observer import agent_checks, attention_summary, latest_reports, rejected_records
            review = attention_summary(db)
            rejected = rejected_records(db)
            deadline = db.execute('''SELECT min(due) FROM entities WHERE type='task' AND due>?
                AND status NOT IN ('completed','cancelled')''', (started,)).fetchone()[0]
            unsynced = db.execute("SELECT count(*) FROM pending_writes WHERE status!='synced'").fetchone()[0]
            proposals = [dict(row) for row in db.execute("""SELECT p.repo,p.task_id,p.status,t.name
                FROM pending_writes p LEFT JOIN entities t ON t.repo=p.repo AND t.type='task' AND t.id=p.task_id
                    AND t.project=json_extract(p.payload,'$.project_id')
                WHERE p.status!='synced' ORDER BY p.status IN ('failed','conflict') DESC,p.updated_at DESC LIMIT 5""")]
        # Deadlines can change the visible state even when no files change.
        times = [r['due'] for r in review['reminders'] if r['due']>started]
        if deadline:
            times.append(deadline)
        for agent in agents:
            for assignment in agent['assignments']:
                if assignment['report_due'] and not assignment['missed']:
                    times.append(assignment['report_due'])
        from .github import activity
        with self.database.open() as db:
            pulls = activity(db)
        return {'github': pulls, 'next_refresh':min(times,default=None), 'review': review, 'rejected': rejected, 'reports': latest_reports(agents), 'checks': agent_checks(agents), 'goals': self.current_goals(), 'proposals': proposals, 'totals': dict(totals), 'projects': self.projects(agents=agents),
                'artifacts': self.list('artifact', {'important': '1', 'limit': '4'})['items'],
                'repositories': self.service.repositories(), 'unsynced': unsynced}
