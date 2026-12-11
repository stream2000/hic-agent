"""The pages and the JSON of `hic serve` beyond the history pages of `hic ui`: the Submit page and its POST, a cancel
POST, the list of jobs as JSON, and the MCP endpoint (hicrun.serve.mcp_http).

Everything is on 127.0.0.1 unless `hic serve --bind` says otherwise, reached from a laptop with `ssh -L`; there is no
account system (an optional `--auth user:password` asks for HTTP basic authentication)."""
import json
import re
import shutil
import tempfile
import threading
from html import escape
from pathlib import Path
from urllib.parse import parse_qs, quote, urlsplit

from hicrun import data
from hicrun.serve import assets as asset_versions
from hicrun.serve import jobs, profiles
from hicrun.ui.shell import Head

MAX_FORM = 65536


def _datasets():
    out = []
    for name in data.datasets():
        try:
            import hicrun as hic
            ds = hic.dataset(name)
            rows = ds.table()
            conditions = list(dict.fromkeys(str(r.get('condition')) for r in rows if r.get('condition')))
            detail = f'{len(rows)} sample{"" if len(rows) == 1 else "s"}' + (
                f' · {", ".join(conditions)}' if conditions else '')
        except Exception:               # a registration that does not load is still listed
            detail = ''
        out.append((name, detail))
    return out


def form_from(session_id):
    """The Submit form filled in from an earlier session's spec, for `Run again with other settings`: the question, the
    data, the agent, the asset version and the fixed parameters it ran with; {} when there is no such session."""
    record = jobs.read_record(session_id)
    spec = (record or {}).get('spec') or {}
    if not spec:
        return {}
    names = {n for n, _ in _datasets()}
    items = [str(i) for i in spec.get('data') or []]
    return {'question': spec.get('question', ''), 'data': next((i for i in items if i in names), ''),
            'files': ' '.join(i for i in items if i not in names), 'profile': (spec.get('profile') or {}).get('name', ''),
            'model': (spec.get('profile') or {}).get('model') or '', 'own_code': spec.get('own_code') or '',
            'assets': '' if (spec.get('assets') or {}).get('ref') in (None, 'default') else spec['assets']['ref'],
            'parameters': '\n'.join(f'{x["target"]}.{x["param"]}={x["value"]}' for x in spec.get('parameters') or []),
            'cores': str(spec.get('cores') or ''), 'run': spec.get('run') or 'interactive'}


