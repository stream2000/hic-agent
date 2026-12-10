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

from hicrun import catalog, config, data, describe
from hicrun.ui import blocks, markdown
from hicrun.ui.history import History, _gone, answer_body, answer_summary, local, read_text, trajectory, when

IMAGES = {'.png', '.jpeg', '.jpg', '.webp', '.svg', '.gif'}
TABLES = {'.tsv', '.csv'}
SCRIPTS = {'.py', '.r', '.sh', '.jl', '.ipynb'}
DOWNLOADS = TABLES | SCRIPTS | {'.pdf', '.txt', '.md', '.json', '.bed', '.bedpe', '.parquet', '.xlsx', '.npz'}
CSS = """
:root{color-scheme:light dark;--bg:#f3f6f5;--surface:#fff;--ink:#172f2c;--muted:#4e6562;--line:#d5e2df;
  --accent:#006b57;--tint:#e3f1ed;--warn:#83530c;--warn-bg:#fff3dc;--fail:#9a3636;--fail-bg:#fbeaea}
@media(prefers-color-scheme:dark){:root{--bg:#121b1b;--surface:#1a2625;--ink:#e5f1ee;--muted:#a8c0bb;
  --line:#374c48;--accent:#94e2ca;--tint:#223d35;--warn:#ffce7e;--warn-bg:#453720;--fail:#ffb0b0;--fail-bg:#462d2d}}
*{box-sizing:border-box}
body{margin:0;background:var(--bg);color:var(--ink);font:15px/1.62 system-ui,sans-serif}
a{color:var(--accent);text-underline-offset:3px}
a:focus-visible,summary:focus-visible{outline:2px solid var(--accent);outline-offset:4px}
.top{background:var(--surface);border-bottom:1px solid var(--line)}
nav,main{max-width:1136px;margin:auto;padding-inline:clamp(16px,4vw,52px)}
nav{display:flex;align-items:center;gap:1rem;padding-block:14px}
nav a{text-decoration:none;padding:.25rem .6rem;border-radius:6px}
nav a[aria-current]{background:var(--tint);font-weight:650}
nav .brand{padding-left:0;margin-right:auto;font-weight:760;letter-spacing:-.02em;color:var(--ink)}
nav .brand::before{content:'';display:inline-block;width:11px;height:11px;background:var(--accent);
  margin-right:9px;border-radius:3px;box-shadow:4px 4px 0 var(--tint);vertical-align:1px}
main{padding-block:40px 70px}
h1,h2,h3,h4{line-height:1.25;overflow-wrap:anywhere}
h1{font-size:clamp(1.9rem,4vw,2.8rem);letter-spacing:-.045em;margin:0 0 .5rem}
h2{font-size:1.25rem;letter-spacing:-.02em;margin:0 0 1rem}
h3{font-size:1.02rem;margin:0 0 .4rem}
h4{margin-block:1rem 0.4rem}
p{margin:.55rem 0 .85rem;overflow-wrap:anywhere;max-width:85ch}
section{margin-top:29px}
.panel{min-width:0;background:var(--surface);border:1px solid var(--line);border-radius:12px;
  padding:clamp(15px,3vw,24px);margin-bottom:10px}
.panel section{margin-top:20px}
.panel > :last-child{margin-bottom:0}
.heading{display:flex;justify-content:space-between;align-items:baseline;gap:12px;flex-wrap:wrap}
.heading h2{margin-bottom:.7rem}
.status{display:inline-block;white-space:normal;padding:2px 8px;border-radius:5px;
  background:var(--tint);color:var(--accent);font-size:.83rem;font-weight:650}
.warn{background:var(--warn-bg);color:var(--warn)}
.failed{background:var(--fail-bg);color:var(--fail)}
.meta{color:var(--muted);font-size:.9rem;overflow-wrap:anywhere}
.conclusion{font-weight:650;margin-top:0}
.trajectory li + li{margin-top:.8rem}
.trajectory pre{margin:.25rem 0;white-space:pre-wrap;overflow-wrap:anywhere}
.resolutions{display:flex;flex-wrap:wrap;gap:3px 12px;padding:0;margin:0;max-width:29ch;list-style:none}
.resolutions li{white-space:nowrap}
.crumb{margin-bottom:16px;font-size:.9rem}
.stack{display:grid;gap:8px}
.call{display:grid;align-items:baseline;gap:10px;grid-template-columns:5.6rem minmax(0,1fr) auto;
  border-top:1px solid var(--line);padding:11px 0}
.call:first-child{border-top:0}
.call p,.call h3{margin:0}
.table-scroll{overflow:auto;margin-bottom:.7rem}
table{border-collapse:collapse;width:100%;font-size:.9rem;text-align:left}
th,td{border-bottom:1px solid var(--line);padding:7px 10px;vertical-align:top}
th{background:var(--tint);white-space:nowrap}
td{overflow-wrap:anywhere;min-width:5ch}
figure{margin:0;border:1px solid var(--line);border-radius:8px;padding:9px;background:var(--surface);min-width:0}
figure img{width:100%;height:auto}
figure.seen{margin:12px 0}figure.seen figcaption{font-size:.92em;margin-top:6px}
figcaption{padding-top:5px;font-size:.85rem;color:var(--muted);overflow-wrap:anywhere}
.gallery{display:grid;grid-template-columns:repeat(auto-fit,minmax(min(270px,100%),1fr));gap:12px;align-items:start}
img{max-width:100%}
.prose h1{font-size:1.35rem}
.prose h2{font-size:1.15rem;margin-top:1.1rem}
.prose h3{margin-top:1rem}
pre,code{font: .9em ui-monospace,SFMono-Regular,Consolas,monospace;background:var(--tint);border-radius:4px}
code{padding:.1em .25em;overflow-wrap:anywhere}
pre{padding:13px;overflow:auto}
pre code{padding:0;overflow-wrap:normal}
details{margin:.8rem 0}
summary{cursor:pointer;font-weight:650}
ul,ol{padding-left:1.4rem}
li{overflow-wrap:anywhere}
hr{border:0;border-top:1px solid var(--line);margin:1.2rem 0}
.definition{white-space:pre-wrap;overflow-wrap:anywhere}
form.edit{display:flex;flex-wrap:wrap;gap:8px 12px;align-items:end;margin-top:.6rem}
form.edit label{display:grid;gap:3px;font-size:.85rem;color:var(--muted)}
form.edit label.grow{flex:1 1 18rem}
form.edit input,form.edit select{font:inherit;color:var(--ink);background:var(--bg);border:1px solid var(--line);
  border-radius:6px;padding:5px 8px;min-width:8rem}
form.edit button{font:inherit;font-weight:650;border:0;border-radius:6px;padding:6px 14px;background:var(--accent);
  color:var(--surface);cursor:pointer}
form.edit button.quiet{background:var(--tint);color:var(--accent)}
.chip{display:inline-block;padding:1px 8px;border-radius:5px;font-size:.8rem;font-weight:650;background:var(--tint);color:var(--accent);white-space:nowrap}
.chip.agent{background:#efe9fb;color:#5b3fa0}
@media(prefers-color-scheme:dark){.chip.agent{background:#35294f;color:#cdb8ff}}
.rests{margin:.2rem 0 .8rem;padding-left:1.2rem}
.actions{display:flex;gap:8px;flex-wrap:wrap;margin:.4rem 0 0}
.actions a{text-decoration:none;font-weight:650;border-radius:6px;padding:6px 14px;background:var(--tint)}
.panel details{margin:.5rem 0}\n@media(max-width:570px){nav{gap:.35rem}nav a{padding-inline:.33rem}.call{grid-template-columns:minmax(0,1fr) auto}.call time{grid-column:1/-1}}
"""


