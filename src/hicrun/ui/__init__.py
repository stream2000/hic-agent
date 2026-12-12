"""Browse HiCAgent work folders as a local site or a static snapshot."""
import csv
import errno
import os
import re
import secrets
import shlex
import shutil
import sys
import tempfile
from html import escape
from http.server import HTTPServer, SimpleHTTPRequestHandler, ThreadingHTTPServer
from itertools import islice
from pathlib import Path
from urllib.parse import parse_qs, quote, unquote, urlsplit

from hicrun import catalog, config, data, describe, session_folder
from hicrun.session_folder import IMAGES, SCRIPTS, TABLES
from hicrun.ui import blocks, links, live, markdown, reading, shell
from hicrun.ui.history import (History, answer_summary, image_size, local, read_text, size_attrs, trajectory,
                               when)
from hicrun.ui.shell import LONG_TITLE, Head

DOWNLOADS = TABLES | SCRIPTS | {'.pdf', '.txt', '.md', '.json', '.bed', '.bedpe', '.parquet', '.xlsx', '.npz'}
PUBLIC_MAX_ASSET_KB = 512


def status(text):
    """A status as plain words, coloured only where it asks for attention: a problem amber, a failure red, a run going
    on with a small dot; `ok` and `done` grey."""
    text = str(text)
    return f'<span class="st {_state_css(text)}">{escape(text)}</span>'


def _state_css(text):
    return ('ok' if text in {'ok', 'done'} else 'fail' if text in {'failed', 'stopped', 'cancelled'}
            else 'run' if text in {'running', 'queued', 'paused'} else 'warn')


def pill(text):
    """A session's or call's state as the small label after its title: grey when it ended well, coloured only for a
    problem, a failure or a run going on."""
    text = str(text)
    return f'<span class="pill {_state_css(text)}">{escape("done" if text == "ok" else text)}</span>'


def dot(call):
    """A call's state as a dot: grey when ok, amber with a problem, red when it failed, the accent while it runs."""
    state = str(call.get('status'))
    css = ('fail' if state == 'failed' else 'run' if state in ('running', 'queued')
           else 'warn' if call.get('problems') else 'ok')
    return f'<span class="dot {css}"></span>'


def card(title, body, lead='', *, css='', anchor=''):
    """A section of a page: a white card with its heading, an optional line under it, its contents."""
    return (f'<section class="card{" " + css if css else ""}"' + (f' id="{anchor}"' if anchor else '') + '>'
            + (f'<h2>{escape(title)}</h2>' if title else '') + (f'<p class="meta lead">{lead}</p>' if lead else '')
            + body + '</section>')


# A number in the answer's opening paragraph is marked when it reads as a value: it has a sign, a decimal part, an
# exponent or a percent sign, and it is not one end of a range (0.1–1 Mb). Integers (a call's number, 2 vs 2) are left
# plain, and nothing in code, links, tables or headings is touched. One rule, on the text as written; no markup from a
# model (ui.reading applies it to each answer's opening paragraph only, the conclusion).
NUMBER = re.compile(r'(?<![\w.,/\u2013\u2212+-])([\u2212+-]?)(\d[\d,]*(?:\.\d+)?(?:[eE][+-]?\d+)?)(%?)'
                    r'(?![\w\u2013]|[.,]\d|-\d)')
UNTOUCHED = {'code', 'pre', 'a', 'table', 'h1', 'h2', 'h3', 'h4', 'h5', 'h6', 'kbd', 'mark', 'script', 'style', 'svg'}


def _mark(match):
    sign, digits, percent = match.groups()
    if sign or '.' in digits or percent or 'e' in digits.lower():
        return f'<mark class="n">{match[0]}</mark>'
    return match[0]


def highlight(html):
    """`html` with the values in its text marked (NUMBER)."""
    out, inside = [], 0
    for part in re.split(r'(<[^>]*>)', html):
        if part.startswith('<'):
            tag = re.match(r'<(/?)([A-Za-z][A-Za-z0-9]*)', part)
            if tag and tag[2].lower() in UNTOUCHED and not part.endswith('/>'):
                inside = max(inside + (-1 if tag[1] else 1), 0)
            out.append(part)
        else:
            out.append(part if inside else NUMBER.sub(_mark, part))
    return ''.join(out)


VOID = {'area', 'br', 'col', 'hr', 'img', 'input', 'link', 'meta', 'source', 'wbr'}


def _blocks(html):
    """The top-level elements of `html` in order (text between them goes with the next one)."""
    out, depth, start = [], 0, 0
    for tag in re.finditer(r'<(/?)([A-Za-z][A-Za-z0-9]*)\b[^>]*?(/?)>', html):
        if tag[2].lower() in VOID or tag[3]:
            if depth == 0:
                out.append(html[start:tag.end()])
                start = tag.end()
            continue
        depth += -1 if tag[1] else 1
        if depth == 0:
            out.append(html[start:tag.end()])
            start = tag.end()
    if html[start:].strip():
        out.append(html[start:])
    return out


def _call_time(call):
    """A call's date and local time; the run log's UTC clock when its date is not known."""
    return session_folder.date(call['when']) if call.get('when') else f'{call["time"]} UTC'


def _call_duration(call):
    start, end = when(call.get('started')), call.get('when')
    return session_folder.duration({'started': start.isoformat(), 'ended': end.isoformat()}) if start and end else ''


def _session_title(session):
    return str(session.get('question') or 'Session ' + session['id'])


# an absolute path of two parts or more in text, or one under ~ (not a URL's path, not a closing tag): the public
# report keeps its name
PATH = re.compile(r'(?<![\w:/<.~-])~?/[\w.-]+(?:/[\w.@+-]+)+')
TILDE_USER_PATH = re.compile(r'(?<![\w:/<.~-])~[A-Za-z_][\w.-]*/[^\s\x22\x27<>\x60),;\]]*')
SSH_TARGET = re.compile(r'(?i)(\bssh(?:\s+-[^\s]+(?:\s+[^\s]+)?)*\s+)[\w.-]+@[\w.-]+')
PRIVATE_USER_HOST = re.compile(
    r'\b[\w.-]+@(?:(?:10\.\d+\.\d+\.\d+|192\.168\.\d+\.\d+|172\.(?:1[6-9]|2\d|3[01])\.\d+\.\d+)'
    r'|[\w.-]+\.(?:local|internal|lan|cluster|hpc))\b'
)
_RAW_BLOCK = re.compile(r'(?is)(<style\b[^>]*>.*?</style\s*>|<script\b[^>]*>.*?</script\s*>)')
_HTML_PART = re.compile(r'(<[^>]+>)')
_TEXT_ATTR = re.compile(r'\b(title|alt|data-copy)="([^"]*)"')
_URL_ATTR = re.compile(r'\b(href|src)="([^"]*)"')


def unpathed(text):
    """`text` with every absolute path cut to its last part (…/inter_30.txt): what the public report shows of a path
    in the user's question, the answer and the problem lines."""
    return PATH.sub(lambda m: '…/' + m.group(0).rstrip('/').rsplit('/', 1)[-1], text)


def _shorten_local_path(raw):
    """Cut a local filesystem path to `…/<name>`, or `[local path]` when the last part would expose a user or root."""
    trail = ''
    while raw and raw[-1] in '.:;!?':
        trail = raw[-1] + trail
        raw = raw[:-1]
    head, sep, layer = raw.partition('::')
    parts = [p for p in head.split('/') if p]
    if not parts:
        return '[local path]' + sep + layer + trail
    first = parts[0]
    if first in ('home', 'Users') and len(parts) <= 2:
        return '[local path]' + sep + layer + trail
    if first.startswith('~') and len(parts) <= 1:
        return '[local path]' + sep + layer + trail
    if (first in ('tmp', 'workspace') or re.fullmatch(r'work\d*', first)) and len(parts) <= 2 and '.' not in parts[-1]:
        return '[local path]' + sep + layer + trail
    if first == 'var' and len(parts) >= 2 and parts[1] == 'tmp' and len(parts) <= 3 and '.' not in parts[-1]:
        return '[local path]' + sep + layer + trail
    tail = parts[-1] + ('/' if head.endswith('/') else '')
    return '…/' + tail + sep + layer + trail


def _known_roots(work=None, extra_roots=()):
    candidates = []
    for item in (work, *extra_roots):
        if item:
            p = Path(item)
            candidates.extend([p, p.resolve()])
    for home in (os.environ.get('HOME'), Path.home()):
        if home:
            p = Path(home)
            candidates.extend([p, p.resolve()])
    for getter in (config.assets, config.references, config.images, config.data):
        try:
            p = Path(getter())
            candidates.extend([p, p.resolve()])
        except (OSError, ValueError, RuntimeError):
            pass
    try:
        for p in config.registry_roots():
            candidates.extend([Path(p), Path(p).resolve()])
    except (OSError, ValueError, RuntimeError):
        pass
    roots = []
    for p in candidates:
        text = str(p).rstrip('/')
        if text.startswith('/') and text.count('/') >= 2:
            roots.append(text)
    return sorted(set(roots), key=len, reverse=True)


