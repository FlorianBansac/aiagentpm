"""Optional read-only CSV, GA4 and Stripe connectors."""

import csv
import hashlib
import json
import os
import re
from datetime import UTC, date, datetime
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode
from urllib.request import HTTPRedirectHandler, Request, build_opener

from .protocol import json_dump, now_iso, record_time, validate_record


class ConnectorError(ValueError):
    pass


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def fetch_json(url, token, body=None):
    if not token or not isinstance(token, str) or not token.isascii() or not token.strip() or any(c.isspace() for c in token):
        raise ConnectorError('Set the connector’s read-only credential in the environment.')
    headers = {'Authorization': 'Bearer ' + token, 'Accept': 'application/json'}
    if body is not None:
        headers['Content-Type'] = 'application/json'
    request = Request(url, headers=headers, data=json_dump(body).encode() if body is not None else None)
    try:
        with build_opener(NoRedirect()).open(request, timeout=30) as response:
            data = response.read(16_000_001)
    except HTTPError as exc:
        exc.close()
        explanation = {401: 'Check the API credential.', 403: 'Check read permissions and property access.',
                       429: 'Rate limit reached. Retry later.'}.get(exc.code, 'Check configuration or retry later.')
        raise ConnectorError(f'Provider returned HTTP {exc.code}. {explanation}') from None
    except (URLError, OSError):
        raise ConnectorError('Provider is unavailable. Check network connectivity.') from None
    if len(data) > 16_000_000:
        raise ConnectorError('Provider page exceeds the supported response size.')
    try:
        value = json.loads(data)
    except (ValueError, UnicodeError, RecursionError):
        raise ConnectorError('Provider returned invalid JSON.') from None
    if not isinstance(value, dict):
        raise ConnectorError('Provider returned an unexpected response.')
    return value


def stable_id(prefix, *values):
    return prefix + '-' + hashlib.sha256(json_dump(values).encode()).hexdigest()[:36]


def csv_preview(path, mapping, project):
    if not isinstance(mapping, dict) or not isinstance(mapping.get('fields'), dict) or not isinstance(mapping.get('defaults', {}), dict):
        raise ConnectorError('CSV mapping needs a fields object and optional defaults object.')
    fields = mapping['fields']
    allowed = {'id', 'metric', 'timestamp', 'entity_id', 'event_type', 'value', 'unit', 'agent_id',
               'run_id', 'series_id', 'measurement', 'model', 'workflow', 'channel', 'quality'}
    if fields.keys() - allowed or not all(isinstance(column, str) for column in fields.values()):
        raise ConnectorError('Map supported event field names to CSV column names.')
    issues, records = [], []
    seen = {}
    with Path(path).open(encoding='utf-8-sig', newline='') as stream:
        reader = csv.DictReader(stream)
        if not reader.fieldnames or len(set(reader.fieldnames)) != len(reader.fieldnames):
            raise ConnectorError('CSV must have a header with unique column names.')
        missing = set(fields.values()) - set(reader.fieldnames)
        if missing:
            raise ConnectorError('Mapped CSV columns are missing: ' + ', '.join(sorted(missing)))
        for row in reader:
            line = reader.line_num
            if line > 150_000:
                raise ConnectorError('CSV exceeds the supported row limit. Split it and retry.')
            if None in row or any(value is None for value in row.values()):
                issues.append({'line': line, 'message': 'Row width differs from the CSV header.'})
                continue
            event = {'quality': 'imported'} | mapping.get('defaults', {}) | {
                key: row[column].strip() for key, column in fields.items() if row[column].strip()
            }
            event.update(type='event', project_id=project)
            try:
                if isinstance(event.get('value'), str):
                    event['value'] = float(event['value'])
                key = event.get('id') or stable_id('csv', mapping.get('namespace', 'csv'), project, event)
                event['id'] = key
                problems = validate_record(event)
                if problems:
                    issues.extend({'line': line, 'message': message} for _, message in problems)
                elif key in seen and seen[key] != event:
                    issues.append({'line': line, 'message': 'Conflicting duplicate event ID.'})
                elif key not in seen:
                    seen[key] = event
                    records.append(event)
            except (ValueError, TypeError, OverflowError):
                issues.append({'line': line, 'message': 'Value or mapping cannot be read as an event.'})
    return records, issues