def status(text):
    style = 'failed' if text in {'failed', 'stopped'} else '' if text in {'ok', 'done'} else 'warn'
    return f'<span class="status {style}">{escape(str(text))}</span>'


def _date(value):
    """The date and time in the local time zone of whoever builds the page (named, e.g. JST)."""
    moment = when(value)
    return moment.astimezone().strftime('%d %b %Y, %H:%M %Z') if moment else 'Date unavailable'


def _call_time(call):
    """A call's date and local time; the run log's UTC clock when its date is not known."""
    return _date(call['when']) if call.get('when') else f'{call["time"]} UTC'


def _duration(session):
    start, end = when(session.get('started')), when(session.get('ended'))
    if not start or not end or end < start:
        return ''
    hours, remainder = divmod(int((end - start).total_seconds()), 3600)
    minutes, seconds = divmod(remainder, 60)
    return f'{hours}h {minutes}m' if hours else f'{minutes}m {seconds}s' if minutes else f'{seconds}s'


def _session_title(session):
    return str(session.get('question') or 'Session ' + session['id'])


def _session_page(session):
    return f'session-{quote(session["id"], safe="")}.html'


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


def _problem_list(calls):
    """The problems of the calls once each, with the calls that raised them (the same problem of two calls is one
    entry), and a failed call by its status. Entries that read the same are one line, with "× n"."""
    lines = {}
    for title, numbers in blocks.merged_problems(calls):
        lines.setdefault(escape(title), []).append(numbers)
    for call in calls:
        if call['status'] == 'failed':
            text = f'{escape(call["name"])} · {escape(call["result"] or call["status"])}'
            lines.setdefault(text, []).append([call['number']])
    entries = []
    for text, groups in lines.items():
        numbers = sorted({n for group in groups for n in group})
        links = ', '.join(f'<a href="call-{number}.html">{number}</a>' for number in numbers)
        times = f' × {len(groups)}' if len(groups) > 1 else ''
        entries.append(f'<li>{text}{times} · {escape(blocks.calls_text(numbers).split(" ", 1)[0])} {links}</li>')
    return '<ul>' + ''.join(entries) + '</ul>' if entries else ''


