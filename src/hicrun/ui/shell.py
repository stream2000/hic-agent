"""The shell every page of `hic ui` and `hic serve` is drawn in, apart from what it holds: a top bar (the product
and its sections; on the right the host and version, New question and Settings), then the page: a breadcrumb, the
title with its state as a small label and its actions as plain buttons, a summary card of one row (or a line of
attributes), and the contents. The top bar reads Sessions, Datasets, Analyses, and on the right a solid New question
(the Submit page, hic serve only) and Settings; a static copy has neither. A page with a list of its own sections (a session: Overview, Figures, Calls, Files,
Log, and its calls) has that list on the left and the contents beside it; every section and tab is its own address,
so a static copy works without script. Contents that are not already in cards are put in one. The report is the same
page with the top bar's links left out (`bare`).

One stylesheet (console.css) and one small script (console.js: the Copy buttons, the filter of the Sessions table,
the Submit form's model field) are inlined in each page; the policy allows that script by its hash and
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
POLICY = f"default-src 'none'; img-src 'self' file:; connect-src 'self'; style-src 'unsafe-inline'; script-src {SCRIPT_HASH}"
# Sessions is the home page (most people come to read results; their own agent is the main route), then what they
# have and what they can ask; on the right the one solid button of the shell (hic serve only) and Settings
NAV = (('sessions', '/', 'Sessions'), ('datasets', '/datasets', 'Datasets'), ('analyses', '/analyses', 'Analyses'))
RIGHT = (('submit', '/submit', 'New question'), ('settings', '/settings', 'Settings'))
LONG_TITLE = 240       # characters of a title shown; a longer question is cut (the page shows it whole elsewhere)


@dataclass
class Head:
    """What the shell shows above a page's contents. `crumbs` and `actions` are (label, address) pairs, an action may
    also be HTML (a form's button); `state` is the HTML of the small label after the title; `summary` the summary
    card's (label, HTML) items; `attrs` are HTML pieces joined by ' · ' (a muted line); `where` is a folder on the
    server (the card's last item, or its own line); `tabs` are (label, address, count or None) and `tab` the current
    one's address; `aside` the HTML of the page's own list of sections on the left; `nav` the top bar's item."""
    title: str
    nav: str = ''
    crumbs: tuple = ()
    actions: tuple = ()
    attrs: tuple = ()
    where: str = ''
    tabs: tuple = ()
    tab: str = ''
    notes: list = field(default_factory=list)       # HTML under the head, above the contents (an error, a warning)
    state: str = ''
    summary: tuple = ()
    aside: str = ''


def version():
    import re
    text = (HERE.parents[2] / 'pyproject.toml').read_text() if (HERE.parents[2] / 'pyproject.toml').is_file() else ''
    found = re.search(r'^version\s*=\s*"([^"]+)"', text, re.M)
    return found[1] if found else ''


def _link(label, href, current=False, css=''):
    return (f'<a href="{escape(href)}"' + (f' class="{css}"' if css else '')
            + (' aria-current="page"' if current else '') + f'>{label}</a>')


def _where(where):
    return (f'<code>cd {escape(where)}</code><button type="button" class="copy" data-copy="cd {escape(where)}">'
            'Copy</button>')


def head_html(head):
    out = []
    if head.crumbs:
        out.append('<div class="crumb">' + ' › '.join(_link(escape(label), href) if href else escape(label)
                                                        for label, href in head.crumbs) + '</div>')
    actions = ''.join(a if isinstance(a, str) else _link(escape(a[0]), a[1], css='btn') for a in head.actions)
    shown = head.title if len(head.title) <= LONG_TITLE else head.title[:LONG_TITLE].rsplit(' ', 1)[0] + ' …'
    out.append(f'<div class="titlerow"><h1 title="{escape(head.title)}">{escape(shown)}{head.state}</h1>'
               + (f'<div class="acts">{actions}</div>' if actions else '') + '</div>')
    if head.summary:
        items = [f'<div><span class="k">{escape(label)}</span><span class="v">{value}</span></div>'
                 for label, value in head.summary]
        if head.where:      # a row of its own, on one line (it scrolls when it must), Copy at its end
            items.append(f'<div class="path"><span class="k">On the server</span><span class="v"><code>cd '
                         f'{escape(head.where)}</code></span><button type="button" class="copy" '
                         f'data-copy="cd {escape(head.where)}">Copy</button></div>')
        out.append('<div class="card summary">' + ''.join(items) + '</div>')
    if head.attrs:
        out.append('<div class="attrs">' + ' · '.join(head.attrs) + '</div>')
    if head.where and not head.summary:
        out.append(f'<div class="where">On the server: {_where(head.where)}</div>')
    out += head.notes
    return ''.join(out)


def _tabs(head):
    if not head.tabs:
        return ''
    return '<nav class="tabs" aria-label="Tabs">' + ''.join(
        _link(escape(label) + (f'<span class="n">{count}</span>' if count is not None else ''), href, href == head.tab)
        for label, href, count in head.tabs) + '</nav>'


def _carded(body):
    """Contents in cards: a body that does not start with one is put in one."""
    return body if body.lstrip().startswith(('<section class="card', '<div class="card', '<section class="live"',
                                                          '<section class="thread-page"')) \
        or not body.strip() \
        else f'<div class="card">{body}</div>'


def render(head, body, *, items=('sessions', 'datasets'), host='', bare=False, refresh=0):
    """The page: `items` are the top bar's entries this site has (of NAV and RIGHT; a static copy has no New question
    or Settings), `host` is named on its right (the live pages), `bare` leaves its links out (the report), `refresh`
    marks a page that changes while a session goes: the script pulls it again in the background and changes only
    what changed (console.js); with the script off it reloads after so many seconds."""
    links = '' if bare else ''.join(_link(label, href, key == head.nav) for key, href, label in NAV if key in items)
    right = '' if bare else ''.join(_link(label, href, key == head.nav, 'btn primary' if key == 'submit' else '')
                                    for key, href, label in RIGHT if key in items)
    about = '' if bare else escape(' · '.join(filter(None, [host, version()])))
    top = (f'<header class="top"><a class="brand" href="{"#" if bare else "/"}">HiCAgent</a>'
           f'<nav aria-label="Main">{links}</nav><span class="sp"></span>'
           + (f'<span class="host">{about}</span>' if about else '') + (f'<nav aria-label="Settings">{right}</nav>'
                                                                       if right else '') + '</header>')
    contents = _tabs(head) + _carded(body)
    if head.aside:
        contents = (f'<div class="layout"><nav class="aside" aria-label="This page">{head.aside}</nav>'
                    f'<div class="col">{contents}</div></div>')
    refresh_tag = f'<noscript><meta http-equiv="refresh" content="{refresh}"></noscript>' if refresh else ''
    return ('<!doctype html><html lang="en"><head><meta charset="utf-8">'
            '<meta name="viewport" content="width=device-width, initial-scale=1">'
            f'<meta http-equiv="Content-Security-Policy" content="{POLICY}; base-uri \'none\'">'
            + refresh_tag
            + f'<title>{escape(head.title)} · HiCAgent</title><style>{CSS}</style></head>'
            f'<body class="{"bare" if bare else "app"}"' + (f' data-refresh="{refresh}"' if refresh else '') + f'>{top}<main>{head_html(head)}{contents}</main>'
            f'<script>{SCRIPT}</script></body></html>')