def submit_page(pages, notice='', form=None):
    """The Submit form, as a page of `pages` (in its shell)."""
    form = form or {}
    options = ''.join(f'<option value="{escape(n)}"' + (' selected' if form.get('data') == n else '') + f'>{escape(n)}'
                      + (f' — {escape(d)}' if d else '') + '</option>' for n, d in _datasets())
    try:
        found = profiles.load()
    except ValueError as exc:
        found, notice = [], notice or str(exc)
    from hicrun.setup import start
    blocked = {}
    for p in found:          # a profile that cannot start here is shown, with why and the fix, and cannot be chosen
        try:
            blocked[p['name']] = jobs.blockers(p)
        except ValueError:
            blocked[p['name']] = []
    usable = [p for p in found if not blocked[p['name']]]
    agents = ''.join(f'<option value="{escape(p["name"])}" data-model="{escape(p["model"])}"'
                     + (' disabled' if blocked[p['name']] else ' selected' if form.get('profile') == p['name'] else '')
                     + f'>{escape(p["name"])}' + (' — unavailable' if blocked[p['name']] else
                                                  f' — {escape(p["note"])}' if p['note'] else '') + '</option>'
                     for p in found)
    unavailable = ''.join(f'<p class="warn">{"" if said.startswith(name) else escape(name) + ": "}{escape(said)}</p>'
                          for name, why in blocked.items() if why
                          for said in [" ".join(b.say(start.THEN_RELOAD) for b in why)])
    found = usable or found
    chosen = next((p for p in found if p['name'] == form.get('profile')), found[0] if found else None)
    # the models each usable profile can use here, read from its agent and configuration (start.models): the profile's
    # own first, then "other…" for a full id; the page shows the chosen profile's
    asked = form.get('model') or ''
    listed = {p['name']: start.models(p['harness'], p, max_age=300) for p in found if not blocked[p['name']]}
    other = bool(asked) and chosen is not None and asked not in listed.get(chosen['name'], [])
    models = ''.join(
        f'<option value="" data-profile="{escape(p["name"])}"' + (' hidden' if p is not chosen else '')
        + (' selected' if p is chosen and not asked else '') + '>'
        + (f'{escape(p["model"])} (the profile\'s default)' if p['model'] else 'the agent\'s default') + '</option>'
        + ''.join(f'<option value="{escape(m)}" data-profile="{escape(p["name"])}"' + (' hidden' if p is not chosen else '')
                  + (' selected' if p is chosen and m == asked else '') + f'>{escape(m)}</option>'
                  for m in listed.get(p['name'], []) if m != p['model'])
        for p in found if p['name'] in listed)
    models += f'<option value="other"{" selected" if other else ""}>other…</option>'
    # the own-code modes each profile can run here, with decide()'s sentence; the page shows the chosen profile's
    modes = ''.join(f'<option value="{m}" data-profile="{escape(p["name"])}"'
                    + (' selected' if form.get('own_code') == m and p is chosen else '')
                    + (' hidden' if p is not chosen else '') + f'>{m}: {escape(note)}</option>'
                    for p in found for m, note in jobs.own_code_choices(p))
    offered = asset_versions.refs()
    versions = '<option value="">the version this server runs</option>' + ''.join(
        f'<option value="{escape(v["ref"])}"' + (' selected' if form.get('assets') == v['ref'] else '') +
        f'>{escape(v["ref"])} · {v["sha"][:7]} · {escape(v["date"])}</option>' for v in offered)
    # Advanced is folded and empty by default: nothing is fixed unless a person writes it here
    from hicrun import config
    headless = form.get('run') == 'headless'
    advanced = ('<details' + (' open' if form.get('parameters') or form.get('assets') or form.get('own_code')
                              or form.get('cores') or headless else '')
                + '><summary>Advanced: how it runs, cores, own code, asset version, fixed parameters</summary>'
                + '<label>How it runs<select name="run"><option value="interactive">interactive: you come back to it; the '
                'agent may stop to ask you, and draws figures for a reader</option><option value="headless"'
                + (' selected' if headless else '') + '>headless: it runs to the end with no questions, writes down what '
                'it assumed; the page puts the analysis process first</option></select></label>'
                + f'<label>Cores<input name="cores" inputmode="numeric" value="{escape(str(form.get("cores") or ""))}" '
                f'placeholder="empty: the server\'s default ({config.cores()})"></label>'
                '<p class="meta">What the agent\'s analyses and its own scripts may use on this server (1 to '
                f'{config.cores()}).</p>'
                + '<label>Own code<select name="own_code" id="own-code"><option value="">the profile\'s setting</option>'
                + modes + '</select></label>'
                + (f'<label>Asset version<select name="assets">{versions}</select></label>' if offered else '')
                + '<label>Parameters to fix for this run<textarea name="parameters" rows="3" placeholder="boundary_comparison.window=200000">'
                + escape(form.get('parameters', '')) + '</textarea></label>'
                '<p class="meta">One per line, <code>measure-or-query.parameter=value</code>; only parameters a laboratory may '
                'set (<a href="settings-parameters.html">the list, with what each decision does</a>). Left empty, every '
                'parameter keeps its definition\'s default and nothing is added to what the agent sees.</p></details>')
    notice_html = f'<p class="fail">{escape(notice)}</p>' if notice else ''
    body = f'''{notice_html}<form method="post" action="/submit" class="form">
<label>Question<textarea name="question" required rows="5">{escape(form.get("question", ""))}</textarea></label>
<label>Data<select name="data"><option value="">(none: the agent lists the registered datasets)</option>{options}</select></label>
<label>Or files on this server<input name="files" placeholder="path/to/a.mcool or condition=path/to/b.mcool, separated by spaces" value="{escape(form.get("files", ""))}"></label>
<label>Agent<select name="profile" id="profile">{agents}</select></label>{unavailable}
<label>Model<select name="model" id="model">{models}</select></label>
<label id="model-other-label"{"" if other else " hidden"}>Model id<input name="model_other" id="model-other" value="{escape(asked if other else "")}" placeholder="a full model id the agent accepts"></label>{advanced}
<p class="meta">The data stay on this server whichever agent is chosen. The choices are recorded with the run.</p>
<button type="submit" class="primary">Submit</button> <span class="meta">opens the run's page; it refreshes while the run goes on</span>
</form>'''
    head = Head('Ask a question about your Hi-C data', nav='submit',
                attrs=('An agent on this server answers it with HiCAgent\'s verified analyses',))
    return pages.html(head, body)


def follow_up_page(pages, form, notice=''):
    """The Submit form for a follow-up to a finished job (`form['session']`): the question only."""
    record = jobs.read_record(form.get('session', '')) or {}
    notice_html = f'<p class="fail">{escape(notice)}</p>' if notice else ''
    body = f'''{notice_html}<form method="post" action="/submit" class="form">
<input type="hidden" name="session" value="{escape(form.get("session", ""))}">
<p class="meta">A follow-up to <a href="session-{quote(form.get("session", ""))}.html">{escape(record.get("question") or form.get("session", ""))}</a>:
the same agent goes on from where it ended, with the same data, and the answer joins that session's page.</p>
<label>Question<textarea name="question" required rows="5">{escape(form.get("question", ""))}</textarea></label>
<button type="submit" class="primary">Submit</button>
</form>'''
    return pages.html(Head('Ask a follow-up', nav='submit'), body)


