"""Browse HiCAgent work folders as a local site or a static snapshot."""
import csv
import errno
import json
import os
import re
import secrets
import shlex
import shutil
import sys
import tempfile
import threading
from html import escape
from http.server import HTTPServer, SimpleHTTPRequestHandler, ThreadingHTTPServer
from itertools import islice
from pathlib import Path
from urllib.parse import parse_qs, quote, unquote, urlsplit

from hicrun import catalog, config, data, describe, session_folder
from hicrun.session_folder import IMAGES, SCRIPTS, TABLES
from hicrun.ui import blocks, markdown, shell
from hicrun.ui.history import History, _gone, answer_body, answer_summary, local, read_text, trajectory, when
from hicrun.ui.shell import Head

LONG_TITLE = 240       # characters: a question longer than this may not fit the title's three lines
DOWNLOADS = TABLES | SCRIPTS | {'.pdf', '.txt', '.md', '.json', '.bed', '.bedpe', '.parquet', '.xlsx', '.npz'}


def status(text):
    """A status as plain words, coloured only where it asks for attention: a problem amber, a failure red, a run going
    on with a small dot; `ok` and `done` grey."""
    text = str(text)
    css = ('ok' if text in {'ok', 'done'} else 'fail' if text in {'failed', 'stopped', 'cancelled'}
           else 'run' if text in {'running', 'queued'} else 'warn')
    return f'<span class="st {css}">{escape(text)}</span>'


def _call_time(call):
    """A call's date and local time; the run log's UTC clock when its date is not known."""
    return session_folder.date(call['when']) if call.get('when') else f'{call["time"]} UTC'


def _call_duration(call):
    start, end = when(call.get('started')), call.get('when')
    return session_folder.duration({'started': start.isoformat(), 'ended': end.isoformat()}) if start and end else ''


def _session_title(session):
    return str(session.get('question') or 'Session ' + session['id'])


def _session_page(session, tab=''):
    return f'session-{quote(session["id"], safe="")}' + (f'-{tab}' if tab else '') + '.html'


def _call_page(number, tab=''):
    return f'call-{number}' + (f'-{tab}' if tab else '') + '.html'


def _sections(text):
    """Split a generated call page into its introduction and level-two sections."""
    if text.startswith('# '):
        text = text.partition('\n')[2]
    intro, *sections = re.split(r'(?m)(?=^## .+$)', text)
    return intro.strip(), [(block.partition('\n')[0][3:].strip(), block.strip()) for block in sections]


def _problem_guidance(text):
    """Separate the generated follow-up instructions from the findings above them."""
    findings, guidance = [], []
    number = ''
    for line in text.splitlines():
        if match := re.match(r'^(\d+\.) ', line):
            number = match[1]
        if line.startswith('   -> '):
            guidance.append(f'{number} {line[6:]}'.strip())
        else:
            findings.append(line)
    return '\n'.join(findings), '\n'.join(guidance)


def _result_table(section, header, rows):
    """Explain omissions in the human-facing readings, including old saved switching calls."""
    switching = section.lower().startswith('switching (')
    single = switching and section.endswith(', one map each)')
    if switching and len(header) == 2 and header[0].lower() == 'reading':
        header = [*header, 'basis']
    if len(header) < 2 or header[0].lower() != 'reading':
        return header, rows
    reason = 'Not recorded for this reading.'
    if single:
        reason = 'Descriptive. One map per condition.'
    for row in rows:
        row.extend([''] * (len(header) - len(row)))
        if not row[1]:
            row[1] = 'Not computed. The result records no value for this reading.'
        if single and row[0].startswith('switched against each ') and row[1].endswith(' among themselves'):
            row[1] += ': not computed (only one reference map)'
        if len(header) == 3 and not row[2]:
            row[2] = reason
    return header, rows


def _resolution_list(value):
    if not re.fullmatch(r'\d+(?:,\d+)*', value):
        return escape(value)
    items = ''.join(f'<li>{int(bp):,}</li>' for bp in value.split(','))
    return f'<ul class="resolutions" role="list">{items}</ul>'


def _counts(calls):
    """(calls, calls with a problem, failed calls)."""
    return (len(calls), sum(bool(c['problems']) and c['status'] != 'failed' for c in calls),
            sum(c['status'] == 'failed' for c in calls))


def script_files(work, session=None):
    """Agent scripts saved alongside a session or in the user's work folder."""
    root = session['directory'] if session else work
    for path in root.rglob('*'):
        if not path.is_file() or path.suffix.lower() not in SCRIPTS or path.is_symlink():
            continue
        parts = path.relative_to(work).parts
        if any(part.startswith('.') for part in parts):
            continue
        if session:
            if local(work, path) and 'report' not in path.relative_to(root).parts:
                yield path
            continue
        if parts[0] in {'jobs', 'queries', 'sessions', 'compare'} or any(
                (parent / 'RESULT.md').is_file() for parent in path.parents if parent.is_relative_to(work)):
            continue
        if local(work, path):
            yield path


