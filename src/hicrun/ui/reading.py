"""A session's page as a person reads it: the answer the agent wrote, as it wrote it, then the run's records.

The answer is rendered as Markdown and not rearranged (the agent writes the order a reader needs:
`hic session answer --help`). Three things are added to it, all made from the records:

- "(call 9)", "(calls 12–16)" become small markers linking to the call's line below;
- a picture it shows gets its number in the session's one list of figures (session_folder.figures: the files of the
  session's figures/, which hic_job, the Figures tab and the zip read too);
- each figure says where it came from: a library call, a script of the agent's, or the agent with no script recorded
  (session_folder.origins);
- below the answer, what a reviewer checks, from the records: the problems to keep in mind (once each, naming their
  calls), the choices the calls rest on (what the agent set first, each with what the other value does), what was made
  outside the library (the agent's scripts and what they wrote), then one line per call: what it read and how, its
  state, its result page.

A session with calls and no answer (calls made through hic_run) shows its figures and its calls. A question is said to
be stopped only when the session's record says so."""
import re
from html import escape
from pathlib import Path

from hicrun import session_folder
from hicrun.ui import blocks, links
from hicrun.ui.history import read_text, size_attrs

# "(call 9)", "(calls 12–16)", "(calls 4, 5 and 13)", "(see call 7)", "(call 15; a note)": the citations the agent writes
CITE = re.compile(r'\(\s*(?:see\s+|from\s+)?calls?\s+(\d+(?:\s*(?:,|;|and|&|–|—|-|to)\s*(?:calls?\s+)?\d+)*)'
                  r'(?:\s*[;:]\s*([^()]*?))?\s*\)', re.I)
CITE_SPACED = re.compile(r'[ \t]*' + CITE.pattern, re.I)
UNTOUCHED = {'code', 'pre', 'a', 'script', 'style', 'svg'}
STOPPED = ('stopped', 'cancelled', 'failed')


def numbers(spec):
    """'12–16, 18' as [12, 13, 14, 15, 16, 18]."""
    out = []
    parts = re.split(r'\s*(?:,|;|and|&)\s*', re.sub(r'calls?\s+', '', spec, flags=re.I))
    for part in filter(None, (p.strip() for p in parts)):
        span = re.fullmatch(r'(\d+)\s*(?:–|—|-|to)\s*(\d+)', part)
        if span and int(span[1]) <= int(span[2]) <= int(span[1]) + 200:
            out += range(int(span[1]), int(span[2]) + 1)
        elif part.isdigit():
            out.append(int(part))
    return list(dict.fromkeys(out))


def cited(html):
    """The call numbers cited in `html`'s text, in order."""
    text = re.sub(r'<[^>]+>', ' ', html)
    return list(dict.fromkeys(n for match in CITE.finditer(text) for n in numbers(match[1])))


def _text_nodes(html, change):
    """`html` with `change` applied to each text node outside code, links and scripts."""
    out, inside = [], 0
    for part in re.split(r'(<[^>]*>)', html):
        if part.startswith('<'):
            tag = re.match(r'<(/?)([A-Za-z][A-Za-z0-9]*)', part)
            if tag and tag[2].lower() in UNTOUCHED and not part.endswith('/>'):
                inside = max(inside + (-1 if tag[1] else 1), 0)
            out.append(part)
        else:
            out.append(part if inside else change(part))
    return ''.join(out)


