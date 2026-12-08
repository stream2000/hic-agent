"""The Settings section of `hic ui`: the runtime settings with where each value comes from, the parameters a laboratory
may set (from the asset definitions, as `hic describe --detail` prints them), an edit form for each and the history
of changes. Every read and write goes through hicrun.settings, the module `hic settings` uses; the forms post to the
local server (ui.serve), which checks the page's token and that the request names this machine."""
import json
import re
from html import escape
from urllib.parse import quote

from hicrun import catalog, settings
from hicrun.describe import _param_lines

BACK = re.compile(r'settings[\w%.-]*\.html(#[\w%.-]*)?')      # where a form returns to: one of these pages


def asset_page(name):
    return 'settings-asset-' + quote(name, safe='') + '.html'


def _shown(value):
    return '' if value is None else value if isinstance(value, str) else json.dumps(value)


def _form(token, key, back, value='', choices=(), unset=False, label='Value'):
    if choices:
        options = ''.join(f'<option value="{escape(_shown(c))}"' + (' selected' if _shown(c) == _shown(value) else '')
                          + f'>{escape(_shown(c) or "(empty)")}</option>' for c in choices)
        field = f'<select name="value">{options}</select>'
    else:
        field = f'<input name="value" value="{escape(_shown(value))}" autocomplete="off">'
    return (f'<form class="edit" method="post" action="/settings">'
            f'<input type="hidden" name="token" value="{escape(token)}">'
            f'<input type="hidden" name="key" value="{escape(key)}">'
            f'<input type="hidden" name="back" value="{escape(back)}">'
            f'<label>{label} {field}</label>'
            '<label class="grow">Reason <input name="reason" required maxlength="300" autocomplete="off" '
            'placeholder="one line: why this laboratory changes it"></label>'
            '<button name="action" value="set">Save</button>'
            + ('<button name="action" value="unset" class="quiet">Unset</button>' if unset else '') + '</form>')


def _source(row):
    detail = f' ({row["detail"]})' if row['detail'] else ''
    return escape(row['source'] + detail)


def _changes(rows):
    if not rows:
        return '<p class="meta">No change recorded yet.</p>'
    body = ''.join(
        f'<tr><td>{escape(r["at"])}</td><td>{escape(r["by"])}</td><td><code>{escape(r["key"])}</code></td>'
        f'<td>{escape("(unset)" if r["old"] is None else _shown(r["old"]))}</td>'
        f'<td>{escape("(unset)" if r["new"] is None else _shown(r["new"]))}</td><td>{escape(r["reason"])}</td></tr>'
        for r in rows)
    return ('<div class="table-scroll"><table><tr><th>When</th><th>Who</th><th>Setting</th><th>From</th><th>To</th>'
            f'<th>Reason</th></tr>{body}</table></div>')


def _nav():
    links = [('settings.html', 'Runtime'), ('settings-parameters.html', 'Measure parameters'),
             ('settings-history.html', 'History')]
    return '<p class="crumb">' + ' · '.join(f'<a href="{h}">{escape(t)}</a>' for h, t in links) + '</p>'


def _order():
    return (f'<p class="meta">{escape(settings.order_text())} Every change keeps who made it, when, the old and new '
            'values and the reason. The same settings: <code>hic settings</code>.</p>')


