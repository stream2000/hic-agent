"""The Files view of the live pages (`hic ui`, `hic serve`): a session's folder as its layout lists it
(session_folder.files) with its calls, a call's files as hic_result lists them (mcp.call_files), and one file opened by
its kind, read-only and drawn on the server: a picture shown, code and logs as text with line numbers, a table's first
rows, Markdown rendered, anything else its size and a download link. What may be opened is what those listings hold
(mcp.pick, hic_result's rule): another session's file, a name outside them or a path that climbs out is refused.

  /sessions/<id>/files[?path=<name>]  the session's files, a folder of them, or one file (files?session=<id>)
  /calls/<n>/files[?path=<name>]      a call's files, or one of them (files?call=<n>)
  file?session=<id>&path=<name>       the file itself (a picture shown in a page, a download); call=<n> likewise

Nothing is written, uploaded or deleted here."""
import csv
import mimetypes
from html import escape
from itertools import islice
from pathlib import Path
from urllib.parse import quote

from hicrun import mcp, session_folder
from hicrun.session_folder import IMAGES, TABLES
from hicrun.ui import links, markdown

LIMIT = 300            # names shown in one folder
ROWS = 200             # rows of a table
LINES = 5000           # lines of a text file
TEXT = {'.txt', '.log', '.json', '.jsonl', '.yaml', '.yml', '.bed', '.bedpe', '.stderr', '.err', '.out', '.toml',
        '.cfg', '.ini', '.html', '.xml'} | session_folder.SCRIPTS


class Refused(Exception):
    """A request for something the listings do not hold (404)."""


def _size(n):
    for unit in ('bytes', 'KB', 'MB', 'GB'):
        if n < 1024 or unit == 'GB':
            return f'{n:.0f} {unit}' if unit == 'bytes' else f'{n:.1f} {unit}'
        n /= 1024


def source(history, query):
    """(listing {name: path}, the session or None, the call or None) that a request names."""
    if query.get('session'):
        session = next((s for s in history.sessions if s['id'] == query['session']), None)
        if session is None:
            raise Refused(f'no session {query["session"]!r} here')
        return session_folder.files(session['directory']), session, None
    try:
        call = next(c for c in history.calls if c['number'] == int(query.get('call', '')))
    except (ValueError, StopIteration):
        raise Refused(f'no call {query.get("call")!r} here') from None
    if not call.get('path'):
        raise Refused(f'call {call["number"]} has no result folder ({call["status"]})')
    return mcp.call_files({**call, 'result': str(call['path'])}, history.work), None, call


def opened(history, query):
    """The file a request names, by hic_result's rule (mcp.pick over the listing)."""
    listed, session, call = source(history, query)
    try:
        return mcp.pick(listed, query.get('path', ''), f'session {session["id"]}' if session else f'call {call["number"]}')
    except mcp.ToolError as exc:
        raise Refused(str(exc)) from None


def raw(history, query):
    """(content type, bytes, a download name or None) of `file?`: a picture is shown, anything else is downloaded."""
    path = opened(history, query)
    kind = mimetypes.guess_type(path.name)[0] or 'application/octet-stream'
    shown = path.suffix.lower() in IMAGES - {'.svg'} or path.suffix.lower() == '.svg' and not query.get('download')
    return (kind if shown else 'application/octet-stream'), path.read_bytes(), None if shown and not query.get(
        'download') else path.name


def page(pages, query):
    """The HTML of `files?`: the listing or a folder of it, or one file, in the shell of the session or call page."""
    history = pages.history
    listed, session, call = source(history, query)
    name = query.get('path', '').strip('/')
    what = f'session={quote(session["id"])}' if session else f'call={call["number"]}'
    here = links.session_page(session, 'files') if session else links.call_page(call['number'], 'files')
    link = lambda path, label=None: f'<a href="{here}?path={quote(path)}">{escape(label or path)}</a>'
    if session:
        head = pages.session_head(session, session['items'], here)
    else:
        owner = next((s for s in history.sessions if call in s['items']), None)
        parent = (owner['id'], links.session_page(owner)) if owner else ('Calls outside a session', '/')
        head = pages.call_head(call, parent, here)
    if name and not any(n.startswith(name + '/') for n in listed):        # a file, not a folder of the listing
        path = opened(history, query)
        name = next(k for k, v in listed.items() if v == path)
    trail = [f'<a href="{here}">Files</a>'] + [
        link('/'.join(name.split('/')[:i + 1]), part) for i, part in enumerate(name.split('/')[:-1])] if name else []
    folder = name not in listed
    body = [f'<p class="crumb">{" / ".join(trail + [escape(name.split("/")[-1])]) if name else "Files"}</p>']
    if folder:
        body.append(_folder(listed, name, what, link, here))
        if session and not name:
            body.append(_calls(session['items']))
    else:
        body.append(_file(listed[name], what, name, listed, link))
    return pages.html(head, ''.join(body))