class Reading:
    """The page of one session. `pages` renders the Markdown and copies files (ui.Pages); `call_pages`: each call has
    a page to link to (the console), else its RESULT.md is linked (the report); `public`: file names only."""

    def __init__(self, pages, session, calls, *, call_pages=True, public=False):
        self.pages, self.session, self.calls = pages, session, calls
        self.call_pages, self.public = call_pages, public
        self.by_number = {c['number']: c for c in calls}
        folder = Path(session['directory'])
        for c in calls:                 # the result page as the call ended (blocks.inputs)
            kept = folder / 'calls' / f'call-{c["number"]}-RESULT.md'
            if kept.is_file():
                c.setdefault('page', kept)
        own = (folder / 'session.json').is_file()
        self.figures = pages.session_figures(session) if own else []
        self.origins = {}             # (device, inode) of a figure -> where it came from (session_folder.origins)
        if own:
            for name, origin in pages.origins(session).items():
                try:
                    st = (folder / name).stat()
                except OSError:
                    continue
                self.origins[st.st_dev, st.st_ino] = (origin, name)
        self.shown = set()            # the figures of the list the answer shows

    def _clean(self, text):
        """Sanitize paths/credentials in record-derived text when `public` is True."""
        text = str(text)
        if not self.public:
            return text
        from hicrun.ui import unpathed
        return unpathed(self.pages.transform(text))

    def number_of(self, path):
        """The number of `path` in the session's list of figures (the same file: a hard link counts), or None."""
        import os
        for n, (_, listed) in enumerate(self.figures, 1):
            try:
                if path and os.path.samefile(listed, path):
                    self.shown.add(n)
                    return n
            except OSError:
                continue
        return None

    def answers(self):
        """[(question, the answer's HTML)] of each question answered, and [(n, question)] of those the record says were
        stopped (a turn left unanswered where the session was stopped, or replaced by a later question)."""
        session, folder = self.session, Path(self.session['directory'])
        turns = session.get('turns') or []
        out, stopped = [], []
        if turns:
            for n, turn in enumerate(turns, 1):
                path = folder / str(turn.get('answer') or f'answer-{n}.md')
                text = read_text(path) if path.is_file() else ''
                if text.strip():
                    out.append((str(turn.get('question') or ''), self.render(path, text)))
                elif n < len(turns) or session.get('status') in STOPPED:
                    stopped.append((n, str(turn.get('question') or '')))
            return out, stopped
        html_path = folder / 'answer.html'
        if html_path.is_file() and read_text(html_path).strip():
            return [(str(session.get('question') or ''), self.pages.html_body(html_path))], stopped
        from hicrun.ui.history import answer_body
        path = folder / str(session.get('answer') or 'answer.md')
        text = answer_body(read_text(path)) if path.is_file() else ''
        if text.strip():
            return [(str(session.get('question') or ''), self.render(path, text))], stopped
        if session.get('status') in STOPPED:
            stopped.append((1, str(session.get('question') or '')))
        return [], stopped

    def render(self, path, text):
        """The answer's Markdown as HTML, as written, with its citations as markers and its pictures numbered."""
        html = self.pages.prose(path, text, paths=True, session=self.session if self.pages.live else None)
        html = html.removeprefix('<div class="prose">').removesuffix('</div>')
        html = re.sub(r'<p>\s*((?:<img [^>]*>\s*)+)</p>', self._figure, html)
        return self.markers(html)

    def _figure(self, match):
        """A paragraph of pictures as a figure: each picture with its number in the session's list and its text."""
        out = []
        for src, alt in re.findall(r'<img src="([^"]*)" alt="([^"]*)">', match[1]):
            path = self.pages.path_of(src)
            n = self.number_of(path)
            out.append(f'<figure><a href="{src}"><img loading="lazy" src="{src}" alt="{alt}"{size_attrs(path)}></a>'
                       '<figcaption>'
                       + self.source(path) + (f'<b>Figure {n}.</b> ' if n else '') + f'{alt}{self.footnote(path)}'
                       '</figcaption></figure>')
        return ''.join(out)

    def origin_of(self, path):
        """(origin, its name in the session folder) of a figure (session_folder.origins), or (None, '')."""
        try:
            st = Path(path).stat()
        except (OSError, TypeError):
            return None, ''
        return self.origins.get((st.st_dev, st.st_ino), (None, ''))

    def source(self, path):
        """Where a figure came from, as a small label at the head of its caption."""
        return source_tag(self.origin_of(path)[0], self.marker if self.calls else None)

    def footnote(self, path):
        """Where a figure came from, in a line under its caption, from the records: the call (its analysis, what it
        read and how) and whether the file is a copy of the call's; the script that drew it and what that reads; or
        that no script in the record made it. The file's name in the session folder ends it."""
        origin, name = self.origin_of(path)
        if not origin:
            return ''
        kind, what, more = origin
        folder = Path(self.session['directory'])
        link = lambda rel: (f'<span class="mono">{escape(rel)}</span>' if self.public or not (folder / rel).is_file()
                            else f'<a class="mono" href="{self.pages.asset(folder / rel)}">{escape(rel)}</a>')
        if kind == 'call':
            call = self.by_number.get(what)
            said = [f'call {self.marker(what)}']
            if call:
                said.append(f'<code>{escape(call["name"])}</code> {escape(str(call.get("kind") or ""))}')
                said += [escape(text) + (' <span class="agent">(set by the agent)</span>' if mine else '')
                         for text, mine in blocks.computed_on(call)[:4]]
            if more == 'copy':
                said.append('the agent\'s copy of the call\'s figure')
        elif kind == 'script':
            said = [f'drawn by {link(what)}']
            if more:
                shown = [self._clean(r) for r in more[:4]]
                said.append('it reads ' + ', '.join(escape(r) for r in shown) + (' …' if len(more) > 4 else ''))
        else:
            said = ['no script in the record made it']
        return f'<span class="src-note">{" · ".join(said)} · <span class="mono">{escape(name)}</span></span>'

    def marker(self, number):
        if number not in self.by_number:
            return f'<span class="m gone" title="not a call of this session">{number}</span>'
        return f'<a class="m" href="#call-{number}" title="call {number}">{number}</a>'

    def markers(self, html):
        """The citations in `html`'s text as markers (the parentheses go; a note after a semicolon stays)."""
        def change(text):
            def one(match):
                return ' ' + ' '.join(self.marker(n) for n in numbers(match[1])) + (f' ({match[2]})' if match[2] else '')
            return CITE_SPACED.sub(one, text)
        return _text_nodes(html, change)

    def _result(self, call):
        """A call's RESULT.md: its place in the session's calls/ when it is there (one copy), else where it is."""
        placed = Path(self.session['directory']) / 'calls' / f'call-{call["number"]}-RESULT.md'
        return placed if placed.is_file() else Path(call['path'])

    def line(self, call):
        """One call in one line, from its record: what it read and how (what the agent set marked), its state, its
        result page. Its problems are said once each above (keep_in_mind), naming the calls."""
        state = (f'<span class="fail">failed</span>: {escape(blocks.failure_text(call))}' if call.get('status') == 'failed'
                 else escape(str(call.get('status') or '')))
        computed = ' · '.join(escape(self._clean(text)) + (' <span class="agent">(set by the agent)</span>' if mine else '')
                              for text, mine in blocks.computed_on(call))
        path = call.get('path')
        where = (f'<a href="{links.call_page(call["number"])}">result</a>' if self.call_pages else
                 '' if not path or not Path(path).is_file() else
                 f'<span class="mono">{escape(Path(path).parent.name)}/RESULT.md</span>' if self.public else
                 f'<a href="{self.pages.asset(self._result(call))}">RESULT.md</a>')
        return (f'<li id="call-{call["number"]}"><span class="m">{call["number"]}</span> <code>{escape(call["name"])}</code> '
                f'{state}' + (f' · {computed}' if computed else '') + (f' · {where}' if where else '') + '</li>')

    def keep_in_mind(self):
        """The problems the library found in the calls, once each, naming them; what to do folded."""
        entries = blocks.keep_in_mind(self.calls)
        if not entries:
            return ''
        items = ''.join(
            f'<li><b>{escape(e["title"])}</b> ' + ' '.join(self.marker(n) for n in e['calls'])
            + (f'<p>{escape(self._clean(e["text"]))}</p>' if e['text'] else '')
            + (f'<details><summary>What to do</summary><p>{escape(self._clean(e["action"]))}</p></details>'
               if e['action'] else '')
            + '</li>' for e in entries)
        return ('<section class="card review" id="keep"><h2>To keep in mind</h2><p class="meta lead">What the library '
                'found in the calls\' records, once each, with the calls it holds for. The agent\'s own account is in '
                f'its answer.</p><ul class="keep">{items}</ul></section>')

    def choices(self):
        """The choices the calls rest on: what the agent set, then the library's rules, then its defaults (folded)."""
        rows = blocks.choices(self.calls, self.session)
        if not rows:
            return ''
        if self.public:
            rows = [{**r, 'value': self._clean(r['value'])} for r in rows]
        main = [r for r in rows if r['who'] != 'default']
        rest = [r for r in rows if r['who'] == 'default']
        out = ['<section class="card review" id="choices"><h2>Choices</h2><p class="meta lead">Where another value '
               'can change the conclusion: what each analysis used and who set it. What the agent set comes first.</p>']
        if main:
            out.append(choice_table(main, self.marker))
        if rest:
            out.append(f'<details{"" if main else " open"}><summary>{len(rest)} more at the library\'s default'
                       f'</summary>{choice_table(rest, self.marker)}</details>')
        return ''.join(out) + '</section>'

    def outside(self):
        """What the agent made with its own code: each script with what it reads and writes, then figures and
        tables no script is recorded for."""
        folder = Path(self.session['directory'])
        if not (folder / 'session.json').is_file():
            return ''
        from hicrun.ui.history import trajectory
        listed = session_folder.files(folder)
        commands = [value for what, value in trajectory(self.session, '') if what == 'command']
        link = lambda name: (f'<span class="mono">{escape(name)}</span>' if self.public else
                             f'<a class="mono" href="{self.pages.asset(listed[name])}">{escape(name)}</a>')
        items = []
        for name, path in listed.items():
            top = name.split('/')[0]
            if top == 'scripts' or (session_folder.kind(path) == 'scripts' and top != 'report'
                                    and not session_folder.is_log(name)):
                reads, writes = session_folder.script_io(path, folder, self.pages.work, listed, commands)
                reads = [self._clean(r) for r in reads]
                said = '; '.join(filter(None, ['reads ' + ', '.join(escape(r) for r in reads) if reads else '',
                                               'writes ' + ', '.join(link(w) for w in writes) if writes else '']))
                items.append(f'<li>{link(name)}' + (f' <span class="meta">{said}</span>' if said else '') + '</li>')
        loose = [name for name, (kind, _, _) in self.pages.origins(self.session).items()
                 if kind == 'agent']
        if loose:
            items.append('<li>No script recorded for ' + ', '.join(link(n) for n in loose) + '</li>')
        if not items:
            return ''
        return ('<section class="card review" id="own"><h2>Made outside the library</h2><p class="meta lead">The '
                'agent\'s own code and what it wrote. No library check ran on these: read them as you would a '
                f'colleague\'s script.</p><ul class="own">{"".join(items)}</ul></section>')

    def build(self, reproduce=''):
        """(the title the agent gave or '', the page's cards)."""
        answers, stopped = self.answers()
        title, out = '', []
        for n, (question, html) in enumerate(answers, 1):
            if n == 1 and (h1 := re.match(r'\s*<h1>(.*?)</h1>', html, re.S)):
                title, html = re.sub(r'<[^>]+>', '', h1[1]).strip(), html[h1.end():]
            asked = (f'<p class="asked"><b>{"Asked" if len(answers) == 1 else f"Question {n}"}:</b> '
                     f'{escape(self._clean(question))}</p>') if question else ''
            out.append(f'<section class="card answer" id="q{n}">{asked}<div class="prose">{html}</div></section>')
        if stopped:
            out.append('<section class="card"><p class="meta">' + '; '.join(
                f'Question {n} was stopped before an answer: “{escape(self._clean(q))}”' for n, q in stopped)
                + '.</p></section>')
        others = [(n, title_, path) for n, (title_, path) in enumerate(self.figures, 1) if n not in self.shown]
        if others:
            grid = ''.join(f'<figure><a href="{self.pages.asset(path)}"><img loading="lazy" src="{self.pages.asset(path)}" '
                           f'alt="{escape(title_)}"{size_attrs(path)}></a><figcaption>{self.source(path)}<b>Figure {n}.</b> '
                           f'{escape(title_)}{self.footnote(path)}</figcaption></figure>'
                           for n, title_, path in others)
            label = 'More figures of this session' if answers else 'Figures'
            out.append(f'<section class="card"><details{"" if answers else " open"}><summary>{label} ({len(others)})'
                       f'</summary><div class="figgrid">{grid}</div></details></section>')
        if self.calls:
            out += [self.keep_in_mind(), self.choices()]
        out.append(self.outside())
        if self.calls:
            out.append('<section class="card calls" id="calls"><h2>Calls</h2><p class="meta lead">From the run\'s '
                       'records: what each read and how, its state.</p><ol class="calllines">'
                       + ''.join(self.line(c) for c in self.calls) + '</ol>' + reproduce + '</section>')
        elif reproduce:
            out.append(f'<section class="card">{reproduce}</section>')
        return title, ''.join(out)


