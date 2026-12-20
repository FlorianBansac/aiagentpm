import sqlite3
import tempfile
import unittest
from contextlib import closing
from datetime import UTC, datetime, timedelta
from pathlib import Path

from aiagentpm.database import Database, V1
from aiagentpm.metrics import configured_metrics, usage_totals
from aiagentpm.profiles import PALETTE
from aiagentpm.protocol import (block, external_url, included, initialize, iso, parse, relative_path, skill_from_file,
                                skill_front_matter, validate_record)
from aiagentpm.queries import temporal_status
from aiagentpm.repositories import github_url


class ProtocolTests(unittest.TestCase):
    def test_tool_credentials_and_verification_validation(self):
        tool = {'type': 'tool', 'id': 'db', 'project_id': 'one', 'name': 'Database', 'kind': 'database',
                'credentials': [{'id': 'login', 'storage': 'Host / environment', 'reference': 'DB_PASSWORD'}],
                'access': [{'agent_id': 'reporter', 'runtime': 'Cron on reporting host',
                            'permissions': ['Read'], 'credential_ids': ['login'], 'verification': 'documented'}]}
        self.assertEqual(validate_record(tool), [])
        self.assertTrue(included('.aiagentpm/tools.md', {'include': [], 'exclude': ['**']}))
        self.assertTrue(included('.aiagentpm/skills.md', {'include': [], 'exclude': ['**']}))
        invalid = [tool | {'credentials': [{'id': 'login', 'reference': 'DB_PASSWORD'}]},
                   tool | {'credentials': [tool['credentials'][0] | {'password': 'forbidden'}]},
                   tool | {'credentials': tool['credentials'] * 2},
                   tool | {'access': [tool['access'][0] | {'credential_ids': ['missing']}]},
                   tool | {'access': [tool['access'][0] | {'verification': 'verified'}]},
                   tool | {'access': [tool['access'][0] | {'last_verified_at': '2026-11-23T10:00:00'}]},
                   tool | {'access': [tool['access'][0] | {'permissions': 'Read'}]},
                   tool | {'access': [tool['access'][0] | {'runtime': ''}]},
                   tool | {'credentials': None}, tool | {'access': [None]}]
        for record in invalid:
            with self.subTest(record=record):
                rows, issues = parse(block([record, tool]), '.aiagentpm/tools.md')
                self.assertTrue(issues)
                self.assertEqual([r for _, r in rows], [tool])
        verified = tool | {'access': [tool['access'][0] | {'verification': 'verified', 'last_verified_at': '2026-11-23T10:00:00+07:00'}]}
        self.assertEqual(validate_record(verified), [])
        self.assertEqual(validate_record(tool | {'credentials': [{'id': 'login', 'storage': 'Unknown', 'reference': 'Unknown'}]}), [])

    def test_skill_front_matter(self):
        cases = {
            '---\nname: check\ndescription: Verify sources. # note\n---\n# Body': {'name': 'check', 'description': 'Verify sources.'},
            "﻿---\nname: \"Check: sources\"\ndescription: 'It''s quoted'\n---\n": {'name': 'Check: sources', 'description': "It's quoted"},
            '---\ndescription: >\n  Folded across\n  two lines.\nmetadata:\n  description: nested\n---\n': {'description': 'Folded across two lines.'},
            '---\ndescription: Plain start\n  continues here\nname: x\n---\n': {'description': 'Plain start continues here', 'name': 'x'},
            '---\ndescription: |\n  Literal\n\n  block\n---\n': {'description': 'Literal block'},
            '---\ndescription: ~\n---\n': {},
            '---\ndescription: Unclosed\n': {},
            '# No front matter\ndescription: ignored\n': {},
        }
        for text, expected in cases.items():
            with self.subTest(text=text):
                self.assertEqual(skill_front_matter(text), expected)
        path = 'team/.claude/skills/check/SKILL.md'
        record = skill_from_file('---\ndescription: Verify sources.\n---\n', path, 'demo', 'check')
        self.assertEqual((record['name'], record['path'], validate_record(record)), ('check', path, []))
        self.assertIsNone(skill_from_file('---\nname: check\n---\n', path, 'demo', 'check'))
        self.assertIsNone(skill_from_file('---\ndescription: Verify.\n---\n', 'notes/SKILL.md', 'demo', 'check'))

    def test_agent_lifecycle_fields_and_generated_briefs_are_not_indexed(self):
        agent = {'type': 'agent', 'id': 'scout-v2', 'name': 'Scout', 'status': 'paused', 'succeeds': ['scout-v1']}
        self.assertEqual(validate_record(agent), [])
        for invalid in ({'status': 'gone'}, {'succeeds': 'scout-v1'}, {'succeeds': ['bad id']}, {'succeeds': ['scout-v2']}):
            with self.subTest(invalid=invalid):
                self.assertTrue(validate_record(agent | invalid))
        run = {'type': 'run', 'id': 'r', 'project_id': 'one', 'agent_id': 'scout-v2', 'status': 'completed',
               'started_at': '2026-11-23T10:00:00Z'}
        self.assertEqual(validate_record(run | {'next_steps': 'Check the queue.'}), [])
        self.assertTrue(validate_record(run | {'next_steps': 3}))
        self.assertFalse(included('.aiagentpm/briefs/scout-v2.md', {'include': ['**/*.md']}))

    def test_multiple_fences_and_invalid_neighbors(self):
        project = {'type': 'project', 'id': 'one', 'name': 'One', 'extension': {'plain': 1}}
        value = block([project, {'type': 'task', 'id': 'invalid id'}])
        sample = '# Report\n\n' + '~~~~markdown\n' + value + '~~~~\n' + value + '\n~~~aiagentpm\n{ invalid }\n~~~\n' + value
        records, errors = parse(sample, 'reports/watch.md')
        self.assertEqual([record for _, record in records], [project, project])
        self.assertTrue(all(error.path == 'reports/watch.md' and error.line > 0 for error in errors))
        self.assertIn('APM-001', {error.code for error in errors})
        self.assertIn('APM-004', {error.code for error in errors})
        unicode_record = project | {'name': 'Name\u2028with a separator'}
        self.assertEqual(parse(block([unicode_record]))[0][0][1], unicode_record)

    def test_version_duplicate_keys_and_unclosed(self):
        for body, expected in (
            ('{"schema_version":true,"records":[]}', 'APM-002'),
            ('{"schema_version":2,"records":[]}', 'APM-002'),
            ('{"schema_version":1,"records":[],"records":[]}', 'APM-001'),
            ('{"schema_version":1,"records":[{"type":"event","value":1e3000}]}', 'APM-001'),
            ('{"schema_version":1}', 'APM-003'),
        ):
            rows, issues = parse('~~~aiagentpm\n' + body + '\n~~~')
            self.assertFalse(rows)
            self.assertEqual(issues[0].code, expected)
        self.assertEqual(parse('~~~aiagentpm\n')[1][0].code, 'APM-001')

    def test_timezones_and_schedule_validation(self):
        self.assertEqual(iso('2026-01-02T10:30:00+07:00'), '2026-01-02T03:30:00.000000Z')
        with self.assertRaises(ValueError):
            iso('2026-01-02T10:30:00')
        agent = {'type': 'agent', 'id': 'scout', 'name': 'Scout', 'schedule': {'type': 'scheduled'}}
        self.assertEqual(validate_record(agent | {'schedule': {'type': 'scheduled', 'cron': '0 9 * * 2,6'}}), [])
        self.assertIn('APM-102', {code for code, _ in validate_record(agent | {'schedule': {'type': 'scheduled', 'cron': 'every morning'}})})
        self.assertIn('APM-102', {code for code, _ in validate_record(agent)})
        agent['schedule'].update(detect_missing=False, timezone='UTC')
        self.assertEqual(validate_record(agent), [])
        agent['schedule']['timezone'] = 'not a timezone'
        self.assertIn('APM-105', {code for code, _ in validate_record(agent)})

    def test_scan_patterns_and_path_safety(self):
        match = {'include': ['reports/**/*.md', 'artifacts/*/a?.json'], 'exclude': ['**/generated/**']}
        self.assertTrue(included('reports/daily.md', match))
        self.assertTrue(included('reports/sub/daily.md', match))
        self.assertTrue(included('artifacts/run/a1.json', match))
        self.assertTrue(included('.aiagentpm/agents.md', {'include': []}))
        self.assertFalse(included('reports/generated/daily.md', match))
        self.assertFalse(included('reports/node_modules/index.md', match))
        self.assertFalse(included('artifacts/run/x/a1.json', match))
        for path in ('../target', '/root/path', 'one/../../outside.md', 'c:/escape', 't\\x',
                     '.git/config', 'a/CON.txt', 'a/NUL.txt', 'a/trailing. ', 'a/alternate:stream'):
            with self.subTest(path=path), self.assertRaises(ValueError):
                relative_path(path)

    def test_urls(self):
        self.assertEqual(external_url('https://example.org/path'), 'https://example.org/path')
        self.assertEqual(github_url('owner/project'), 'https://github.com/owner/project.git')
        for value in ('javascript:alert(1)', 'file:///secret', 'https://user:pass@example.org',
                      'https://example.com\\evil', 'data:text/html,hi', 'https://example.org:99999'):
            with self.subTest(value=value), self.assertRaises(ValueError):
                external_url(value)
        for remote in ('https://another.example/owner/repo', 'https://github.com@another.example/owner/repo',
                       'owner/../other', 'https://github.com/owner/repo?token=no'):
            with self.subTest(remote=remote), self.assertRaises(ValueError):
                github_url(remote)

    def test_setup_is_idempotent(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / 'AGENTS.md').write_text('Keep these instructions.\n', encoding='utf-8')
            (root / 'work.md').write_text('Existing work.\n', encoding='utf-8')
            self.assertEqual(len(initialize(root, 'one', 'One', ['work.md'])), 4)
            saved = (root / '.aiagentpm/project.md').read_bytes()
            self.assertEqual(initialize(root, 'other'), [])
            self.assertEqual((root / '.aiagentpm/project.md').read_bytes(), saved)
            self.assertEqual((root / 'AGENTS.md').read_text(encoding='utf-8'), 'Keep these instructions.\n')
            self.assertEqual((root / 'work.md').read_text(encoding='utf-8'), 'Existing work.\n')
            self.assertFalse((root / 'research').exists())


