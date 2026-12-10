"""The shell every page of `hic ui` and `hic serve` is drawn in, apart from what it holds: a side navigation (the
product; Sessions, Submit, Datasets, Analyses, Settings; the host and version), then the content area: a breadcrumb,
the title with its actions as text links, a line of attributes, where the thing is on the server, the tabs (each
its own address, so a static copy works without script), then the page's own contents. The report is the same
page with no side navigation (`bare`).

One stylesheet (console.css) and one small script (console.js: the Copy buttons, the filter of the Sessions table,
the Submit form's model and own-code fields) are inlined in each page; the policy allows that script by its hash and
nothing else, and the pages work without it."""
import base64
import hashlib
from dataclasses import dataclass, field
from html import escape
from pathlib import Path

HERE = Path(__file__).parent
CSS = (HERE / 'console.css').read_text()
SCRIPT = (HERE / 'console.js').read_text()
SCRIPT_HASH = "'sha256-" + base64.b64encode(hashlib.sha256(SCRIPT.encode()).digest()).decode() + "'"
POLICY = f"default-src 'none'; img-src 'self' file:; style-src 'unsafe-inline'; script-src {SCRIPT_HASH}"
NAV = (('sessions', 'index.html', 'Sessions'), ('submit', 'submit', 'Submit'), ('datasets', 'datasets.html', 'Datasets'),
       ('analyses', 'catalog.html', 'Analyses'), ('settings', 'settings.html', 'Settings'))


@dataclass
class Head:
    """What the shell shows above a page's contents. `crumbs` and `actions` are (label, address) pairs, an action may
    also be HTML (a form's button); `attrs` are HTML pieces joined by ' · '; `where` is a folder on the server; `tabs`
    are (label, address, count or None) and `tab` the current one's address; `nav` the side navigation's item."""
    title: str
    nav: str = ''
    crumbs: tuple = ()
    actions: tuple = ()
    attrs: tuple = ()
    where: str = ''
    tabs: tuple = ()
    tab: str = ''
    notes: list = field(default_factory=list)       # HTML under the head, above the tabs (an error, a warning)


def version():
    import re
    text = (HERE.parents[2] / 'pyproject.toml').read_text() if (HERE.parents[2] / 'pyproject.toml').is_file() else ''
    found = re.search(r'^version\s*=\s*"([^"]+)"', text, re.M)
    return found[1] if found else ''


def _link(label, href, current=False):
    return f'<a href="{escape(href)}"' + (' aria-current="page"' if current else '') + f'>{label}</a>'


def head_html(head):
    out = []
    if head.crumbs:
        out.append('<div class="crumb">' + ' / '.join(_link(escape(label), href) if href else escape(label)
                                                        for label, href in head.crumbs) + '</div>')
    actions = ''.join(a if isinstance(a, str) else _link(escape(a[0]), a[1]) for a in head.actions)
    out.append(f'<div class="titlerow"><h1 class="clamp" title="{escape(head.title)}">{escape(head.title)}</h1>'
               + (f'<div class="acts">{actions}</div>' if actions else '') + '</div>')
    if head.attrs:
        out.append('<div class="attrs">' + ' · '.join(head.attrs) + '</div>')
    if head.where:
        out.append(f'<div class="where">On the server: cd {escape(head.where)}'
                   f'<button type="button" data-copy="cd {escape(head.where)}">Copy</button></div>')
    out += head.notes
    if head.tabs:
        out.append('<nav class="tabs" aria-label="Tabs">' + ''.join(
            _link(escape(label) + (f'<span class="n">{count}</span>' if count is not None else ''), href, href == head.tab)
            for label, href, count in head.tabs) + '</nav>')
    return ''.join(out)


def render(head, body, *, items=('sessions', 'datasets'), host='', bare=False, refresh=0):
    """The page: `items` are the side navigation's entries this site has (of NAV), `host` is named at its foot (the
    live pages), `bare` leaves the navigation out (the report), `refresh` reloads the page after so many seconds."""
    side = '' if bare else (
        '<aside class="side"><div class="brand">HiCAgent</div><nav aria-label="Main">'
        + ''.join(_link(label, href, key == head.nav) for key, href, label in NAV if key in items)
        + '</nav><div class="foot">' + escape(' · '.join(filter(None, [host, version()]))) + '</div></aside>')
    return ('<!doctype html><html lang="en"><head><meta charset="utf-8">'
            '<meta name="viewport" content="width=device-width, initial-scale=1">'
            f'<meta http-equiv="Content-Security-Policy" content="{POLICY}; base-uri \'none\'">'
            + (f'<meta http-equiv="refresh" content="{refresh}">' if refresh else '')
            + f'<title>{escape(head.title)} · HiCAgent</title><style>{CSS}</style></head>'
            f'<body class="{"bare" if bare else "shell"}">{side}<main>{head_html(head)}{body}</main>'
            f'<script>{SCRIPT}</script></body></html>')
