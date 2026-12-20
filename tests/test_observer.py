"""End-to-end checks for local observation and confirmed human actions."""

import hashlib
import json
import tempfile
import threading
import unittest
from pathlib import Path
from unittest.mock import patch

from aiagentpm.briefs import OVERVIEW, render
from aiagentpm.cli import DASHBOARD, data_lock, main, validate_folder, workspace_lock
from aiagentpm.improvements import save as save_improvement
from aiagentpm.publication import publish_learning
from aiagentpm.repositories import Conflict
from aiagentpm.metrics import configured_metrics, observations, performance
from aiagentpm.observer import activity, mark_reviewed, personal, tracking
from aiagentpm.protocol import MAX_FILE, block, initialize
from aiagentpm.queries import Queries
from aiagentpm.server import Worker
from aiagentpm.sync import LEDGER, PROJECT, Service

STAMP = '2026-01-01T10:00:00Z'
AGENT = dict(type='agent', id='scout', name='Scout', teams=['Research'], swarms=['Survey'])
TASK = dict(type='task', id='t', project_id='demo', title='Check source', status='needs_human',
            requested_by='scout', action_type='review', created_at=STAMP)
ACTION = dict(action='approve', response='Verified source', human_minutes=3, follow_up_at=STAMP)


class ObserverTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.base = Path(temp.name)
        self.root = self.base / 'repo'
        self.root.mkdir()
        initialize(self.root, 'demo', 'Demo')
        self.write('.aiagentpm/agents.md', AGENT)
        self.write('.aiagentpm/tasks.md', TASK)
        self.service = Service(self.base / 'data')
        self.repo = self.service.register(str(self.root))['id']
        self.query = Queries(self.service)
        self.db = self.service.database
        self.sync()

    def sync(self, **opts):
        result = self.service.sync(**opts)[0]
        self.assertEqual(result['status'], 'synced', result)

    def write(self, path, *records):
        target = self.root / path
        target.parent.mkdir(exist_ok=True, parents=True)
        target.write_text(block(records), encoding='utf-8')

    def test_observe_without_agent_or_prompt_changes(self):
        self.write(PROJECT, dict(type='project', id='demo', name='Demo', project_group='research',
                                 scan={'run_logs':['runtime.jsonl','missing.jsonl']}))
        log = self.root / 'runtime.jsonl'
        run = dict(id='first', agent_id='guest', started_at=STAMP, status='success',
                   prompt='omitted', usage={'input_tokens':0,'internal':'omitted'})
        log.write_text(json.dumps(run) + '\ninvalid\n' + json.dumps(run | {'id':'second'}), encoding='utf-8')
        self.sync()
        info = tracking(self.query)
        guest, scout = info['assignments']
        self.assertFalse(guest['registered'])
        self.assertEqual((guest['run'], guest['usage']), (2,2))
        self.assertEqual(scout['teams'], ['Research'])
        self.assertEqual(scout['swarms'], ['Survey'])
        self.assertEqual(info['repositories'][0]['group'], 'research')
        self.assertEqual(info['repositories'][0]['missing_logs'], ['missing.jsonl'])
        with self.db.open() as db:
            self.assertNotIn('omitted', db.execute("SELECT payload FROM entities WHERE type='run'").fetchone()[0])
        with self.assertRaises(LookupError):
            self.service.preview(self.repo, 'runtime.jsonl')
        self.assertIn(2, [i['line'] for i in self.service.diagnostics()['issues'] if i['path']==log.name])
        self.assertEqual(performance(self.query)['usage']['runs'], 2)
        mark_reviewed(self.db, activity(self.db,{})['review']['until'])
        self.sync(rebuild_index=True)
        self.assertEqual(activity(self.db,{})['total'], 0)
        log.write_text(json.dumps(run), encoding='utf-8')
        self.sync()
        self.assertEqual(activity(self.db,{})['total'], 1)
        self.assertEqual(activity(self.db,{'mode':'timeline','q':'guest'})['total'], 1)

    def test_personal_state_survives_restart_without_repo_writes(self):
        before = {p:p.read_bytes() for p in self.root.rglob('*.md')}
        item = dict(repo=self.repo, type='task', id='t')
        personal(self.db, item | {'pinned':True})
        personal(self.db, item | {'remind_at':STAMP})
        other = Service(self.service.data)
        response = activity(other.database, {'mode':'bookmarks'})
        self.assertEqual(response['items'][0]['name'], 'Check source')
        self.assertEqual(response['review']['due'], 1)
        self.assertEqual(before, {p:p.read_bytes() for p in self.root.rglob('*.md')})

    def test_proposal_is_private_until_confirmed_and_rebuildable(self):
        with self.assertRaises(ValueError):
            self.service.queue_action(self.repo,'t',{'action':'complete'})
        op = self.service.queue_action(self.repo,'t', ACTION)
        with patch.object(self.service, '_append_local', side_effect=OSError('offline')):
            self.assertEqual(self.service.flush()[0]['status'], 'failed')
        with self.db.open() as db:
            preview = render(db,self.repo)
        self.assertIn(TASK['title'], preview[OVERVIEW])
        self.assertNotIn(ACTION['response'], str(preview))
        self.assertEqual(self.query.home()['proposals'], [
            dict(repo=self.repo,task_id='t',status='failed',name=TASK['title'])])
        self.assertEqual(activity(self.db,{'mode':'decisions'})['total'], 0)
        report = performance(self.query)['projects'][0]
        self.assertEqual((report['tasks_completed'],report['human_tasks'],report['human_minutes']), (0,1,None))
        other = Service(self.service.data)
        self.assertEqual(other.flush(op['id'])[0]['status'], 'synced')
        fresh = Service(self.base / 'fresh')
        fresh.register(str(self.root))
        fresh.sync()
        for service in (other,fresh):
            report = performance(Queries(service))['projects'][0]
            self.assertEqual((report['tasks_completed'],report['human_minutes']), (1,3))
            self.assertEqual(activity(service.database,{})['review']['due'],1)
        self.assertEqual(Queries(fresh).search('Verified source')[0]['id'],'t')
        personal(fresh.database,dict(repo=self.repo,type='decision',id=op['id']))
        self.assertEqual(activity(fresh.database,{})['review']['due'],0)
        self.assertEqual(activity(other.database,{})['review']['due'],1)

    def test_ledger_size_and_readback(self):
        path = self.root / LEDGER
        original = b'# Notes\n' + b' ' * (MAX_FILE - 40)
        path.write_bytes(original)
        op = self.service.queue_action(self.repo,'t',ACTION)
        self.assertEqual(self.service.flush()[0]['status'],'conflict')
        self.assertEqual(path.read_bytes(),original)
        path.write_text('# Notes\n',encoding='utf-8')
        with patch.object(self.service,'_append_local'):
            self.assertEqual(self.service.flush(op['id'])[0]['status'],'conflict')
        self.assertEqual(self.service.flush(op['id'])[0]['status'],'synced')

    def test_publishing_requires_opt_in_and_preserves_edits(self):
        target = self.root / OVERVIEW
        self.assertEqual(self.service.publish_briefs(automatic=True),[])
        self.assertFalse(target.exists())
        self.service.set_briefs(self.repo, True)
        self.assertEqual(self.service.publish_briefs(automatic=True)[0]['status'],'published')
        target.write_text('My notes',encoding='utf-8')
        self.assertEqual(self.service.publish_briefs(automatic=True)[0]['status'],'failed')
        self.assertEqual(target.read_text(),'My notes')
        self.assertTrue(self.service.repository(self.repo)['brief_error'])
        fresh = Service(self.base / 'fresh')
        fresh.register(str(self.root))
        fresh.sync()
        self.assertEqual(fresh.publish_briefs()[0]['status'],'failed')
        self.assertEqual(target.read_text(),'My notes')

    def test_registering_a_skill_clears_discovery_warning(self):
        path = '.agents/skills/check/SKILL.md'
        skill = self.root / path
        skill.parent.mkdir(parents=True)
        skill.write_text('# Check',encoding='utf-8')
        self.sync()
        def unregistered():
            return any(i['code']=='APM-107' for i in self.service.diagnostics()['issues'])
        self.assertTrue(unregistered())
        self.write('.aiagentpm/skills.md',dict(type='skill',project_id='demo',id='check',name='Check',path=path,description='Verify sources.'))
        self.sync()
        self.assertFalse(unregistered())
        self.assertEqual(tracking(self.query)['skills'],[])
        self.assertEqual(self.query.search('Verify sources',self.repo)[0]['type'],'skill')

    def test_skill_front_matter_describes_unregistered_skills(self):
        own, other = '.claude/skills/check/SKILL.md', 'team/.cursor/skills/check/SKILL.md'
        def skill(path, description):
            target = self.root / path
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_text(f'---\nname: check\ndescription: {description}\n---\n# Steps\n', encoding='utf-8')
        def listed():
            return sorted((item['id'], item['path'], item['description']) for item in self.query.skills()['items'])
        def warned():
            return sorted(i['path'] for i in self.service.diagnostics()['issues'] if i['code'] == 'APM-107')
        skill(own, 'Verify sources.')
        skill(other, 'Check team drafts.')
        self.sync()
        self.assertEqual(listed(), [('check', own, 'Verify sources.'),
                                    ('skill:' + hashlib.sha256(other.encode()).hexdigest()[:12], other, 'Check team drafts.')])
        self.assertEqual((warned(), tracking(self.query)['skills']), ([], []))
        # A registration takes precedence and keeps its own ID; the other file then takes the folder name.
        self.write('.aiagentpm/skills.md', dict(type='skill', project_id='demo', id='verify', name='Verify',
                                                path=own, description='Registered text.'))
        self.sync()
        self.assertEqual(listed(), [('check', other, 'Check team drafts.'), ('verify', own, 'Registered text.')])
        (self.root / '.aiagentpm/skills.md').unlink()
        skill(other, 'Edited.')
        (self.root / own).write_text('# No front matter', encoding='utf-8')
        self.sync()
        self.assertEqual(listed(), [('check', other, 'Edited.')])
        self.assertEqual(warned(), [own])
        self.assertEqual([s['path'] for s in tracking(self.query)['skills']], [own])
        self.sync(rebuild_index=True)
        self.assertEqual((listed(), warned()), ([('check', other, 'Edited.')], [own]))

    def test_rate_freshness_and_mixed_currency(self):
        metrics = [{'id':'hit'}, {'id':'view'}, dict(id='rate',aggregation='rate',numerator='hit',denominator='view')]
        events = [dict(metric=key,id=key,indexed_time=STAMP) for key in ('hit','view')]
        events.append(dict(metric='other',id='new',indexed_time='2026-12-01T00:00:00Z'))
        rate = configured_metrics({'metrics':metrics},events)[0][-1]
        self.assertEqual((rate['observed_at'],rate['samples'],rate['value']), (STAMP,2,1))
        run = dict(type='run',project_id='demo',agent_id='scout',started_at=STAMP,status='success')
        self.write('reports/runs.md',run | dict(id='a',usage={'cost_usd':1}),
                   run | dict(id='b',usage={'cost':2,'cost_currency':'EUR'}),
                   dict(type='artifact',id='out',project_id='demo',agent_id='scout',
                        title='Report',kind='report',status='accepted',path='reports/runs.md'))
        self.sync()
        agent = performance(self.query)['agents'][0]
        self.assertEqual(agent['accepted_artifacts'],1)
        self.assertEqual(agent['usage']['costs'],{'USD':1,'EUR':2})
        self.assertIsNone(agent['cost_per_accepted'])

    def test_offline_validation_and_single_writer(self):
        with patch('aiagentpm.sync.git', return_value=b'https://github.com/example/test.git'), \
                patch('aiagentpm.sync.github_metadata') as network:
            validate_folder(self.root)
            network.assert_not_called()
        with data_lock(self.service.data) as first, data_lock(self.service.data) as second:
            self.assertTrue(first)
            self.assertFalse(second)

    def test_commands_wait_for_a_sync_and_find_a_running_dashboard(self):
        data, note = self.service.data, self.service.data / DASHBOARD
        ready, done = threading.Event(), threading.Event()

        def hold():
            with data_lock(data):
                ready.set()
                done.wait(10)

        other = threading.Thread(target=hold)
        other.start()
        self.addCleanup(done.set)
        self.assertTrue(ready.wait(5))
        with workspace_lock(data) as state:
            self.assertEqual(state, (False, None))
        note.write_text('http://127.0.0.1:8765/', encoding='utf-8')
        with patch('builtins.print') as output:
            self.assertEqual(main(['--data-dir', str(data), 'serve', '--no-browser']), 0)
            self.assertIn('already running at http://127.0.0.1:8765/', output.call_args.args[0])
            self.assertEqual(main(['--data-dir', str(data), 'sync']), 1)
        note.unlink()
        timer = threading.Timer(.5, done.set)
        timer.start()
        with patch('sys.stderr'), workspace_lock(data, 10) as state:
            self.assertEqual(state, (True, None))
        other.join()
        note.write_text('stale', encoding='utf-8')
        with workspace_lock(data) as state:
            self.assertEqual(state, (True, None))
        self.assertFalse(note.exists())

    def test_authority_precedes_time_window(self):
        event = dict(type='event', id='obs', project_id='demo', timestamp=STAMP, metric='visits', value=1)
        self.write('reports/events.md', event)
        self.sync()
        with self.db.open(write=True) as db:
            db.execute("INSERT INTO connector_events VALUES (?,?,?,?,?)",
                       (self.repo,'obs','fixture','2026-06-01T00:00:00Z',json.dumps(event | {'value':2})))
            self.assertEqual(list(observations(db,self.repo,start='2026-05-01')),[])
            self.assertEqual([e['value'] for _,e in observations(db)], [1])

    def test_periodic_worker_detects_handoff_without_touching_the_project(self):
        self.db.set_setting('sync_interval', 1)
        self.write('reports/handoff.md', TASK | dict(id='t2', title='Choose a venue'))
        before = {p:p.read_bytes() for p in self.root.rglob('*') if p.is_file()}
        observed = threading.Event()
        sync = self.service.sync

        def notify(*args, **kwargs):
            result = sync(*args, **kwargs)
            observed.set()
            return result

        with patch.object(self.service, 'sync', side_effect=notify):
            worker = Worker(self.service, startup=False)
            try:
                self.assertTrue(observed.wait(timeout=10))
            finally:
                worker.stop.set()
                worker.thread.join(timeout=5)
        self.assertFalse(worker.thread.is_alive())
        self.assertEqual(self.query.home()['totals']['human'],2)
        self.assertEqual(before, {p:p.read_bytes() for p in self.root.rglob('*') if p.is_file()})

    def test_context_search_is_scoped_with_or_without_fts(self):
        self.write(PROJECT, dict(type='project',id='demo',name='Demo',goals=['Grow membership']))
        self.write('.aiagentpm/tools.md',dict(type='tool',project_id='demo',id='db',
                                             name='Membership database',kind='database'))
        self.sync()
        for fts in (self.db.fts,False):
            self.db.fts = fts
            self.assertEqual({r['type'] for r in self.query.search('membership')},{'tool','goal'})
            self.assertEqual(self.query.search('membership','other'),[])

    def test_project_review_is_independent_and_counts_changed_records_only(self):
        second = self.base / 'second'
        second.mkdir()
        initialize(second,'second','Second')
        other = self.service.register(str(second))['id']
        self.sync()
        def current():
            return activity(self.db,{'repo':self.repo})['review']
        first = current()
        self.assertEqual(first['counts'], {'task':1})
        mark_reviewed(self.db,first['until'],self.repo)
        self.assertEqual(current()['changes'],0)
        self.assertEqual({r['repo'] for r in activity(self.db,{})['items']},{other})
        self.write('.aiagentpm/tasks.md', TASK,TASK | dict(id='new',title='New request'))
        self.sync()
        self.assertEqual(current()['counts'],{'task':1})
        self.sync(rebuild_index=True)
        self.assertEqual(current()['counts'],{'task':1})
        mark_reviewed(self.db,first['until'],self.repo)
        self.assertEqual(current()['changes'],1)
        self.assertEqual(self.query.home()['totals']['human'],2)

    def test_home_lists_agents_to_check(self):
        cron = dict(type='scheduled', cron='0 9 * * *', timezone='UTC', detect_missing=False)
        self.write('.aiagentpm/agents.md', AGENT | dict(schedule=cron), AGENT | dict(id='editor', name='Editor'),
                   AGENT | dict(id='old', name='Old', status='retired', schedule=cron))
        run = dict(type='run', project_id='demo', status='completed', started_at=STAMP)
        self.write('reports/runs.md', run | dict(id='s1', agent_id='scout'), run | dict(id='o1', agent_id='old'),
                   *(run | dict(id=f'e{i}', agent_id='editor', status='partial') for i in range(3)))
        self.sync()
        checks = {c['agent']: c for c in self.query.home()['checks']}
        self.assertEqual(set(checks), {'scout', 'editor'})
        self.assertEqual(checks['scout']['unreported'][0], '2026-01-02T09:00:00.000000Z')
        self.assertFalse(checks['scout']['failed'])
        self.assertEqual((checks['editor']['partial'], checks['editor']['missed']), (3, False))
        issues = self.query.agents({'health': 'issues'})['items']
        self.assertEqual({agent['id'] for agent in issues}, {'scout', 'editor'})
        self.assertEqual(self.query.projects()[0]['agent_issues'], 2)

    def test_home_focus_and_noop_sync(self):
        self.write('.aiagentpm/tasks.md',TASK,TASK | dict(id='ordinary',status='todo'),
                   TASK | dict(id='blocked',status='blocked',priority='P0'))
        self.sync()
        self.assertEqual([r['id'] for r in self.query.list('task',{'attention':'1'})['items']],['t','blocked'])
        self.assertEqual(self.query.list('task')['total'],3)
        before = self.service.status()['repositories'][0]
        self.sync()
        after = self.service.status()['repositories'][0]
        self.assertEqual(before['generation'],after['generation'])
        self.assertGreater(self.db.storage()['file'],0)
        self.write('.aiagentpm/tasks.md',TASK)
        self.sync()
        self.assertGreater(self.service.status()['repositories'][0]['generation'],before['generation'])

    def test_experiment_snapshots_ignore_view_filters_and_freeze_at_review(self):
        self.write(PROJECT, dict(type='project', id='demo', name='Demo',
            goals=[dict(id='grow', title='Grow', metric='sales', target=15)],
            metrics=[dict(id='sales', aggregation='sum'), dict(id='unknown', aggregation='count')]))
        events = [dict(id='s'+str(i), project_id='demo', type='event', metric='sales', value=value,
                       timestamp=f'2026-01-{day}T10:00:00Z')
                  for i, (day, value) in enumerate([('01',0), ('08',3), ('15',9)])]
        self.write('reports/outcomes.md', *events)
        self.sync()
        with patch('aiagentpm.improvements.now_iso', return_value='2026-01-15T11:00:00Z'):
            data = performance(self.query, {'improve':'1','from':'2027-01-01'})
            measures = data['cards'][self.repo]['metrics']
            self.assertEqual((measures['sales']['previous'], measures['sales']['value']), (0,3))
            self.assertIsNone(measures['unknown']['value'])
            idea = dict(action='track', repo=self.repo, area='Sales', title='Trial', plan='Measure weekly sales',
                        goal='grow', metric='sales')
            with self.assertRaises(ValueError):
                save_improvement(self.db, idea | dict(metric='invalid'))
            key = save_improvement(self.db, idea)['id']
        with patch('aiagentpm.improvements.now_iso', return_value='2026-01-22T11:00:00Z'):
            save_improvement(self.db, dict(action='finish',id=key,result='Check cohort size'))
        with patch('aiagentpm.improvements.now_iso', return_value='2026-02-22T11:00:00Z'):
            details = performance(self.query, {'improve':'1'})['saved'][0]['details']
        self.assertEqual((details['baseline']['value'],details['current']['value']), (3,9))
        self.assertEqual(details['goal_title'], 'Grow')

    def test_learning_requires_review_is_project_scoped_and_survives_reindex(self):
        key = save_improvement(self.db,dict(repo=self.repo, action='track', title='Private idea', area='Testing',
                                           plan='Private plan', evidence='Private evidence'))['id']
        share = dict(id=key, repo=self.repo, project_id='demo', title='Test finding', evidence='Report 1',
                     destination='local', finding='Keep the short checklist', scope='Pilot only')
        with self.assertRaises(LookupError):
            publish_learning(self.service,share)
        save_improvement(self.db,dict(action='finish',id=key,result='Private result'))
        path = self.root / '.aiagentpm/learnings.md'
        self.assertFalse(path.exists())
        with self.assertRaises(Conflict):
            publish_learning(self.service,share | dict(project_id='other'))
        with self.assertRaises(ValueError):
            publish_learning(self.service,share | dict(evidence=''))
        path.write_text('# Notes\n\n```aiagentpm\ninvalid\n```\n',encoding='utf-8')
        with self.assertRaises(Conflict):
            publish_learning(self.service,share)
        self.assertIn('invalid',path.read_text())
        path.write_text('# Notes\n',encoding='utf-8')
        publish_learning(self.service,share)
        publish_learning(self.service,share)
        with self.assertRaises(Conflict):
            publish_learning(self.service,share | dict(finding='Conflicting finding'))
        content = path.read_text(encoding='utf-8')
        self.assertTrue(content.startswith('# Notes'))
        self.assertEqual(content.count('Test finding'),1)
        self.assertNotIn('Private',content)
        self.sync(rebuild_index=True)
        with self.db.open() as db:
            brief = render(db,self.repo)['.aiagentpm/briefs/scout.md']
        self.assertIn('Keep the short checklist',brief)
        self.assertNotIn('Private',brief)
        self.assertEqual(performance(self.query,{'improve':'1'})['learnings'][0]['scope'],'Pilot only')

    def test_improvements_use_evidence_and_keep_notes_local(self):
        self.write('.aiagentpm/agents.md',AGENT | dict(schedule=dict(type='scheduled',expected_interval_hours=1)))
        run = dict(type='run',project_id='demo',started_at=STAMP,agent_id='scout',status='failed',duration_seconds=3700)
        self.write('reports/jobs.md',run | {'id':'a'},run | {'id':'b'},
                   run | dict(id='c',agent_id='unknown',status='success'))
        self.sync()
        before = {p:p.read_bytes() for p in self.root.rglob('*.md')}
        report = performance(self.query,{'improve':'1'})
        ideas = report['ideas']
        self.assertTrue(any('interval' in i['title'] for i in ideas))
        self.assertTrue(any(i['area']=='Data collection' for i in ideas))
        self.assertTrue(any(i['area']=='Agents' and i['agent']=='unknown' for i in ideas))
        failures = next(i for i in ideas if 'repeated failures' in i['title'])
        self.assertIn('2 of the latest 2',failures['evidence'])
        later = performance(self.query,{'improve':'1','from':'2026-01-02'})
        self.assertFalse(any('failures' in i['title'] for i in later['ideas']))
        for _ in range(2):
            save_improvement(self.db,failures | dict(action='track'))
        save_improvement(self.db,dict(action='finish',id=failures['id'],result='Reduced duplicates'))
        stored = performance(Queries(Service(self.service.data)),{'improve':'1'})['saved']
        self.assertEqual(len(stored),1)
        self.assertEqual(stored[0]['result'],'Reduced duplicates')
        self.assertEqual(stored[0]['evidence'],failures['evidence'])
        self.assertNotIn('saved',performance(self.query))
        self.assertEqual(before,{p:p.read_bytes() for p in self.root.rglob('*.md')})
        with self.assertRaises(ValueError):
            save_improvement(self.db,dict(action='track',title=' ',area='Anything',plan='Test'))

    def test_structure_suggestions_are_tied_to_the_source(self):
        self.write(PROJECT,dict(type='project',id='demo',name='Demo',scan={'run_logs':['missing.jsonl']}))
        self.write('.aiagentpm/agents.md',AGENT | {'status':'retired'})
        self.sync()
        def ideas():
            return performance(self.query,{'improve':'1'})['ideas']
        self.assertTrue(any('missing.jsonl' in i['evidence'] for i in ideas()))
        self.assertTrue(any('successor' in i['evidence'] for i in ideas()))
        self.write('.aiagentpm/agents.md',AGENT)
        (self.root / 'missing.jsonl').write_text('',encoding='utf-8')
        self.sync()
        self.assertFalse(ideas())

    def test_home_wakes_for_the_next_reminder_with_no_report_writes(self):
        when = '2099-01-01T12:00:00Z'
        self.write('.aiagentpm/tasks.md', TASK | {'due_at':'2099-01-02T12:00:00Z'})
        self.sync()
        item = dict(repo=self.repo,type='task',id='t')
        personal(self.db, item | {'remind_at':when})
        self.assertEqual(self.query.home()['next_refresh'],'2099-01-01T12:00:00.000000Z')
        personal(self.db, item | {'remind_at':None})
        self.assertEqual(self.query.home()['next_refresh'],'2099-01-02T12:00:00.000000Z')

    def test_project_can_suggest_any_improvement_without_asking_for_a_human(self):
        idea = TASK | dict(kind='improvement',status='todo',title='Review the onboarding checklist')
        self.write('.aiagentpm/tasks.md',idea)
        self.sync()
        self.assertEqual(self.query.home()['totals']['human'],0)
        self.assertEqual(performance(self.query,{'improve':'1'})['ideas'][0]['task'],'t')
        self.write('.aiagentpm/tasks.md',idea | dict(status='completed'))
        self.sync()
        self.assertEqual(performance(self.query,{'improve':'1'})['ideas'],[])