def public_transform(work=None, extra_roots=()):
    """Reusable plain-text sanitizer for `--public` static exports: redacts credentials, known local roots
    (`work`, `$HOME`, config/registry/session roots), `/home/*`, `/Users/*`, `/tmp/*`, `~user/*`,
    other absolute filesystem paths, SSH targets, and machine-specific hostnames."""
    from hicrun import export

    roots = _known_roots(work, extra_roots)
    root_set = set(roots)
    root_re = (re.compile(r'(?<![\w:/])(?:' + '|'.join(re.escape(r) for r in roots)
                          + r')(?:/[^\s\x22\x27<>\x60),;\]]*)?')
               if roots else None)

    def replace_root(match):
        raw = match.group(0)
        stripped = raw.rstrip('.:;!?').rstrip('/')
        if stripped in root_set:
            trail = raw[len(stripped):].lstrip('/')
            return '[local path]' + trail
        return _shorten_local_path(raw)

    user = os.environ.get('USER') or os.environ.get('LOGNAME') or ''
    nodename = os.uname().nodename if hasattr(os, 'uname') else ''
    short_host = nodename.split('.')[0] if nodename else ''
    uh_parts = []
    if nodename and nodename != 'localhost':
        uh_parts.append(r'\b[\w.-]+@' + re.escape(nodename) + r'\b')
    if user and short_host and short_host != 'localhost':
        uh_parts.append(r'\b' + re.escape(user) + r'@' + re.escape(short_host) + r'\b')
    user_host_re = re.compile('|'.join(uh_parts)) if uh_parts else None
    host_re = (re.compile(r'(?<![\w.-])' + re.escape(nodename) + r'(?![\w.-])')
               if nodename and nodename != 'localhost'
               and ('.' in nodename or '-' in nodename or any(c.isdigit() for c in nodename))
               else None)

    def scrub(text):
        if not text:
            return text
        text = export.CREDENTIAL.sub('[redacted]', text)
        if root_re is not None:
            text = root_re.sub(replace_root, text)
        text = export.REDACT.sub(lambda m: _shorten_local_path(m.group(0)), text)
        text = TILDE_USER_PATH.sub(lambda m: _shorten_local_path(m.group(0)), text)
        text = PATH.sub(lambda m: _shorten_local_path(m.group(0)), text)
        text = SSH_TARGET.sub(r'\1[host]', text)
        text = PRIVATE_USER_HOST.sub('[redacted]', text)
        if user_host_re is not None:
            text = user_host_re.sub('[redacted]', text)
        if host_re is not None:
            text = host_re.sub('[host]', text)
        return text

    return scrub


def _transform_html(html, fn):
    """Apply plain-text sanitizer `fn` to HTML text nodes and human-text attributes (`title`, `alt`, `data-copy`),
    leaving `<style>`, `<script>` (CSP hash) and site-internal `href`/`src` paths intact."""
    from html import unescape
    from hicrun import export

    def clean_attr(match):
        return f'{match[1]}="{escape(fn(unescape(match[2])), quote=True)}"'

    def clean_url(match):
        val = unescape(match[2])
        cleaned = export.CREDENTIAL.sub('[redacted]', val)
        return match[0] if cleaned == val else f'{match[1]}="{escape(cleaned, quote=True)}"'

    def clean_chunk(chunk):
        out = []
        for part in _HTML_PART.split(chunk):
            if not part:
                continue
            if part.startswith('<'):
                if not part.startswith(('</', '<!')):
                    part = _TEXT_ATTR.sub(clean_attr, part)
                    part = _URL_ATTR.sub(clean_url, part)
                out.append(part)
            else:
                out.append(escape(fn(unescape(part)), quote=False))
        return ''.join(out)

    parts = _RAW_BLOCK.split(html)
    return ''.join(part if i % 2 else clean_chunk(part) for i, part in enumerate(parts))


def _size_text(nbytes):
    if nbytes >= 1024 * 1024:
        return f'{nbytes / (1024 * 1024):.1f} MB'
    if nbytes >= 1024:
        return f'{nbytes / 1024:.0f} KB'
    return f'{nbytes} B'


_session_page = links.session_page
_call_page = links.call_page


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


def _link_or_copy(source, target):
    """A hard link (the same file, no space), or a copy where the two are on different disks; a file already there
    (put by a page that showed it) is left as it is."""
    if os.path.lexists(target):
        return target
    try:
        os.link(source, target)
    except OSError:
        shutil.copy2(source, target)


def _counts(calls):
    """(calls, calls with something to keep in mind, failed calls nothing ran again): a failure a later call of the
    same analysis repaired and a caveat of the design (said once on the page) are not counted (ui.blocks.counts)."""
    return blocks.counts(calls)[:3]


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


def _wide(path):
    """Whether a PNG is wider than 1.6 times its height (a region over its tracks, several loci side by side): read
    from its header."""
    size = image_size(path)
    return bool(size) and size[1] > 0 and size[0] > 1.6 * size[1]