def _cost(session):
    value = session.get('cost_usd')
    return f'${value:.4f}' if isinstance(value, (int, float)) else ''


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
            if local(work, path):
                yield path
            continue
        if parts[0] in {'jobs', 'queries', 'sessions', 'compare'} or any(
                (parent / 'RESULT.md').is_file() for parent in path.parents if parent.is_relative_to(work)):
            continue
        if local(work, path):
            yield path


class Pages:
    def __init__(self, history, target, transform=None, export_instructions=True, script_root=None, settings_token=None,
                 submit=False):
        self.settings_token = settings_token      # the live server's: the Settings pages and their forms
        self.history = history
        self.work = history.work
        self.target = target
        self.files = {}
        self.transform = transform or (lambda value: value)
        self.export_instructions = export_instructions
        self.include_catalog = export_instructions
        self.script_root = script_root
        self.bare = False         # a standalone page (the report): no links to the other pages
        self.submit = submit      # hic serve: the Submit page, Cancel buttons
        self.refresh = 0          # seconds after which the page reloads itself (a session that is still going)

    def page(self, name, title, content, current=None):
        (self.target / name).write_text(self.html(title, content, current), encoding='utf-8')

    def html(self, title, content, current=None):
        links = [('index.html', 'History'), ('datasets.html', 'Datasets')]
        if self.include_catalog:
            links.append(('catalog.html', 'Catalog'))
        if self.settings_token:
            links.append(('settings.html', 'Settings'))
        if self.submit:
            links.insert(0, ('submit', 'Submit'))
        nav = ''.join(f'<a href="{path}"' + (' aria-current="page"' if current == path else '') + f'>{label}</a>'
                      for path, label in links) if not self.bare else ''
        html = ('<!doctype html><html lang="en"><meta charset="utf-8">'
                '<meta name="viewport" content="width=device-width, initial-scale=1">'
                '<meta http-equiv="Content-Security-Policy" content="default-src \'none\'; '
                'img-src \'self\' file:; style-src \'unsafe-inline\'; base-uri \'none\'">'
                + (f'<meta http-equiv="refresh" content="{self.refresh}">' if self.refresh else '') +
                f'<title>{escape(title)} · HiCAgent</title><style>{CSS}</style>'
                '<header class="top"><nav aria-label="Main"><a class="brand"'
                + ('' if self.bare else ' href="index.html"') + '>HiCAgent</a>'
                f'{nav}</nav></header><main>{content}</main></html>')
        return self.transform(html)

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

    def prose(self, path, text=None, *, paths=False, prepare_table=None):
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

    def gallery(self, paths):
        figures = []
        for path in dict.fromkeys(paths):
            alt = escape(path.stem.replace('_', ' '))
            figures.append(f'<figure><img loading="lazy" src="{self.asset(path)}" alt="{alt}">'
                           f'<figcaption>{escape(path.name)}</figcaption></figure>')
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

    def timeline(self, calls):
        rows = []
        for call in calls:
            record = call['record']
            changed = record.get('changed', {})
            values = []
            for key, value in changed.items():
                value = value.get('value') if isinstance(value, dict) else value
                values.append(f'{key}={value}')
            if not values:
                choices = read_text(call['path']).partition('## Choices\n')[2].partition('\n\n')[0]
                values = re.findall(r'(?:^|, )([^\n]+?) \(yours(?:[^)]*)\)', choices)
            if not values:
                values = [f'{choice["param"]}={choice["value"]}' for choice in call['detail'].get('decisions', [])
                          if choice.get('how') == 'changed']
            job = self.history.by_id.get(record.get('job'), {})
            dataset = record.get('dataset') or (job.get('context') or {}).get('dataset')
            meta = ' · '.join(str(x) for x in (dataset, ', '.join(values)) if x)
            label = f' · {escape(call["label"])}' if call['label'] else ''
            rows.append(f'<article class="call"><time class="meta">{escape(_call_time(call))}</time>'
                        f'<div><h3><a href="call-{call["number"]}.html">{escape(call["name"])}</a></h3>'
                        f'<p class="meta">{escape(call["kind"])}{label}'
                        + (f' · {escape(meta)}</p>' if meta else '</p>')
                        + f'</div>{status(call["status"])}</article>')
        return ''.join(rows) or '<p class="meta">No calls recorded.</p>'

    def home(self, sessions, groups):
        out = ['<h1>Run history</h1>']
        out.append('<section><h2>Sessions</h2>')
        for session in sessions:
            calls = session['items']
            title = escape(_session_title(session))
            latest, turn = self.history.latest_answer(session)
            summary = answer_summary(latest)
            if summary and turn > 1:
                summary = f'Follow-up {turn - 1}: {summary}'
            info = ' · '.join(filter(None, [str(session.get('agent') or ''), _date(session.get('started')),
                                            _duration(session), f'{len(calls)} calls', _cost(session)]))
            flags = _problem_list(calls)
            out.append(f'<article class="panel"><div class="heading"><h3><a href="{quote(_session_page(session))}">{title}</a>'
                       f'</h3>{status(session.get("status") or "unknown")}</div>'
                       f'<p class="meta">{escape(info)}</p>')
            if summary:
                out.append('<p>' + markdown.inline(summary, lambda *_: None) + '</p>')
            if flags:
                out.append(f'<details><summary>Flagged problems</summary>{flags}</details>')
            out.append('</article>')
        if not sessions:
            out.append('<p class="meta">No sessions recorded. Questions started with <code>hic ask</code> appear here.</p>')
        out.append('</section><section><h2>Calls outside a session</h2>')
        for index, group in groups:
            moment = group[-1]['when']
            end = escape(group[-1]['time'])
            titles = ', '.join(dict.fromkeys(call['name'] for call in group))
            flagged = sum(bool(call['problems'] or call['status'] == 'failed') for call in group)
            out.append(f'<article class="panel"><div class="heading"><h3><a href="outside-{index}.html">'
                       f'{_date(moment) if moment else end + " UTC"}</a></h3>'
                       f'<span class="meta">{len(group)} calls · {flagged} flagged</span>'
                       f'</div><p>{escape(titles)}</p></article>')
        if not groups:
            out.append('<p class="meta">No calls recorded outside sessions.</p>')
        out.append('</section>')
        self.page('index.html', 'Run history', ''.join(out), 'index.html')

    def _script_links(self, scripts):
        labels = [f'<li><a download="{escape(path.name)}" href="{self.asset(path)}">'
                  f'{escape(path.relative_to(self.work).as_posix())}</a></li>' for path in scripts]
        return '<section><h2>Scripts written outside the library</h2><ul>' + ''.join(labels) + '</ul></section>' if labels else ''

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
        return self.prose(answer, answer_body(read_text(answer)), paths=True) if read_text(answer).strip() else ''

    def session_info(self, session):
        spec = session.get('spec') or {}
        profile = (spec.get('profile') or {}).get('name') or ' '.join(filter(None, [str(session.get('agent') or ''),
                                                                                  str(session.get('model') or '')]))
        assets = spec.get('assets') or {}
        assets_text = f'assets {assets.get("ref")} {str(assets.get("sha") or "")[:7]}'.strip() if assets else ''
        return ' · '.join(filter(None, [
            f'submitted by {spec["submitted_by"]}' if spec.get('submitted_by') else '', profile, assets_text,
            ', '.join(str(x) for x in (spec.get('data') or [])),
            _date(session.get('started') or session.get('queued_at')) if (session.get('started') or session.get('queued_at')) else '',
            _duration(session), _cost(session)]))

    def session(self, filename, session, calls):
        title = _session_title(session) if session else 'Calls outside a session'
        out = ['<p class="crumb"><a href="index.html">← Run history</a></p>',
               f'<h1>{escape(title)}</h1>']
        if session:
            out.append(f'<p class="meta">{escape(self.session_info(session))} · '
                       f'{status(session.get("status") or "unknown")}</p>')
            actions = []
            if (session['directory'] / 'report' / 'report.html').is_file():
                actions.append(f'<a href="{quote(self.report_link(session))}">Report</a>')
            if self.submit and (session.get('spec') or {}).get('question'):
                actions.append(f'<a href="/submit?again={quote(session["id"])}">Run again with other settings</a>')
            if self.export_instructions and session.get('status') not in ('queued', 'running'):
                actions.append('<a href="#export">Export run</a>')
            if actions:
                out.append('<div class="actions">' + ''.join(actions) + '</div>')
            if session.get('error'):
                out.append(f'<p class="status failed">{escape(str(session["error"]))}</p>')
            if session.get('status') in ('queued', 'running'):
                out.append('<p class="meta">This page reloads itself while the run goes on. The answer and what it rests on '
                           'appear when it ends.</p>')
                if self.submit:
                    out.append(f'<form method="post" action="/cancel" class="edit"><input type="hidden" name="id" '
                               f'value="{escape(session["id"])}"><button class="quiet" type="submit">Cancel</button></form>')
            if ambiguous := session.get('ambiguous_calls'):
                calls_text = ', '.join(map(str, ambiguous))
                out.append(f'<p class="warn">Calls {calls_text} have ambiguous attribution in overlapping session records.</p>')
            answer_text = read_text(local(session['directory'], session.get('answer') or 'answer.md'))
            answer = self.answer_html(session)
            if answer:
                out.append('<section><h2>Answer</h2><article class="panel">' + answer + '</article></section>')
        else:
            answer_text = ''
        going = bool(session) and session.get('status') in ('queued', 'running')
        if not going:       # while it runs the page is light: what the answer rests on is read when it has ended
            out.append(blocks.section(session, calls, lambda name: asset_page(name) if self.include_catalog else None))
        figures = self.gallery(path for call in calls for path in self.artifacts(call) if path.suffix.lower() in IMAGES)
        if session:
            own_figures = sorted(p for p in session['directory'].rglob('*')
                                 if p.suffix.lower() in IMAGES and p.is_file() and local(self.work, p)
                                 and 'report' not in p.relative_to(session['directory']).parts)
            figures += self.gallery(own_figures)
        if figures:
            out.append('<section><h2>Figures</h2>' + figures + '</section>')
        if session:
            from hicrun import figures
            drawn = session['directory'] / 'report' / 'figures'
            out.append(blocks.figures_html(figures.read_entries(drawn), lambda name: self.asset(drawn / name)))
        if session:
            events = []
            for kind, value in trajectory(session, answer_text):
                if kind == 'command':
                    events.append(f'<li><pre><code>{escape(value)}</code></pre></li>')
                else:
                    events.append('<li>' + self.prose(session['directory'] / 'transcript.jsonl', value, paths=True) + '</li>')
            if events:
                out.append(f'<section><details><summary>How the agent got there ({len(events)} steps)</summary>'
                           '<div class="panel"><ol class="trajectory">' + ''.join(events) + '</ol></div></details></section>')
        if calls:
            out.append(f'<section><details><summary>Call timeline ({len(calls)})</summary><div class="panel">'
                       + self.timeline(calls) + '</div></details></section>')
        out.append(self._script_links(sorted(script_files(self.work, session))))
        source = session['id'] if session else str(self.work)
        if self.export_instructions and not going:
            out.append('<section id="export"><h2>Export run</h2><div class="panel">'
                   '<p>Run this command where HiCAgent recorded the analysis. The bundle includes results and a '
                   'recipe replay with digest checks.</p><pre><code>'
                   f'{escape(shlex.join(["hic", "export", source, "./run-bundle", "--zip"]))}</code></pre>'
                   + (f'<p><a href="export-{quote(session["id"])}.zip">Download the bundle as a zip</a> '
                      '(built when you ask; a long run takes a while).</p>' if self.submit and session else '')
                   + '</div></section>')
        self.refresh = 5 if session and session.get('status') in ('queued', 'running') else 0
        self.page(filename, title, ''.join(out))
        self.refresh = 0

    def report(self, session, calls, audience='internal'):
        """The report of a finished session as one standalone page (hicrun.report): the question, the answer, what the
        answer rests on, the pictures, and how to reproduce it. `public` leaves out what only the lab needs (the agent's
        steps, cost, paths). The page is made from the run's records; no part of it is written by a model."""
        public = audience == 'public'
        title = _session_title(session)
        spec = session.get('spec') or {}
        assets = spec.get('assets') or {}
        info = ' · '.join(filter(None, [
            ', '.join(str(x) for x in (spec.get('data') or session.get('data') or []) if not str(x).startswith('/')),
            _date(session.get('started')), '' if public else str((spec.get('profile') or {}).get('name') or ''),
            f'assets {assets.get("ref")} {str(assets.get("sha") or "")[:7]}'.strip() if assets else '']))
        out = [f'<h1>{escape(title)}</h1>', f'<p class="meta">{escape(info)}</p>']
        answer = self.answer_html(session)
        if answer:
            out.append('<section><h2>Answer</h2><article class="panel">' + answer + '</article></section>')
        out.append(blocks.section(session, calls, None, link=False))
        roots = [call['path'].parent for call in calls if call.get('path')]
        images = [p for call in calls for p in self.artifacts(call) if p.suffix.lower() in IMAGES
                  and (not public or any(p.is_relative_to(root) for root in roots))]
        if images:
            out.append('<section><h2>Figures</h2>' + self.gallery(images[:24])
                       + (f'<p class="meta">{len(images) - 24} more in the run folder.</p>' if len(images) > 24 else '')
                       + '</section>')
        from hicrun import figures
        entries = figures.render_session(self.history, calls, self.work, self.target / 'figures')
        out.append(blocks.figures_html(entries, lambda name: f'figures/{quote(name)}'))
        reproduce = [f'<p>Question, data, assets version and every parameter are recorded with the run; '
                     f'<code>{escape(shlex.join(["hic", "export", session["id"], "./run-bundle", "--zip"]))}</code> '
                     'bundles the results with a checked replay.</p>']
        if assets:
            reproduce.append(f'<p class="meta">Assets {escape(str(assets.get("ref")))} '
                             f'{escape(str(assets.get("sha") or ""))}</p>')
        out.append('<section><details><summary>Reproduce</summary><div class="panel">' + ''.join(reproduce)
                   + '</div></details></section>')
        self.bare = True
        self.page('report.html', title, ''.join(out))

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

    def call(self, call, parent, conclusion=''):
        title = call['name']
        path = call['path']
        subtitle = f'{call["kind"].capitalize()} · {_call_time(call)}'
        if call['label']:
            subtitle += f' · {call["label"]}'
        out = [f'<p class="crumb"><a href="{parent}">← Run timeline</a></p>',
               f'<div class="heading"><h1>{escape(title)}</h1>{status(call["status"])}</div>',
               f'<p class="meta">{escape(subtitle)}</p>']
        intro, sections = _sections(read_text(path))
        lead = {heading: block for heading, block in sections if heading in {'Problems', 'Result'}}
        rendered = local(self.work, path.with_name('RESULT.html')) if path else None
        if rendered and rendered.is_file() and read_text(rendered).strip():
            # the run wrote its result as HTML too: that page is used as it is, the Markdown is not rendered again
            out.append('<article class="panel">' + self.html_body(rendered) + '</article>')
            lead = {}
            sections = []
            intro = ''
        if problems := lead.get('Problems'):
            findings, guidance = _problem_guidance(problems.partition('\n')[2])
            out.append('<article class="panel"><h2>Problems</h2>' + self.prose(path, findings, paths=True))
            if guidance:
                out.append('<details><summary>How to handle these problems</summary>'
                           + self.prose(path, guidance, paths=True) + '</details>')
            out.append('</article>')
        if result := lead.get('Result'):
            body = self.prose(path, result.partition('\n')[2], prepare_table=_result_table)
            summary = '<p class="conclusion">' + markdown.inline(conclusion, lambda *_: None) + '</p>' if conclusion else ''
            out.append('<article class="panel"><h2>Result</h2>' + summary + body + '</article>')
        if not path and call['result']:
            out.append(f'<p class="panel">{escape(call["result"])}</p>')
        paths = sorted(set(self.artifacts(call)))
        figures = self.gallery(path for path in paths if path.suffix.lower() in IMAGES)
        pdfs = [f'<li><a href="{self.asset(p)}" download>{escape(p.name)}</a></li>'
                for p in paths if p.suffix.lower() == '.pdf']
        if figures or pdfs:
            out.append('<section><h2>Figures</h2>' + figures + ('<ul>' + ''.join(pdfs) + '</ul>' if pdfs else '')
                       + '</section>')
        if path:
            remaining = '\n\n'.join(part for part in [intro, *(block for heading, block in sections if heading not in lead)]
                                    if part)
            if remaining:
                out.append('<article class="panel">' + self.prose(path, remaining) + '</article>')
            report = local(self.work, path.with_name('REPORT.md'))
            published = {heading for heading, _ in sections}
            if report and report.is_file():
                _, report_sections = _sections(read_text(report))
                extra = '\n\n'.join(block for heading, block in report_sections if heading not in published)
                out.append('<details class="panel"><summary>Full report</summary>'
                           f'<p><a href="{self.asset(report)}">Open REPORT.md</a></p>'
                           + self.prose(report, extra) + '</details>')
            card = local(self.work, path.with_name('CARD.md'))
            if card and card.is_file():
                card_intro, card_sections = _sections(read_text(card))
                extra = '\n\n'.join([card_intro, *(block for heading, block in card_sections
                                                     if heading not in published)])
                out.append('<details class="panel"><summary>Call card</summary>'
                           f'<p><a href="{self.asset(card)}">Open CARD.md</a></p>'
                           + self.prose(card, extra) + '</details>')
        tables = [path for path in paths if path.suffix.lower() in TABLES]
        if tables:
            out.append(f'<details class="panel"><summary>Tables ({len(tables)})</summary>')
            for table in tables:
                with table.open(encoding='utf-8', errors='replace', newline='') as handle:
                    rows = list(islice(csv.reader(handle, delimiter='\t' if table.suffix.lower() == '.tsv' else ','), 7))
                out.append(f'<details><summary>{escape(table.name)}</summary>'
                           f'<p><a download="{escape(table.name)}" href="{self.asset(table)}">Download</a></p>'
                           + (markdown.table(rows[0], rows[1:]) if rows else '<p class="meta">Empty table</p>')
                           + '</details>')
            out.append('</details>')
        self.page(f'call-{call["number"]}.html', title, ''.join(out))

    def catalog(self, groups):
        out = ['<h1>Catalog</h1>', '<p>Browse the analyses by area.</p>']
        if not groups:
            out.append('<p class="meta">No assets found. Set <code>HICRUN_ASSETS</code> to an asset checkout.</p>')
        written = set()
        for _, heading, entries in groups:
            out.append(f'<section class="panel"><h2>{escape(heading)}</h2><ul>')
            for name, kind, title in entries:
                href = asset_page(name)
                out.append(f'<li><a href="{href}">{escape(title or name)}</a> '
                           f'<span class="meta">· {escape(KIND_LABELS.get(kind, kind))} · <code>{escape(name)}</code></span></li>')
                if name not in written:
                    written.add(name)
                    brief = escape(describe(name))
                    detail = describe(name, detail=True)
                    self.page(href, title or name,
                              '<p class="crumb"><a href="catalog.html">← Catalog</a></p>'
                              f'<h1>{escape(title or name)}</h1><p class="meta"><code>{escape(name)}</code></p>'
                              f'<pre class="definition">{brief}</pre>' + _definition_folds(detail))
            out.append('</ul></section>')
        self.page('catalog.html', 'Catalog', ''.join(out), 'catalog.html')

    def datasets(self, records=None):
        out = ['<h1>Datasets</h1>']
        records = data.datasets() if records is None else records
        for name, path in sorted(records.items()):
            dataset = data.Dataset(name, path)
            rows = dataset.table()
            fields = ('sample', 'condition', 'replicate', 'resolutions', 'unit', 'features')
            headings = ['Resolutions (bp)' if key == 'resolutions' else key.capitalize() for key in fields]
            table = markdown.table(headings, ([row.get(key, '') for key in fields] for row in rows),
                                   render_cell=lambda i, cell: _resolution_list(cell) if fields[i] == 'resolutions'
                                   else escape(cell))
            info = ' · '.join(filter(None, [str(dataset.assembly or ''), f'{len(rows)} samples']))
            out.append(f'<article class="panel"><h2>{escape(name)}</h2><p class="meta">{escape(info)}</p>{table}</article>')
        if not records:
            out.append('<p class="meta">No datasets are registered.</p>')
        self.page('datasets.html', 'Datasets', ''.join(out), 'datasets.html')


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
        out.append(f'<details class="panel"{opened}><summary>{escape(head)}</summary>'
                   f'<pre class="definition">{escape(body)}</pre></details>')
    return ''.join(out)