class Pages:
    """The pages of a work folder's history, each drawn in the shell (ui.shell): what is on a page is decided here,
    how a page is framed there. `live` is the server's (hic ui, hic serve): the Files view, the host, the folder on
    the server; a static copy (hic ui --build, hic export, the report) has the same pages without them."""

    def __init__(self, history, target, transform=None, export_instructions=True, script_root=None, settings_token=None,
                 submit=False, live=False):
        self.settings_token = settings_token      # the live server's: the Settings pages and their forms
        self.history = history
        self.work = history.work
        self.target = target
        self.files = {}
        self.figures = {}         # a session's pictures and a call's files, read once for all their tabs
        self.transform = transform or (lambda value: value)
        self.export_instructions = export_instructions
        self.include_catalog = export_instructions
        self.script_root = script_root
        self.submit = submit      # hic serve: the Submit page, Cancel, Run again, the zip
        self.live = live or submit
        self.where = transform is None            # a copy for elsewhere (hic export) does not name this machine's folders
        self.refresh = 0          # seconds after which the page reloads itself (a session that is still going)

    # ---- the frame ---------------------------------------------------------------------------------------------

    def html(self, head, body, bare=False):
        items = ['sessions', 'datasets'] + (['submit'] if self.submit else []) + (
            ['analyses'] if self.include_catalog else []) + (['settings'] if self.settings_token else [])
        return self.transform(shell.render(head, body, items=items, host=os.uname().nodename if self.live else '',
                                           bare=bare, refresh=self.refresh))

    def page(self, name, head, body, bare=False):
        (self.target / name).write_text(self.html(head, body, bare), encoding='utf-8')

    def file_link(self, label, path=None, session=None, call=None, css=''):
        """A link to a file in the Files view (live pages), else the label alone."""
        if not self.live or path is None:
            return label
        what = f'session={quote(session["id"])}' if session else f'call={call}'
        return f'<a{css} href="files?{what}&amp;path={quote(str(path))}">{label}</a>'

    # ---- pieces ------------------------------------------------------------------------------------------------

    def asset(self, path):
        if path not in self.files:
            extension = path.suffix.lower()
            stored = f'{len(self.files) + 1:05d}-{path.name}'
            if extension in SCRIPTS:
                stored += '.txt'
            destination = self.target / 'files' / stored
            destination.parent.mkdir(exist_ok=True)
            if extension in TABLES | SCRIPTS | {'.md', '.txt', '.json', '.bed', '.bedpe'}:
                destination.write_text(self.transform(read_text(path)), encoding='utf-8')
            else:
                shutil.copyfile(path, destination)
            self.files[path] = quote(destination.relative_to(self.target).as_posix())
        return self.files[path]

    def prose(self, path, text=None, *, paths=False, prepare_table=None, session=None):
        """Markdown of `path` as HTML, its links resolved to copies beside the pages; on the live pages a file of
        `session`'s folder opens in the Files view instead."""
        def resolve(link, image):
            if link.startswith('#') and not image:
                return link
            raw = Path(unquote(urlsplit(link).path))
            candidate = path.parent / raw
            path_in_work = local(self.work, candidate, moved=raw.is_absolute())
            if path_in_work is None and self.history.artifact_root != self.work:
                path_in_work = local(self.history.artifact_root, candidate, moved=raw.is_absolute())
            if path_in_work is None and path.parent.is_relative_to(self.work / 'sessions'):
                # an answer names work folder paths (queries/<name>/RESULT.md) as the agent saw them
                path_in_work = (local(self.work, self.work / raw) if not raw.is_absolute() else None) \
                    or local(self.work, path.parent / raw.name)
            if path_in_work and path_in_work.is_file():
                suffix = path_in_work.suffix.lower()
                if self.live and session and path_in_work.is_relative_to(session['directory']):
                    name = quote(path_in_work.relative_to(session['directory']).as_posix())
                    return f'{"file" if image else "files"}?session={quote(session["id"])}&path={name}'
                if suffix in SCRIPTS and self.script_root and not path_in_work.is_relative_to(self.script_root):
                    return None
                if suffix in IMAGES or not image and suffix in DOWNLOADS:
                    return self.asset(path_in_work)
            return None

        def autolink(path_text):
            if Path(path_text).suffix.lower() in DOWNLOADS and not path_text.startswith('//'):
                return resolve(quote(path_text), False)
            return None

        text = read_text(path) if text is None else text
        return '<div class="prose">' + markdown.render(
            text, resolve, autolink=autolink if paths else None, prepare_table=prepare_table) + '</div>'

    def gallery(self, pictures):
        """Pictures as a grid: (path, caption HTML) pairs, or paths (captioned by their names)."""
        figures = []
        for item in dict.fromkeys(pictures):
            path, caption = item if isinstance(item, tuple) else (item, escape(item.name))
            alt = escape(path.stem.replace('_', ' '))
            figures.append(f'<figure><img loading="lazy" src="{self.asset(path)}" alt="{alt}">'
                           f'<figcaption>{caption}</figcaption></figure>')
        return '<div class="gallery">' + ''.join(figures) + '</div>' if figures else ''

    def artifacts(self, call):
        result = call['path']
        roots = [result.parent] if result else []
        record = call['record']
        jobs = list(record.get('jobs') or [record.get('job')])
        if record.get('kind') == 'query':
            jobs += [row['id'] for row in self.history.ledger if row.get('kind') == 'job'
                     and isinstance(row.get('caller'), dict) and row['caller'].get('id') == record['id']]
        for job_id in dict.fromkeys(jobs):
            job = self.history.by_id.get(job_id, {})
            folder = local(self.work, job.get('folder'), moved=True)
            if folder:
                roots.append(folder / 'out')
        for root in dict.fromkeys(roots):
            for path in sorted(root.rglob('*')):
                if path.suffix.lower() in IMAGES | TABLES | {'.pdf'} and path.is_file() and local(self.work, path):
                    yield path

    def calls_table(self, calls, limit=None):
        """The calls as a table: number, analysis, what it ran on, the result, when and for how long."""
        rows = []
        for call in calls[-limit:] if limit else calls:
            record = call['record']
            job = self.history.by_id.get(record.get('job'), {})
            dataset = record.get('dataset') or (job.get('context') or {}).get('dataset') or ''
            label = f' <span class="meta">{escape(call["label"])}</span>' if call['label'] else ''
            said = call['status'] if call['status'] in ('ok', 'failed') else call['status']
            rows.append(f'<tr><td class="num">{call["number"]}</td><td><a class="mono" href="{_call_page(call["number"])}">'
                        f'{escape(call["name"])}</a>{label}</td>'
                        + ('' if limit else f'<td class="meta">{escape(call["kind"])}</td><td>{escape(dataset)}</td>')
                        + f'<td>{status(said)}</td>'
                        + ('' if limit else f'<td class="meta nowrap">{escape(_call_time(call))}</td>'
                           f'<td class="meta num">{escape(_call_duration(call))}</td>') + '</tr>')
        if not rows:
            return '<p class="meta">No calls recorded.</p>'
        head = '' if limit else ('<thead><tr><th class="num">#</th><th>Analysis</th><th>Kind</th><th>Data</th>'
                                 '<th>Result</th><th>Ended</th><th class="num">Took</th></tr></thead>')
        return f'<div class="table-scroll"><table>{head}<tbody>' + ''.join(rows) + '</tbody></table></div>'

    def html_body(self, path):
        """The body of an HTML file a run wrote beside its Markdown one (answer.html, RESULT.html), shown as it is:
        where there is HTML it is used, and the Markdown is rendered only when there is none. The page's own policy
        (no script, no outside resource) applies to it."""
        text = read_text(path)
        text = re.sub(r'(?is)<(script|style|iframe|object|embed)\b.*?</\1\s*>', '', text)
        body = re.search(r'(?is)<body[^>]*>(.*)</body>', text)
        return '<div class="prose">' + (body[1] if body else text) + '</div>'

    def answer_html(self, session):
        """The session's answer: answer.html when the run has one, else answer.md rendered."""
        html = local(session['directory'], 'answer.html')
        if html and html.is_file() and read_text(html).strip():
            return self.html_body(html)
        answer = local(session['directory'], session.get('answer') or 'answer.md')
        return self.prose(answer, answer_body(read_text(answer)), paths=True, session=session) \
            if read_text(answer).strip() else ''

    # ---- Sessions ----------------------------------------------------------------------------------------------

    def home(self, sessions, groups):
        rows = []
        order = sorted(sessions, key=lambda s: s.get('status') not in ('queued', 'running'))    # running first
        for session in order:
            calls = session['items']
            total, problems, failed = _counts(calls)
            state = str(session.get('status') or 'unknown')
            tags = {'queued': 'running', 'running': 'running', 'failed': 'failed', 'stopped': 'failed'}.get(state, 'done')
            tags += ' problems' if problems or failed else ''
            facts = session_folder.about(session)
            latest, turn = self.history.latest_answer(session)
            summary = answer_summary(latest)
            if summary and turn > 1:
                summary = f'Follow-up {turn - 1}: {summary}'
            flagged = ' · '.join(filter(None, [f'<span class="warn">{problems} with a problem</span>' if problems else '',
                                               f'<span class="fail">{failed} failed</span>' if failed else '']))
            rows.append(f'<tr data-status="{tags}"><td>{status(state)}</td>'
                        f'<td><a class="clamp" href="{quote(_session_page(session))}">{escape(_session_title(session))}</a>'
                        + (f'<div class="meta">{markdown.inline(summary, lambda *_: None)}</div>' if summary else '')
                        + f'</td><td>{escape(facts.get("agent", ""))}</td><td>{escape(facts.get("data", ""))}</td>'
                        f'<td class="num">{total}</td><td>{flagged}</td>'
                        f'<td class="meta nowrap">{escape(facts.get("when", ""))}</td>'
                        f'<td class="meta num">{escape(facts.get("took", ""))}</td></tr>')
        out = []
        if rows:
            out.append('<div class="filters"><select data-filter-status aria-label="Status"><option value="">All sessions'
                       '</option><option value="running">Running</option><option value="problems">With problems</option>'
                       '<option value="failed">Failed</option><option value="done">Done</option></select>'
                       '<input type="search" data-filter-text placeholder="Search the questions" aria-label="Search"></div>'
                       '<div class="table-scroll"><table><thead><tr><th>Status</th><th>Question</th><th>Agent and model'
                       '</th><th>Data</th><th class="num">Calls</th><th>Problems</th><th>Started</th><th class="num">Took'
                       '</th></tr></thead><tbody>' + ''.join(rows) + '</tbody></table></div>')
        else:
            out.append('<p class="meta">No sessions recorded. Questions asked with <code>hic ask</code>, handed to '
                       '<code>hic serve</code> or recorded with <code>hic session</code> appear here.</p>')
        if groups:
            out.append('<h2>Calls outside a session</h2><div class="table-scroll"><table><thead><tr><th>Ended</th>'
                       '<th class="num">Calls</th><th>Problems</th><th>Analyses</th></tr></thead><tbody>')
            for index, group in groups:
                moment = group[-1]['when']
                total, problems, failed = _counts(group)
                flagged = ' · '.join(filter(None, [f'<span class="warn">{problems} with a problem</span>' if problems
                                                   else '', f'<span class="fail">{failed} failed</span>' if failed else '']))
                out.append(f'<tr><td class="nowrap"><a href="outside-{index}.html">'
                           f'{escape(session_folder.date(moment) if moment else group[-1]["time"] + " UTC")}</a></td>'
                           f'<td class="num">{total}</td><td>{flagged}</td><td class="mono">'
                           f'{escape(", ".join(dict.fromkeys(call["name"] for call in group)))}</td></tr>')
            out.append('</tbody></table></div>')
        self.page('index.html', Head('Sessions', nav='sessions'), ''.join(out))

    # ---- a session: Overview, Calls, Figures, Files (live), Log -------------------------------------------------

    def session_head(self, session, calls, tab):
        going = session.get('status') in ('queued', 'running')
        facts = session_folder.about(session)
        state = str(session.get('status') or 'unknown')
        attrs = [status(state) + (f' in {escape(facts["took"])}' if facts.get('took') else '')]
        attrs += [escape(facts['agent'])] if 'agent' in facts else []
        attrs += [f'profile {escape(facts["profile"])}'] if 'profile' in facts else []
        attrs += ['own code ' + escape(facts['own code'])] if 'own code' in facts else []
        attrs += [f'data {escape(facts["data"])}'] if 'data' in facts else []
        attrs += [escape(facts[k]) for k in ('when', 'cost') if k in facts]
        spec = session.get('spec') or {}
        if spec.get('submitted_by'):
            attrs.append('submitted by ' + escape(str(spec['submitted_by'])))
        if spec.get('assets'):
            version = spec['assets']
            attrs.append(escape(f'assets {version.get("ref")} {str(version.get("sha") or "")[:7]}'.strip()))
        actions = []
        if self.submit and going:
            actions.append(f'<form method="post" action="/cancel"><input type="hidden" name="id" '
                           f'value="{escape(session["id"])}"><button type="submit">Cancel</button></form>')
        if self.submit and spec.get('question'):
            actions.append(('Run again with other settings', f'/submit?again={quote(session["id"])}'))
        if (session['directory'] / 'report' / 'report.html').is_file():
            actions.append(('Report', self.report_link(session)))
        if self.submit and not going:
            actions.append(('Download', f'export-{quote(session["id"])}.zip'))
        notes = []
        if session.get('error'):
            notes.append(f'<p class="fail">{escape(str(session["error"]))}</p>')
        if ambiguous := session.get('ambiguous_calls'):
            notes.append(f'<p class="warn">Calls {", ".join(map(str, ambiguous))} have ambiguous attribution in '
                         'overlapping session records.</p>')
        pictures, drawn = self.session_figures(session, calls)
        tabs = [('Overview', _session_page(session), None), ('Calls', _session_page(session, 'calls'), len(calls)),
                ('Figures', _session_page(session, 'figures'), len(pictures) + sum(not e.get('error') for e in drawn))]
        if self.live:
            tabs.append(('Files', f'files?session={quote(session["id"])}', None))
        tabs.append(('Log', _session_page(session, 'log'), None))
        return Head(_session_title(session), nav='sessions', crumbs=(('Sessions', 'index.html'), (session['id'], None)),
                    actions=tuple(actions), attrs=tuple(attrs), notes=notes, tabs=tuple(tabs), tab=tab,
                    where=str(session['directory']) if self.where else '')

    def session_figures(self, session, calls):
        """(pictures for the gallery: the calls' and the session's own, the report's drawn figures as entries)."""
        key = session['id'] if session else None
        if key not in self.figures:
            self.figures[key] = self._session_figures(session, calls)
        return self.figures[key]

    def _session_figures(self, session, calls):
        pictures = [(path, f'<a href="{_call_page(call["number"])}">call {call["number"]}</a> · {escape(path.name)}')
                    for call in calls for path in self.artifacts(call) if path.suffix.lower() in IMAGES]
        drawn = []
        if session:
            from hicrun import figures
            folder = session['directory']
            drawn = figures.read_entries(folder / 'report' / 'figures')
            pictures += [(path, self.file_link(escape(name), name, session))
                         for name, path in session_folder.files(folder).items()
                         if path.suffix.lower() in IMAGES and name.split('/')[0] != 'report'
                         and not session_folder.is_log(name)]
        return pictures, drawn

    def session(self, session, calls):
        going = session.get('status') in ('queued', 'running')
        self.refresh = 5 if going else 0
        pictures, drawn = self.session_figures(session, calls)
        head = lambda tab: self.session_head(session, calls, tab)
        self.page(_session_page(session), head(_session_page(session)), self.overview(session, calls, going))
        self.page(_session_page(session, 'calls'), head(_session_page(session, 'calls')), self.calls_table(calls))
        folder = session['directory'] / 'report' / 'figures'
        body = (blocks.figures_html(drawn, lambda name: self.asset(folder / name)) + (
            '<h2>Pictures of the calls and of the session</h2>' + self.gallery(pictures) if pictures else ''))
        self.page(_session_page(session, 'figures'), head(_session_page(session, 'figures')),
                  body or '<p class="meta">No figure yet.</p>')
        self.page(_session_page(session, 'log'), head(_session_page(session, 'log')), self.log(session))
        self.refresh = 0

    def overview(self, session, calls, going):
        out = []
        if going:
            from hicrun import calls as running
            now = [r for r in running.records(self.work) if r.get('session_id') == session['id']
                   and running.state(r) == 'running']
            out.append('<h2>Running now</h2>' + (''.join(f'<p class="mono">{escape(running.heartbeat(r)[10:])}</p>'
                                                         for r in now) or '<p class="meta">No hic call is running; the '
                                                                          'agent is reading or writing.</p>')
                       + '<p class="meta">This page reloads itself while the run goes on; the answer and what it rests '
                       'on come when it ends.</p>')
            steps = [value for kind, value in trajectory(session, '') if kind == 'command']
            if steps:
                out.append(f'<h2>Steps so far ({len(steps)})</h2><ol class="trajectory" start="{max(len(steps) - 9, 1)}">'
                           + ''.join(f'<li><pre><code>{escape(v)}</code></pre></li>' for v in steps[-10:]) + '</ol>')
        if len(_session_title(session)) > LONG_TITLE:      # the title shows three lines: the whole question is here
            out.append(f'<h2>Question</h2><p>{escape(_session_title(session))}</p>')
        answer = self.answer_html(session)
        if answer:
            out.append(f'<h2>Answer</h2><div class="answer">{answer}</div>')
        total, problems, failed = _counts(calls)
        if not going and calls:
            out.append(f'<div class="strip"><span><b>{total}</b> call{"" if total == 1 else "s"}</span>'
                       + (f'<span class="warn"><b>{problems}</b> with a problem</span>' if problems else '')
                       + (f'<span class="fail"><b>{failed}</b> failed</span>' if failed else '')
                       + '<a href="#rests">what the answer rests on</a></div>')
        listed = [name for name in session_folder.files(session['directory']) if not session_folder.is_log(name)
                  and (name.split('/')[0] not in ('report', 'session.json') or name == 'report/report.html')]
        files = ''.join(f'<li>{self.file_link(escape(name), name, session)}</li>' for name in listed[:10])
        more = (f'<a class="more" href="files?session={quote(session["id"])}">Browse all files</a>' if self.live
                else f'<p class="meta">{len(listed) - 10} more in the folder.</p>' if len(listed) > 10 else '')
        out.append('<div class="two"><div><h2>Recent calls</h2>' + self.calls_table(calls, limit=6)
                   + (f'<a class="more" href="{_session_page(session, "calls")}">All {total} calls</a>' if total > 6 else '')
                   + '</div><div><h2>Files</h2>' + (f'<ul class="files">{files}</ul>' if files else
                                                    '<p class="meta">Nothing written in the session folder yet.</p>')
                   + more + '</div></div>')
        if not going:
            out.append('<div id="rests">' + blocks.section(session, calls, asset_page if self.include_catalog else None)
                       + '</div>')
        if self.export_instructions and not going:
            out.append('<h2>Take it home</h2><p><code>'
                       + escape(shlex.join(['hic', 'export', session['id'], './run-bundle', '--zip']))
                       + '</code>: the folder as it is here, the calls\' results and a replay checked against the '
                       'recorded digests.</p>')
        return ''.join(out)

    def log(self, session):
        answer_text = read_text(local(session['directory'], session.get('answer') or 'answer.md'))
        events = []
        for kind, value in trajectory(session, answer_text):
            if kind == 'command':
                events.append(f'<li><pre><code>{escape(value)}</code></pre></li>')
            else:
                events.append('<li>' + self.prose(session_folder.found(session['directory'], 'transcript.jsonl'), value,
                                                  paths=True) + '</li>')
        out = [f'<h2>What the agent did ({len(events)} steps)</h2><ol class="trajectory">' + ''.join(events) + '</ol>'
               if events else '<p class="meta">No steps recorded (the agent\'s transcript is empty or not kept).</p>']
        logs = [name for name in session_folder.files(session['directory']) if session_folder.is_log(name)]
        if logs:
            out.append('<h2>Log files</h2><ul class="files">' + ''.join(
                f'<li>{self.file_link(escape(name), name, session)}</li>' for name in logs) + '</ul>')
        return ''.join(out)

    def outside(self, filename, index, group):
        moment = group[-1]['when']
        title = 'Calls outside a session'
        head = Head(title, nav='sessions', crumbs=(('Sessions', 'index.html'), (title, None)),
                    attrs=(escape(session_folder.date(moment) if moment else group[-1]['time'] + ' UTC'),
                           f'{len(group)} calls'))
        self.page(filename, head, blocks.section(None, group, asset_page if self.include_catalog else None)
                  + '<h2>Calls</h2>' + self.calls_table(group))

    # ---- the report: one page, no side navigation --------------------------------------------------------------

    def report(self, session, calls, audience='internal'):
        """The report of a finished session as one standalone page (hicrun.report): the question, the answer, what the
        answer rests on, the pictures, and how to reproduce it. `public` leaves out what only the lab needs (the agent's
        steps, cost, paths). The page is made from the run's records; no part of it is written by a model."""
        public = audience == 'public'
        spec = session.get('spec') or {}
        assets = spec.get('assets') or {}
        facts = session_folder.about(session, public=public)
        attrs = [escape(facts[k]) for k in ('when', 'took', 'cost') if k in facts]
        attrs += [f'data {escape(facts["data"])}'] if 'data' in facts else []
        if not public:
            attrs = ([escape(facts['agent'])] if 'agent' in facts else []) + (
                ['own code ' + escape(facts['own code'])] if 'own code' in facts else []) + attrs
        if assets:
            attrs.append(escape(f'assets {assets.get("ref")} {str(assets.get("sha") or "")[:7]}'.strip()))
        out = []
        answer = self.answer_html(session)
        if answer:
            out.append(f'<h2>Answer</h2><div class="answer">{answer}</div>')
        out.append(blocks.section(session, calls, None, link=False))
        roots = [call['path'].parent for call in calls if call.get('path')]
        images = [p for call in calls for p in self.artifacts(call) if p.suffix.lower() in IMAGES
                  and (not public or any(p.is_relative_to(root) for root in roots))]
        from hicrun import figures
        entries = figures.render_session(self.history, calls, self.work, self.target / 'figures')
        out.append(blocks.figures_html(entries, lambda name: f'figures/{quote(name)}'))
        if images:
            out.append('<h2>Pictures of the calls</h2>' + self.gallery(images[:24])
                       + (f'<p class="meta">{len(images) - 24} more in the run folder.</p>' if len(images) > 24 else ''))
        reproduce = [f'<p>Question, data, assets version and every parameter are recorded with the run; '
                     f'<code>{escape(shlex.join(["hic", "export", session["id"], "./run-bundle", "--zip"]))}</code> '
                     'bundles the results with a checked replay.</p>']
        if assets:
            reproduce.append(f'<p class="meta">Assets {escape(str(assets.get("ref")))} '
                             f'{escape(str(assets.get("sha") or ""))}</p>')
        out.append('<details><summary>Reproduce</summary>' + ''.join(reproduce) + '</details>')
        head = Head(_session_title(session), attrs=tuple(attrs),
                    where='' if public or not self.where else str(session['directory']))
        self.page('report.html', head, ''.join(out), bare=True)

    def report_link(self, session):
        """Where a session's report is served from: its folder is copied beside the pages when they are built (its
        pictures are relative to it)."""
        name = 'report-' + re.sub(r'[^\w.-]', '_', session['id'])
        destination = self.target / name
        if not destination.exists():
            shutil.copytree(session['directory'] / 'report', destination)
            for path in destination.rglob('*'):     # a shared snapshot: its text files go through the transform too
                if path.is_file() and path.suffix.lower() in TABLES | SCRIPTS | {'.md', '.txt', '.json', '.html'}:
                    path.write_text(self.transform(read_text(path)), encoding='utf-8')
        return f'{name}/report.html'

    # ---- a call: Result, Tables, Figures, Files (live) ---------------------------------------------------------

    def call(self, call, parent, conclusion=''):
        """`parent` is (label, page) of the session or the group the call belongs to."""
        path = call['path']
        tables, pictures, pdfs = self.call_files(call)
        number = call['number']
        head = lambda tab: self.call_head(call, parent, tab)
        self.page(_call_page(number), head(_call_page(number)), self.call_result(call, conclusion))
        out = []
        for table in tables:
            with table.open(encoding='utf-8', errors='replace', newline='') as handle:
                rows = list(islice(csv.reader(handle, delimiter='\t' if table.suffix.lower() == '.tsv' else ','), 11))
            name = escape(table.relative_to(path.parent).as_posix() if path and table.is_relative_to(path.parent)
                          else table.name)
            out.append(f'<h3 class="mono">{name}</h3><p class="meta"><a download="{escape(table.name)}" '
                       f'href="{self.asset(table)}">Download</a> · the first {max(len(rows) - 1, 0)} rows</p>'
                       + (markdown.table(rows[0], rows[1:]) if rows else '<p class="meta">Empty table</p>'))
        self.page(_call_page(number, 'tables'), head(_call_page(number, 'tables')),
                  ''.join(out) or '<p class="meta">This call wrote no table.</p>')
        figures = self.gallery(pictures) + ('<ul>' + ''.join(
            f'<li><a href="{self.asset(p)}" download>{escape(p.name)}</a></li>' for p in pdfs) + '</ul>' if pdfs else '')
        self.page(_call_page(number, 'figures'), head(_call_page(number, 'figures')),
                  figures or '<p class="meta">This call drew no figure.</p>')

    def call_files(self, call):
        """(tables, pictures, PDFs) a call wrote and its jobs made, for its Tables and Figures tabs (read once)."""
        if ('call', call['number']) not in self.figures:
            paths = sorted(set(self.artifacts(call)))
            self.figures['call', call['number']] = tuple([p for p in paths if p.suffix.lower() in kinds]
                                                         for kinds in (TABLES, IMAGES, {'.pdf'}))
        return self.figures['call', call['number']]

    def call_head(self, call, parent, tab):
        number, path = call['number'], call['path']
        tables, pictures, pdfs = self.call_files(call)
        tabs = [('Result', _call_page(number), None), ('Tables', _call_page(number, 'tables'), len(tables)),
                ('Figures', _call_page(number, 'figures'), len(pictures) + len(pdfs))]
        if self.live and path:
            tabs.append(('Files', f'files?call={number}', None))
        command = shlex.join(['hic', *map(str, call['argv'])]) if call.get('argv') else f'hic {call["kind"]} {call["name"]}'
        attrs = [status(call['status']), escape(_call_time(call))]
        attrs += [escape(_call_duration(call))] if _call_duration(call) else []
        attrs += [escape(call['label'])] if call['label'] else []
        attrs += [escape(str(call['record']['dataset']))] if call['record'].get('dataset') else []
        return Head(command, nav='sessions', crumbs=(('Sessions', 'index.html'), parent, (f'Call {number}', None)),
                    attrs=tuple(attrs), tabs=tuple(tabs), tab=tab, where=str(path.parent) if path and self.where else '')

    def call_result(self, call, conclusion):
        path = call['path']
        out = []
        intro, sections = _sections(read_text(path))
        lead = {heading: block for heading, block in sections if heading in {'Problems', 'Result'}}
        rendered = local(self.work, path.with_name('RESULT.html')) if path else None
        if rendered and rendered.is_file() and read_text(rendered).strip():
            # the run wrote its result as HTML too: that page is used as it is, the Markdown is not rendered again
            out.append(self.html_body(rendered))
            lead, sections, intro = {}, [], ''
        if problems := lead.get('Problems'):
            findings, guidance = _problem_guidance(problems.partition('\n')[2])
            out.append('<h2>Problems</h2>' + self.prose(path, findings, paths=True))
            if guidance:
                out.append('<details><summary>How to handle these problems</summary>'
                           + self.prose(path, guidance, paths=True) + '</details>')
        if result := lead.get('Result'):
            body = self.prose(path, result.partition('\n')[2], prepare_table=_result_table)
            summary = '<p><b>' + markdown.inline(conclusion, lambda *_: None) + '</b></p>' if conclusion else ''
            out.append('<h2>Result</h2>' + summary + body)
        if not path and call['result']:
            out.append(f'<p class="fail">{escape(call["result"])}</p>')
        if path:
            remaining = '\n\n'.join(part for part in [intro, *(block for heading, block in sections if heading not in lead)]
                                    if part)
            if remaining:
                out.append('<h2>The rest of the page</h2>' + self.prose(path, remaining))
            published = {heading for heading, _ in sections}
            for name, label in (('REPORT.md', 'Full report'), ('CARD.md', 'Call card')):
                extra_path = local(self.work, path.with_name(name))
                if extra_path and extra_path.is_file():
                    own_intro, own = _sections(read_text(extra_path))
                    extra = '\n\n'.join(([own_intro] if name == 'CARD.md' else [])
                                        + [block for heading, block in own if heading not in published])
                    out.append(f'<details><summary>{label}</summary>'
                               f'<p><a href="{self.asset(extra_path)}">Open {name}</a></p>'
                               + self.prose(extra_path, extra) + '</details>')
        return ''.join(out)

    # ---- Analyses and Datasets ---------------------------------------------------------------------------------

    def catalog(self, groups):
        out = []
        if not groups:
            out.append('<p class="meta">No assets found. Set <code>HICRUN_ASSETS</code> to an asset checkout.</p>')
        written = set()
        if groups:
            out.append('<p class="areas">' + ''.join(f'<a href="#area-{n}">{escape(heading)}</a>'
                                                     for n, (_, heading, _) in enumerate(groups, 1)) + '</p>')
        for n, (_, heading, entries) in enumerate(groups, 1):
            out.append(f'<h2 id="area-{n}">{escape(heading)}</h2><div class="table-scroll"><table><tbody>')
            for name, kind, title in entries:
                href = asset_page(name)
                out.append(f'<tr><td><a href="{href}">{escape(title or name)}</a></td><td class="mono">{escape(name)}'
                           f'</td><td class="meta">{escape(KIND_LABELS.get(kind, kind))}</td></tr>')
                if name not in written:
                    written.add(name)
                    head = Head(title or name, nav='analyses', crumbs=(('Analyses', 'catalog.html'), (name, None)),
                                attrs=(f'<code>{escape(name)}</code>', escape(KIND_LABELS.get(kind, kind))))
                    self.page(href, head, f'<pre class="definition">{escape(describe(name))}</pre>'
                              + _definition_folds(describe(name, detail=True)))
            out.append('</tbody></table></div>')
        self.page('catalog.html', Head('Analyses', nav='analyses', attrs=('The analyses of the library, by area',)),
                  ''.join(out))

    def datasets(self, records=None):
        records = data.datasets() if records is None else records
        fields = ('sample', 'condition', 'replicate', 'resolutions', 'unit', 'features')
        rows = []
        for name, path in sorted(records.items()):
            dataset = data.Dataset(name, path)
            samples = dataset.table()
            conditions = ', '.join(dict.fromkeys(str(r['condition']) for r in samples if r.get('condition')))
            rows.append(f'<tr><td><a href="{dataset_page(name)}">{escape(name)}</a></td><td class="num">{len(samples)}'
                        f'</td><td>{escape(conditions)}</td><td>{escape(str(dataset.assembly or ""))}</td>'
                        f'<td class="mono">{escape(str(path))}</td></tr>')
            table = markdown.table(['Resolutions (bp)' if key == 'resolutions' else key.capitalize() for key in fields],
                                   ([row.get(key, '') for key in fields] for row in samples),
                                   render_cell=lambda i, cell: _resolution_list(cell) if fields[i] == 'resolutions'
                                   else escape(cell))
            head = Head(name, nav='datasets', crumbs=(('Datasets', 'datasets.html'), (name, None)),
                        attrs=tuple(escape(x) for x in filter(None, [str(dataset.assembly or ''), f'{len(samples)} samples',
                                                                     conditions])),
                        where=str(Path(path).parent) if self.where else '')
            self.page(dataset_page(name), head, f'<div class="table-scroll">{table}</div>')
        body = ('<div class="table-scroll"><table><thead><tr><th>Name</th><th class="num">Samples</th><th>Conditions</th>'
                '<th>Assembly</th><th>Registered in</th></tr></thead><tbody>' + ''.join(rows) + '</tbody></table></div>'
                if rows else '<p class="meta">No datasets are registered.</p>')
        self.page('datasets.html', Head('Datasets', nav='datasets'), body)


