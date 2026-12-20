"""Operational metrics, custom aggregations, funnels and usage coverage."""

import json
from collections import Counter, defaultdict

from datetime import datetime, timedelta

from .database import confirmed_rows
from .protocol import iso, number
from .queries import FAILURE, date_value, use_offset

TOKEN_FIELDS = ('input_tokens', 'output_tokens', 'cached_input_tokens', 'reasoning_tokens')


def usage_totals(runs):
    result = {field: None for field in TOKEN_FIELDS}
    costs, sources, breakdown, coverage = defaultdict(float), Counter(), defaultdict(float), Counter()
    count = 0
    for run in runs:
        count += 1
        usage = run.get('usage') or {}
        for field in TOKEN_FIELDS:
            value = usage.get(field)
            if number(value):
                result[field] = (result[field] or 0) + value
                coverage[field] += 1
        currency = usage.get('cost_currency') or usage.get('currency') or 'USD'
        value = usage.get('cost_usd')
        if number(value):
            currency = 'USD'
        else:
            value = usage.get('cost')
        if not isinstance(currency, str):
            currency = 'unknown'
        currency = currency.upper()
        if number(value):
            costs[currency] += value
            basis = usage.get('cost_source')
            basis = basis if isinstance(basis, str) and basis else 'unspecified'
            sources[basis] += 1
            coverage['cost'] += 1
            label = run.get('model')
            label = label if isinstance(label, str) and label else 'Unspecified model'
            breakdown[(label, currency, basis)] += value
        if number(usage.get('tool_cost')):
            costs[currency] += usage['tool_cost']
            breakdown[('Other tools', currency, 'reported')] += usage['tool_cost']
            if not number(value):
                coverage['cost'] += 1
                sources['tool_reported'] += 1
    result.update(total_tokens=None if result['input_tokens'] is None and result['output_tokens'] is None
                  else (result['input_tokens'] or 0) + (result['output_tokens'] or 0),
                  costs=dict(costs), currency_costs=dict(costs), cost_sources=dict(sources), coverage=dict(coverage), runs=count,
                  breakdown=[{'model': model, 'currency': currency, 'source': source, 'value': value}
                             for (model, currency, source), value in sorted(breakdown.items())])
    result['cost_usd'] = costs.get('USD')
    return result


def observation_rows(rows):
    results, snapshots = [], {}
    for event in rows:
        if event.get('measurement') in ('snapshot', 'cumulative'):
            series = event.get('series_id') or event.get('entity_id') or event['metric']
            key = str(series), str(event.get('unit'))
            previous = snapshots.get(key)
            if previous is None or (event['indexed_time'], event['id']) > (previous['indexed_time'], previous['id']):
                snapshots[key] = event
        else:
            results.append(event)
    return results + list(snapshots.values())


def observations(db, repo=None, start=None, end=None):
    """Select repository-authoritative events before applying date or attribution filters."""
    restrictions, args = [], []
    for column, operator, value in [('repo', '=', repo), ('at', '>=', start), ('at', '<', end)]:
        if value:
            restrictions.append(f' AND {column}{operator}?')
            args.append(value)
    where = ''.join(restrictions)
    for row in db.execute("""SELECT repo,at,payload FROM entities WHERE type='event'""" + where +
                          """ UNION ALL SELECT repo,at,payload FROM connector_events c WHERE NOT EXISTS (
                              SELECT 1 FROM entities e WHERE e.repo=c.repo AND e.type='event' AND e.id=c.id)
                              AND json_extract(c.payload,'$.project_id')=(
                              SELECT id FROM entities WHERE repo=c.repo AND type='project')""" + where, args * 2):
        yield row['repo'], json.loads(row['payload']) | {'indexed_time': row['at']}


def contributing_rows(definition, rows):
    unit = definition.get('unit')
    aggregation = definition.get('aggregation', 'count')
    for row in observation_rows(rows):
        if unit and row.get('unit') not in (None, unit):
            continue
        if aggregation == 'count_distinct_entities' and not row.get('entity_id'):
            continue
        if aggregation not in ('count', 'count_distinct_entities') and not number(row.get('value')):
            continue
        yield row


def measured(definition, rows):
    rows = observation_rows(rows)
    aggregation = definition.get('aggregation', 'count')
    unit = definition.get('unit')
    if unit:
        rows = [row for row in rows if row.get('unit') in (None, unit)]
    elif aggregation in ('sum', 'average', 'duration', 'monetary_total') and len(
        {str(row['unit']) for row in rows if row.get('unit') is not None}
    ) > 1:
        return None, set()
    if not rows:
        return None, set()
    entities = {row['entity_id'] for row in rows if isinstance(row.get('entity_id'), str) and row['entity_id']}
    if aggregation == 'count_distinct_entities':
        return len(entities) if entities else None, entities
    if aggregation == 'count':
        return len(rows), entities
    values = [row['value'] for row in rows if number(row.get('value'))]
    if not values:
        return None, entities
    return (sum(values) / len(values) if aggregation == 'average' else sum(values)), entities