class Pages:
    """The pages of a work folder's history, each drawn in the shell (ui.shell): what is on a page is decided here,
    how a page is framed there. `live` is the server's (hic ui, hic serve): the Files view, the host, the folder on
    the server; a static copy (hic ui --build, hic export, the report) has the same pages without them.

    The server renders the one page asked for (`wanted`: its address, ui.links), into `rendered`; a copy writes
    every page into `target`. A file a page shows or links is at its path in the work folder (/sessions/<id>/
    figures/x.png): the server sends it from there, a copy puts it at the same path beside its pages."""

    def __init__(self, history, target, transform=None, export_instructions=True, script_root=None, settings_token=None,
                 submit=False, live=False, wanted=None, *, include_catalog=None, public=False, max_asset_kb=None,
                 extra_roots=()):
        if max_asset_kb is not None and max_asset_kb < 0:
            raise ValueError('--max-asset-kb must be 0 or greater')
        self.wanted = wanted
        self.rendered = None
        self.settings_token = settings_token      # the live server's: the Settings pages and their forms
        self.history = history
        self.work = history.work
        self.target = target
        self.files = {}
        self.figures = {}         # a session's pictures and a call's files, read once for all their tabs
        self.public = bool(public)
        self.has_transform = self.public or transform is not None
        if self.public:
            roots = [getattr(history, 'artifact_root', None), *extra_roots]
            scrub = public_transform(self.work, extra_roots=roots)
            self.transform = (lambda value, a=scrub, b=transform: b(a(value))) if transform else scrub
        else:
            self.transform = transform or (lambda value: value)
        self.export_instructions = False if self.public else export_instructions
        self.include_catalog = ((True if self.public else export_instructions)
                                if include_catalog is None else bool(include_catalog))
        self.script_root = script_root
        self.submit = submit      # hic serve: the Submit page, Cancel, Run again, the zip
        self.live = live or submit
        self.where = not self.public and transform is None   # a copy for elsewhere does not name this machine's folders
        effective_kb = PUBLIC_MAX_ASSET_KB if (self.public and max_asset_kb is None) else max_asset_kb
        self.max_asset_bytes = effective_kb * 1024 if (effective_kb is not None and effective_kb > 0) else None
        self.included_sessions = None
        self.refresh = 0          # seconds after which the page reloads itself (a session that is still going)
        self.titles = {}          # session id -> the title the agent gave its answer (ui.reading), if any
        self.in_place = None      # a folder whose files the pages link where they are (report: the session's folder)

    # ---- the frame ---------------------------------------------------------------------------------------------

    def html(self, head, body, bare=False):
        items = ['sessions', 'datasets'] + (['submit'] if self.submit else []) + (
            ['analyses'] if self.include_catalog else []) + (['settings'] if self.settings_token else [])
        rendered = shell.render(head, body, items=items, host=os.uname().nodename if self.live else '',
                                bare=bare, refresh=self.refresh)
        return _transform_html(rendered, self.transform) if self.has_transform else rendered

    def wants(self, address, *, under=False):
        """Whether the page at `address` (with `under`: or one below it) is to be rendered."""
        return self.wanted is None or self.wanted == address or under and self.wanted.startswith(address + '/')

    def page(self, name, head, body, bare=False):
        """The page at address `name` (ui.links): the server keeps the one it was asked for; a copy writes each as
        <name>/index.html with its links made relative (it opens from the disk). A name ending in .html (the report)
        is written as that file."""
        if self.wanted is not None:
            if name == self.wanted:
                self.rendered = self.html(head, body, bare)
            return
        html = self.html(head, body, bare)
        if name.endswith('.html'):
            (self.target / name).write_text(html, encoding='utf-8')
            return
        path = self.target / links.file_of(name)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(html if self.live else links.relative(html, name), encoding='utf-8')

    def session_figures(self, session):
        """session_folder.figures of a session, read once for all its pages."""
        key = ('session', session['id'])
        if key not in self.figures:
            self.figures[key] = session_folder.figures(session['directory'])
        return self.figures[key]

    def session_file_count(self, session):
        key = ('files', session['id'])
        if key not in self.figures:
            self.figures[key] = len(session_folder.files(session['directory']))
        return self.figures[key]

    def origins(self, session):
        """session_folder.origins of a session, read once for all its pages."""
        key = ('origins', session['id'])
        if key not in self.figures:
            self.figures[key] = session_folder.origins(self.work, session)
        return self.figures[key]

    def file_link(self, label, path=None, session=None, call=None, css=''):
        """A link to a file in the Files view (live pages), else the label alone."""
        if not self.live or path is None:
            return label
        what = f'session={quote(session["id"])}' if session else f'call={call}'
        return f'<a{css} href="/files?{what}&amp;path={quote(str(path))}">{label}</a>'

    # ---- pieces ------------------------------------------------------------------------------------------------

    def _file_size(self, path):
        try:
            return Path(path).stat().st_size
        except OSError:
            return 0

    def _too_large(self, path):
        """True when `path` is a non-figure asset larger than `max_asset_bytes` (skipped in static copy)."""
        path = Path(path)
        if self.max_asset_bytes is None or path.suffix.lower() in IMAGES:
            return False
        return self._file_size(path) > self.max_asset_bytes

    def asset(self, path, name=None):
        """The address of a file a page shows or links: its path in the work folder (/sessions/<id>/figures/x.png).
        A copy puts the file there beside its pages (a hard link without a transform). The report in its session's
        folder (`in_place`) links a file of that folder where it is. `name` is kept for the download's name."""
        path = Path(path)
        if self.in_place and path.resolve().is_relative_to(Path(self.in_place).resolve()):
            self.files[path] = quote(os.path.relpath(path.resolve(), self.target.resolve()))
            return self.files[path]
        if path in self.files:
            return self.files[path]
        found = path.resolve()
        work = self.work.resolve()
        rel = found.relative_to(work).as_posix() if found.is_relative_to(work) else 'files/' + path.name
        if self.target is not None and self.wanted is None:      # a copy: the file beside its pages
            destination = self.target / rel
            destination.parent.mkdir(parents=True, exist_ok=True)
            if not destination.exists():
                if self.where:
                    _link_or_copy(found, destination)
                elif path.suffix.lower() in TABLES | SCRIPTS | {'.md', '.txt', '.json', '.bed', '.bedpe'}:
                    destination.write_text(self.transform(read_text(found)), encoding='utf-8')
                else:
                    shutil.copyfile(found, destination)
        self.files[path] = '/' + quote(rel)
        return self.files[path]

    def path_of(self, src):
        """The file behind an address these pages use for it (its path in the work folder, or the Files view's)."""
        src = unquote(src)
        for path, link in self.files.items():
            if unquote(link) == src:
                return path
        if match := re.match(r'/?files?\?session=([^&]+)&(?:amp;)?path=(.+)$', src):
            session = next((s for s in self.history.sessions if s['id'] == match[1]), None)
            return session['directory'] / match[2] if session else None
        if src.startswith('/') and '?' not in src:
            found = local(self.work, src.lstrip('/'))
            return found if found and found.is_file() else None
        return None

    def files_used(self, html):
        """The files whose addresses `html` uses (an image shown, a file linked)."""
        found = [self.path_of(src) for src in re.findall(r'(?:src|href)="([^"#]+)"', html)]
        return [p for p in found if p]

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
                # an answer names work folder paths (queries/<name>/RESULT.md) as the agent saw them, and files of
                # the project folder that holds ./hic (a figure the agent drew there) as it saw them from there
                project = self.work.parent if self.work.name == 'hic' else None
                path_in_work = (local(self.work, self.work / raw) if not raw.is_absolute() else None) \
                    or local(self.work, path.parent / raw.name) \
                    or (local(project, project / raw) if project else None)
            if path_in_work and path_in_work.is_file():
                suffix = path_in_work.suffix.lower()
                if self.live and session and path_in_work.is_relative_to(session['directory']):
                    name = quote(path_in_work.relative_to(session['directory']).as_posix())
                    return f'/{"file" if image else "files"}?session={quote(session["id"])}&path={name}'
                if suffix in SCRIPTS and self.script_root and not path_in_work.is_relative_to(self.script_root):
                    return None
                if suffix in IMAGES or not image and suffix in DOWNLOADS:
                    if not image and self._too_large(path_in_work):
                        return None
                    return self.asset(path_in_work)
            return None

        def autolink(path_text):
            if Path(path_text).suffix.lower() in DOWNLOADS | IMAGES and not path_text.startswith('//'):
                return resolve(quote(path_text), False)
            return None

        text = read_text(path) if text is None else text
        return '<div class="prose">' + markdown.render(
            text, resolve, autolink=autolink if paths else None, prepare_table=prepare_table) + '</div>'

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
        if self.public:
            text = re.sub(r'(?s)<!--.*?-->', '', text)
        body = re.search(r'(?is)<body[^>]*>(.*)</body>', text)
        return '<div class="prose">' + (body[1] if body else text) + '</div>'

    # ---- Sessions ----------------------------------------------------------------------------------------------

    def home(self, sessions, groups):
        rows = []
        order = sorted(sessions, key=lambda s: s.get('status') not in ('queued', 'running', 'paused', 'asking'))    # running first
        for session in order:
            calls = session['items']
            total, problems, failed = _counts(calls)
            state = str(session.get('status') or 'unknown')
            tags = {'queued': 'running', 'running': 'running', 'paused': 'running', 'asking': 'running', 'failed': 'failed', 'stopped': 'failed'}.get(state, 'done')
            tags += ' problems' if problems or failed else ''
            facts = session_folder.about(session, public=self.public)
            latest, turn = self.history.latest_answer(session)
            summary = answer_summary(latest)
            if summary and turn > 1:
                summary = f'Follow-up {turn - 1}: {summary}'
            flagged = ' · '.join(filter(None, [f'<span class="warn">{problems} with a problem</span>' if problems else '',
                                               f'<span class="fail">{failed} failed</span>' if failed else '']))
            rows.append(f'<tr data-status="{tags}"><td>{status(state)}</td>'
                        f'<td><a class="clamp q" href="{quote(_session_page(session))}">{escape(_session_title(session))}</a>'
                        + (f'<div class="meta">{markdown.inline(summary, lambda *_: None)}</div>' if summary else '')
                        + f'</td><td class="nowrap">{escape(facts.get("agent", ""))}</td>'
                        f'<td>{escape(facts.get("data", ""))}</td><td class="num">{total}</td><td>{flagged}</td>'
                        f'<td class="num">{escape(facts.get("took", ""))}'
                        f'<div class="meta nowrap">{escape(facts.get("when", ""))}</div></td></tr>')
        out = []
        if rows:
            out.append('<div class="card"><div class="filters"><select data-filter-status aria-label="Status">'
                       '<option value="">All sessions</option><option value="running">Running</option><option '
                       'value="problems">With problems</option><option value="failed">Failed</option><option '
                       'value="done">Done</option></select><input type="search" data-filter-text placeholder="Search the '
                       'questions" aria-label="Search"></div><div class="table-scroll"><table class="sessions"><thead><tr>'
                       '<th>Status</th><th>Question</th><th>Agent and model</th><th>Data</th><th class="num">Calls</th>'
                       '<th>Problems</th><th class="num">Took</th></tr></thead><tbody>' + ''.join(rows)
                       + '</tbody></table></div></div>')
        else:
            out.append('<div class="card"><p class="meta">No sessions here yet. Start your agent in this project folder '
                       'and ask it a question: each question and its answer appear here (run <code>hic ui</code> in the '
                       'project folder whose <code>./hic</code> holds them).</p></div>')
        if groups:
            out.append('<section class="card"><h2>Calls outside a session</h2><div class="table-scroll"><table><thead><tr>'
                       '<th>Ended</th><th class="num">Calls</th><th>Problems</th><th>Analyses</th></tr></thead><tbody>')
            for index, group in groups:
                moment = group[-1]['when']
                total, problems, failed = _counts(group)
                flagged = ' · '.join(filter(None, [f'<span class="warn">{problems} with a problem</span>' if problems
                                                   else '', f'<span class="fail">{failed} failed</span>' if failed else '']))
                out.append(f'<tr><td class="nowrap"><a href="/outside/{index}">'
                           f'{escape(session_folder.date(moment) if moment else group[-1]["time"] + " UTC")}</a></td>'
                           f'<td class="num">{total}</td><td>{flagged}</td><td class="mono">'
                           f'{escape(", ".join(dict.fromkeys(call["name"] for call in group)))}</td></tr>')
            out.append('</tbody></table></div></section>')
        self.refresh = 5 if self.live and any(live.is_active(s) for s in sessions) else 0    # its states change
        self.page('/', Head('Sessions', nav='sessions'), ''.join(out))
        self.refresh = 0

    # ---- a session: Overview, Figures, Calls, Files (live), Log --------------------------------------------------

    def running_now(self, session, short=False):
        """What hic is running for a session that is still going: one line per call (its heartbeat), or with `short`
        the analysis, how long it has run and its jobs (the summary card)."""
        from hicrun import calls as running
        now = [r for r in running.records(self.work) if r.get('session_id') == session['id']
               and running.state(r) == 'running']
        if not short:
            return [running.heartbeat(r)[10:] for r in now]
        return [' · '.join(filter(None, [str(r.get('name') or ''), running._span(running._elapsed(r)),
                                         f'jobs {r.get("jobs_done", 0)}/{r["jobs_total"]}' if r.get('jobs_total') else '']))
                for r in now]

    def session_aside(self, session, calls, current):
        """The session's own list on the left: its sections in the order a reader goes (the live thread while it is
        going, else the answer and what it rests on, the pictures, the files to take away, the agent's thread), then
        each call with its state (the one list of the calls a reader moves through)."""
        active = live.is_active(session)
        lead_label = (f'<span class="dot {"warn" if session.get("status") == "asking" else "run pulse"}"></span>Live'
                      if active else 'Overview')
        entries = [(lead_label, _session_page(session), None),
                   ('Figures', _session_page(session, 'figures'), len(self.session_figures(session)))]
        if self.live:
            entries.append(('Files', _session_page(session, 'files'), self.session_file_count(session)))
        entries.append(('Log', _session_page(session, 'log'), None))
        out = [f'<a href="{escape(href)}"' + (' aria-current="page"' if href == current else '') + f'>{label}'
               + (f'<small>{count}</small>' if count else '') + '</a>' for label, href, count in entries
               if count != 0 or href == current]         # a section with nothing in it is left out
        if calls:
            again = blocks.retries(calls)        # a failure run again is said quietly: its retry carries it
            out.append('<div class="lab">Calls</div>')
            out += [f'<a href="{_call_page(c["number"])}"' + (' aria-current="page"' if _call_page(c['number']) == current
                                                               else '')
                    + f' title="{escape(c["name"])}: {escape(str(c["status"]))}'
                    + (f', run again as call {again[c["number"]]}' if c['number'] in again else '') + '">'
                    + (dot({'status': 'ok'}) if c['number'] in again else dot(c)) + f'<span class="name">{c["number"]} · '
                    f'{escape(c["name"])}</span><small>{escape(_call_duration(c))}</small></a>' for c in calls]
        return ''.join(out)

    def session_head(self, session, calls, tab, *, compact=False):
        going = session.get('status') in ('queued', 'running', 'paused')
        facts = session_folder.about(session, public=self.public)
        state = 'needs action' if session.get('needs_action') else str(session.get('status') or 'unknown')
        total, problems, failed, again = blocks.counts(calls)
        summary = []
        if session.get('status') == 'queued':
            summary.append(('Waiting', 'in the queue'))
        elif session.get('status') == 'paused':
            summary.append(('Paused', 'until ' + escape(', '.join(self.running_now(session, short=True)) or 'its calls end')))
        elif going:
            now = self.running_now(session, short=True)
            summary.append(('Running', escape('; '.join(now)) if now else 'the agent is reading or writing'))
        summary += [('Took', escape(facts['took']))] if facts.get('took') else [('Started', escape(facts['when']))] \
            if facts.get('when') else []
        summary += [('Agent', escape(facts['agent']))] if 'agent' in facts else []
        summary += [('Data', escape(facts['data']))] if 'data' in facts else []
        problems = len(blocks.keep_in_mind(calls))       # once each, as the overview's To keep in mind lists them
        summary += [('Calls', f'{total}' + (f' <span class="meta">({again} run again)</span>' if again else '')),
                    ('Problems', f'<a class="warn" href="{_session_page(session)}#keep">{problems}</a>' if problems
                     else '0')]
        summary += [('Failed', f'<span class="fail">{failed}</span>')] if failed else []
        summary += [('Cost', escape(facts['cost']))] if 'cost' in facts and not self.public else []
        attrs = [f'started {escape(facts["when"])}'] if facts.get('when') and facts.get('took') else []
        attrs += ['headless run (to the end, no questions)'] if session.get('run') == 'headless' else []
        attrs += [f'profile {escape(facts["profile"])}'] if 'profile' in facts and not self.public else []
        attrs += [f'{escape(facts["cores"])} cores'] if 'cores' in facts and not self.public else []
        spec = session.get('spec') or {}
        if spec.get('submitted_by') and not self.public:
            attrs.append('submitted by ' + escape(str(spec['submitted_by'])))
        if spec.get('assets'):
            version = spec['assets']
            attrs.append(escape(f'assets {version.get("ref")} {str(version.get("sha") or "")[:7]}'.strip()))
        actions = []
        if self.submit and (going or session.get('status') == 'asking'):
            actions.append(f'<form method="post" action="/cancel"><input type="hidden" name="id" '
                           f'value="{escape(session["id"])}"><button type="submit" class="btn">Cancel</button></form>')
        if self.submit and spec.get('question'):
            actions.append(('Run again', f'/submit?again={quote(session["id"])}'))
        if self.submit and not going and session.get('agent_session') and spec.get('question') \
                and session.get('status') != 'asking':
            actions.append(('Follow-up', f'/submit?session={quote(session["id"])}'))
        if (session['directory'] / 'report' / 'report.html').is_file():
            actions.append(('Report', self.report_link(session)))
        if self.submit and not going:
            actions.append(('Download', _session_page(session) + '.zip'))
        notes = []
        if session.get('needs_action'):      # it could not start: what the person does (hicrun.setup.start)
            from hicrun.setup import start
            then = start.THEN_RUN_AGAIN if self.submit else start.THEN_ASK
            notes += [f'<p class="warn">{escape(start.said([entry], then))}</p>' for entry in session['needs_action']]
        elif session.get('error'):
            notes.append(f'<p class="fail">{escape(str(session["error"]))}</p>')
        if ambiguous := session.get('ambiguous_calls'):
            notes.append(f'<p class="warn">Calls {", ".join(map(str, ambiguous))} have ambiguous attribution in '
                         'overlapping session records.</p>')
        title = self.titles.get(session['id']) or _session_title(session)
        if compact:         # the live page: the question is the thread's first message, the facts one line
            title = title if len(title) <= 90 else title[:90].rsplit(' ', 1)[0] + ' …'
            attrs, summary = live.head_attrs(session, calls, public=self.public), ()
        return Head(title, nav='sessions', crumbs=(('Sessions', '/'), (session['id'], None)),
                    actions=tuple(actions), attrs=tuple(attrs), notes=notes, state=pill(state),
                    summary=tuple(summary), aside=self.session_aside(session, calls, tab),
                    where=str(session['directory']) if self.where else '')

    def figure_items(self, entries, src, pictures=(), locate=None, files=False):
        """(address, alt text, caption HTML, wide) of each figure: the drawn ones, then the pictures with where they
        came from. The drawn ones of one kind (four region figures) are a set: its title and what to look for once,
        above it (an item with no address), then each figure with what it shows and where it came from. `locate`
        (file name -> path) lets a wide figure (a region over its tracks, several loci) take the whole row. `files`:
        [(item, the files it shows)] instead (('set', n) for a set's heading: the n items after it are its figures),
        for ui.reading's fold of the figures the answer does not show."""
        items, kinds = [], {}
        for e in entries:
            if not e.get('error'):
                kinds.setdefault(e['name'], []).append(e)
        for name, group in kinds.items():
            if len(group) > 1:
                title = group[0]['title'].split(' (')[0]
                items.append(((None, '', f'<strong>{escape(title)}</strong> <span class="meta">{len(group)} figures'
                                         f'</span><span class="look">Look for: {escape(group[0]["look_for"])}</span>', True),
                              ('set', len(group))))
            for e in group:
                facts = ' · '.join(filter(None, [blocks.calls_text(e['calls']) if e.get('calls') else '',
                                                 f'{len(e["samples"])} sample{"s" if len(e["samples"]) != 1 else ""}',
                                                 f'{e["left_out"]} left out to keep it readable' if e.get('left_out')
                                                 else '']))
                look = f'<span class="look">Look for: {escape(e["look_for"])}</span>' if len(group) == 1 else ''
                items.append(((src(e['file']), e['title'], f'<strong>{escape(e["title"])}</strong>{look}'
                               f'<span class="meta">{"Drawn when the call ended" if e.get("source") else "Drawn after the run"}'
                               f' · {escape(facts)}</span>', bool(locate) and _wide(locate(e['file']))),
                              [p for p in (locate(e['file']) if locate else None,
                                           Path(e['source']) if e.get('source') else None) if p]))
        for path, caption in dict.fromkeys(pictures):
            items.append(((self.asset(path), path.stem.replace('_', ' '), caption, _wide(path)), [path]))
        return items if files else [item for item, _ in items]

    def figure_grid(self, items):
        """Figures in rows of two at most, large enough to read a contact map, each with its caption and source; a wide
        one (wider than 1.6 times its height) takes the whole row, and a set's heading spans the row above it."""
        out = []
        for item in items:
            src, alt, caption = item[:3]
            wide = item[3] if len(item) > 3 else False
            if src is None:
                out.append(f'<div class="fighead">{caption}</div>')
                continue
            css = ' class="wide"' if wide else ''
            size = size_attrs(self.path_of(src)) if '?' not in src else ''
            out.append(f'<figure{css}><a href="{escape(src)}"><img loading="lazy" '
                       f'src="{escape(src)}" alt="{escape(alt)}"{size}></a><figcaption>{caption}</figcaption></figure>')
        return '<div class="figgrid">' + ''.join(out) + '</div>'

    def session(self, session, calls):
        """A session's pages: its overview (its live thread while it goes), its figures, its thread (the Log). While it
        goes they pull themselves again every few seconds (ui.shell refresh); the live thread every 2."""
        active = live.is_active(session)
        going = session.get('status') in ('queued', 'running', 'paused')
        head = lambda tab, compact=False: self.session_head(session, calls, tab, compact=compact)
        if self.wants(_session_page(session)):
            self.refresh = 2 if going else 0
            overview = live.view(self, session, calls) if active else self.overview(session, calls, going)
            self.page(_session_page(session), head(_session_page(session), compact=active), overview)
        self.refresh = 4 if going else 0
        if self.wants(_session_page(session, 'figures')):
            said = reading.Reading(self, session, calls, public=self.public)
            items = [(self.asset(path), title, said.source(path) + f'<b>Figure {n}.</b> {escape(title)}'
                      + said.footnote(path), _wide(path)) for n, (title, path) in enumerate(self.session_figures(session), 1)]
            self.page(_session_page(session, 'figures'), head(_session_page(session, 'figures')),
                      card('Figures', self.figure_grid(items) if items else '<p class="meta">No figure yet.</p>',
                           'The session folder\'s figures (figures/): the calls\' as they ended, and the agent\'s.'))
        if self.wants(_session_page(session, 'log')):
            self.page(_session_page(session, 'log'), head(_session_page(session, 'log')), self.log(session, calls))
        self.refresh = 0

    def overview(self, session, calls, going):
        """The session as a person reads it (ui.reading): while it runs, what is running and the steps so far; the
        answer the agent wrote, laid out by question, each number opening its call's record in place; what no answer
        uses folded at the end."""
        out = []
        if session.get('status') == 'asking':       # its agent waits for the person's answer: the question, a reply box
            form = (f'<form method="post" action="/submit" class="form"><input type="hidden" name="session" '
                    f'value="{escape(session["id"])}"><label>Your reply<textarea name="question" required rows="3">'
                    '</textarea></label><button type="submit" class="primary">Reply</button></form>') if self.submit else ''
            out.append(card('The agent asks', f'<p>{markdown.inline(session.get("asks") or "", lambda *_: None)}</p>' + form,
                            'The same agent goes on from your reply.'))
        place = going and session.get('status') == 'queued' and _queue_place(session)
        if place:
            from hicrun.serve import jobs
            out.append(card('Queued', f'<p>{escape(jobs.waiting_text(place))}</p>',
                            'It starts when a running question ends; this page reloads itself.'))
        elif going:
            from hicrun.serve import jobs
            now = self.running_now(session)
            if session.get('status') == 'paused':
                out.append(card('Paused', f'<p>{escape(jobs.paused_text(session))}</p>'))
            out.append(card('Running now', ''.join(f'<p class="mono">{escape(line)}</p>' for line in now)
                            or '<p class="meta">No hic call is running; the agent is reading or writing.</p>',
                            'This page reloads itself while the run goes on; the answer comes when the agent has '
                            'written it.'))
            done = jobs.finished(session['id'], self.work)
            if done:            # what the calls that ended found so far, one line each
                out.append(card(f'Finished calls ({len(done)})', ''.join(f'<p class="mono">{escape(line)}</p>'
                                                                         for line in done)))
            steps = [value for kind, value in trajectory(session, '') if kind == 'command']
            if steps:
                out.append(card(f'Steps so far ({len(steps)})', f'<ol class="trajectory" start="{max(len(steps) - 9, 1)}">'
                                + ''.join(f'<li><pre><code>{escape(v)}</code></pre></li>' for v in steps[-10:]) + '</ol>'))
        joined = reading.Reading(self, session, calls, call_pages=True, public=self.public)
        reproduce = ('<p class="meta takeaway">Take it home: <code>'
                     + escape(shlex.join(['hic', 'export', session['id'], './run-bundle', '--zip']))
                     + '</code> bundles the folder as it is here, the calls\' results and a replay checked against the '
                     'recorded digests.</p>') if self.export_instructions and not going else ''
        title, body = joined.build(reproduce=reproduce)
        self.titles[session['id']] = title
        if not title and len(_session_title(session)) > LONG_TITLE and 'class="card answer"' not in body:
            out.append(card('Question', f'<p>{escape(_session_title(session))}</p>'))
        out.append(body)
        return ''.join(out)

    def group_records(self, calls):
        """Calls outside a session: their records (ui.reading), as for a session with no answer."""
        holder = {'id': '', 'question': '', 'status': 'done', 'directory': self.work / '.no-session', 'turns': []}
        return reading.Reading(self, holder, calls, call_pages=True, public=self.public).build()[1]

    def log(self, session, calls):
        """How the agent went about it, as the live page shows a session still going (ui.live): the question, the
        agent's own words, each stretch of tool work folded to one line that opens to every command and what it
        printed, a command that ran a hic call linked to it; then the log files, folded."""
        thread = live.stream_html(self, session, calls,
                                  transform=self.transform if self.has_transform else None,
                                  public=self.public)
        out = [f'<section class="thread-page"><div class="thread">{thread}</div></section>' if thread else
               card('How the agent went about it', '<p class="meta">No steps recorded (the agent\'s transcript is '
                                                   'empty or not kept).</p>')]
        if not self.public:
            logs = [name for name in session_folder.files(session['directory']) if session_folder.is_log(name)]
            if logs:
                out.append(card('', '<details><summary>Log files (' + str(len(logs)) + ')</summary><ul class="files">'
                                + ''.join(f'<li>{self.file_link(escape(name), name, session)}</li>' for name in logs)
                                + '</ul></details>'))
        return ''.join(out)

    def outside(self, filename, index, group):
        moment = group[-1]['when']
        title = 'Calls outside a session'
        head = Head(title, nav='sessions', crumbs=(('Sessions', '/'), (title, None)),
                    attrs=(escape(session_folder.date(moment) if moment else group[-1]['time'] + ' UTC'),
                           f'{len(group)} calls'))
        self.page(filename, head, self.group_records(group) + card('Calls', self.calls_table(group)))

    # ---- the report: one page, no links to the rest of the site -------------------------------------------------

    def _report_doc(self, session, calls, audience='internal'):
        public = audience == 'public'
        spec = session.get('spec') or {}
        assets = spec.get('assets') or {}
        facts = session_folder.about(session, public=public)
        total, problems, failed, again = blocks.counts(calls)
        summary = [('Took', escape(facts['took']))] if 'took' in facts else []
        summary += [('Agent', escape(facts['agent']))] if 'agent' in facts and not public else []
        summary += [('Data', escape(facts['data']))] if 'data' in facts else []
        problems = len(blocks.keep_in_mind(calls))
        summary += [('Calls', f'{total}' + (f' <span class="meta">({again} run again)</span>' if again else '')),
                    ('Problems', f'<a class="warn" href="#keep">{problems}</a>' if problems else '0')]
        summary += [('Failed', f'<span class="fail">{failed}</span>')] if failed else []
        summary += [('Cost', escape(facts['cost']))] if 'cost' in facts and not public else []
        attrs = [escape(facts['when'])] if 'when' in facts else []
        if assets:
            attrs.append(escape(f'assets {assets.get("ref")} {str(assets.get("sha") or "")[:7]}'.strip()))
        scrub = unpathed if public else (lambda text: text)
        if self.public:
            reproduce = ('<p>Question, data, assets version and every parameter are recorded with the run.'
                         + (f' Assets {escape(str(assets.get("ref")))} {escape(str(assets.get("sha") or ""))}.'
                            if assets else '') + '</p>')
        else:
            reproduce = (f'<p>Question, data, assets version and every parameter are recorded with the run; '
                         f'<code>{escape(shlex.join(["hic", "export", session["id"], "./run-bundle", "--zip"]))}</code> '
                         'bundles the results with a checked replay.'
                         + (f' Assets {escape(str(assets.get("ref")))} {escape(str(assets.get("sha") or ""))}.' if assets
                            else '') + '</p>')
        title, body = reading.Reading(self, session, calls, call_pages=False, public=public).build(reproduce=reproduce)
        out = []
        if not title and len(_session_title(session)) > LONG_TITLE and 'class="card answer"' not in body:
            out.append(card('Question', f'<p>{escape(scrub(_session_title(session)))}</p>'))
        out.append(_transform_html(body, scrub) if public and not self.has_transform else body)
        if session.get('run') == 'headless':
            attrs.append('headless run (to the end, no questions)')
        head = Head(scrub(title or _session_title(session)), attrs=tuple(attrs),
                    state=pill(str(session.get('status') or 'done')), summary=tuple(summary),
                    where='' if public or not self.where else str(session['directory']))
        return head, ''.join(out)

    def report(self, session, calls, audience='internal'):
        """The report of a session as one standalone page (hicrun.report): the answer the agent wrote, laid out by
        question and joined to the run's records (ui.reading: each number opens its call's record in place), what no
        answer uses folded at the end, and how to reproduce it. `public` leaves out what only the lab needs (the
        agent's steps, cost, paths)."""
        folder = Path(session['directory'])
        if self.target.resolve().is_relative_to(folder.resolve()):
            self.in_place = folder          # the report in the session folder links its figures where they are
        head, body = self._report_doc(session, calls, audience)
        self.page('report.html', head, body, bare=True)

    def _write_public_report(self, session, name):
        """Write a clean standalone `audience='public'` report into `<target>/<name>/report/report.html` without
        copying internal report files, scripts, or oversized tables."""
        report_dir = self.target / name / 'report'
        report_dir.mkdir(parents=True, exist_ok=True)
        prev_in_place, prev_refresh = self.in_place, self.refresh
        self.in_place, self.refresh = None, 0
        try:
            head, body = self._report_doc(session, session['items'], audience='public')
            html = self.html(head, body, bare=True)
        finally:
            self.in_place, self.refresh = prev_in_place, prev_refresh
        (report_dir / 'report.html').write_text(links.relative(html, f'/{name}/report'), encoding='utf-8')

    def report_link(self, session):
        """Where a session's report is: sessions/<id>/report/report.html, its path in the work folder (the server
        sends it from there); a copy puts the session's report/, figures/, tables/, calls/ and scripts/ beside its
        pages as in the session folder (hard links where they can be), so the report's links (../figures/...) hold.
        In `public` mode a fresh `audience='public'` report is rendered instead of copying the internal one."""
        name = 'sessions/' + re.sub(r'[^\w.-]', '_', session['id'])
        destination = self.target / name if self.target is not None and self.wanted is None else None
        if self.public:
            if destination is not None and not (destination / 'report' / 'report.html').exists():
                self._write_public_report(session, name)
            return f'/{name}/report/report.html'
        if destination is not None and not (destination / 'report').exists():
            for part in ('report', 'figures', 'tables', 'calls', 'scripts'):     # what the report links
                if (session['directory'] / part).is_dir():
                    shutil.copytree(session['directory'] / part, destination / part, copy_function=_link_or_copy,
                                    dirs_exist_ok=True)
            for path in [] if self.where else destination.rglob('*'):   # a shared snapshot: its text files too
                if path.is_file() and path.suffix.lower() in TABLES | SCRIPTS | {'.md', '.txt', '.json', '.html'}:
                    text = read_text(path)
                    path.unlink()                   # a hard link: the session's own file is left as it is
                    cleaned = _transform_html(text, self.transform) if path.suffix.lower() == '.html' else self.transform(text)
                    path.write_text(cleaned, encoding='utf-8')
        return f'/{name}/report/report.html'

    # ---- a call: Result, Tables, Figures, Files (live) ---------------------------------------------------------

    def call(self, call, parent):
        """`parent` is (label, page) of the session or the group the call belongs to."""
        tables, pictures, pdfs = self.call_files(call)
        number = call['number']
        head = lambda tab: self.call_head(call, parent, tab)
        if self.wants(_call_page(number)):
            self.page(_call_page(number), head(_call_page(number)), card('', self.call_result(call), css='result'))
        if self.wants(_call_page(number, 'tables')):
            self.call_tables(call, tables, head)
        if self.wants(_call_page(number, 'figures')):
            pdf_items = []
            for p in pdfs:
                if self._too_large(p):
                    pdf_items.append(f'<li>{escape(p.name)} <span class="meta">({_size_text(self._file_size(p))})</span></li>')
                else:
                    pdf_items.append(f'<li><a href="{self.asset(p)}" download="{escape(self.table_name(call, p))}">'
                                     f'{escape(p.name)}</a></li>')
            figures = (self.figure_grid([(self.asset(p), p.stem, escape(p.name)) for p in pictures])
                       + ('<ul>' + ''.join(pdf_items) + '</ul>' if pdf_items else ''))
            self.page(_call_page(number, 'figures'), head(_call_page(number, 'figures')),
                      figures or '<p class="meta">This call drew no figure.</p>')

    def call_tables(self, call, tables, head):
        number = call['number']
        out = []
        for table in tables:
            with table.open(encoding='utf-8', errors='replace', newline='') as handle:
                rows = list(islice(csv.reader(handle, delimiter='\t' if table.suffix.lower() == '.tsv' else ','), 11))
            stored = self.table_name(call, table)
            name = escape(stored.removeprefix(f'call-{number}-'))
            if self._too_large(table):
                lead = f'{_size_text(self._file_size(table))} (preview only) · the first {max(len(rows) - 1, 0)} rows'
            else:
                lead = (f'<a download="{escape(stored)}" href="{self.asset(table)}">Download</a>'
                        f' · the first {max(len(rows) - 1, 0)} rows')
            out.append(f'<h3 class="mono">{name}</h3><p class="meta">{lead}</p>'
                       + (markdown.table(rows[0], rows[1:]) if rows else '<p class="meta">Empty table</p>'))
        self.page(_call_page(number, 'tables'), head(_call_page(number, 'tables')),
                  card('', ''.join(out) or '<p class="meta">This call wrote no table.</p>', css='result'))

    def table_name(self, call, path):
        """The name a call's table (or PDF) is copied under, the zip's results/files/ and the Tables tab's Download:
        call-<number>-<analysis>-<sample>-<table> for a job's (jobs/<analysis>/<sample>-<key>/out/<table>),
        call-<number>-<its path in the call's folder> for the call's own. Stable and readable: a table a script of
        one's own reads keeps its call and sample in its name."""
        def clean(text):
            return re.sub(r'[^\w.+-]', '_', text)
        parts = path.parts
        for i in range(len(parts) - 2, 1, -1):      # a job folder, in the work folder or the heavy-job store
            if parts[i] == 'out' and re.fullmatch(r'.+-[0-9a-f]{16}', parts[i - 1]):
                sample = parts[i - 1].rpartition('-')[0]
                return f'call-{call["number"]}-' + '-'.join(clean(p) for p in (parts[i - 2], sample, *parts[i + 1:]))
        result = call['path']
        if result and path.is_relative_to(result.parent):
            return f'call-{call["number"]}-' + '-'.join(clean(p) for p in path.relative_to(result.parent).parts)
        return f'call-{call["number"]}-{clean(path.name)}'

    def call_files(self, call):
        """(tables, pictures, PDFs) a call wrote and its jobs made, for its Tables and Figures tabs (read once)."""
        if ('call', call['number']) not in self.figures:
            paths = sorted(set(self.artifacts(call)))
            self.figures['call', call['number']] = tuple([p for p in paths if p.suffix.lower() in kinds]
                                                         for kinds in (TABLES, IMAGES, {'.pdf'}))
        return self.figures['call', call['number']]

    def call_head(self, call, parent, tab):
        """The head of a call's pages: the analysis it ran, its state, a card of when, how long and on what, the
        command under it (to copy), and the list of the session it belongs to on the left (this call marked), so a
        reader moves between the calls."""
        number, path = call['number'], call['path']
        tables, pictures, pdfs = self.call_files(call)
        tabs = [('Result', _call_page(number), None), ('Tables', _call_page(number, 'tables'), len(tables)),
                ('Figures', _call_page(number, 'figures'), len(pictures) + len(pdfs))]
        if self.live and path:
            tabs.append(('Files', _call_page(number, 'files'), None))
        tabs = [entry for entry in tabs if entry[2] != 0 or entry[1] == tab]     # a tab with nothing in it is left out
        command = shlex.join(['hic', *map(str, call['argv'])]) if call.get('argv') else f'hic {call["kind"]} {call["name"]}'
        if self.has_transform:
            command = self.transform(command)
        summary = [('Ended', escape(_call_time(call)))]
        summary += [('Took', escape(_call_duration(call)))] if _call_duration(call) else []
        summary += [('Data', escape(str(call['record']['dataset'])))] if call['record'].get('dataset') else []
        summary += [('Kind', escape(KIND_LABELS.get(call['kind'], call['kind'])))]
        summary += [('Label', escape(call['label']))] if call['label'] else []
        owner = self.owner(call)
        ran = (f'<code>{escape(command)}</code><button type="button" class="copy" data-copy="{escape(command)}">Copy'
               '</button>')
        return Head(call['name'], nav='sessions', crumbs=(('Sessions', '/'), parent, (f'Call {number}', None)),
                    state=pill(call['status']), summary=tuple(summary), tabs=tuple(tabs), tab=tab, attrs=(ran,),
                    aside=self.session_aside(owner, owner['items'], _call_page(number)) if owner else '',
                    where=str(path.parent) if path and self.where else '')

    def owner(self, call):
        """The session a call belongs to, or None."""
        sessions = self.history.sessions
        if self.included_sessions is not None:
            sessions = [s for s in sessions if s['id'] in self.included_sessions]
        return next((s for s in sessions if any(c['number'] == call['number'] for c in s['items'])), None)

    def call_drawn(self, call):
        """The entries of the library's figures a call drew when it ended (<call folder>/figures/figures.json)."""
        from hicrun import figures
        folder = local(self.work, call['path'].parent / 'figures') if call.get('path') else None
        return [dict(e, source='call') for e in figures.read_entries(folder)] if folder else []

    def call_result(self, call):
        path = call['path']
        out = []
        owner = self.owner(call)        # the page as the call ended: a later call with the same settings writes the
        kept = owner and Path(owner['directory']) / 'calls' / f'call-{call["number"]}-RESULT.md'   # folder's again
        intro, sections = _sections(read_text(kept if kept and kept.is_file() else path))
        lead = {heading: block for heading, block in sections if heading in {'Problems', 'Result'}}
        told = {'Choices', 'More'}      # said from the record below (the choices) and by the Tables and Files tabs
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
            out.append('<h2>Result</h2>' + body)
        drawn = self.call_drawn(call)
        if drawn:            # the library's figures of the call, under its result: where a person looks first
            folder = path.parent / 'figures'
            items = self.figure_items(drawn, lambda name: self.asset(folder / name), (), lambda name: folder / name)
            if items:
                out.append('<h2>Figures</h2>' + self.figure_grid(items))
        if not path and call['result']:
            out.append(f'<p class="fail">{escape(call["result"])}</p>')
        rows = blocks.choices([call], owner)
        if rows:
            out.append('<h2>Choices</h2><p class="meta">Where another value can change the conclusion: what this call '
                       'used and who set it.</p>' + reading.choice_table(rows))
        if path:
            intro = re.sub(r'\s*Folder: \S+', '', intro).strip()          # the folder is in the head, with Copy
            remaining = '\n\n'.join(part for part in [intro, *(block for heading, block in sections if heading not in lead
                                                               and heading not in told
                                                               and not (drawn and heading == 'Figures'))]
                                    if part)
            if remaining:
                out.append('<h2>About this run</h2>' + self.prose(path, remaining))
            published = {heading for heading, _ in sections}
            for name, label in (('REPORT.md', 'Full report'), ('CARD.md', 'Call card')):
                extra_path = local(self.work, path.with_name(name))
                if extra_path and extra_path.is_file():
                    own_intro, own = _sections(read_text(extra_path))
                    extra = '\n\n'.join(([own_intro] if name == 'CARD.md' else [])
                                        + [block for heading, block in own if heading not in published])
                    open_link = (f'<p class="meta">{escape(name)} ({_size_text(self._file_size(extra_path))})</p>'
                                 if self._too_large(extra_path) else
                                 f'<p><a href="{self.asset(extra_path)}">Open {name}</a></p>')
                    out.append(f'<details><summary>{label}</summary>{open_link}'
                               + self.prose(extra_path, extra) + '</details>')
        return ''.join(out)

    # ---- Analyses and Datasets ---------------------------------------------------------------------------------

    def catalog(self, groups):
        out = []
        if not groups:
            out.append('<p class="meta">No assets found. Set <code>HICRUN_ASSETS</code> to an asset checkout.</p>')
        written = set()
        aside = ''.join(f'<a href="#area-{n}">{escape(heading)}<small>{len(entries)}</small></a>'
                        for n, (_, heading, entries) in enumerate(groups, 1))
        for n, (_, heading, entries) in enumerate(groups, 1):
            rows = []
            for name, kind, title in entries:
                href = asset_page(name)
                rows.append(f'<tr><td><a href="{href}">{escape(title or name)}</a></td><td class="mono">{escape(name)}'
                            f'</td><td class="meta nowrap">{escape(KIND_LABELS.get(kind, kind))}</td></tr>')
                if name not in written and self.wants(href):
                    written.add(name)
                    head = Head(title or name, nav='analyses', crumbs=(('Analyses', '/analyses'), (name, None)),
                                attrs=(f'<code>{escape(name)}</code>', escape(KIND_LABELS.get(kind, kind))))
                    self.page(href, head, card('', f'<pre class="definition">{escape(describe(name))}</pre>'
                                                   + _definition_folds(describe(name, detail=True))))
            out.append(card(heading, '<div class="table-scroll"><table><tbody>' + ''.join(rows) + '</tbody></table></div>',
                            anchor=f'area-{n}'))
        if self.wants('/analyses'):
            self.page('/analyses', Head('Analyses', nav='analyses', attrs=('The analyses of the library, by area',),
                                           aside=aside), ''.join(out))

    def datasets(self, records=None, only=None):
        """The datasets and a page for each (`only`: the one page asked for, its address)."""
        records = data.datasets() if records is None else records
        if only:
            records = {name: path for name, path in records.items() if dataset_page(name) == only}
        fields = ('sample', 'condition', 'replicate', 'resolutions', 'unit', 'features')
        rows = []
        for name, path in sorted(records.items()):
            dataset = data.Dataset(name, path)
            samples = dataset.table()
            conditions = ', '.join(dict.fromkeys(str(r['condition']) for r in samples if r.get('condition')))
            reg_cell = '' if self.public else f'<td class="mono">{escape(str(path))}</td>'
            rows.append(f'<tr><td><a href="{dataset_page(name)}">{escape(name)}</a></td><td class="num">{len(samples)}'
                        f'</td><td>{escape(conditions)}</td><td>{escape(str(dataset.assembly or ""))}</td>'
                        f'{reg_cell}</tr>')

            def render_cell(i, cell):
                if fields[i] == 'resolutions':
                    if re.fullmatch(r'\d+(?:,\d+)*', cell):
                        return _resolution_list(cell)
                    return escape(self.transform(cell) if self.has_transform else cell)
                return escape(self.transform(cell) if self.has_transform else cell)

            table = markdown.table(['Resolutions (bp)' if key == 'resolutions' else key.capitalize() for key in fields],
                                   ([row.get(key, '') for key in fields] for row in samples),
                                   render_cell=render_cell)
            head = Head(name, nav='datasets', crumbs=(('Datasets', '/datasets'), (name, None)),
                        attrs=tuple(escape(x) for x in filter(None, [str(dataset.assembly or ''), f'{len(samples)} samples',
                                                                     conditions])),
                        where=str(Path(path).parent) if self.where else '')
            self.page(dataset_page(name), head, f'<div class="table-scroll">{table}</div>')
        reg_head = '' if self.public else '<th>Registered in</th>'
        body = ('<div class="table-scroll"><table><thead><tr><th>Name</th><th class="num">Samples</th><th>Conditions</th>'
                f'<th>Assembly</th>{reg_head}</tr></thead><tbody>' + ''.join(rows) + '</tbody></table></div>'
                if rows else '<p class="meta">No datasets are registered.</p>')
        self.page('/datasets', Head('Datasets', nav='datasets'), body)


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