EXPORT_PATH = re.compile(r'^/export-([A-Za-z0-9][A-Za-z0-9_.-]*)\.zip$')
EXPORT_LOCK = threading.Lock()


class App:
    """What `hic serve` adds to the history server: routes the handler asks before it serves a page."""

    def __init__(self, pages_factory, local_only):
        self.pages = pages_factory          # () -> a Pages for a dynamic page
        self.local_only = local_only

    def _send(self, handler, code, body, ctype='text/html; charset=utf-8', headers=()):
        raw = body.encode() if isinstance(body, str) else body
        handler.send_response(code)
        handler.send_header('Content-Type', ctype)
        handler.send_header('Content-Length', str(len(raw)))
        for key, value in headers:
            handler.send_header(key, value)
        handler.end_headers()
        handler.wfile.write(raw)

    def get(self, handler):
        path = urlsplit(handler.path).path
        if path == '/submit':
            query = parse_qs(urlsplit(handler.path).query)
            again, after = query.get('again', [''])[-1], query.get('session', [''])[-1]
            self._send(handler, 200, follow_up_page(self.pages(), {'session': after}) if after else
                       submit_page(self.pages(), form=form_from(again) if again else None))
            return True
        if path == '/api/jobs':
            self._send(handler, 200, json.dumps(jobs.listing(), indent=1), 'application/json')
            return True
        if match := EXPORT_PATH.match(path):
            self.download(handler, match.group(1))
            return True
        return False

    def download(self, handler, sid):
        """The run bundle of a session (`hic export <session> <folder> --zip`: results, scripts, recorded inputs, replay
        recipe): what to take home to look at with one's own tools. One is built at a time; the zip is made fresh."""
        from hicrun import export
        with EXPORT_LOCK, tempfile.TemporaryDirectory(prefix='hic-download-') as scratch:
            try:
                archive = export.create(sid, str(Path(scratch) / 'bundle'), zipped=True, quiet=True)
            except ValueError as exc:
                self._send(handler, 404, str(exc), 'text/plain; charset=utf-8')
                return
            handler.send_response(200)
            handler.send_header('Content-Type', 'application/zip')
            handler.send_header('Content-Length', str(archive.stat().st_size))
            handler.send_header('Content-Disposition', f'attachment; filename="hic-run-{sid}.zip"')
            handler.end_headers()
            with archive.open('rb') as body:
                shutil.copyfileobj(body, handler.wfile)

    def post(self, handler):
        path = urlsplit(handler.path).path
        if path not in ('/submit', '/cancel', '/mcp'):
            return False
        length = int(handler.headers.get('Content-Length') or 0)
        if length > MAX_FORM * 16:
            handler.send_error(413)
            return True
        body = handler.rfile.read(length).decode('utf-8', 'replace')
        if path == '/mcp':
            from hicrun.serve import mcp_http, request_host
            with request_host(handler.headers.get('Host') or ''):      # links on the address the caller reached
                reply = mcp_http.handle_body(body)
            if reply is None:
                self._send(handler, 202, '')
            else:
                self._send(handler, 200, json.dumps(reply, ensure_ascii=False), 'application/json')
            return True
        form = {k: v[-1] for k, v in parse_qs(body, keep_blank_values=True).items()}
        if path == '/cancel':
            try:
                jobs.cancel(form.get('id', ''))
            except ValueError as exc:
                self._send(handler, 400, str(exc), 'text/plain; charset=utf-8')
                return True
            self._send(handler, 303, '', headers=[('Location', f'/session-{quote(form.get("id", ""))}.html')])
            return True
        items = [form.get('data', '')] + form.get('files', '').split()
        if form.get('session'):         # a follow-up to a finished job: the same conversation, the same page
            try:
                sid = jobs.submit(form.get('question', ''), via='web', session=form['session'])
            except ValueError as exc:
                self._send(handler, 400, follow_up_page(self.pages(), form, str(exc)))
                return True
            self._send(handler, 303, '', headers=[('Location', f'/session-{quote(sid)}.html')])
            return True
        try:
            sid = jobs.submit(form.get('question', ''), items, form.get('profile') or None, via='web',
                              assets=form.get('assets') or None, parameters=form.get('parameters', ''),
                              model=(form.get('model_other') if form.get('model') == 'other' else form.get('model'))
                              or None, own_code=form.get('own_code') or None, cores=form.get('cores') or None,
                              run=form.get('run') or None)
        except ValueError as exc:
            self._send(handler, 400, submit_page(self.pages(), str(exc), form))
            return True
        self._send(handler, 303, '', headers=[('Location', f'/session-{quote(sid)}.html')])
        return True