def configured_metrics(project, events):
    grouped = defaultdict(list)
    for event in events:
        grouped[event['metric']].append(event)
    definitions = {definition['id']: definition for definition in project.get('metrics', [])}
    values, identities, result, evidence = {}, {}, {}, {}
    for key, definition in definitions.items():
        if definition.get('aggregation') != 'rate':
            evidence[key] = list(contributing_rows(definition, grouped[key]))
            values[key], identities[key] = measured(definition, evidence[key])
    for key, definition in definitions.items():
        if definition.get('aggregation') == 'rate':
            numerator, denominator = values.get(str(definition.get('numerator'))), values.get(str(definition.get('denominator')))
            values[key] = numerator / denominator if numerator is not None and denominator and denominator > 0 else None
            evidence[key] = [row for field in ('numerator','denominator')
                             for row in evidence.get(str(definition.get(field)), [])]
        events_for_metric = evidence[key]
        result[key] = {'id': key, 'label': definition.get('label') or key, 'unit': definition.get('unit', 'count'),
                       'value': values[key], 'aggregation': definition.get('aggregation', 'count'),
                       'observed_at': max((r.get('indexed_time') or r.get('timestamp') or '' for r in events_for_metric), default=None),
                       'samples': len(events_for_metric), 'unattributed': sum(not row.get('agent_id') for row in events_for_metric),
                       'quality': dict(Counter(str(row.get('quality') or 'reported') for row in events_for_metric)),
                       'preferred': key in project.get('dashboard_metrics', [])}
    funnels = []
    for index, funnel in enumerate(project.get('funnels', [])):
        steps = []
        prior_key = None
        for stage in funnel['stages']:
            stage = {'metric': stage} if isinstance(stage, str) else stage
            key = stage['metric']
            source = result.get(key)
            value = source['value'] if source and source['aggregation'] == 'count_distinct_entities' else None
            current = identities.get(key, set())
            if value is None and identities.get(key):
                value = len(identities[key])
            if value is None and key not in definitions:
                value, current = measured({'aggregation': 'count_distinct_entities'}, grouped[key])
            prior = identities.get(prior_key, set())
            rate = len(current) / len(prior) if current and prior and current.issubset(prior) else None
            steps.append({'metric': key, 'label': stage.get('label') or (source['label'] if source else key),
                          'value': value, 'rate': rate})
            identities[key] = current
            prior_key = key
        if steps:
            funnels.append({'id': funnel.get('id', str(index)), 'label': funnel.get('label', 'Outcome funnel'),
                            'stages': steps, 'incomplete': any(s['value'] is None for s in steps) or
                            any(s['rate'] is None for s in steps[1:])})
    return list(result.values()), funnels