asset_page = links.analysis_page
dataset_page = links.dataset_page


def _select_sessions(history, specs):
    """Resolve repeatable `--session` selectors (exact ID, else unique prefix/suffix) in given order."""
    selected, seen = [], set()
    for spec in specs:
        hits = [s for s in history.sessions if s['id'] == spec]
        if not hits:
            hits = [s for s in history.sessions if s['id'].startswith(spec) or s['id'].endswith(spec)]
        if not hits:
            raise ValueError(f'no session matching {spec!r} in {history.work}')
        if len(hits) > 1:
            names = ', '.join(s['id'] for s in hits)
            raise ValueError(f'session {spec!r} matches multiple sessions: {names}')
        if hits[0]['id'] not in seen:
            seen.add(hits[0]['id'])
            selected.append(hits[0])
    return selected


def _referenced_datasets(history, sessions, calls):
    """Registered datasets referenced by `sessions` or `calls` (so filtered/public builds never dump the whole registry)."""
    registered = data.datasets()
    candidates = set()
    for session in sessions:
        for item in [*(session.get('data') or []), *((session.get('spec') or {}).get('data') or [])]:
            if isinstance(item, str) and item:
                candidates.add(item)
    for call in calls:
        record = call.get('record') or {}
        for ds in (record.get('dataset'), (record.get('context') or {}).get('dataset')):
            if isinstance(ds, str) and ds:
                candidates.add(ds)
        for job_id in [record.get('job'), *(record.get('jobs') or [])]:
            job = history.by_id.get(job_id) or {}
            ds = (job.get('context') or {}).get('dataset')
            if isinstance(ds, str) and ds:
                candidates.add(ds)
    out = {}
    for name in sorted(candidates):
        if name in registered:
            out[name] = registered[name]
        else:
            path = Path(name)
            if path.stem in registered:
                out[path.stem] = registered[path.stem]
            elif path.suffix.lower() in {'.yaml', '.yml'} and path.is_file():
                out[path.stem] = path
    return out


