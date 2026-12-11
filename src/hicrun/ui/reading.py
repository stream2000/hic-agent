"""A session's page as a person reads it: the answer the agent wrote, laid out, joined to the run's records.

The agent writes one Markdown section per question (`hic session answer --help` says how): the conclusion first, the
figure it rests on, what was done, what it depends on, each number citing its call as "(call 9)". This module lays the
sections out and joins them to the records (ui.blocks), the same way on the session page and in the report:

- each "(call N)" becomes a small marker that opens call N's record in place (CSS :target, no script);
- a call's record sits at the foot of the first section that cites it (nothing is printed twice): what it read and
  how, the choices set by the agent or a rule, what to keep in mind, its main reading, its files;
- under each figure and table, a line "computed on …" made from the records of the calls it cites (or the call
  whose folder holds the figure);
- a failed call that a later call ran again is the "earlier try" of that call's record, out of every count; a
  caveat of the design several calls share is said once;
- what no section cites (other calls, other figures, questions stopped before an answer, the run as a whole) folds
  into one block at the end;
- "In short" at the top is the first paragraph of each section, as written.

The agent's text is the agent's; everything else here is made from the records (the same records give the same
lines). A cited call that is not in the run log, or a file that is not there, is shown as such."""
import re
import struct
from html import escape
from pathlib import Path

from hicrun import session_folder
from hicrun.ui import blocks
from hicrun.ui.history import read_text

# "(call 9)", "(calls 12–16)", "(calls 4, 5 and 13)", "(see call 7)": the citations the agent writes
CITE = re.compile(r'\(\s*(?:see\s+|from\s+)?calls?\s+(\d+(?:\s*(?:,|;|and|&|–|—|-|to)\s*(?:calls?\s+)?\d+)*)'
                  r'(?:\s*[;:]\s*([^()]*?))?\s*\)', re.I)     # "(call 15; my summary of its table)" keeps its note
CITE_SPACED = re.compile(r'[ \t]*' + CITE.pattern, re.I)
SIDE = re.compile(r'what was done|what (?:it|this|the result) depends on|depends on|what was run|how it was done|'
                  r'how the analysis went', re.I)
DEPENDS = re.compile(r'depends on', re.I)
METHODS = re.compile(r'^\s*methods\b', re.I)
UNTOUCHED = {'code', 'pre', 'a', 'script', 'style', 'svg'}
LONG_TABLE = 6        # body rows shown open; a longer table is folded under its first row of headings
WIDE = 1.6            # a figure wider than this (width / height) takes the whole width, its text below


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


def _png_size(path):
    try:
        with open(path, 'rb') as handle:
            head = handle.read(24)
        if head[:8] == b'\x89PNG\r\n\x1a\n':
            return struct.unpack('>II', head[16:24])
    except OSError:
        pass
    return None


def _strip(html):
    return re.sub(r'\s+', ' ', re.sub(r'<[^>]+>', ' ', html)).strip()