def asset_page(name):
    return 'asset-' + quote(name, safe='') + '.html'


def build(history, target, sessions=None, calls=None, datasets=None, *, transform=None, export_instructions=True,
          catalog_groups=None, settings_token=None, submit=False):
    """Render a complete history or an exported subset into an existing empty directory. With `settings_token` (the
    live server's), the Settings pages too (ui.settings_page), whose forms carry the token."""
    script_root = sessions[0]['directory'] if calls is not None and sessions and len(sessions) == 1 else None
    pages = Pages(history, Path(target), transform, export_instructions, script_root, settings_token, submit)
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
        filename = _session_page(session)
        items = session['items']
        pages.session(filename, session, items)
        parents.update({call['number']: quote(filename) for call in items})
        if session.get('agent') == 'hic demo' and len(items) == 1:
            conclusions[items[0]['number']] = answer_summary(history.answer(session))
    for index, group in groups:
        filename = f'outside-{index}.html'
        pages.session(filename, None, group)
        parents.update({call['number']: filename for call in group})
    for call in history.calls if calls is None else calls:
        number = call['number']
        pages.call(call, parents.get(number, 'index.html'), conclusions.get(number, ''))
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
            def do_GET(self):
                nonlocal current, signature
                if not authorised(self):
                    return
                if app and _local_ok(self) and app.get(self):
                    return
                with rebuild:
                    records = [work / name for name in ('RUNLOG.md', 'ledger.jsonl', '.problems.json')]
                    for name in ('session.json', 'transcript.jsonl', 'answer.md'):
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
                        build(History(work, artifact_root), updated, settings_token=token, submit=serving)
                        current = updated
                        signature = new_signature
                    shown = current
                self.directory = str(shown)
                super().do_GET()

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
                                 "form-action 'self'; frame-ancestors 'none'")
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
                from hicrun.serve import mcp_http
                mcp_http.PORT['value'] = port
            print(f'HiCAgent {"server" if serving else "history"} at http://{bind}:{port}/ (settings: /settings.html'
                  + (', submit: /submit, MCP: /mcp' if serving else '') + ')', flush=True)
            if serving:
                print(f'To register the MCP endpoint (http://{"127.0.0.1" if bind in ("0.0.0.0", "::") else bind}:{port}/mcp): '
                      f'hic serve --print-mcp-config --port {port}', flush=True)
            if not local_only:
                print(f'Listening on {bind}, not only on this machine: ' + (
                    'basic authentication is on.' if auth else 'there is no password; reach it only from a network you trust '
                    '(or leave --bind at 127.0.0.1 and use ssh -L).'), flush=True)
            if os.environ.get('SSH_CONNECTION'):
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