def build(history, target, sessions=None, calls=None, datasets=None, *, transform=None, export_instructions=True,
          include_catalog=None, public=False, max_asset_kb=None,
          catalog_groups=None, settings_token=None, submit=False, live=False, wanted=None):
    """Render a complete history or an exported subset into an existing empty directory; or, with `wanted` (an
    address, ui.links), the one page the server was asked for, returned as HTML (None: no such page). With
    `settings_token` (the live server's), the Settings pages too (ui.settings_page), whose forms carry the token."""
    filtered_sessions = sessions is not None
    sessions = list(history.sessions if sessions is None else sessions)
    groups = history.outside
    if calls is not None:
        chosen = {call['number'] for call in calls}
        groups = [[call for call in group if call['number'] in chosen] for group in groups]
        groups = [group for group in groups if group]
    groups = list(enumerate(groups, 1))
    chosen_calls = list(history.calls if calls is None else calls)
    if datasets is None and (public or filtered_sessions):
        ds_calls = [c for s in sessions for c in s['items']] if (filtered_sessions and calls is None) else chosen_calls
        datasets = _referenced_datasets(history, sessions, ds_calls)
    extra_roots = ([Path(p).parent for p in (datasets or {}).values()]
                   + [s['directory'] for s in sessions]) if public else ()
    script_root = sessions[0]['directory'] if calls is not None and sessions and len(sessions) == 1 else None
    pages = Pages(history, Path(target) if target else None, transform, export_instructions, script_root,
                  settings_token, submit, live, wanted, include_catalog=include_catalog, public=public,
                  max_asset_kb=max_asset_kb, extra_roots=extra_roots)
    if filtered_sessions:
        pages.included_sessions = {s['id'] for s in sessions}
    under = lambda address: wanted is None or wanted == address or wanted.startswith(address + '/')
    if settings_token and under('/settings'):
        from hicrun.ui import settings_page
        settings_page.build(pages, settings_token)
    if (pages.include_catalog or catalog_groups is not None) and not under('/analyses'):
        pages.include_catalog = True                  # the top bar names it; its pages are not the one asked for
    elif pages.include_catalog or catalog_groups is not None:
        pages.include_catalog = True
        if catalog_groups is None:
            try:
                catalog_groups = catalog.list_groups()
            except FileNotFoundError:
                catalog_groups = []
        pages.catalog(catalog_groups)
    if pages.wants('/'):
        pages.home(sessions, groups)
    parents = {}
    for session in sessions:
        items = session['items']
        if under(_session_page(session)):
            pages.session(session, items)
        parents.update({call['number']: (session['id'], _session_page(session)) for call in items})
    for index, group in groups:
        address = f'/outside/{index}'
        if under(address):
            pages.outside(address, index, group)
        parents.update({call['number']: ('Calls outside a session', address) for call in group})
    for call in chosen_calls:
        number = call['number']
        if under(_call_page(number)):
            pages.call(call, parents.get(number, ('Sessions', '/')))
    if under('/datasets'):
        pages.datasets(datasets, only=None if wanted in (None, '/datasets') else wanted)
    return pages.rendered