class Reading:
    """The joined page of one session. `pages` renders the Markdown and copies files (ui.Pages); `call_pages`: the
    pages have a page per call to link to (the console), else the record is all there is (the report); `public`: file
    names only, no paths."""

    def __init__(self, pages, session, calls, *, call_pages=True, public=False):
        self.pages, self.session, self.calls = pages, session, calls
        self.call_pages, self.public = call_pages, public
        self.by_number = {c['number']: c for c in calls}
        self.again = blocks.retries(calls)                    # failed call -> the call that ran it again
        self.earlier = {b: a for a, b in self.again.items()}  # that call -> its failed first try
        self.owner = {}                                       # call -> the section whose foot holds its record
        self.cited_files = set()                              # the files the answer shows or links
        self.said_caveats = set()
        # a headless run (it ran to the end; hicrun.setup.ask.RUNS) puts the analysis process first and folds figures
        self.headless = (session.get('run') or (session.get('spec') or {}).get('run')) == 'headless'
        # the session's one numbered list of figures (session_folder.figures: the answer's first), as hic_job gives it
        folder = Path(session['directory'])
        listed = session_folder.figures(folder) if (folder / 'session.json').is_file() else []
        self.numbered = {Path(path).resolve(): n for n, (_, path) in enumerate(listed, 1)}

    def number_of(self, paths):
        """'Figure N. ' for the first of `paths` the session's list numbers, else ''."""
        for path in paths:
            if path and Path(path).resolve() in self.numbered:
                return f'<b>Figure {self.numbered[Path(path).resolve()]}.</b> '
        return ''

    # ---- the answer, as sections ------------------------------------------------------------------------------

    def answers(self):
        """[(question, its answer's HTML)] for each question answered, and [(turn number, question)] of those
        stopped before an answer."""
        session, folder = self.session, self.session['directory']
        turns = session.get('turns') or []
        out, stopped = [], []
        if turns:
            for n, turn in enumerate(turns, 1):
                path = folder / str(turn.get('answer') or f'answer-{n}.md')
                text = read_text(path) if path.is_file() else ''
                if text.strip():
                    out.append((str(turn.get('question') or ''), self._render(path, text)))
                elif n < len(turns) or session.get('status') not in ('running', 'queued'):
                    stopped.append((n, str(turn.get('question') or '')))
            return out, stopped
        html_path = folder / 'answer.html'
        if html_path.is_file() and read_text(html_path).strip():
            return [(str(session.get('question') or ''), self.pages.html_body(html_path))], stopped
        from hicrun.ui.history import answer_body
        path = folder / str(session.get('answer') or 'answer.md')
        text = answer_body(read_text(path)) if path.is_file() else ''
        return ([(str(session.get('question') or ''), self._render(path, text))] if text.strip() else []), stopped

    def _render(self, path, text):
        before = dict(self.pages.files)
        html = self.pages.prose(path, text, paths=True, session=self.session if self.pages.live else None)
        self.cited_files |= set(self.pages.files) - set(before) | set(self.pages.files_used(html))
        return html.removeprefix('<div class="prose">').removesuffix('</div>')

    def sections(self, answers):
        """(the title the agent gave or '', [{heading, question, blocks}]): each answer split at its second-level
        headings; what comes before the first is headed by the question."""
        title, out = '', []
        from hicrun.ui import _blocks
        for question, html in answers:
            parts = _blocks(html)
            current = None
            for block in parts:
                if (h1 := re.match(r'\s*<h1>(.*?)</h1>\s*$', block, re.S)) and not title and not out and current is None:
                    title = _strip(h1[1])
                    continue
                if h2 := re.match(r'\s*<h2>(.*?)</h2>\s*$', block, re.S):
                    current = {'heading': h2[1], 'question': question, 'blocks': []}
                    out.append(current)
                    question = ''             # the question is shown with the first section of its answer
                    continue
                if current is None:
                    if not block.strip():
                        continue
                    current = {'heading': escape(_cut(question, 90)), 'question': question, 'blocks': []}
                    out.append(current)
                    question = ''
                current['blocks'].append(block)
        return title, out

    # ---- markers and records -------------------------------------------------------------------------------------

    def _target(self, number):
        """The record a marker of call `number` opens: a failed first try opens the call that ran it again."""
        return self.again.get(number, number)

    def marker(self, number):
        if number not in self.by_number:
            return f'<span class="m gone" title="not in this run\'s records">{number} not found</span>'
        return f'<a class="m" href="#rec-{self._target(number)}" title="call {number}: its record">{number}</a>'

    def markers(self, html):
        """The citations in `html`'s text as markers (the parentheses go; a marker links to the call's record)."""
        def change(text):
            def one(match):
                return ' ' + ' '.join(self.marker(n) for n in numbers(match[1])) + (f' ({match[2]})' if match[2] else '')
            return CITE_SPACED.sub(one, text)
        return _text_nodes(html, change)

    def record(self, number, back):
        """The record of one call: what it read and how, the choices set by the agent or a rule, what to keep in
        mind, its main reading, its files; a failed first try of it on one line."""
        call = self.by_number[number]
        title = blocks.title_of(call)
        rows = []
        state = 'ok' if call.get('status') == 'ok' else 'failed' if call.get('status') == 'failed' else 'ok'
        own = blocks.own_problems(call)
        rows.append(('Status', f'<span class="fail">failed</span>: {escape(blocks.failure_text(call))}'
                     if state == 'failed' else 'ok' + (f', {len(own)} to keep in mind' if own else '')))
        if number in self.earlier:
            first = self.by_number[self.earlier[number]]
            rows.append(('Earlier try', f'call {first["number"]}, <span class="fail">failed</span>: '
                         f'{escape(blocks.failure_text(first))}; no values. Its settings: '
                         f'{escape(blocks.computed_on_text(first))}'))
        rows.append(('Computed on', self._computed(call)))
        ds = blocks.decisions([call], self.session)
        named = [g for g in ds if g['who'] in ('agent', 'call', 'lab', 'job', 'rule')]
        if named or ds:
            said = [f'{escape(str(g["param"]))}: {escape(blocks.rule_said(g) if g["who"] == "rule" else blocks.plain(g["param"], g["value"]))}'
                    f' ({escape(blocks.WHO[g["who"]][0])}' + (f'; default {escape(str(g["default"]))}' if g['default']
                                                              and g['who'] in ('agent', 'call') else '') + ')'
                    + (f'. {escape(blocks.first_sentence(g["decision"]))}' if g['decision'] else '') for g in named]
            rest = [g for g in ds if g not in named]
            if rest:
                said.append(f'{len(rest)} more at the library\'s default: '
                            + escape(', '.join(blocks.plain(g['param'], g['value']) for g in rest)))
            rows.append(('Choices', '<br>'.join(said)))
        for p in own:
            rows.append(('<span class="warn">To keep in mind</span>', escape(f'{blocks.problem_title(p)}. '
                                                                            f'{blocks.problem_said(p)}')))
        carried = [p for p in (call.get('detail') or {}).get('problems') or [] if p.get('carried')
                   and p.get('kind') != 'failed jobs']
        froms = blocks.inputs(call)
        if carried and froms:
            rows.append(('Carries', 'the note of ' + ' '.join(self.marker(n) for n in froms) + ' on what it read'))
        reading, meaning = blocks.main_reading(call)
        if reading:
            rows.append(('Main reading', escape(reading) + (f'<br><span class="meaning">{escape(reading.split(":")[0].split()[0])}: '
                                                            f'{escape(meaning)}</span>' if meaning else '')))
        rows.append(('Files', self._files(call)))
        body = ''.join(f'<dt>{k}</dt><dd>{v}</dd>' for k, v in rows if v)
        return (f'<div class="rec" id="rec-{number}"><a class="close" href="#{back}">close</a>'
                f'<h4>Call {number} · <code>{escape(call["name"])}</code>'
                + (f' <span class="what">{escape(title)}</span>' if title else '') + f'</h4><dl>{body}</dl></div>')

    def _computed(self, call):
        return ' · '.join(escape(text) + (' <span class="agent">(set by the agent)</span>' if mine else '')
                          for text, mine in blocks.computed_on(call)) or '—'

    def _files(self, call):
        path = call.get('path')
        if not path:
            return ''
        name = escape(f'{path.parent.parent.name}/{path.parent.name}/{path.name}')
        if self.call_pages:
            return f'<a href="call-{call["number"]}.html">Open call {call["number"]} →</a> (its result, tables, figures)'
        if self.public:
            return f'<span class="mono">{name}</span>'
        return f'<a href="{self.pages.asset(path)}">{name}</a>'

    def chip(self, number):
        call = self.by_number[number]
        own = blocks.own_problems(call)
        state = ('<span class="fail">failed</span>' if call.get('status') == 'failed'
                 else f'<span class="warn">{len(own)} to keep in mind</span>' if own else '<span class="ok">ok</span>')
        retry = ' <span class="meta">(retry of ' + str(self.earlier[number]) + ')</span>' if number in self.earlier else ''
        return (f'<a class="rchip" href="#rec-{number}"><span class="no">{number}</span>{escape(call["name"])} · '
                f'{state}{retry}</a>')

    def foot(self, owned, anchor, label='Records behind this answer'):
        """The chips of the calls a section owns, the caveat of the design they share (once), their records."""
        if not owned:
            return ''
        caveat = ''
        for c in blocks.caveats(self.calls):
            key = c['title']
            if key in self.said_caveats or not set(c['calls']) & set(owned):
                continue
            self.said_caveats.add(key)
            caveat += (f'<p class="shared"><span class="warn">Holds for {blocks.calls_word(c["calls"])}:</span> '
                       f'{escape(c["title"].lower())}. {escape(c["said"])}</p>')
        return (f'<div class="recs"><span class="lab">{escape(label)}</span>'
                + ''.join(self.chip(n) for n in owned) + caveat
                + ''.join(self.record(n, anchor) for n in owned) + '</div>')

    # ---- a section, laid out ----------------------------------------------------------------------------------------

    def figure(self, block, following):
        """A paragraph that holds only images, as a figure: the images, their caption (the alt text, its citations as
        markers) and the line of what the cited calls computed on."""
        images = re.findall(r'<img src="([^"]*)" alt="([^"]*)">', block)
        alts = ' '.join(alt for _, alt in images)
        numbers_ = cited(alts)
        paths = [self.pages.path_of(src) for src, _ in images]
        if not numbers_:
            numbers_ = [c['number'] for p in paths if p for c in self.calls
                        if c.get('path') and Path(p).is_relative_to(c['path'].parent)]
        if not numbers_ and following and following.lstrip().startswith('<p'):
            numbers_ = cited(following)
        size = next((s for s in (_png_size(p) for p in paths if p) if s), None)
        wide = bool(size and size[1] and size[0] / size[1] > WIDE)
        caption = self.number_of(paths) + (self.markers(escape(alts)) if alts else '')
        html = (f'<figure>' + ''.join(f'<a href="{src}"><img loading="lazy" src="{src}" alt="{alt}"></a>'
                                      for src, alt in images)
                + (f'<figcaption>{caption}</figcaption>' if caption else '') + self.computed_line(numbers_)
                + '</figure>')
        return html, wide

    def computed_line(self, numbers_):
        known = [n for n in dict.fromkeys(self._target(n) for n in numbers_) if n in self.by_number]
        if not known:
            return ''
        return ('<p class="computed"><span class="lab">Computed on</span> ' + '<br>'.join(
            f'{self.marker(n)} <code>{escape(self.by_number[n]["name"])}</code>: {self._computed(self.by_number[n])}'
            for n in known[:4]) + (f'<br>and {len(known) - 4} more calls' if len(known) > 4 else '') + '</p>')

    def table(self, block, before, after):
        # the calls a table cites, else those of the paragraph that introduces it, else of the one after it
        numbers_ = cited(block) or (cited(before) if before.lstrip().startswith('<p') else []) \
            or (cited(after) if after.lstrip().startswith('<p') else [])
        rows = block.count('<tr>') - 1
        html = self.markers(block)
        if rows > LONG_TABLE:
            heads = [_strip(h) for h in re.findall(r'<th[^>]*>(.*?)</th>', block, re.S)][:4]
            html = (f'<details class="tablefold"><summary>Table: {escape(", ".join(heads))}… ({rows} rows)</summary>'
                    + html + '</details>')
        return html + self.computed_line(numbers_)

    def section(self, index, section):
        if self.headless:
            return self.process_section(index, section)
        anchor = f'q{index}'
        blocks_ = section['blocks']
        first = next((i for i, b in enumerate(blocks_) if b.lstrip().startswith('<p') and '<img' not in b), None)
        conclusion = blocks_[first].strip() if first is not None else ''
        rest = [b for i, b in enumerate(blocks_) if i != first]
        figure, wide, side, other = '', False, [], []
        in_side = False
        for i, block in enumerate(rest):
            nxt = rest[i + 1] if i + 1 < len(rest) else ''
            prev = rest[i - 1] if i else ''
            if re.match(r'\s*<h3>', block):
                in_side = bool(SIDE.search(_strip(block)))
                (side if in_side else other).append(self.markers(block))
                continue
            if re.fullmatch(r'\s*<p>\s*(?:<img [^>]*>\s*)+</p>\s*', block):
                html, is_wide = self.figure(block, nxt)
                if not figure and not in_side:
                    figure, wide = html, is_wide
                else:
                    other.append(html)
                continue
            if '<table' in block:
                (side if in_side else other).append(self.table(block, prev, nxt))
                continue
            (side if in_side else other).append(self.markers(block))
        from hicrun.ui import highlight
        asked = _cut(section['question'], 220)
        head = (f'<h2>{section["heading"]}</h2>' + (f'<p class="asked"><b>Asked:</b> {escape(asked)}</p>' if asked else '')
                + (f'<div class="conclusion">{highlight(self.markers(conclusion))}</div>' if conclusion else ''))
        parts = []                  # each heading with what follows it, kept together
        for block in side:
            if block.lstrip().startswith('<h3') or not parts:
                parts.append([])
            parts[-1].append(block)
        side_html = ''.join(f'<div class="part">{"".join(p)}</div>' for p in parts)
        if figure and side and not wide:
            body = (f'<div class="reading"><div class="main">{figure}</div><div class="side">{side_html}</div></div>')
        else:
            body = figure + (f'<div class="side wide">{side_html}</div>' if side else '')
        body += ''.join(other)
        return anchor, head, body, conclusion

    def process_section(self, index, section):
        """A section of a headless run: the conclusion, then the analysis process (the agent's steps in order, then
        the calls of the section in order from the records: what each computed on, what the agent set, what to keep in
        mind), then what it depends on; its figures folded at the end."""
        anchor = f'q{index}'
        blocks_ = section['blocks']
        first = next((i for i, b in enumerate(blocks_) if b.lstrip().startswith('<p') and '<img' not in b), None)
        conclusion = blocks_[first].strip() if first is not None else ''
        rest = [b for i, b in enumerate(blocks_) if i != first]
        process, depends, figures = [], [], []
        target = process
        for i, block in enumerate(rest):
            nxt = rest[i + 1] if i + 1 < len(rest) else ''
            prev = rest[i - 1] if i else ''
            if re.match(r'\s*<h3>', block):
                target = depends if DEPENDS.search(_strip(block)) else process
                target.append(self.markers(block))
            elif re.fullmatch(r'\s*<p>\s*(?:<img [^>]*>\s*)+</p>\s*', block):
                figures.append(self.figure(block, nxt)[0])
            elif '<table' in block:
                target.append(self.table(block, prev, nxt))
            else:
                target.append(self.markers(block))
        owned = sorted(n for n, i in self.owner.items() if i == index)
        steps = ''.join(f'<li>{self.marker(n)} <code>{escape(self.by_number[n]["name"])}</code>: {self._computed(self.by_number[n])}'
                        + self._step_notes(n) + '</li>' for n in owned)
        if steps:
            process.append('<div class="steps"><p class="lab">The calls, in order (from the records)</p>'
                           f'<ol class="callsteps">{steps}</ol></div>')
        from hicrun.ui import highlight
        asked = _cut(section['question'], 220)
        head = (f'<h2>{section["heading"]}</h2>' + (f'<p class="asked"><b>Asked:</b> {escape(asked)}</p>' if asked else '')
                + (f'<div class="conclusion">{highlight(self.markers(conclusion))}</div>' if conclusion else ''))
        body = (f'<div class="process">{"".join(process)}</div>' + (f'<div class="depends">{"".join(depends)}</div>'
                                                                     if depends else '')
                + (f'<details class="figfold"><summary>Figures ({len(figures)})</summary>{"".join(figures)}</details>'
                   if figures else ''))
        return anchor, head, body, conclusion

    def _step_notes(self, number):
        """A call's step in the process, from its record: a failed first try, the choices set by the agent or a rule,
        what to keep in mind."""
        call = self.by_number[number]
        notes = []
        if number in self.earlier:
            first = self.by_number[self.earlier[number]]
            notes.append(f'run again after call {first["number"]} failed ({escape(blocks.failure_text(first))})')
        chosen = [g for g in blocks.decisions([call], self.session) if g['who'] in ('rule', 'lab', 'job')]
        if chosen:
            notes.append('library rule: ' + escape('; '.join(f'{g["param"]} {blocks.rule_said(g)}' if g['who'] == 'rule'
                                                             else f'{g["param"]} {blocks.plain(g["param"], g["value"])}'
                                                             for g in chosen)))
        notes += [f'<span class="warn">keep in mind</span>: {escape(blocks.problem_title(p))}'
                  for p in blocks.own_problems(call)]
        return ('<br><span class="meta">' + ' · '.join(notes) + '</span>') if notes else ''

    # ---- the page ------------------------------------------------------------------------------------------------------

    def build(self, others=(), run_lines=True, reproduce=''):
        """(title the agent gave or '', the page's cards HTML). `others`: [(item, paths)] of the figures the run drew
        (ui.Pages.figure_items entries with the files each shows), those the answer does not show folded at the end."""
        answers, stopped = self.answers()
        title, sections = self.sections(answers)
        reading = [s for s in sections if not METHODS.match(_strip(s['heading']))]
        methods = [s for s in sections if METHODS.match(_strip(s['heading']))]
        # who owns which record: the first section that cites a call (a failed first try goes with its retry)
        for index, section in enumerate(reading, 1):
            for n in cited(''.join(section['blocks'])):
                n = self._target(n)
                if n in self.by_number:
                    self.owner.setdefault(n, index)
        cards, short = [], []
        for index, section in enumerate(reading, 1):
            anchor, head, body, conclusion = self.section(index, section)
            owned = sorted(n for n, i in self.owner.items() if i == index)
            cards.append(f'<section class="card qsec" id="{anchor}">{head}{body}{self.foot(owned, anchor)}</section>')
            if conclusion:
                short.append(f'<li>{_strip_markers(self.markers(conclusion))} <a class="go" href="#{anchor}">'
                             f'{_strip(section["heading"])} →</a></li>')
        out = []
        if len(short) > 1:
            out.append('<section class="card short"><h2>In short</h2><ol>' + ''.join(short) + '</ol></section>')
        out += cards
        if methods:
            out.append('<section class="card methods" id="methods"><h2>Methods</h2><details><summary>'
                       + escape(_strip(methods[0]['heading'])) + ' (written by the agent)</summary>'
                       + ''.join(self.markers(b) for s in methods for b in s['blocks']) + '</details></section>')
        out.append(self.rest(stopped, others, run_lines, reproduce, bool(reading)))
        return title, ''.join(out)

    def rest(self, stopped, others, run_lines, reproduce, answered):
        """The fold at the end: the calls no section cites, the failures run again, questions stopped before an
        answer, the figures the answer does not show, the run as a whole, how to reproduce it."""
        unused = [c['number'] for c in self.calls if c['number'] not in self.owner and c['number'] not in self.again]
        parts = []
        if unused:
            label = 'Not used by any answer' if answered else 'Calls'
            parts.append(f'<details{" open" if not answered else ""}><summary>{label}: '
                         f'{len(unused)} call{"" if len(unused) == 1 else "s"}</summary>'
                         + self.foot(unused, 'rest', 'Records') + '</details>')
        if self.again:
            parts.append('<p class="meta">' + escape(
                f'{blocks.calls_text(self.again).capitalize()} failed and {"was" if len(self.again) == 1 else "were"} run again as '
                f'{blocks.calls_text(self.again.values())}; each failure is on the record of the call that ran it '
                'again.') + '</p>')
        if stopped:
            parts.append('<p class="meta">' + '; '.join(
                f'Question {n} was stopped before an answer: “{escape(_cut(q, 120))}”' for n, q in stopped) + '.</p>')
        cited_files = set(map(str, self.cited_files))
        unseen = lambda paths: not set(map(str, paths)) & cited_files
        numbered = lambda o: ((o[0][0], o[0][1], self.number_of(o[1]) + o[0][2]), o[1])
        others, shown, k = list(others), [], 0
        while k < len(others):               # a set's heading (('set', n)) stays when a figure of its set does
            item, paths = others[k]
            if isinstance(paths, tuple) and paths[:1] == ('set',):
                members = [numbered(o) for o in others[k + 1:k + 1 + paths[1]] if unseen(o[1])]
                shown += [(item, None), *members] if members else []
                k += 1 + paths[1]
                continue
            if unseen(paths):
                shown.append(numbered((item, paths)))
            k += 1
        if shown:
            from hicrun.ui import Pages
            count = sum(1 for _, paths in shown if paths is not None)
            parts.append(f'<details><summary>Other figures the run drew ({count})</summary>'
                         + Pages.figure_grid([item for item, _ in shown]) + '</details>')
        if run_lines:
            parts.append('<details><summary>The run as a whole</summary><ul class="runlines">' + ''.join(
                f'<li>{escape(line)}</li>' for line in blocks.summary(self.session, self.calls, on_records=True)) + '</ul></details>')
        if reproduce:
            parts.append(reproduce)
        if not parts:
            return ''
        title = 'Calls no answer uses, and the run as a whole' if answered else 'What was run'
        return (f'<section class="card rest" id="rest"><h2>{title}</h2><p class="meta lead">Made by hic from the run\'s '
                'records.</p>' + ''.join(parts) + '</section>')

    def facts(self):
        """The header's line of counts: calls, how they ended (failures run again said as such), caveats once."""
        total, keep, failed, again = blocks.counts(self.calls)
        if not total:
            return ''
        bits = (['headless run (to the end, no questions)'] if self.headless else []) + [f'{total} call{"" if total == 1 else "s"}']
        if failed:
            bits.append(f'<span class="fail">{failed} failed, not run again</span>')
        elif again:
            bits.append(f'every analysis finished ({again} failed on the first try and '
                        f'{"was" if again == 1 else "were"} run again)')
        if keep:
            bits.append(f'<span class="warn">{keep} with something to keep in mind</span>')
        return ' · '.join(bits)


def _strip_markers(html):
    return re.sub(r' ?<a class="m"[^>]*>\d+</a>', '', html)


def _cut(text, n):
    text = ' '.join(str(text or '').split())
    return text if len(text) <= n else text[:n].rsplit(' ', 1)[0] + ' …'