def _folder(listed, prefix, what, link, here):
    """One level of the listing under `prefix`, in the listing's order (the layout's): each folder with its count,
    each file with its size; a folder of pictures only (figures/) as a grid of thumbnails."""
    entries = {}            # name at this level -> the files under it (a folder) or None (a file)
    for name in listed:
        if prefix and not name.startswith(prefix + '/'):
            continue
        rest = name[len(prefix) + 1:] if prefix else name
        top = rest.split('/')[0]
        entries.setdefault(top, []) if '/' in rest else entries.setdefault(top, None)
        if '/' in rest:
            entries[top].append(name)
    full = lambda top: (prefix + '/' if prefix else '') + top
    files = [top for top, under in entries.items() if under is None]
    if files and len(files) == len(entries) and all(Path(n).suffix.lower() in IMAGES for n in files):
        return '<div class="gallery">' + ''.join(
            f'<figure><a href="{here}?path={quote(full(n))}"><img loading="lazy" alt="{escape(Path(n).stem)}" '
            f'src="/file?{what}&amp;path={quote(full(n))}"></a><figcaption>{escape(n)}</figcaption></figure>'
            for n in files[:LIMIT]) + '</div>' + _more(len(files))
    rows = [f'<li>{link(full(top), top + "/")}<span class="meta">{len(under)} file{"" if len(under) == 1 else "s"}</span></li>'
            if under is not None else
            f'<li>{link(full(top), top)}<span class="meta">{_size(listed[full(top)].stat().st_size)}</span></li>'
            for top, under in list(entries.items())[:LIMIT]]
    return ('<ul class="tree">' + ''.join(rows) + '</ul>' + _more(len(entries))) if rows else \
        '<p class="meta">Nothing here yet.</p>'


def _more(count):
    return (f'<p class="meta">The first {LIMIT} of {count}; the rest are in the folder on the server.</p>'
            if count > LIMIT else '')


def _calls(calls):
    if not calls:
        return ''
    return ('<h2>The calls\' files</h2><p class="meta">hic writes each call\'s result in the work folder.</p>'
            '<ul class="tree">' + ''.join(
                f'<li><a href="{links.call_page(c["number"], "files")}">Call {c["number"]} · {escape(c["name"])}</a>'
                f'<span class="meta">{escape(c["status"])}</span></li>' for c in calls if c.get('path')) + '</ul>')


def _file(path, what, name, listed, link):
    suffix = path.suffix.lower()
    size = path.stat().st_size
    download = f'<a href="/file?{what}&amp;path={quote(name)}&amp;download=1">Download</a>'
    facts = f'<p class="meta">{_size(size)} · {download}</p>'
    if suffix in IMAGES:
        return facts + f'<figure class="seen"><img alt="{escape(path.stem)}" src="/file?{what}&amp;path={quote(name)}"></figure>'
    if suffix in TABLES:
        with path.open(encoding='utf-8', errors='replace', newline='') as handle:
            rows = list(islice(csv.reader(handle, delimiter='\t' if suffix == '.tsv' else ','), ROWS + 1))
        total = sum(1 for _ in path.open('rb')) - 1 if size <= mcp.COUNT_LIMIT else None
        said = (f'{total} rows' if total is not None else 'many rows') + (
            f', the first {ROWS} shown' if total is None or total > ROWS else '')
        return (f'<p class="meta">{said} · {_size(size)} · {download}</p>'
                + (f'<div class="table-scroll">{markdown.table(rows[0], rows[1:])}</div>' if rows else ''))
    if suffix == '.md':
        def resolve(target, image):
            wanted = (Path(name).parent / target).as_posix() if not target.startswith(('/', '#', 'http')) else ''
            if wanted in listed:
                return f'{"file" if image else "files"}?{what}&path={quote(wanted)}'
            return target if target.startswith('#') else None
        text = path.read_text(encoding='utf-8', errors='replace')
        return facts + '<div class="prose">' + markdown.render(text, resolve) + '</div>'
    with path.open('rb') as handle:
        head = handle.read(8192)
    if suffix in TEXT or (b'\0' not in head and suffix not in {'.pdf', '.zip', '.gz', '.mcool', '.cool', '.hic'}):
        lines = []
        with path.open(encoding='utf-8', errors='replace') as handle:
            for number, line in enumerate(handle, 1):
                if number > LINES:
                    break
                lines.append(f'<tr><td class="no">{number}</td><td>{escape(line.rstrip(chr(10)))}</td></tr>')
        more = f' · the first {LINES} lines' if len(lines) == LINES and size > 0 else ''
        return (f'<p class="meta">{_size(size)}{more} · {download}</p><div class="table-scroll"><table class="lines">'
                + ''.join(lines) + '</table></div>')
    return facts + '<p class="meta">This kind of file is not shown here.</p>'