LOCAL = {'127.0.0.1', 'localhost', '::1'}
PORT_TRIES = 20      # hic ui takes the next free port when the one asked for is in use


def served(work, rel, calls):
    """The file the server sends for its path in the work folder, or None: a file of a session's folder or of a job's
    output (jobs/<analysis>/<job>/out/), the run log and the problems page, or a file of a call's folder (`calls()`:
    the calls, read only then): what the pages show and the Files view lists; nothing hidden."""
    parts = Path(rel).parts
    if not parts or any(part.startswith('.') or part == '..' for part in parts):
        return None
    path = Path(work) / rel
    if not path.is_file():
        return None
    if parts[0] == 'sessions' or parts[0] == 'jobs' and len(parts) > 4 and parts[3] == 'out' or rel in RECORDS:
        return path
    return path if any(c.get('path') and path.parent.is_relative_to(Path(c['path']).parent) for c in calls()) else None


TEXT = {'.md', '.txt', '.log', '.json', '.bed', '.bedpe', '.stderr'}       # sent as text to read in the browser
RECORDS = {'RUNLOG.md', 'PROBLEMS.md'}           # the work folder's own pages a page links


def _queue_place(session):
    """hicrun.serve.jobs.waiting of a queued session of hic serve (its folder's sessions), or None."""
    from hicrun.serve import jobs
    try:
        return jobs.waiting(session['id'], Path(session['directory']).parent)
    except (KeyError, OSError, ValueError):
        return None