class DomainTests(unittest.TestCase):
    def test_grace_boundary_manual_and_explicit_failure(self):
        now = datetime(2026, 6, 1, 12, tzinfo=UTC)
        scheduled = {'schedule': {'type': 'scheduled', 'expected_interval_hours': 2, 'grace_minutes': 30}}
        fresh = {'indexed_time': (now - timedelta(hours=2, minutes=30)).isoformat(), 'status': 'completed'}
        fresh['started_at'] = fresh['indexed_time']
        self.assertEqual(temporal_status(scheduled, [fresh], now=now)[0], 'normal')
        self.assertEqual(temporal_status(scheduled, [fresh], now=now + timedelta(seconds=1))[0], 'missed')
        self.assertEqual(temporal_status(scheduled, [], now=now)[0], 'unknown')
        self.assertEqual(temporal_status({}, [fresh], now=now)[0], 'manual')
        self.assertEqual(temporal_status({}, [fresh | {'status': 'failed'}], now=now)[0], 'failed')
        scheduled['schedule']['first_expected_at'] = (now - timedelta(hours=1)).isoformat()
        self.assertTrue(temporal_status(scheduled, [], now=now)[2])

    def test_outcomes_distinct_rates_snapshots_and_missing(self):
        project = {'metrics': [{'id': 'a', 'aggregation': 'count_distinct_entities'},
            {'id': 'b', 'aggregation': 'count_distinct_entities'}, {'id': 'c', 'aggregation': 'count_distinct_entities'},
            {'id': 'fraction', 'aggregation': 'rate', 'numerator': 'b', 'denominator': 'a'},
            {'id': 'money', 'aggregation': 'sum', 'unit': 'USD'}, {'id': 'time', 'aggregation': 'average'}],
            'funnels': [{'stages': ['a', 'b', 'c']}]}
        def event(key, metric, entity, value=1, day=1, **extra):
            return {'id': key, 'metric': metric, 'entity_id': entity, 'value': value,
                    'indexed_time': f'2026-06-0{day}T00:00:00Z'} | extra
        events = [event('one', 'a', '1'), event('same', 'a', '1'), event('two', 'a', '2'),
                  event('advance', 'b', '1'), event('different', 'c', '3'),
                  event('m1', 'money', 'company', 10, unit='USD', measurement='snapshot'),
                  event('m2', 'money', 'company', 12, 2, unit='USD', measurement='snapshot'),
                  event('m3', 'money', 'another', 30, unit='EUR'),
                  event('t1', 'time', 'meeting', 10), event('t2', 'time', 'call', 2)]
        metrics, funnel = configured_metrics(project, events)
        values = {item['id']: item['value'] for item in metrics}
        self.assertEqual(values, {'a': 2, 'b': 1, 'c': 1, 'fraction': .5, 'money': 12, 'time': 6})
        self.assertEqual(funnel[0]['stages'][1]['rate'], .5)
        self.assertIsNone(funnel[0]['stages'][2]['rate'])
        self.assertTrue(funnel[0]['incomplete'])
        self.assertIsNone(configured_metrics(project, [])[0][0]['value'])

    def test_costs_separate_currencies_and_unknown(self):
        rows = [{'model': 'A', 'usage': {'input_tokens': 5, 'output_tokens': 3, 'cached_input_tokens': 2,
                  'cost_usd': .4, 'cost_source': 'estimated'}},
                {'model': 'B', 'usage': {'cost': 2, 'currency': 'EUR', 'cost_source': 'provider_reported'}},
                {'usage': None}]
        result = usage_totals(rows)
        self.assertEqual(result['total_tokens'], 8)
        self.assertEqual(result['costs'], {'USD': .4, 'EUR': 2})
        self.assertEqual(result['coverage']['cost'], 2)
        self.assertEqual(result['cost_sources']['estimated'], 1)
        self.assertIsNone(usage_totals([{}])['cost_usd'])
        self.assertIsNone(usage_totals([{}])['total_tokens'])