def source_tag(origin, marker=None):
    """Where a figure or table came from, as a small label: a library call (its number linked by `marker`), a script
    of the agent's, or the agent with no script recorded; '' when the record does not say."""
    if not origin:
        return ''
    kind, what = origin[:2]
    if kind == 'call':
        return (f'<span class="src lib">Library · call {marker(what) if marker else what}</span>')
    if kind == 'script':
        return f'<span class="src own">Agent\'s script · {escape(Path(what).name)}</span>'
    return '<span class="src own">Added by the agent</span>'


def choice_table(rows, marker=None):
    """Choices as a table: the analysis and its setting, the value, who set it, what the other value does, the calls
    (a call's own page leaves `marker` out and the column with it)."""
    def why(text):
        first = blocks.first_sentence(text)
        rest = ' '.join(str(text or '').split())[len(first):].strip(' .;:')
        return escape(first) + (f'<details><summary>more</summary>{escape(rest)}</details>' if rest else '')
    mine = ' class="mine"'
    body = ''.join(
        f'<tr{mine if r["who"] in ("agent", "call") else ""}><td><span class="meta">{escape(r["of"] or "")}'
        f'</span> <code>{escape(r["param"] or "")}</code></td><td>{escape(r["value"])}</td>'
        f'<td class="nowrap">{escape(blocks.WHO.get(r["who"], r["who"]))}</td><td>{why(r["decision"])}</td>'
        + (f'<td class="nowrap">{" ".join(marker(n) for n in r["calls"])}</td>' if marker else '') + '</tr>'
        for r in rows)
    head = ('<tr><th>Setting</th><th>Value</th><th>Set by</th><th>What the other value does</th>'
            + ('<th>Calls</th>' if marker else '') + '</tr>')
    return f'<div class="table-scroll"><table class="choice-table"><thead>{head}</thead><tbody>{body}</tbody></table></div>'