def _local_request(headers):
    """True when the request names this machine (Host, and Origin when sent): a page of another site in the same
    browser, or a name rebound to 127.0.0.1, cannot post a change. The port may differ (ssh -L forwards another)."""
    host = urlsplit('//' + (headers.get('Host') or '')).hostname
    origin = headers.get('Origin')
    return host in LOCAL and (origin is None or urlsplit(origin).hostname in LOCAL)


def serve(work, port, artifact_root=None, *, serving=False, bind='127.0.0.1', auth=None):
    """Serve the pages on 127.0.0.1: each page is drawn when it is asked for, from the records as they are then, and a
    file a page shows is sent from its place in the work folder (ui.links, Pages.asset). The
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
    directory = None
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
            if not authorised(self):
                return
            ids = [p.name for p in (work / 'sessions').glob('*') if p.is_dir()]
            self.path, elsewhere = links.route(self.path, ids)
            if elsewhere:
                self.send_response(302)
                self.send_header('Location', elsewhere)
                self.send_header('Content-Length', '0')
                self.end_headers()
                return
            if app and _local_ok(self) and app.get(self):
                return
            address = unquote(urlsplit(self.path).path)
            if address in ('/files', '/file'):
                return self.files()
            if '.' not in address.rstrip('/').rsplit('/', 1)[-1]:         # a page: drawn now (a file has a suffix)
                html = build(History(work, artifact_root), None, settings_token=token, submit=serving, live=True,
                             wanted=address.rstrip('/') or '/')
                if html is None:
                    return self.send_error(404)
                return self.send(200, 'text/html; charset=utf-8', html.encode('utf-8'))
            path = served(work, address.lstrip('/'), lambda: History(work, artifact_root).calls)
            if path is None:
                return self.send_error(404)
            kind = ('text/plain; charset=utf-8' if path.suffix.lower() in TABLES | SCRIPTS | TEXT
                    else self.guess_type(str(path)))
            return self.send(200, kind, path.read_bytes())

        def send(self, code, kind, body, name=None):
            self.send_response(code)
            self.send_header('Content-Type', kind)
            self.send_header('Content-Length', str(len(body)))
            if name:
                self.send_header('Content-Disposition', f'attachment; filename="{quote(name)}"')
            self.end_headers()
            self.wfile.write(body)

        def files(self):
            """The Files view (ui.files), drawn for each request from the records as they are now."""
            from hicrun.ui import files
            query = {k: v[-1] for k, v in parse_qs(urlsplit(self.path).query).items()}
            pages = Pages(History(work, artifact_root), None, settings_token=token, submit=serving, live=True)
            try:
                if urlsplit(self.path).path == '/file':
                    kind, body, name = files.raw(pages.history, query)
                else:
                    kind, body, name = 'text/html; charset=utf-8', files.page(pages, query).encode(), None
            except files.Refused as exc:
                return self.send_error(404, str(exc))
            self.send(200, kind, body, name)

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
            back = back if settings_page.BACK.fullmatch(back) else '/settings'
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
            self.send_header('Location', back)
            self.send_header('Content-Length', '0')
            self.end_headers()

        def end_headers(self):
            self.send_header('X-Content-Type-Options', 'nosniff')
            self.send_header('Content-Security-Policy', "default-src 'none'; img-src 'self'; connect-src 'self'; "
                             f"style-src 'unsafe-inline'; script-src {shell.SCRIPT_HASH}; form-action 'self'; "
                             "frame-ancestors 'none'")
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
            print(f'HiCAgent history at http://{bind}:{port}/ (settings: /settings)', flush=True)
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
    public = bool(getattr(args, 'public', False))
    selected_specs = list(getattr(args, 'session', None) or ())
    max_asset_kb = getattr(args, 'max_asset_kb', None)
    if not args.build and (public or selected_specs or max_asset_kb is not None):
        raise ValueError('--public, --session and --max-asset-kb require --build DIRECTORY')
    if max_asset_kb is not None and max_asset_kb < 0:
        raise ValueError('--max-asset-kb must be 0 or greater')
    if args.build:
        target = Path(args.build).resolve()
        if target == work:
            raise ValueError('the build destination must differ from the work folder')
        history = History(work, artifact_root)
        sessions = _select_sessions(history, selected_specs) if selected_specs else None
        if sessions is not None:
            selected_nums = {c['number'] for s in sessions for c in s['items']}
            calls = [c for c in history.calls if c['number'] in selected_nums]
        else:
            calls = None
        target.parent.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(prefix='.hic-ui-', dir=target.parent) as scratch:
            staging = Path(scratch) / 'site'
            staging.mkdir()
            build(history, staging, sessions=sessions, calls=calls, public=public, max_asset_kb=max_asset_kb)
            os.replace(staging, target)
        print(target / 'index.html')
    else:
        from hicrun import settings
        serve(work, settings.get('ui_port') if args.port is None else args.port, artifact_root)