class GA4:
    name = 'ga4'
    requirements = 'GA4 property ID and analytics.readonly credential'
    capabilities = ('sessions', 'keyEvents', 'eventCount', 'traffic sources', 'campaigns', 'landing pages')

    def __init__(self, token, transport=fetch_json):
        self.token = token
        self.transport = transport

    def sync(self, project, *, property_id, start, end, dimensions, metrics):
        if not isinstance(property_id, str) or not re.fullmatch(r'[0-9]{1,20}', property_id):
            raise ConnectorError('Provide the numeric GA4 property ID.')
        if date.fromisoformat(start) > date.fromisoformat(end):
            raise ConnectorError('Set the GA4 start date before the end date.')
        if any(not re.fullmatch(r'[A-Za-z][A-Za-z0-9_]{0,80}', key) for key in [*dimensions, *metrics]):
            raise ConnectorError('Use GA4 dimension and metric names.')
        dims = ['date', *dict.fromkeys(item for item in dimensions if item != 'date')]
        if len(dims) > 9 or not 1 <= len(metrics) <= 10 or len(set(metrics)) != len(metrics):
            raise ConnectorError('Use up to nine dimensions and one to ten distinct metrics.')
        endpoint = f'https://analyticsdata.googleapis.com/v1beta/properties/{property_id}:runReport'
        offset = 0
        for _ in range(150):
            body = {'dateRanges': [{'startDate': start, 'endDate': end}], 'dimensions': [{'name': name} for name in dims],
                    'metrics': [{'name': name} for name in metrics], 'orderBys': [{'dimension': {'dimensionName': name}} for name in dims],
                    'limit': '1000', 'offset': str(offset)}
            response = self.transport(endpoint, self.token, body)
            try:
                rows = response.get('rows', [])
                total = int(response['rowCount']) if 'rowCount' in response else len(rows) + offset
                if not isinstance(rows, list) or total < offset or total < offset + len(rows):
                    raise ValueError
                metadata = response.get('metadata') or {}
                for row in rows:
                    parts = [item['value'] for item in row['dimensionValues']]
                    values = [item['value'] for item in row['metricValues']]
                    if len(parts) != len(dims) or len(values) != len(metrics):
                        raise ValueError
                    day = datetime.strptime(parts[0], '%Y%m%d').date().isoformat()
                    tags = dict(zip(dims[1:], parts[1:]))
                    for metric, value in zip(metrics, values):
                        yield {'type': 'event', 'id': stable_id('ga4', project, property_id, dims, parts, metric),
                               'project_id': project, 'metric': metric if len(dims) == 1 else metric + '.by.' + '.'.join(dims[1:]),
                               'timestamp': day + 'T00:00:00Z', 'period_date': day,
                               'unit': 'count' if metric in ('sessions', 'keyEvents', 'eventCount', 'totalUsers') else None,
                               'value': float(value), 'quality': 'provider_reported',
                               'dimensions': tags, 'provider_timezone': metadata.get('timeZone'),
                               'channel': tags.get('sessionSource'), 'workflow': tags.get('sessionCampaignName')}
            except (KeyError, TypeError, ValueError, OverflowError):
                raise ConnectorError('GA4 returned unexpected rows. Check dimensions and metrics.') from None
            offset += len(rows)
            if offset >= total:
                return
            if not rows:
                raise ConnectorError('GA4 pagination stalled. Retry a smaller date range.')
        raise ConnectorError('GA4 exceeded the page limit. Use a smaller date range.')


class Stripe:
    name = 'stripe'
    requirements = 'Stripe API key with read access to charges, refunds, and subscriptions'
    capabilities = ('successful payments', 'refunds', 'subscriptions', 'cancellations')

    def __init__(self, token, transport=fetch_json):
        self.token = token
        self.transport = transport

    def rows(self, resource):
        query = {'limit': 100}
        if resource == 'subscriptions':
            query['status'] = 'all'
        for _ in range(500):
            page = self.transport('https://api.stripe.com/v1/' + resource + '?' + urlencode(query), self.token)
            rows = page.get('data')
            if not isinstance(rows, list) or type(page.get('has_more')) is not bool:
                raise ConnectorError('Stripe returned an unexpected list response.')
            yield from rows
            if not page['has_more']:
                return
            cursor = rows[-1].get('id') if rows and isinstance(rows[-1], dict) else None
            if not isinstance(cursor, str) or cursor == query.get('starting_after'):
                raise ConnectorError('Stripe pagination stalled. Retry later.')
            query['starting_after'] = cursor
        raise ConnectorError('Stripe exceeded the page limit. Reduce the account dataset before retrying.')

    def sync(self, project, *, resources=('charges', 'refunds', 'subscriptions'), namespace='default'):
        def record(metric, row, timestamp, value, unit):
            return {'type': 'event', 'id': stable_id('stripe', project, namespace, metric, row['id']),
                    'project_id': project, 'metric': metric, 'entity_id': row['id'], 'value': value, 'unit': unit,
                    'timestamp': datetime.fromtimestamp(timestamp, UTC).isoformat(), 'quality': 'provider_reported'}
        for resource in resources:
            if resource not in ('charges', 'refunds', 'subscriptions'):
                raise ConnectorError('Choose charges, refunds, or subscriptions.')
            try:
                for row in self.rows(resource):
                    if resource == 'charges' and row['status'] == 'succeeded' and row['paid'] is True:
                        yield record('stripe_payment', row, row['created'], row['amount'], row['currency'].upper() + '_minor')
                    elif resource == 'refunds' and row['status'] == 'succeeded':
                        yield record('stripe_refund', row, row['created'], row['amount'], row['currency'].upper() + '_minor')
                    elif resource == 'subscriptions':
                        yield record('stripe_subscription', row, row['created'], 1, 'count')
                        if row.get('canceled_at') and row.get('status') == 'canceled':
                            yield record('stripe_cancellation', row, row['canceled_at'], 1, 'count')
            except ConnectorError:
                raise
            except (KeyError, TypeError, ValueError, OSError, OverflowError, AttributeError):
                raise ConnectorError('Stripe returned an unexpected transaction shape.') from None


