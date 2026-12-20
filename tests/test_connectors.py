import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from urllib.error import HTTPError
from urllib.parse import parse_qs, urlsplit

from aiagentpm.connectors import ConnectorError, GA4, Stripe, csv_preview, fetch_json, save_events
from aiagentpm.protocol import initialize
from aiagentpm.sync import Service


class ConnectorTests(unittest.TestCase):
    def test_csv_preview_and_idempotent_import_with_rollback(self):
        with tempfile.TemporaryDirectory() as directory:
            base = Path(directory)
            path = base / 'metrics.csv'
            path.write_text('key,day,amount\nevent-one,2026-01-01T12:00:00Z,7\nevent-one,2026-01-01T12:00:00Z,7\n',
                            encoding='utf-8')
            mapping = {'fields': {'id': 'key', 'timestamp': 'day', 'value': 'amount'}, 'defaults': {'metric': 'views'}}
            rows, issues = csv_preview(path, mapping, 'sample')
            self.assertEqual(issues, [])
            self.assertEqual(len(rows), 1)
            self.assertEqual(rows[0]['value'], 7)
            service = Service(base / 'data')
            root = base / 'project'
            root.mkdir()
            initialize(root, 'sample')
            repo = service.register(str(root))['id']
            self.assertEqual(save_events(service, repo, 'csv', rows), 1)
            self.assertEqual(save_events(service, repo, 'csv', rows), 0)
            with self.assertRaises(ConnectorError):
                save_events(service, repo, 'csv', [rows[0] | {'id': 'other'}, rows[0] | {'value': float('inf')}])
            with service.database.open() as db:
                self.assertEqual(db.execute('SELECT count(*) FROM connector_events').fetchone()[0], 1)
            with path.open('a', encoding='utf-8') as stream:
                stream.write('event-one,2026-01-01T12:00:00Z,9\n')
                stream.write('invalid,2026-01-01,NaN\n')
            preview, issues = csv_preview(path, mapping, 'sample')
            self.assertEqual(len(preview), 1)
            self.assertTrue(any('Conflicting' in issue['message'] for issue in issues))
            self.assertTrue(any('ISO 8601' in issue['message'] for issue in issues))

    def test_ga4_fetch_pages_and_normalize_stable_rows(self):
        calls = []
        def transport(url, token, body):
            calls.append((url, token, body))
            i = int(body['offset'])
            return {'rowCount': 2, 'metadata': {'timeZone': 'UTC'}, 'rows': [{
                'dimensionValues': [{'value': f'2026010{i+1}'}, {'value': 'organic'}],
                'metricValues': [{'value': str(9+i)}, {'value': '1'}],
            }]}
        ga = GA4('fixture-token', transport)
        options = dict(property_id='321', start='2026-01-01', end='2026-01-15',
                       dimensions=['sessionSource'], metrics=['sessions', 'keyEvents'])
        rows = list(ga.sync('sample', **options))
        self.assertEqual(len(rows), 4)
        self.assertEqual(calls[1][2]['offset'], '1')
        self.assertTrue(calls[0][0].endswith('/321:runReport'))
        self.assertEqual(rows[0]['metric'], 'sessions.by.sessionSource')
        self.assertEqual(rows[0]['channel'], 'organic')
        self.assertEqual(rows, list(ga.sync('sample', **options)))
        with self.assertRaises(ConnectorError):
            list(ga.sync('sample', **(options | {'property_id': '../unsafe'})))
        empty_ga = GA4('fixture-token', lambda *args: {'rowCount': 9, 'rows': []})
        with self.assertRaisesRegex(ConnectorError, 'pagination stalled'):
            list(empty_ga.sync('sample', **options))

    def test_stripe_cursor_and_read_only_fields(self):
        calls = []
        def transport(url, token):
            calls.append((url, token))
            parsed = urlsplit(url)
            keys = parse_qs(parsed.query)
            if parsed.path.endswith('charges'):
                if keys.get('starting_after') == ['ch_one']:
                    return {'has_more': False, 'data': [{'id': 'ch_two', 'created': 1700000000,
                        'currency': 'usd', 'amount': 30, 'status': 'failed', 'paid': False}]}
                return {'has_more': True, 'data': [{'id': 'ch_one', 'created': 1700000000,
                    'currency': 'usd', 'amount': 2500, 'status': 'succeeded', 'paid': True,
                    'billing_details': {'email': 'private@example.org'}}]}
            if parsed.path.endswith('refunds'):
                return {'has_more': False, 'data': [{'id': 're_one', 'created': 1700000000,
                    'currency': 'jpy', 'amount': 200, 'status': 'succeeded'}]}
            return {'has_more': False, 'data': [{'id': 'sub_one', 'created': 1700000000, 'canceled_at': 1700000130,
                'status': 'canceled'}]}
        rows = list(Stripe('fixture-token', transport).sync('sample'))
        self.assertEqual([row['metric'] for row in rows], [
            'stripe_payment', 'stripe_refund', 'stripe_subscription', 'stripe_cancellation'])
        self.assertEqual(rows[1]['unit'], 'JPY_minor')
        self.assertIn('starting_after=ch_one', calls[1][0])
        self.assertNotIn('private', json.dumps(rows))

    def test_authentication_errors_hide_provider_payload(self):
        with patch('aiagentpm.connectors.build_opener') as opener:
            opener.return_value.open.side_effect = HTTPError('https://example.org/', 401, 'secret', None, None)
            with self.assertRaisesRegex(ConnectorError, 'HTTP 401') as exc:
                fetch_json('https://example.org/', 'test-token')
            self.assertNotIn('secret', str(exc.exception))
            sent = opener.return_value.open.call_args.args[0]
            self.assertEqual(sent.get_method(), 'GET')
            self.assertEqual(sent.get_header('Authorization'), 'Bearer test-token')
        with self.assertRaises(ConnectorError):
            fetch_json('https://example.org/', None)


if __name__ == '__main__':
    unittest.main()
