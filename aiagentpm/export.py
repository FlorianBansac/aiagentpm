"""Standalone, escaped HTML performance export."""

from datetime import UTC, datetime
from html import escape

from .metrics import performance


def report_html(queries, opts=None):
    opts = opts or {}
    data = performance(queries, opts)
    filters = ' · '.join(escape(field + ' ' + str(opts[field])) for field in
                         ('repo', 'from', 'to', 'agent', 'model', 'workflow', 'channel') if opts.get(field))
    zone = -int(opts.get('offset') or 0)
    stamp = datetime.now(UTC).strftime('%Y-%m-%d %H:%M UTC')
    scope = f"{filters or 'All indexed history'} · UTC{zone / 60:+g} · Generated {stamp}"


    def value(item):
        if item is None:
            return 'Unavailable'
        if isinstance(item, float):
            return f'{item:,.4g}'
        return escape(str(item))

    names = [escape(str(project['name'])) for project in data['projects']]
    sources = f"{len(names)} project{'' if len(names) == 1 else 's'}" + (': ' + ', '.join(names) if names else '')
    rows = []
    chart = []
    detail = []
    maximum = max((project['tasks_completed'] for project in data['projects']), default=0)
    for project in data['projects']:
        name = escape(project['name'])
        rows.append('<tr>' + ''.join(f'<td>{value(item)}</td>' for item in (
            project['name'], project['agents'], project['runs'], project['tasks_completed'],
            project['human_tasks'], project['artifacts'], project['usage']['total_tokens'],
            f"{project['usage']['coverage'].get('cost',0)} of {project['runs']}",
            ', '.join(f'{currency} {cost:,.4g}' for currency, cost in project['usage']['costs'].items()) or None,
        )) + '</tr>')
        chart.append(f'<li>{name} <meter min="0" max="{maximum or 1}" value="{project["tasks_completed"]}"></meter> {project["tasks_completed"]}</li>')
        if project['metrics']:
            detail.append(f'<h3>{name}</h3><dl>' + ''.join(
                f'<dt>{escape(str(metric["label"]))}</dt><dd>{value(metric["value"])} {value(metric["unit"])} · {metric["samples"]} observations</dd>' for metric in project['metrics']) + '</dl>')
        for funnel in project['funnels']:
            detail.append(f'<h4>{escape(str(funnel["label"]))}</h4>' + ('<p>Incomplete evidence</p>' if funnel['incomplete'] else '') + '<ol>' + ''.join(
                f'<li>{escape(str(stage["label"]))} · {value(stage["value"])}</li>' for stage in funnel['stages']) + '</ol>')
    return """<!doctype html><html lang="en"><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1"><title>aiagent.pm performance</title>
<style>body{font:16px system-ui;margin:2rem auto;max-width:76rem;padding:0 1rem;color:#12243a;background:#f5f7fa}
h1,h2{line-height:1.15}table{border-collapse:collapse;background:white;width:100%}td,th{text-align:left;padding:.65rem;border-bottom:1px solid #d8e0eb}
.scroll{overflow:auto}li,dd{margin-block:.4rem}meter{width:min(220px,45vw);vertical-align:middle}small{color:#4a586a}</style>
<h1>Performance report</h1><p>""" + scope + """</p><p>Handoffs reflect current workload. Completions count currently completed tasks. Costs include reported amounts only.</p>
<p><strong>Contains data from """ + sources + """.</strong> Check that everyone receiving it may see those projects.</p>
<h2>Project comparison</h2><div class="scroll"><table><thead><tr>""" + ''.join(
        f'<th scope="col">{label}</th>' for label in ('Project', 'Agents', 'Runs', 'Completed', 'Human actions',
                                                      'Artifacts', 'Tokens', 'Cost coverage', 'Costs')) + '</tr></thead><tbody>' + (
        ''.join(rows) or '<tr><td colspan="9">No indexed projects.</td></tr>') + '</tbody></table></div>' + (
        '<h2>Tasks completed</h2><ul>' + ''.join(chart) + '</ul>' if chart else '') + (
        '<h2>Configured outcomes</h2>' + ''.join(detail) if detail else '') + '</html>'