def runtime(pages, token):
    rows = settings.runtime_rows()
    out = ['<h1>Settings</h1>', _nav(), _order(), '<section><h2>Runtime settings</h2>']
    for r in (r for r in rows if r['editable']):
        env = (f' The environment variable <code>{escape(r["env"])}</code> wins over this page.' if r['env'] else '')
        warn = ('<p class="status warn">Set by the environment now: a value saved here applies where it is not '
                'set.</p>' if r['source'] == 'environment' else '')
        out.append(f'<article class="panel" id="{escape(r["key"])}"><div class="heading"><h3><code>{escape(r["key"])}'
                   f'</code> = {escape(_shown(r["value"]) or "(empty)")}</h3><span class="meta">{_source(r)}</span></div>'
                   f'<p class="meta">{escape(r["help"])} Default: {escape(_shown(r["default"]) or "(empty)")}.{env}</p>'
                   + warn + _form(token, r['key'], f'settings.html#{r["key"]}', r['value'], r['choices'],
                                  unset=r['source'] == 'settings database') + '</article>')
    out.append('</section><section><h2>Set in the config file</h2><div class="panel"><p class="meta">Folders and the '
               'engine are written by <code>hic setup config --set key=value</code> (or their environment '
               'variables); they are shown here with their source.</p><div class="table-scroll"><table>'
               '<tr><th>Setting</th><th>Value</th><th>From</th></tr>')
    out += [f'<tr><td><code>{escape(r["key"])}</code></td><td>{escape(_shown(r["value"]) or "(empty)")}</td>'
            f'<td>{_source(r)}</td></tr>' for r in rows if not r['editable']]
    out.append('</table></div></div></section>')
    labs = [r for r in settings.parameter_rows() if r['lab']]
    out.append('<section><h2>Laboratory defaults in force</h2><div class="panel">')
    if labs:
        out.append('<div class="table-scroll"><table><tr><th>Parameter</th><th>Value</th><th>Definition default</th>'
                   '<th>Set</th><th>Reason</th></tr>')
        for r in labs:
            lab = r['lab']
            applied = '' if not lab['not_applied'] else \
                f'<br><span class="status warn">not applied: {escape(lab["not_applied"])}</span>'
            out.append(f'<tr><td><a href="{asset_page(r["asset"])}#{escape(r["param"])}"><code>{escape(r["asset"])}.'
                       f'{escape(r["param"])}</code></a></td><td>{escape(_shown(lab["value"]))}{applied}</td>'
                       f'<td>{escape(_shown(r["default"]))}</td><td>{escape(lab["by"])}, {escape(lab["at"])}</td>'
                       f'<td>{escape(lab["reason"])}</td></tr>')
        out.append('</table></div>')
    else:
        out.append('<p class="meta">None: every call reads the defaults of the definitions.</p>')
    out.append('<p><a href="settings-parameters.html">Measure and query parameters a laboratory may set</a></p>'
               '</div></section><section><h2>Recent changes</h2><div class="panel">'
               + _changes(settings.history(limit=8)) + '<p><a href="settings-history.html">Full history</a></p>'
               '</div></section>')
    pages.page('settings.html', 'Settings', ''.join(out), 'settings.html')


def parameters(pages, token):
    rows = settings.parameter_rows()
    by_asset = {}
    for r in rows:
        by_asset.setdefault(r['asset'], []).append(r)
    out = ['<h1>Measure parameters</h1>', _nav(),
           '<p>A laboratory default replaces the default of a <em>convention</em> parameter (one with an outside '
           'source that may change with a reason) in every call that does not give the parameter. It enters the job '
           'key through the value, each call that reads it says so beside the parameter (result page, card, run log, '
           'ledger), and an export replays the value the jobs ran with. A value given on the call wins. '
           '<em>Locked</em> parameters are part of what is measured and cannot be set; <em>question</em> parameters '
           'are set on each call.</p>',
           '<div class="panel"><div class="table-scroll"><table><tr><th>Measure or query</th><th>Kind</th>'
           '<th>Convention</th><th>Locked</th><th>Question</th><th>Laboratory defaults</th></tr>']
    for asset, items in by_asset.items():
        count = lambda level: sum(r['level'] == level for r in items)
        labs = sum(bool(r['lab']) for r in items)
        out.append(f'<tr><td><a href="{asset_page(asset)}">{escape(asset)}</a></td><td>{escape(items[0]["kind"])}</td>'
                   f'<td>{count("convention")}</td><td>{count("locked")}</td><td>{count("question")}</td>'
                   f'<td>{labs or ""}</td></tr>')
        asset_settings(pages, token, asset, items)
    out.append('</table></div></div>')
    pages.page('settings-parameters.html', 'Measure parameters', ''.join(out), 'settings.html')


