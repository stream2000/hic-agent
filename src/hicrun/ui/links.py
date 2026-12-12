"""The addresses of the pages, one scheme for the server and the copies.

Every page has an address by what it shows, and the code links pages by it:

    /                              the sessions
    /sessions/<id>                 a session: its answer (its live thread while it goes)
    /sessions/<id>/figures         its figures; /log its thread; /files its folder (the server's Files view)
    /sessions/<id>.zip             its folder to take home (the server's)
    /calls/<n>                     a call's result; /tables, /figures, /files likewise
    /datasets, /datasets/<name>    the data
    /analyses, /analyses/<name>    the library's analyses
    /outside/<n>                   calls outside a session
    /settings, /settings/...       the server's settings

A page is written as <its address>/index.html. The server answers its address as it is (route); a copy for
elsewhere (hic ui --build, hic export) has its links made relative, a page's ending in index.html (relative), so it
opens from the disk. The server also takes /<session id> and the end of one (/8757) and sends them on to its
address."""
import re
from urllib.parse import quote, unquote, urlsplit


def session_page(session, tab=''):
    sid = session['id'] if isinstance(session, dict) else session
    return f'/sessions/{quote(str(sid), safe="")}' + (f'/{tab}' if tab else '')


def call_page(number, tab=''):
    return f'/calls/{number}' + (f'/{tab}' if tab else '')


def analysis_page(name):
    return '/analyses/' + quote(name, safe='')


def dataset_page(name):
    return '/datasets/' + quote(name, safe='')


def file_of(address):
    """The file under the pages' folder a page's address is written to: <address>/index.html."""
    path = address.strip('/')
    return (path + '/' if path else '') + 'index.html'


LINK = re.compile(r'((?:href|src|action)=")(/(?!/)[^"]*)(")')


def relative(html, address):
    """`html` of the page at `address` with its site addresses made relative to it, a page's ending in index.html:
    the copy opens from the disk, where a folder is not its index."""
    depth = len([part for part in address.strip('/').split('/') if part])
    up = '../' * depth

    def one(match):
        target = match[2]
        path, _, rest = target.partition('#')
        path, _, query = path.partition('?')
        last = path.rstrip('/').rsplit('/', 1)[-1]
        if '.' not in last:                 # a page: its index
            path = file_of(path)
        else:
            path = path.lstrip('/')
        return match[1] + up + path + (f'?{query}' if query else '') + (f'#{rest}' if rest else '') + match[3]
    return LINK.sub(one, html)


SESSION_ID = r'\d{8}-\d{6}-[0-9A-Za-z]+'
TOP = {'sessions', 'calls', 'datasets', 'analyses', 'outside', 'settings', 'files', 'file', 'live', 'submit', 'cancel',
       'follow-up', 'reply', 'mcp'}


def route(raw, ids=()):
    """(the address to answer, where to send the reader instead or None) of a request for `raw`: /sessions/<id>.zip
    and the Files views are the server's own (export-<id>.zip, files?session=<id>); /<session id>, the end of one
    (/8757, when no other of `ids` ends so) are sent on to the session's address."""
    parts = urlsplit(raw)
    path, query = unquote(parts.path), parts.query
    if m := re.fullmatch(rf'/sessions/({SESSION_ID})\.zip', path):
        return f'/export-{m[1]}.zip', None
    if m := re.fullmatch(rf'/sessions/({SESSION_ID})/files', path):
        return '/files?session=' + quote(m[1]) + (f'&{query}' if query else ''), None
    if m := re.fullmatch(r'/calls/(\d+)/files', path):
        return f'/files?call={m[1]}' + (f'&{query}' if query else ''), None
    name = path.strip('/')
    if name and '/' not in name and '.' not in name and name not in TOP:
        hits = [i for i in ids if i == name] or [i for i in ids if len(name) >= 4 and i.endswith(name)]
        if len(hits) == 1:
            return raw, session_page(hits[0])
    return raw, None
