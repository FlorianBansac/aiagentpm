"""Deterministic, fictional multi-project fixtures for local demos and tests."""

import csv
from datetime import UTC, datetime, timedelta
from pathlib import Path

from .protocol import block
from .repositories import git


def create_examples(destination, *, baseline=None, commits=False):
    destination = Path(destination)
    if baseline is None:
        baseline = datetime.now(UTC).replace(second=0, microsecond=0)
    def at(days=0, hours=0):
        return (baseline + timedelta(days=days, hours=hours)).isoformat(timespec='seconds')
    def entry(record_type, key, **fields):
        return {'type': record_type, 'id': key} | fields
    def write(folder, name, heading, rows=(), prose=''):
        target = folder / name
        target.parent.mkdir(parents=True, exist_ok=True)
        try:
            with target.open('x', encoding='utf-8', newline='\n') as stream:
                stream.write(f'# {heading}\n\n' + (prose + '\n\n' if prose else '') + (block(list(rows)) if rows else ''))
        except FileExistsError:
            pass
    projects = [
        ('atlas-research', 'Atlas Research', 'Infrastructure sourcing and market intelligence.',
         ['Qualify infrastructure buyers', 'Validate supplier capacity'], [
             ('discovered', 'Prospects discovered'), ('qualified', 'Qualified prospects'), ('contacted', 'Contacted'),
             ('replied', 'Replies received'), ('converted', 'Conversions')]),
        ('northstar', 'Northstar SDK', 'Developer tooling, integration quality, and releases.',
         ['Ship reliable integrations', 'Reduce integration setup time'], [('merged', 'Merged changes')]),
        ('signal-studio', 'Signal Studio', 'Editorial planning and content distribution.',
         ['Publish useful research', 'Track measurable engagement'], [('published', 'Posts published'), ('engagement', 'Engaged readers')]),
    ]
    shared = entry('agent', 'codex-builder', name='Codex Builder', teams=['Engineering'], platform='Codex', execution='local', manager='Herdr',
                   role='Implementation and code review', schedule={'type': 'manual'},
                   location={'type': 'terminal', 'description': 'Herdr workspace → Codex Builder', 'identifier': 'codex-builder'})
    atlas_report = 'research/capacity-brief.md'
    north_report = 'reports/release-review.md'
    signal_report = 'reports/editorial-handoff.md'
    paths = []
    for project_id, name, description, goals, metrics in projects:
        root = destination / project_id
        paths.append(root)
        has_history = (root / '.git').exists() and git(root, 'rev-parse', '--verify', 'HEAD', optional=True)
        if (root / '.aiagentpm/decisions.md').is_file() and (not commits or has_history):
            continue
        root.mkdir(parents=True, exist_ok=True)
        write(root, '.aiagentpm/project.md', name, [entry('project', project_id, name=name, description=description,
              goals=([{'id':'qualified-buyers', 'title':'Qualify ten infrastructure buyers', 'status':'active',
                       'success_criteria':'Ten distinct buyers meet the qualification criteria.', 'owner':'Market Scout',
                       'metric':'qualified', 'target':10, 'baseline':0, 'due_at':at(30),
                       'task_ids':['ATL-104'], 'artifact_ids':['ATL-A1'],
                       'evidence':[{'type':'report','path':atlas_report,'label':'Buyer qualification evidence'}]}, *goals]
                     if project_id == 'atlas-research' else goals), timezone='UTC', website='https://example.org/' + project_id,
              scan={'include': ['reports/**/*.md', 'research/**/*.md', 'artifacts/**/*']},
              metrics=[{'id': key, 'label': label, 'unit': 'count',
                         'aggregation': 'count_distinct_entities'} for key, label in metrics],
              dashboard_metrics=[metrics[min(1, len(metrics)-1)][0]],
              funnels=[{'id': 'pipeline', 'label': 'Prospect pipeline', 'stages': [key for key, _ in metrics]}]
              if project_id == 'atlas-research' else [])])
        def row(record_type, key, **fields):
            return entry(record_type, key, project_id=project_id, **fields)
        write(root, '.aiagentpm/tools.md', 'Tools and access', [
            row('tool', 'reporting-database', name='Reporting database', kind='database',
                account='Reporting reader', environment='Production', url='https://example.org/database-access',
                credentials=[{'id': 'database-login', 'label': 'Reporting login',
                              'storage': 'GitHub Actions secrets / ' + project_id,
                              'reference': 'REPORTING_DATABASE_URL'}],
                access=[{'agent_id': 'codex-builder', 'runtime': 'GitHub Actions / report-check workflow',
                         'permissions': ['Read reporting tables'], 'credential_ids': ['database-login'],
                         'verification': 'documented'}]),
            row('tool', 'project-mailbox', name='Project mailbox', kind='email',
                account='team@example.org', environment='Production',
                credentials=[{'id': 'mail-session', 'label': 'Mail session', 'storage': 'Unknown', 'reference': 'Unknown'}],
                access=[])
        ])
        def task(key, title, agent, *, kind='review', priority='P2', status='todo', due=0, **fields):
            return row('task', key, title=title, requested_by=agent, kind=kind, priority=priority, status=status,
                       created_at=at(-3), due_at=at(due, 6), **fields)
        def run(key, agent, summary, days, status='completed', usage=None, model=None):
            return row('run', key, agent_id=agent, started_at=at(days, -1), completed_at=at(days), status=status,
                       summary=summary, usage=usage, model=model)
        def event(key, metric, entity, agent, days=-1):
            return row('event', key, metric=metric, entity_id=entity, value=1, unit='count', agent_id=agent,
                       timestamp=at(days), quality='agent_reported')
        def artifact(key, title, agent, kind, **fields):
            return row('artifact', key, title=title, created_by=agent, kind=kind, created_at=at(-1), **fields)
        def scheduled(key, title, platform, role):
            return entry('agent', key, name=title, platform=platform, role=role, execution='remote',
                         swarms=['Market research'] if project_id == 'atlas-research' else [],
                         schedule={'type': 'scheduled', 'description': 'Daily at 08:00', 'timezone': 'UTC',
                                   'expected_interval_hours': 24, 'grace_minutes': 120},
                         location={'type': 'platform', 'url': 'https://example.org/agents/' + key})
        if project_id == 'atlas-research':
            scouts = [scheduled('market-scout', 'Market Scout', 'OpenAI', 'Research qualified infrastructure buyers'),
                      scheduled('supplier-watch', 'Supplier Watch', 'Grok', 'Monitor market supply and pricing'), shared]
            scouts[0]['skills'] = ['verify-sources']
            write(root, '.agents/skills/verify-sources/SKILL.md', 'Verify sources',
                  prose='Compare a buyer claim with its primary source. Record the date and flag uncertainty.')
            # The registry describes a skill file without front matter; the second skill describes itself.
            write(root, '.aiagentpm/skills.md', 'Research skills', [
                row('skill', 'verify-sources', name='Verify sources', path='.agents/skills/verify-sources/SKILL.md',
                    description='Check buyer claims against primary sources before outreach.')])
            summary = root / '.claude/skills/summarize-findings/SKILL.md'
            summary.parent.mkdir(parents=True, exist_ok=True)
            if not summary.exists():
                summary.write_text('---\nname: Summarize findings\ndescription: Condense a research run into the '
                                   'decisions a reviewer can act on.\n---\n\n# Summarize findings\n\nFor each finding, '
                                   'list the claim, its source and the open question.\n', encoding='utf-8', newline='\n')
            tasks = [
                task('ATL-104', 'Review qualified infrastructure buyers', 'market-scout', kind='opportunity', status='needs_human',
                     priority='P0', due=-1, owner_type='human', action_type='review', handoff_at=at(-1),
                     description='Three organizations match the capacity and geography criteria. Review the shortlist and record who should move to outreach.',
                     instructions='Check location, availability, and the evidence for each buyer before approving.',
                     links=[{'type': 'artifact', 'path': 'artifacts/buyer-shortlist.csv', 'label': 'Open shortlist'}],
                     action_targets=[{'type': 'website', 'url': 'https://example.org/buyers', 'label': 'Buyer workspace'}]),
                task('ATL-107', 'Validate supplier capacity estimates', 'supplier-watch', kind='research', due=2),
                task('ATL-111', 'Contact the shortlisted providers', 'market-scout', kind='outreach', due=3, status='needs_human',
                     owner_type='human', action_type='outreach', prepared_text='Hello, could you confirm capacity and lead time for the next quarter?',
                     action_targets=[{'type': 'crm', 'url': 'https://example.org/crm', 'label': 'Open CRM'}]),
                task('ATL-093', 'Verify the market notes', 'market-scout', kind='research', status='needs_human', action_type='review', due=-4),
            ]
            outcomes = [event(f'ATL-E-{metric}-{i:02}', metric, f'prospect-{i:02}', 'market-scout', -i % 4 - 4)
                        for metric, amount in [('discovered', 12), ('qualified', 7), ('contacted', 4), ('replied', 2)]
                        for i in range(amount)]
            supplier = artifact('ATL-A2', 'Regional capacity research brief', 'supplier-watch', 'research_report',
                                path=atlas_report, source_run_id='atlas-run-03', important=True, status='accepted')
            write(root, atlas_report, 'Regional capacity update', [
                run('atlas-run-01', 'market-scout', 'Reviewed and qualified three infrastructure buyers.', 0,
                    usage={'input_tokens': 20100, 'output_tokens': 3890, 'cost_usd': 0.74, 'cost_source': 'provider_reported'}, model='Research model'),
                run('atlas-run-02', 'codex-builder', 'Validated the report ingestion and CSV columns.', -2,
                    usage={'input_tokens': 7100, 'output_tokens': 3100, 'cost_usd': 0.27, 'cost_source': 'agent_reported'}, model='Coding model'),
                run('atlas-run-03', 'supplier-watch', 'Verified capacity notes against the published availability data.', 0,
                    usage={'input_tokens': 8100, 'output_tokens': 1340, 'cost_usd': 0.19, 'cost_source': 'estimated'}, model='Research model'),
                artifact('ATL-A1', 'Qualified buyer shortlist', 'market-scout', 'prospect_list', path='artifacts/buyer-shortlist.csv',
                         status='needs_review', task_ids=['ATL-104', 'ATL-111'], source_run_id='atlas-run-01', important=True),
                supplier, *outcomes], 'This fictional report compares regional infrastructure capacity and buyer requirements. Source links are illustrative.')
            write(root, 'reports/repeated-observations.md', 'Repeated observations', outcomes[:3])
            write(root, 'reports/malformed-note.md', 'Legacy draft', prose='~~~aiagentpm\n{ broken: true }\n~~~')
            shortlist = root / 'artifacts/buyer-shortlist.csv'
            if not shortlist.exists():
                shortlist.parent.mkdir(exist_ok=True)
                with shortlist.open('x', encoding='utf-8', newline='') as stream:
                    csv.writer(stream).writerows([['reference', 'region', 'qualification'],
                                                 ['Prospect A', 'APAC', 'Capacity confirmed'],
                                                 ['Prospect B', 'Europe', 'Timeline under review'],
                                                 ['Prospect C', 'North America', 'Commercial fit']])
            decisions = [row('decision', 'ATL-D1', task_id='ATL-093', action='approve', resulting_status='completed',
                             resolved_at=at(-2), resolved_by='human', response='Verified all market notes.', human_minutes=12)]
        elif project_id == 'northstar':
            scouts = [shared, scheduled('test-runner', 'Integration Runner', 'GitHub Actions', 'Run integration checks and report failures')]
            tasks = [
                task('NS-082', 'Review SDK authentication changes', 'codex-builder', kind='development', status='needs_human',
                     priority='P1', due=0, owner_type='human', action_type='approval', handoff_at=at(0, -2),
                     description='Review the credential loading and token-refresh changes before merging.',
                     instructions='Check invalid credentials, refresh behavior, and the new integration tests.',
                     action_targets=[{'type': 'pull_request', 'url': 'https://example.org/pulls/82', 'label': 'Open pull request'}]),
                task('NS-084', 'Fix the failing sandbox integration', 'test-runner', priority='P1', status='blocked', kind='bug', due=-1),
                task('NS-087', 'Update the integration guide', 'codex-builder', kind='development', due=1,
                     description='Document the updated configuration and include a minimal working example.'),
                task('NS-071', 'Verify the release candidate', 'codex-builder', status='completed', kind='development', completed_at=at(-2), due=-2),
            ]
            decisions = [
                row('decision', 'NS-D1', task_id='NS-084', action='complete', resulting_status='completed', resolved_at=at(-2), response='Retested.'),
                row('decision', 'NS-D2', task_id='NS-084', action='reopen', resulting_status='todo', resolved_at=at(-1, -5), response='Failure reproduced.'),
                row('decision', 'NS-D3', task_id='NS-084', action='edit', changes={'priority': 'P1'}, resolved_at=at(-1, -4), response='Prioritize investigation.'),
            ]
            write(root, north_report, 'SDK release review', [
                run('ns-run-01', 'codex-builder', 'Implemented auth changes and added integration tests.', 0,
                    usage={'input_tokens': 28700, 'output_tokens': 8250, 'cost_usd': 1.43, 'cost_source': 'provider_reported'}, model='Coding model'),
                run('ns-run-02', 'test-runner', 'Sandbox credentials rejected in the integration test.', 0, status='failed'),
                run('ns-run-03', 'test-runner', 'Integration checks passed after the earlier release.', -1),
                artifact('NS-A1', 'SDK authentication pull request', 'codex-builder', 'pull_request', url='https://example.org/pulls/82',
                         task_ids=['NS-082'], source_run_id='ns-run-01', status='needs_review', important=True),
                artifact('NS-A2', 'Sandbox failure screenshot', 'test-runner', 'screenshot',
                         path='artifacts/sandbox-failure.png', source_run_id='ns-run-02', status='unavailable'),
                event('NS-E1', 'merged', 'pr-71', 'codex-builder', -2)])
        else:
            scouts = [scheduled('editorial-agent', 'Editorial Agent', 'Claude', 'Draft posts and monitor distribution'),
                      entry('agent', 'distribution-assistant', name='Distribution Assistant', platform='Cursor', execution='local',
                            role='Content preparation', schedule={'type': 'manual'})]
            scouts[0]['schedule'] = {'type': 'scheduled', 'description': 'Daily at 08:00', 'timezone': 'UTC', 'cron': '0 8 * * *'}
            tasks = [
                task('SIG-021', 'Publish prepared research post', 'editorial-agent', kind='content', status='needs_human',
                     priority='P1', due=0, owner_type='human', action_type='publish', handoff_at=at(-1),
                     description='The draft has been reviewed for tone. Add the attribution and record the published URL.',
                     prepared_text='What makes infrastructure benchmarks comparable? Our new field notes cover configuration, measurement, and repeatability.',
                     links=[{'type': 'artifact', 'path': 'artifacts/post-draft.md', 'label': 'Read the draft'}],
                     action_targets=[{'type': 'platform', 'url': 'https://www.linkedin.com/', 'label': 'Open LinkedIn'}]),
                task('SIG-026', 'Review the next editorial brief', 'distribution-assistant', kind='content', due=4),
                task('SIG-012', 'Publish the field notes announcement', 'editorial-agent', kind='content', status='needs_human', action_type='publish', due=-5),
            ]
            decisions = [row('decision', 'SIG-D1', task_id='SIG-012', action='publish', resulting_status='completed',
                             resolved_at=at(-5), resolved_by='human', response='Published and shared.',
                             result_url='https://example.org/posts/field-notes', human_minutes=8)]
            write(root, 'artifacts/post-draft.md', 'Research post draft', prose='What makes infrastructure benchmarks comparable?\n\nOur new field notes cover configuration, measurement, and repeatability.')
            write(root, signal_report, 'Editorial handoff', [
                run('sig-run-01', 'editorial-agent', 'Prepared the next post and handoff.', -4),
                run('sig-run-02', 'distribution-assistant', 'Reviewed the release notes and prepared a brief.', -1),
                artifact('SIG-A1', 'Research post draft', 'editorial-agent', 'social_draft', path='artifacts/post-draft.md',
                         task_ids=['SIG-021'], source_run_id='sig-run-01', important=True, status='needs_review'),
                artifact('SIG-A2', 'Field notes announcement', 'editorial-agent', 'social_post', url='https://example.org/posts/field-notes',
                         task_ids=['SIG-012'], status='published'), event('SIG-E1', 'published', 'field-notes', 'editorial-agent', -5),
                *[event(f'SIG-ENG-{i}', 'engagement', f'reader-{i}', 'editorial-agent') for i in range(6)]])
        write(root, '.aiagentpm/agents.md', 'Project agents', scouts)
        write(root, '.aiagentpm/tasks.md', 'Priority tasks', tasks)
        write(root, '.aiagentpm/decisions.md', 'Human decisions', decisions)
        if commits:
            if not (root / '.git').exists():
                git(root, 'init', '-b', 'main')
            known = ['.aiagentpm/project.md', '.aiagentpm/agents.md', '.aiagentpm/tasks.md', '.aiagentpm/decisions.md']
            known.extend({'atlas-research': ['.aiagentpm/skills.md', '.agents/skills/verify-sources/SKILL.md',
                          '.claude/skills/summarize-findings/SKILL.md', atlas_report, 'artifacts/buyer-shortlist.csv',
                          'reports/repeated-observations.md', 'reports/malformed-note.md'],
                         'northstar': [north_report], 'signal-studio': [signal_report, 'artifacts/post-draft.md']}[project_id])
            git(root, 'add', '--', *known)
            git(root, '-c', 'user.name=Fixture Author', '-c', 'user.email=fixture@example.org',
                'commit', '--only', '-m', 'Add demo project', '--', *known)
    return paths