KIND_LABELS = {'measure': 'analysis', 'query': 'composite analysis'}


def _definition_folds(text):
    """The full definition, unchanged, folded by its own headings (a line at the margin after a blank line, with a
    short label before its colon, starts one); the decisions are open."""
    def heading(line):
        return line.split('(', 1)[0].split(':', 1)[0].strip()

    parts, current = [], []
    for line in text.split('\n'):
        if (current and line[:1].strip() and not current[-1].strip() and ':' in line
                and len(heading(line)) <= 40):
            parts.append(current)
            current = []
        current.append(line)
    if current:
        parts.append(current)
    out = []
    for i, lines in enumerate(parts):
        head = heading(lines[0]) if i else 'Overview'
        body = '\n'.join(lines).rstrip('\n')
        opened = ' open' if head.startswith('Decisions') else ''
        out.append(f'<details{opened}><summary>{escape(head)}</summary>'
                   f'<pre class="definition">{escape(body)}</pre></details>')
    return ''.join(out)


def asset_page(name):
    return 'asset-' + quote(name, safe='') + '.html'


def dataset_page(name):
    return 'dataset-' + quote(name, safe='') + '.html'


def build(history, target, sessions=None, calls=None, datasets=None, *, transform=None, export_instructions=True,
          catalog_groups=None, settings_token=None, submit=False, live=False):
    """Render a complete history or an exported subset into an existing empty directory. With `settings_token` (the
    live server's), the Settings pages too (ui.settings_page), whose forms carry the token."""
    script_root = sessions[0]['directory'] if calls is not None and sessions and len(sessions) == 1 else None
    pages = Pages(history, Path(target), transform, export_instructions, script_root, settings_token, submit, live)
    if settings_token:
        from hicrun.ui import settings_page
        settings_page.build(pages, settings_token)
    if pages.include_catalog or catalog_groups is not None:
        pages.include_catalog = True
        if catalog_groups is None:
            try:
                catalog_groups = catalog.list_groups()
            except FileNotFoundError:
                catalog_groups = []
        pages.catalog(catalog_groups)
    sessions = history.sessions if sessions is None else sessions
    groups = history.outside
    if calls is not None:
        wanted = {call['number'] for call in calls}
        groups = [[call for call in group if call['number'] in wanted] for group in groups]
        groups = [group for group in groups if group]
    sessions = list(sessions)
    groups = list(enumerate(groups, 1))
    pages.home(sessions, groups)
    parents = {}
    conclusions = {}
    for session in sessions:
        items = session['items']
        pages.session(session, items)
        parents.update({call['number']: (session['id'], quote(_session_page(session))) for call in items})
        if session.get('agent') == 'hic demo' and len(items) == 1:
            conclusions[items[0]['number']] = answer_summary(history.answer(session))
    for index, group in groups:
        filename = f'outside-{index}.html'
        pages.outside(filename, index, group)
        parents.update({call['number']: ('Calls outside a session', filename) for call in group})
    for call in history.calls if calls is None else calls:
        number = call['number']
        pages.call(call, parents.get(number, ('Sessions', 'index.html')), conclusions.get(number, ''))
    pages.datasets(datasets)