class MigrationTests(unittest.TestCase):
    def test_migrates_versions_and_keeps_settings_and_pending_records(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / 'index.sqlite3'
            with closing(sqlite3.connect(path)) as connection, connection:
                connection.executescript(V1)
                connection.execute('PRAGMA user_version=1')
                connection.execute("INSERT INTO repositories(id,kind,path) VALUES ('old','local','abc')")
                connection.execute("INSERT INTO settings VALUES ('sync_interval','120')")
                connection.execute("""INSERT INTO pending_writes VALUES ('old-op','old','task','{"type":"decision",
                    "id":"old-op","task_id":"task","project_id":"p","action":"record","resolved_at":"2026-01-01T00:00:00Z"}',
                    'pending_sync','2026-01-01T00:00:00Z',NULL,NULL)""")
            database = Database(path)
            self.assertEqual(database.setting('sync_interval', 0), 120)
            with database.open() as db:
                self.assertEqual(db.execute('PRAGMA user_version').fetchone()[0], 13)
                self.assertEqual(db.execute('SELECT status FROM pending_writes').fetchone()[0], 'pending_sync')
                # Existing connections receive the first logo color and an empty local profile.
                self.assertEqual(tuple(db.execute('SELECT color,profile FROM repositories').fetchone()), (PALETTE[0], '{}'))
            with self.assertRaises(RuntimeError):
                with database.open(write=True) as db:
                    db.execute("UPDATE settings SET value='0'")
                    raise RuntimeError
            self.assertEqual(database.setting('sync_interval', 0), 120)


if __name__ == '__main__':
    unittest.main()