def ga_token():
    if os.environ.get('AIAGENTPM_GA4_TOKEN'):
        return os.environ['AIAGENTPM_GA4_TOKEN']
    try:
        import google.auth
        from google.auth.transport.requests import Request as GoogleRequest
        credentials, _ = google.auth.default(scopes=['https://www.googleapis.com/auth/analytics.readonly'])
        credentials.refresh(GoogleRequest())
        return credentials.token
    except Exception:
        raise ConnectorError('Set AIAGENTPM_GA4_TOKEN or configure Google ADC with the optional ga4 extra.') from None


def save_events(service, repo, connector, records):
    stored = 0
    with service.database.open(write=True) as db:
        for event in records:
            issues = validate_record(event)
            if issues:
                raise ConnectorError(f'Invalid {connector} event: {issues[0][1]}')
            previous = db.execute('SELECT connector FROM connector_events WHERE repo=? AND id=?', (repo, event['id'])).fetchone()
            if previous and previous['connector'] != connector:
                raise ConnectorError('This event ID belongs to another connector.')
            data = json_dump(event)
            cursor = db.execute("""INSERT INTO connector_events VALUES (?,?,?,?,?)
                ON CONFLICT(repo,id) DO UPDATE SET at=excluded.at,payload=excluded.payload
                WHERE connector_events.payload!=excluded.payload""", (repo, event['id'], connector, record_time(event), data))
            stored += cursor.rowcount
    return stored


def configure_cli(subparsers):
    csv_cli = subparsers.add_parser('import-csv', help='Preview or import mapped CSV events')
    csv_cli.add_argument('repo')
    csv_cli.add_argument('path', type=Path)
    csv_cli.add_argument('mapping', type=Path)
    csv_cli.add_argument('--apply', action='store_true')
    ga = subparsers.add_parser('import-ga4', help='Fetch aggregate observations using the Google Analytics Data API')
    ga.add_argument('repo')
    ga.add_argument('property')
    ga.add_argument('start', metavar='YYYY-MM-DD')
    ga.add_argument('end', metavar='YYYY-MM-DD')
    ga.add_argument('--dimension', action='append', default=[])
    ga.add_argument('--metric', action='append', default=[])
    ga.add_argument('--apply', action='store_true')
    stripe = subparsers.add_parser('import-stripe', help='Fetch payment, refund and subscription observations')
    stripe.add_argument('repo')
    stripe.add_argument('--resource', action='append', choices=['charges', 'refunds', 'subscriptions'])
    stripe.add_argument('--namespace', default='default')
    stripe.add_argument('--apply', action='store_true')


def run_cli(service, options):
    from .queries import Queries
    project = Queries(service).detail('project', options.repo)['id']
    mode = options.command.removeprefix('import-')
    status = service.database.setting('connectors', {})
    try:
        issues = []
        if mode == 'csv':
            with options.mapping.open(encoding='utf-8-sig') as stream:
                mapping = json.load(stream)
            records, issues = csv_preview(options.path, mapping, project)
        elif mode == 'ga4':
            records = list(GA4(ga_token()).sync(project, property_id=options.property, start=options.start,
                           end=options.end, dimensions=options.dimension, metrics=options.metric or ['sessions', 'keyEvents']))
        else:
            records = list(Stripe(os.environ.get('AIAGENTPM_STRIPE_KEY')).sync(project, namespace=options.namespace,
                           resources=options.resource or ('charges', 'refunds', 'subscriptions')))
        changed = save_events(service, options.repo, mode, records) if options.apply and not issues else 0
        status[mode] = {'at': now_iso(), 'status': 'validation_issues' if issues else 'imported' if options.apply else 'previewed',
                        'records': len(records), 'changed': changed}
        result = {'connector': mode, **status[mode], 'issues': issues[:100], 'issue_count': len(issues),
                  'sample': records[:5]}
        print(json.dumps(result, ensure_ascii=True, indent=2))
        return int(bool(issues))
    except (ValueError, OSError) as exc:
        status[mode] = {'at': now_iso(), 'status': 'failed',
                        'error': str(exc) if isinstance(exc, ConnectorError) else 'Check the input file and configuration.'}
        raise
    finally:
        service.database.set_setting('connectors', status)