def performance(queries, opts=None):
    opts = opts or {}
    repo_filter = opts.get('repo')
    directory = queries.agents()
    roster = directory['items']
    project_map = {p['repo']: p for p in queries.projects(agents=roster) if not repo_filter or p['repo'] == repo_filter}
    start = date_value(opts['from'], offset=use_offset(opts)) if opts.get('from') else None
    end = date_value(opts['to'], end=True, offset=use_offset(opts)) if opts.get('to') else None
    if start and end and start >= end:
        raise ValueError('Set the start date before the end date.')
    data = {repo: {'type_counts': Counter(), 'artifact_types': Counter(), 'daily': defaultdict(Counter), 'runs': [],
                   'events': [], 'effort': [], 'agent_counts': defaultdict(Counter), 'agent_runs': defaultdict(list),
                   'agent_effort': defaultdict(list)} for repo in project_map}
    facets = {k: opts.get(k) for k in ('agent', 'model', 'workflow', 'channel') if opts.get(k)}

    def in_period(timestamp):
        return (not start or timestamp and start <= timestamp) and (not end or timestamp and timestamp < end)

    filt, args = (' AND repo=?', [repo_filter]) if repo_filter else ('', [])
    with queries.database.open() as db:
        db.execute('BEGIN')
        period = ''
        params = list(args)
        for op, stamp in [('>=', start), ('<', end)]:
            if stamp:
                period += f" AND (e.type='task' OR e.at{op}?)"
                params.append(stamp)
        rows = db.execute("""SELECT e.repo,e.id,e.type,e.agent,e.at,e.status,e.payload,e.kind,e.created,e.human,
            t.agent AS task_agent FROM entities e LEFT JOIN entities t
            ON e.type='decision' AND t.repo=e.repo AND t.type='task' AND t.id=json_extract(e.payload,'$.task_id')
            WHERE e.type IN ('artifact','run','task','decision')""" + filt.replace('AND repo=', 'AND e.repo=') + period, params)
        offset = timedelta(minutes=use_offset(opts))

        def day_of(stamp):
            return (datetime.fromisoformat(stamp) - offset).date().isoformat() if offset else stamp[:10]

        for row in confirmed_rows(db, rows, repo_filter):
            repo = row['repo']
            if repo not in data:
                continue
            store = data[repo]
            payload = json.loads(row['payload'])
            attributed_agent = row['task_agent'] if row['type'] == 'decision' else row['agent']
            if any(wanted != (attributed_agent if key == 'agent' else payload.get(key))
                   for key, wanted in facets.items()):
                continue
            count = store['type_counts']
            agent_count = store['agent_counts'][attributed_agent]
            day = day_of(row['at']) if row['at'] else None
            if row['type'] == 'run' and in_period(row['at']):
                store['runs'].append(payload)
                store['agent_runs'][attributed_agent].append(payload)
                count['runs'] += 1
                count['failures'] += row['status'] in FAILURE
                agent_count['runs'] += 1
                if day:
                    store['daily'][day]['runs'] += 1
            if row['type'] == 'artifact' and in_period(row['at']):
                count['artifacts'] += 1
                store['artifact_types'][row['kind']] += 1
                agent_count['accepted_artifacts'] += row['status'] in ('accepted', 'published')
            if row['type'] == 'task':
                if (opts.get('improve')=='1' and row['kind']=='improvement'
                        and row['status'] not in ('completed','cancelled')):
                    store.setdefault('improvement_tasks',[]).append(payload)
                if in_period(row['created']):
                    count['tasks_created'] += 1
                completed = iso(payload['completed_at']) if payload.get('completed_at') else None
                if row['status'] == 'completed' and in_period(completed):
                    count['tasks_completed'] += 1
                    agent_count['tasks_completed'] += 1
                    if completed:
                        store['daily'][day_of(completed)]['tasks_completed'] += 1
                count['human_tasks'] += row['human']
                agent_count['human_tasks'] += row['human']
            if row['type'] == 'decision' and in_period(row['at']) and number(payload.get('human_minutes')):
                store['effort'].append(payload['human_minutes'])
                store['agent_effort'][attributed_agent].append(payload['human_minutes'])
        for repo, event in observations(db, repo_filter, start, end):
            if repo in data and all(event.get('agent_id' if key == 'agent' else key) == wanted
                                    for key, wanted in facets.items()):
                data[repo]['events'].append(event)
    agent_health = defaultdict(Counter)
    for agent in roster:
        for assignment in agent['assignments']:
            agent_health[assignment['repo']]['missed'] += assignment['missed']

    projects, trend, agent_data = [], defaultdict(Counter), {}
    for repo, project in project_map.items():
        store = data[repo]
        usage = usage_totals(store['runs'])
        # Authority for an ID is the repository, followed by locally imported connector records.
        events = store['events']
        metrics, funnels = configured_metrics(project, events)
        for day, counts in store['daily'].items():
            trend[day].update(counts)
        projects.append({'repo': repo, 'name': project['name'], 'project_id': project['id'],
                         'agents': project['agents'], 'scheduled_agents': project['scheduled_agents'],
                         'missed': agent_health[repo]['missed'], **{name: store['type_counts'][name] for name in
                          ('runs', 'failures', 'tasks_created', 'tasks_completed', 'human_tasks', 'artifacts')},
                         'artifact_types': dict(store['artifact_types']), 'usage': usage, 'metrics': metrics, 'funnels': funnels,
                         'human_minutes': sum(store['effort']) if store['effort'] else None,
                         'unattributed_events': sum(not event.get('agent_id') for event in events),
                         'trend': [{ 'date': day, **counts } for day, counts in sorted(store['daily'].items())]})
        for key, counts in store['agent_counts'].items():
            if not key:
                continue
            target = agent_data.setdefault(key, {'counts': Counter(), 'runs': [], 'effort': []})
            target['counts'].update(counts)
            target['runs'].extend(store['agent_runs'][key])
            target['effort'].extend(store['agent_effort'][key])
    names = {item['id']: item['name'] for item in roster}
    agents = []
    for key, info in sorted(agent_data.items(), key=lambda pair: names.get(pair[0], pair[0]).casefold()):
        usage = usage_totals(info['runs'])
        accepted = info['counts']['accepted_artifacts']
        agents.append({'id': key, 'name': names.get(key, key), **{name: info['counts'][name] for name in
            ('runs', 'accepted_artifacts', 'tasks_completed', 'human_tasks')}, 'usage': usage,
            'human_minutes': sum(info['effort']) if info['effort'] else None,
            'cost_per_accepted': usage['cost_usd'] / accepted if set(usage['costs']) == {'USD'} and accepted and
            usage['coverage'].get('cost') == usage['runs'] else None})
    report = {'projects': projects, 'trend': [{'date': day, 'runs': values['runs'], 'tasks_completed': values['tasks_completed']}
                                            for day, values in sorted(trend.items())],
            'agents': agents, 'usage': usage_totals(run for store in data.values() for run in store['runs'])}
    if opts.get('improve')=='1':
        from .improvements import overview, suggestions
        report['ideas'] = suggestions(queries.database, projects, directory, data, opts.get('agent'))
        report['cards'], saved, report['learnings'] = overview(queries.database, project_map)
        report['saved'] = [item for item in saved if not repo_filter or item['repo']==repo_filter]
    return report