LOCAL = {'127.0.0.1', 'localhost', '::1'}
PORT_TRIES = 20      # hic ui takes the next free port when the one asked for is in use


def _local_request(headers):
    """True when the request names this machine (Host, and Origin when sent): a page of another site in the same
    browser, or a name rebound to 127.0.0.1, cannot post a change. The port may differ (ssh -L forwards another)."""
    host = urlsplit('//' + (headers.get('Host') or '')).hostname
    origin = headers.get('Origin')
    return host in LOCAL and (origin is None or urlsplit(origin).hostname in LOCAL)


def serve(work, port, artifact_root=None, *, serving=False, bind='127.0.0.1', auth=None):
    """Serve the pages on 127.0.0.1, rebuilt when the run records, the registrations or the settings change. The
    Settings forms post to /settings: a change needs the token of the pages this server built, a request that names
    this machine and a reason; it goes through hicrun.settings.change, as `hic settings set` does. With `serving`
    (hic serve) the Submit page, the cancel route and the MCP endpoint are added (hicrun.serve.web); `bind` is the
    address (127.0.0.1 unless the lab opens it), `auth` an optional "user:password" for HTTP basic authentication."""
    import base64
    from hicrun import settings
    from hicrun.ui import settings_page
    work = Path(work).resolve()
    token = secrets.token_urlsafe(24)
    local_only = bind in LOCAL
    with tempfile.TemporaryDirectory(prefix='hic-ui-') as temporary:
        directory = Path(temporary)
        current = None
        signature = None
        rebuild = threading.Lock()      # hic serve answers requests in threads: one rebuilds the pages at a time
        app = None
        if serving:
            from hicrun.serve import web
            app = web.App(lambda: Pages(History(work, artifact_root), directory, settings_token=token, submit=True),
                          local_only)

        def authorised(handler):
            if not auth:
                return True
            given = handler.headers.get('Authorization', '')
            expected = 'Basic ' + base64.b64encode(auth.encode()).decode()
            if secrets.compare_digest(given, expected):
                return True
            handler.send_response(401)
            handler.send_header('WWW-Authenticate', 'Basic realm="HiCAgent"')
            handler.send_header('Content-Length', '0')
            handler.end_headers()
            return False

        class Handler(SimpleHTTPRequestHandler):
            def log_message(self, format, *args):
                # to the process's own stderr: an MCP tool's command captures sys.stderr while it runs (mcp.run_command),
                # and another request's log line must not land in its reply
                sys.__stderr__.write(f'{self.address_string()} - - [{self.log_date_time_string()}] {format % args}\n')

            def do_GET(self):
                nonlocal current, signature
                if not authorised(self):
                    return
                if app and _local_ok(self) and app.get(self):
                    return
                if urlsplit(self.path).path in ('/files', '/file'):
                    return self.files()
                with rebuild:
                    records = [work / name for name in ('RUNLOG.md', 'ledger.jsonl', '.problems.json')]
                    for name in ('session.json', 'log/transcript.jsonl', 'transcript.jsonl', 'answer.md'):
                        records.extend((work / 'sessions').glob(f'*/{name}'))
                    records += list(data.datasets().values())
                    records.append(settings.db_path())
                    new_signature = [(path, path.stat().st_mtime_ns) for path in records if path.is_file()]
                    for path in (work / 'sessions').glob('*/session.json'):    # a running session whose process ended
                        try:
                            record = json.loads(path.read_text())
                        except (OSError, ValueError):
                            continue
                        if record.get('status') == 'running':
                            new_signature.append((path, _gone(record)))
                    if signature != new_signature:
                        updated = directory / ('b' if current == directory / 'a' else 'a')
                        shutil.rmtree(updated, ignore_errors=True)    # the folder before the one being read now
                        updated.mkdir()
                        build(History(work, artifact_root), updated, settings_token=token, submit=serving, live=True)
                        current = updated
                        signature = new_signature
                    shown = current
                self.directory = str(shown)
                super().do_GET()

            def files(self):
                """The Files view (ui.files), drawn for each request from the records as they are now."""
                from hicrun.ui import files
                query = {k: v[-1] for k, v in parse_qs(urlsplit(self.path).query).items()}
                pages = Pages(History(work, artifact_root), directory, settings_token=token, submit=serving, live=True)
                try:
                    if urlsplit(self.path).path == '/file':
                        kind, body, name = files.raw(pages.history, query)
                    else:
                        kind, body, name = 'text/html; charset=utf-8', files.page(pages, query).encode(), None
                except files.Refused as exc:
                    return self.send_error(404, str(exc))
                self.send_response(200)
                self.send_header('Content-Type', kind)
                self.send_header('Content-Length', str(len(body)))
                if name:
                    self.send_header('Content-Disposition', f'attachment; filename="{quote(name)}"')
                self.end_headers()
                self.wfile.write(body)

            def do_POST(self):
                if not authorised(self):
                    return
                if app and urlsplit(self.path).path in ('/submit', '/cancel', '/mcp'):
                    if not _local_ok(self):
                        return self.send_error(403, 'this address is not allowed to post here')
                    if app.post(self):
                        return
                if urlsplit(self.path).path != '/settings':
                    return self.send_error(404)
                if not _local_request(self.headers):
                    return self.send_error(403, 'a settings change is accepted from this machine only')
                length = int(self.headers.get('Content-Length') or 0)
                if length > 65536:
                    return self.send_error(413)
                form = {k: v[-1] for k, v in parse_qs(self.rfile.read(length).decode('utf-8', 'replace'),
                                                      keep_blank_values=True).items()}
                if not secrets.compare_digest(form.get('token', ''), token):
                    return self.send_error(403, 'this page is from an earlier hic ui: reload it')
                back = form.get('back', '')
                back = back if settings_page.BACK.fullmatch(back) else 'settings.html'
                try:
                    settings.change(form.get('key', ''), None if form.get('action') == 'unset' else form.get('value', ''),
                                    form.get('reason', ''))
                except (settings.SettingError, OSError, ValueError) as exc:
                    body = settings_page.error_page(Pages(History(work, artifact_root), directory, settings_token=token),
                                                    str(exc), back).encode()
                    self.send_response(400)
                    self.send_header('Content-Type', 'text/html; charset=utf-8')
                    self.send_header('Content-Length', str(len(body)))
                    self.end_headers()
                    self.wfile.write(body)
                    return
                self.send_response(303)
                self.send_header('Location', '/' + back)
                self.send_header('Content-Length', '0')
                self.end_headers()

            def end_headers(self):
                self.send_header('X-Content-Type-Options', 'nosniff')
                self.send_header('Content-Security-Policy', "default-src 'none'; img-src 'self'; style-src 'unsafe-inline'; "
                                 f"script-src {shell.SCRIPT_HASH}; form-action 'self'; frame-ancestors 'none'")
                self.send_header('Cache-Control', 'no-cache')
                super().end_headers()

            def list_directory(self, path):
                self.send_error(404)
                return None

        def _local_ok(handler):
            return not local_only or _local_request(handler.headers)

        server = None
        for candidate in range(port, min(port + PORT_TRIES, 65536)) if port else [0]:
            try:
                server = (ThreadingHTTPServer if serving else HTTPServer)((bind, candidate), Handler)
                break
            except OSError as exc:
                if exc.errno != errno.EADDRINUSE:
                    raise
        if server is None:
            raise OSError(f'ports {port} to {port + PORT_TRIES - 1} on 127.0.0.1 are all in use: hic ui --port <another>')
        with server:
            if port and server.server_port != port:
                print(f'Port {port} is in use (another program, or another hic ui): using {server.server_port}',
                      flush=True)
            port = server.server_port
            if serving:
                from hicrun import serve as service
                service.PORT['value'] = port
            if serving:
                from hicrun.serve import start_text
                print(start_text(port, bind), end='', flush=True)
            else:
                print(f'HiCAgent history at http://{bind}:{port}/ (settings: /settings.html)', flush=True)
            if not local_only:
                print(f'Listening on {bind}, not only on this machine: ' + (
                    'basic authentication is on.' if auth else 'there is no password; reach it only from a network you trust '
                    '(or leave --bind at 127.0.0.1 and use ssh -L).'), flush=True)
            if not serving and os.environ.get('SSH_CONNECTION'):
                addresses = os.environ['SSH_CONNECTION'].split()
                host = addresses[2] if len(addresses) >= 3 else 'your-server'
                destination = f'{os.environ.get("USER", "")}@{host}'.lstrip('@')
                print(f'From your laptop: ssh -N -L {port}:127.0.0.1:{port} {shlex.quote(destination)}', flush=True)
            try:
                server.serve_forever()
            except KeyboardInterrupt:
                return


def command(args):
    work = Path(args.work or config.work()).resolve()
    artifact_root = work
    # A copied project can retain both its hic/ history and linked result files beside it.
    if not (work / 'RUNLOG.md').exists() and (work / 'hic' / 'RUNLOG.md').is_file():
        work = (work / 'hic').resolve()
    if args.build:
        target = Path(args.build).resolve()
        if target == work:
            raise ValueError('the build destination must differ from the work folder')
        target.parent.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(prefix='.hic-ui-', dir=target.parent) as scratch:
            staging = Path(scratch) / 'site'
            staging.mkdir()
            build(History(work, artifact_root), staging)
            os.replace(staging, target)
        print(target / 'index.html')
    else:
        from hicrun import settings
        serve(work, settings.get('ui_port') if args.port is None else args.port, artifact_root)
