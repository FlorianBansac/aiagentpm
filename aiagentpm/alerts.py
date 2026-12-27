"""Short list of things worth a desktop notification. Keys stay stable while the situation does."""

from .github import activity
from .observer import agent_checks


def alerts(queries):
    agents = queries.agents()['items']
    with queries.database.open() as db:
        output = [{'key': f'task:{row["repo"]}:{row["id"]}:{row["status"]}',
                   'title': 'Blocked' if row['status'] == 'blocked' else 'Needs you', 'body': row['name'],
                   'url': '/?status=blocked' if row['status'] == 'blocked' else '/?human=1'}
                  for row in db.execute("""SELECT repo,id,name,status FROM entities WHERE type='task'
                      AND status NOT IN ('completed','cancelled') AND (human=1 OR status='blocked') ORDER BY repo,id LIMIT 1000""")]
        for item in activity(db):
            for pull in item['pulls']:
                # The first key stays when checks recover, so passing again is not announced as a new pull request.
                key = f'pull:{item["repo"]}:{pull["number"]}'
                output.append({'key': key, 'title': 'Pull request open', 'body': pull['title'], 'url': '/'})
                if pull['checks'] == 'failing':
                    output.append({'key': f'{key}:failing:{pull["sha"]}', 'title': 'Checks failing on a pull request',
                                   'body': pull['title'], 'url': '/', 'replaces': key})
            output += [{'key': f'run:{item["repo"]}:{run["branch"]}:{run["name"]}', 'title': 'CI failing on ' + run['branch'],
                        'body': run['name'], 'url': '/'} for run in item['runs']]
    for check in agent_checks(agents):
        reasons = '-'.join(reason for reason in ('failed', 'missed', 'partial') if check[reason])
        output.append({'key': f'agent:{check["repo"]}:{check["agent"]}:{reasons}', 'title': 'Check an agent',
                       'body': check['name'], 'url': '/'})
    return output
