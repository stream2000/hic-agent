"""A session's page as a person reads it: the answer the agent wrote, as it wrote it, then the run's records.

The answer is rendered as Markdown and not rearranged (the agent writes the order a reader needs:
`hic session answer --help`). Three things are added to it, all made from the records:

- "(call 9)", "(calls 12–16)" become small markers linking to the call's line below;
- a picture it shows gets its number in the session's one list of figures (session_folder.figures: the files of the
  session's figures/, which hic_job, the Figures tab and the zip read too);
- below the answer, the session's other figures, then one line per call: what it read and how (the settings the
  agent set marked), its state, its problems, its result page.

A session with calls and no answer (calls made through hic_run) shows its figures and its calls. A question is said to
be stopped only when the session's record says so."""
import re
from html import escape
from pathlib import Path

from hicrun import session_folder
from hicrun.ui import blocks
from hicrun.ui.history import read_text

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
        self.figures = session_folder.figures(folder) if (folder / 'session.json').is_file() else []
        self.shown = set()            # the figures of the list the answer shows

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
            n = self.number_of(self.pages.path_of(src))
            out.append(f'<figure><a href="{src}"><img loading="lazy" src="{src}" alt="{alt}"></a><figcaption>'
                       + (f'<b>Figure {n}.</b> ' if n else '') + f'{alt}</figcaption></figure>')
        return ''.join(out)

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
        """One call in one line, from its record: what it read and how, its state, its problems, its result page."""
        state = (f'<span class="fail">failed</span>: {escape(blocks.failure_text(call))}' if call.get('status') == 'failed'
                 else escape(str(call.get('status') or '')))
        problems = [blocks.problem_title(p) for p in (call.get('detail') or {}).get('problems') or []
                    if p.get('kind') != 'failed jobs' and not p.get('carried')]
        computed = ' · '.join(escape(text) + (' <span class="agent">(set by the agent)</span>' if mine else '')
                              for text, mine in blocks.computed_on(call))
        path = call.get('path')
        where = (f'<a href="call-{call["number"]}.html">result</a>' if self.call_pages else
                 '' if not path or not Path(path).is_file() else
                 f'<span class="mono">{escape(Path(path).parent.name)}/RESULT.md</span>' if self.public else
                 f'<a href="{self.pages.asset(self._result(call))}">RESULT.md</a>')
        return (f'<li id="call-{call["number"]}"><span class="m">{call["number"]}</span> <code>{escape(call["name"])}</code> '
                f'{state}' + (f' · {computed}' if computed else '')
                + (f' · <span class="warn">{escape("; ".join(problems))}</span>' if problems else '')
                + (f' · {where}' if where else '') + '</li>')

    def build(self, reproduce=''):
        """(the title the agent gave or '', the page's cards)."""
        answers, stopped = self.answers()
        title, out = '', []
        for n, (question, html) in enumerate(answers, 1):
            if n == 1 and (h1 := re.match(r'\s*<h1>(.*?)</h1>', html, re.S)):
                title, html = re.sub(r'<[^>]+>', '', h1[1]).strip(), html[h1.end():]
            asked = (f'<p class="asked"><b>{"Asked" if len(answers) == 1 else f"Question {n}"}:</b> '
                     f'{escape(question)}</p>') if question else ''
            out.append(f'<section class="card answer" id="q{n}">{asked}<div class="prose">{html}</div></section>')
        if stopped:
            out.append('<section class="card"><p class="meta">' + '; '.join(
                f'Question {n} was stopped before an answer: “{escape(q)}”' for n, q in stopped) + '.</p></section>')
        others = [(n, title_, path) for n, (title_, path) in enumerate(self.figures, 1) if n not in self.shown]
        if others:
            grid = ''.join(f'<figure><a href="{self.pages.asset(path)}"><img loading="lazy" src="{self.pages.asset(path)}" '
                           f'alt="{escape(title_)}"></a><figcaption><b>Figure {n}.</b> {escape(title_)}</figcaption></figure>'
                           for n, title_, path in others)
            label = 'More figures of this session' if answers else 'Figures'
            out.append(f'<section class="card"><details{"" if answers else " open"}><summary>{label} ({len(others)})'
                       f'</summary><div class="figgrid">{grid}</div></details></section>')
        if self.calls:
            out.append('<section class="card calls" id="calls"><h2>Calls</h2><p class="meta lead">From the run\'s '
                       'records: what each read and how, its state and problems.</p><ol class="calllines">'
                       + ''.join(self.line(c) for c in self.calls) + '</ol>' + reproduce + '</section>')
        elif reproduce:
            out.append(f'<section class="card">{reproduce}</section>')
        return title, ''.join(out)