def asset_settings(pages, token, asset, items):
    record = None
    try:
        record = catalog.get(asset)[1]
    except KeyError:
        pass
    spec = (record or {}).get('parameters') or {}
    title = (record or {}).get('title') or asset
    out = ['<p class="crumb"><a href="settings-parameters.html">← Measure parameters</a></p>',
           f'<h1>{escape(asset)}</h1><p class="meta">{escape(" ".join(str(title).split()))} · '
           f'<code>hic describe {escape(asset)} --detail</code></p>']
    adjustable = [r for r in items if r['state'] == 'adjustable']
    out.append('<section><h2>Parameters a laboratory may set</h2>')
    for r in adjustable:
        lab = r['lab']
        now = (f'laboratory default {escape(_shown(lab["value"]))} (set by {escape(lab["by"])} on {escape(lab["at"])}: '
               f'{escape(lab["reason"])})' if lab and not lab['not_applied'] else
               f'definition default {escape(_shown(r["default"]))}')
        warn = (f'<p class="status warn">Stored value {escape(_shown(lab["value"]))} is not applied: '
                f'{escape(lab["not_applied"])}</p>' if lab and lab['not_applied'] else '')
        entry = spec.get(r['param']) if isinstance(spec.get(r['param']), dict) else {}
        choices = [*(entry.get('choices') or [])]
        text = '\n'.join(_param_lines(spec, [r['param']]))
        out.append(f'<article class="panel" id="{escape(r["param"])}"><div class="heading"><h3><code>'
                   f'{escape(r["param"])}</code></h3>{_status("convention")}</div><p>Calls now read: {now}.</p>{warn}'
                   f'<pre class="definition">{escape(text)}</pre>'
                   + _form(token, f'{asset}.{r["param"]}', f'{asset_page(asset)}#{r["param"]}',
                           lab['value'] if lab else r['default'], choices, unset=bool(lab),
                           label='Laboratory default') + '</article>')
    if not adjustable:
        out.append('<p class="meta">None.</p>')
    out.append('</section>')
    locked = [r for r in items if r['level'] == 'locked' or r['state'] not in ('adjustable',) and r['level'] != 'question']
    if locked:
        out.append('<section><h2>Not set here</h2>')
        for r in locked:
            text = '\n'.join(_param_lines(spec, [r['param']])) if r['param'] in spec else ''
            out.append(f'<article class="panel" id="{escape(r["param"])}"><div class="heading"><h3><code>'
                       f'{escape(r["param"])}</code></h3>{_status("locked" if r["level"] == "locked" else "not set here")}</div>'
                       f'<p class="meta">{escape(r["state"])}</p>'
                       + (f'<pre class="definition">{escape(text)}</pre>' if text else '') + '</article>')
        out.append('</section>')
    question = [r['param'] for r in items if r['level'] == 'question']
    if question:
        out.append('<section><h2>Set on each call</h2><p class="panel">'
                   + ', '.join(f'<code>{escape(q)}</code>' for q in question)
                   + ' (level question: the caller chooses them for the question)</p></section>')
    pages.page(asset_page(asset), f'{asset} settings', ''.join(out), 'settings.html')


def _status(text):
    style = 'failed' if text in ('locked', 'gone') else '' if text == 'convention' else 'warn'
    return f'<span class="status {style}">{escape(text)}</span>'


def history(pages):
    out = ['<h1>Settings history</h1>', _nav(), _order(), '<div class="panel">' + _changes(settings.history()) + '</div>']
    pages.page('settings-history.html', 'Settings history', ''.join(out), 'settings.html')


def build(pages, token):
    runtime(pages, token)
    parameters(pages, token)
    history(pages)


def error_page(pages, message, back):
    return pages.html('Setting not changed', '<p class="crumb"><a href="' + escape(back) + '">← Back</a></p>'
                      '<h1>Setting not changed</h1><p class="panel status failed">' + escape(message) + '</p>',
                      'settings.html')
