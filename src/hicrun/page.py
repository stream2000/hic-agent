"""The decision page of a query: what the call found as three kinds of keyed records, and the files rendered from them.

  Gate     a problem of a hard kind (HARD: failed jobs, left out, balance, resolution, depth, validity, design): it says
           whether a reading can be used as it is or the call is to be run again. Built by gate() (result.problem with
           the kind checked and the facts as data). The call's Problems section holds gates only.
  Reading  one row of a Result table: a label of eight words or so, its value (with the numbers it rests on) and,
           where the call tests it, the test against the samples' own variation (`against`). `note` is the full line
           for the report (method, every listed value); the page gives the label and the value only.
  Fork     a reading read two or more ways (`branches`, each with its numbers). `status='open'` when the branches lead
           to another conclusion (a sign, an order, presence, or a magnitude out of the samples' own spread): it stands
           right under the readings it splits, numbered F1..Fk in page order. `status='settled'` when the branches lead
           to another conclusion but this call's data choose one (`chosen`, for the reason `why`: one branch compares
           other things, as orthogonal vectors): one line of the settled section, the other branch's numbers kept.
           `status='agree'` when every branch leads to the same conclusion: one line of the agree section, with the key
           numbers of each branch. A branch may name its conclusion (`conclusion`: a direction, a sign, an order);
           branches of an agree fork whose conclusions differ are refused (open or settled, never agree). `reads` names
           the step problems (kind, object, measure) the fork reads both ways: they leave the call's Problems and the
           report gives each in full under the fork. `facts` are data the branches rest on (no verdict); `choose_by`
           what the choice between the branches turns on (the decision text of the parameter or the definition).

A text of a gate, a reading or a fork may name a fork by its key as {F:<key>}: the page writes its number (F2), or
'settled' / 'agree' for a settled or agree fork. Every record has a key, unique in the call: one fact is written once, and named by key
elsewhere.

Three renderings of the same records (no other text, so the three never disagree):
  L0  RESULT.md, printed whole on stdout (page()): the status line with both counts, Problems (gates, two lines each,
      self-contained: no text depends on another call), Choices in one line, Result (design line, a table per section,
      the open forks under it, the agree section) and one line of More.
  L1  REPORT.md (report()): every record in full (notes, the step problems each fork reads, each gate's steps), the
      steps and their result files, then the query's own detail (every listed value, every table).
  L2  values.tsv, the steps' tables and steps.tsv (one row per step: its measure, status and result file).

The run log line and PROBLEMS.md read the same records (hicrun.runlog): the open forks are counted on the run log
line and gathered over the run's calls in PROBLEMS.md.

A measure and a comparison are read the same way (flat()): their Problems hold the gates only (the hard kinds); each
'depends on choice' they find (a beside or across reading set against the main one, a declared fork) is an open fork
under their Result lines (fork_of_problem), and a beside reading set against the main one with no difference is one
agree line."""
import re

from . import config, result as rs

HARD = tuple(k for k in rs.KINDS if k != 'depends on choice')
REF = re.compile(r'\{F:([^{}]+)\}')
FORK_ACTION = 'Forks: give the branch the question asks for and say why, or each branch with its numbers.'
DEFAULT_COLUMNS = ('value', 'against the samples\' own variation')
OTHER_FORKS = 'forks the steps found'


def _clean(text):
    return ' '.join(str(text or '').split())


def gate(kind, object, text, means='', action='', n=None, of=None, unit='', items=(), measure='', facts=None,
         table='', reads=()):
    """A problem of a hard kind (HARD): `text` says what this call found, with its numbers; `means` what it means for
    the readings (the page gives its first clause, the report all of it); `action` what can be done (a registered
    parameter value or call); `facts` {name: value} the numbers as data (for scripts: QueryResult.gates); `table` the
    file that lists every object; `reads` [(kind, object, measure)] of step 'depends on choice' problems this gate
    makes moot (a choice about readings the gate says not to read): the report gives them under the gate, and they
    open no fork of their own."""
    if kind not in HARD:
        raise ValueError(f'gate: {kind!r} is no hard kind ({", ".join(HARD)}); a reading read two ways is a fork')
    reads = [tuple(r) for r in reads]
    if any(len(r) != 3 or r[0] != 'depends on choice' for r in reads):
        raise ValueError(f'gate reads (kind, object, measure) of \'depends on choice\' step problems only: {reads}')
    out = rs.problem(kind, object, text, means, action, n=n, of=of, unit=unit, items=items, measure=measure)
    out['facts'] = dict(facts or {})
    out['table'] = str(table or '')
    out['reads'] = reads
    return out


def reading(label, value, against='', section='', key=None, note='', table=''):
    """One row of a Result table (see the module docstring). `key` defaults to '<section>:<label>'."""
    label = _clean(label)
    if not label:
        raise ValueError('reading: a label is needed')
    return {'record': 'reading', 'key': str(key or f'{section}:{label}'), 'section': _clean(section), 'label': label,
            'value': _clean(value), 'against': _clean(against), 'note': _clean(note), 'table': str(table or '')}


STATUSES = ('open', 'settled', 'agree')


def fork(by, changes, branches, facts=(), choose_by='', status='open', section='', key=None, reads=(), note='',
         table='', chosen='', why=''):
    """A reading read two or more ways (see the module docstring). `by`: what differs between the branches (a
    parameter, an axis, a test, a class set); `changes`: which conclusion the branches can move; `branches`:
    [(name, value)], [(name, value, conclusion)] or [{'name', 'value', 'conclusion'}]; `reads`: [(kind, object,
    measure)] of step problems this fork reads both ways (only rs.CHECKABLE kinds: a validity or a fact of the maps
    always reaches Problems). `chosen` and `why` (status 'settled'): the branch this call's data choose and the reason,
    with its numbers."""
    if status not in STATUSES:
        raise ValueError(f"fork: status is one of {STATUSES}, got {status!r}")
    got = []
    for b in branches or ():
        if isinstance(b, dict):
            name, value, said = b.get('name'), b.get('value'), b.get('conclusion', '')
        else:
            name, value, said = (tuple(b) + ('',))[:3]
        got.append({'name': _clean(name), 'value': _clean(value), 'conclusion': _clean(said)})
    said = {b['conclusion'] for b in got if b['conclusion']}
    if status == 'agree' and len(said) > 1:
        raise ValueError(f'fork {by!r}: the branches reach other conclusions ({", ".join(sorted(said))}): an agree '
                         "fork's conclusion does not move; give it status 'open', or 'settled' with the branch the "
                         'data choose and why')
    if status == 'settled' and (_clean(chosen) not in {b['name'] for b in got} or not _clean(why)):
        raise ValueError(f'fork {by!r}: a settled fork names the branch the data choose (chosen=, one of the branch '
                         'names) and why')
    for r in reads or ():
        if len(r) != 3 or r[0] not in rs.CHECKABLE:
            raise ValueError(f'fork: reads holds (kind, object, measure) of a {rs.CHECKABLE} step problem, got {r!r}')
    facts = [facts] if isinstance(facts, str) else list(facts or ())
    return {'record': 'fork', 'key': str(key or f'{section}:{_clean(by)}'), 'by': _clean(by),
            'changes': _clean(changes), 'branches': got, 'facts': [_clean(f) for f in facts if _clean(f)],
            'choose_by': _clean(choose_by), 'status': status, 'section': _clean(section),
            'reads': [tuple(str(x) for x in r) for r in reads or ()], 'note': _clean(note), 'table': str(table or ''),
            'chosen': _clean(chosen), 'why': _clean(why), 'read_problems': []}


def is_page(out):
    """Whether a QueryResult is given as records (gates, readings, forks) rather than an answer block."""
    return bool(getattr(out, 'readings', None) or getattr(out, 'forks', None) or getattr(out, 'gates', None) is not None)


def check_keys(readings, forks):
    seen = {}
    for r in list(readings) + list(forks):
        if r['key'] in seen:
            raise ValueError(f'two records share the key {r["key"]!r}: one fact is one record')
        seen[r['key']] = r


# ------------------------------------------------------------------------------------------------------- layout

def layout(readings, forks):
    """[(section, readings, open forks)] in the order the sections first appear (readings first, then forks of a
    section with no reading; open forks with no section last, under OTHER_FORKS), and the settled and agree forks (one
    list, settled first). Numbers the open forks F1..Fk in that order (fork['id'])."""
    order = list(dict.fromkeys([r['section'] for r in readings] + [f['section'] for f in forks
                                                                    if f['status'] == 'open' and f['section']]))
    sections = [(s, [r for r in readings if r['section'] == s],
                 [f for f in forks if f['status'] == 'open' and f['section'] == s]) for s in order]
    loose = [f for f in forks if f['status'] == 'open' and not f['section']]
    if loose:
        sections.append((OTHER_FORKS, [], loose))
    k = 0
    for _, _, fs in sections:
        for f in fs:
            k += 1
            f['id'] = f'F{k}'
    rest = [f for f in forks if f['status'] == 'settled'] + [f for f in forks if f['status'] == 'agree']
    for f in rest:
        f['id'] = f['status']
    return sections, rest


def resolve(text, forks):
    """{F:<key>} named in a text, written as the fork's number (or 'settled', 'agree'); a key no fork has stays as it
    is."""
    ids = {f['key']: f.get('id') for f in forks}
    return REF.sub(lambda m: ids.get(m.group(1)) or m.group(0), str(text or ''))


def open_forks(forks):
    return [f for f in forks if f['status'] == 'open']


def status(gates, forks, failed=False):
    """'ok', or '<g> problem(s), <f> open fork(s)' (both counts whenever either is not 0), or 'failed'."""
    if failed:
        return 'failed'
    g, f = len(gates), len(open_forks(forks))
    if not g and not f:
        return 'ok'
    return f'{g} problem' + ('s' if g != 1 else '') + f', {f} open fork' + ('s' if f != 1 else '')


def heading(kind, name, gates, forks):
    f = len(open_forks(forks))
    return f'# {kind} {name}: {status(gates, forks)}' + (f' (F1-F{f} in Result)' if f > 1 else
                                                         ' (F1 in Result)' if f == 1 else '')


# --------------------------------------------------------------------------------------------------------- L0

def _cell(text):
    return str(text or '').replace('|', '/').strip()


def gate_lines(gates, forks, full=False):
    """Problems: each gate in two lines (head with the numbers and the first clause of what it means; the action), self-
    contained. A gate carried from an input with the same counts there is one line pointing to the input's result.
    `full` (the report): every sentence of what it means, and the steps it came from."""
    lines = []
    for i, p in enumerate(gates, 1):
        count = rs._count_text(p)
        items = p.get('items') or []
        shown = (': ' + ', '.join(map(str, items[:rs.SHOWN_ITEMS])) + (f', +{len(items) - rs.SHOWN_ITEMS} more'
                                                                       if len(items) > rs.SHOWN_ITEMS else '')) if items else ''
        if rs.pointer(p) and not full:
            where = '; '.join(f'run log line {v["entry"]}, {v["result"]}' if v.get('entry') else v['result']
                              for v in p['via'][:2])
            lines.append(f'{i}. {p["kind"].capitalize()} ({p["object"]}{count}{shown}): the same problem as in its '
                         f'input, written in full there ({where}).')
            continue
        means = p.get('means') or ''
        if means and not full:
            means = rs.first_clause(means)
        head = f'{i}. {p["kind"].capitalize()} ({p["object"]}{count}{shown}). {resolve(p["text"], forks)}'
        if means:
            head = head.rstrip() + ('' if head.rstrip().endswith('.') else '.') + f' {means[0].upper()}{means[1:]}' \
                + ('' if means.endswith('.') else '.')
        lines.append(head)
        action = resolve(p.get('action') or '', forks)
        if action or p.get('table'):
            lines.append(f'   -> {action}' + (f' [{p["table"]}]' if p.get('table') else ''))
        if full:
            srcs = [s for s in p.get('from') or [] if s]
            if srcs:
                lines.append('   From ' + ('this call and ' if '' in (p.get('from') or []) else '') + '; '.join(srcs)
                             + '.')
            if p.get('facts'):
                lines.append('   Facts: ' + ', '.join(f'{k} {v}' for k, v in p['facts'].items()) + '.')
            for q, src in p.get('read_problems') or []:
                lines.append(f'   Makes moot the step problem {q["kind"]}, {q["object"]}{rs._count_text(q)} '
                             f'({q.get("measure") or "the maps"}; {src}): {rs._said(q)}')
    return lines


def choices_line(choices):
    """The Choices section in one line: the values the caller set, then the decisions at their default."""
    mine = [c for c in choices if c.get('how') == 'changed']
    default = [c for c in choices if c.get('how') == 'default']
    rest = [c for c in choices if c not in mine and c not in default]
    val = lambda c: c['value'] if isinstance(c['value'], str) else repr(c['value'])
    parts = []
    if mine:
        parts.append(', '.join(f'{c["param"]}={val(c)}' for c in mine) + ' (yours)')
    if default:
        parts.append(', '.join(f'{c["param"]}={val(c)}' for c in default) + ' (default, a decision)')
    parts += [c['text'] for c in rest]
    return '; '.join(parts)


def _table(section, rows, columns):
    col2, col3 = columns
    third = any(r['against'] for r in rows)
    out = ['| reading | ' + col2 + (f' | {col3}' if third else '') + ' |', '|---|---|' + ('---|' if third else '')]
    for r in rows:
        out.append(f'| {_cell(r["label"])} | {_cell(r["value"])}' + (f' | {_cell(r["against"])}' if third else '') + ' |')
    return out


def fork_lines(f, forks, full=False):
    """An open fork: '<id> open: <by> -> <changes>', a branch per line with its numbers (and its conclusion in brackets
    where the branch names one), its facts and what the choice turns on. `full` (the report): its note and the step problems it reads, in full."""
    out = [f'{f["id"]} open: {f["by"]}' + (f' -> {f["changes"]}' if f['changes'] else '')]
    bs = f['branches']
    width = max((len(b['name']) for b in bs), default=0) + 1
    for i, b in enumerate(bs):
        mark = '`-' if i == len(bs) - 1 else '|-'
        said = f' [{b["conclusion"]}]' if b.get('conclusion') and b['conclusion'] not in b['value'] else ''
        out.append(f'  {mark} {(b["name"] + ":").ljust(width)} {resolve(b["value"], forks)}{said}'.rstrip())
    for fact in f['facts']:
        out.append(f'  facts: {resolve(fact, forks)}')
    if f['choose_by']:
        out.append(f'  choose by: {resolve(f["choose_by"], forks)}')
    if f.get('table'):
        out[-1] += f' [{f["table"]}]'
    if full:
        out += _fork_detail(f, forks)
    return out


def _branch_text(b, forks):
    return (f'{b["name"]} {resolve(b["value"], forks)}'.strip()
            + (f' [{b["conclusion"]}]' if b.get('conclusion') and b['conclusion'] not in b['value'] else ''))


def agree_line(f, forks):
    """One line of the agree section: what was read both ways and the key numbers of each branch."""
    bits = '; '.join(_branch_text(b, forks) for b in f['branches'])
    facts = '; '.join(resolve(x, forks) for x in f['facts'])
    return (f'- {f["by"]}' + (f' ({f["changes"]})' if f['changes'] else '') + f': {bits}' + (f'; {facts}' if facts else '')
            + (f' [{f["table"]}]' if f.get('table') else ''))


def settled_line(f, forks):
    """One line of the settled section: the branch the data choose and why, then every branch with its numbers (the
    other branch's conclusion is kept: it is what reading it would say)."""
    bits = '; '.join(_branch_text(b, forks) for b in f['branches'])
    facts = '; '.join(resolve(x, forks) for x in f['facts'])
    return (f'- {f["by"]}: settled: {f["chosen"]} — {resolve(f["why"], forks)}'
            + ('' if f['why'].endswith('.') else '.') + f' Branches: {bits}' + (f'; {facts}' if facts else '')
            + (f' [{f["table"]}]' if f.get('table') else ''))


SETTLED_HEAD = '### settled (read two ways; the conclusion moves, and this call\'s data choose one branch)'
AGREE_HEAD = '### agree (read two ways; the conclusion does not move)'


def rest_lines(rest, forks, full=False):
    """The settled section, then the agree section."""
    out = []
    for status, head, line in (('settled', SETTLED_HEAD, settled_line), ('agree', AGREE_HEAD, agree_line)):
        got = [f for f in rest if f['status'] == status]
        if not got:
            continue
        out.append(head)
        for f in got:
            out.append(line(f, forks))
            if full:
                out += [f'  {x.strip()}' for x in _fork_detail(f, forks)]
        out.append('')
    return out


def _fork_detail(f, forks):
    out = []
    if f.get('note'):
        out.append(f'  note: {resolve(f["note"], forks)}')
    for p, src in f.get('read_problems') or []:
        count = rs._count_text(p)
        out.append(f'  reads the step problem {p["kind"]}, {p["object"]}{count} ({p.get("measure") or "the maps"}; '
                   f'{src}): {rs._said(p)}')
    return out


def result_lines(design, sections, agree, forks, columns=None):
    """The Result section: design line, one table per section with its open forks under it, the fork action once, the
    agree section."""
    out = []
    if design:
        out += [f'Design: {design.removeprefix("Design: ")}', '']
    for title, rows, fs in sections:
        out.append(f'### {title}')
        if rows:
            out += _table(title, rows, (columns or {}).get(title) or DEFAULT_COLUMNS)
        for f in fs:
            out += [''] + fork_lines(f, forks)
        out.append('')
    if open_forks(forks):
        out += [FORK_ACTION, '']
    return out + rest_lines(agree, forks)


def page(kind, name, line2, gates, choices, design, readings, forks, more, columns=None):
    """RESULT.md of a call given as records (L0; printed whole on stdout)."""
    sections, agree = layout(readings, forks)
    out = [heading(kind, name, gates, forks), line2, '']
    if gates:
        out += ['## Problems', *gate_lines(gates, forks), '']
    if choices:
        out += ['## Choices', choices_line(choices), '']
    body = result_lines(design, sections, agree, forks, columns)
    if body:
        out += ['## Result', *body]
    if more:
        out += ['## More', ' - '.join(f'{f} ({what})' if what else f for f, what in more), '']
    out += [config.assets_text()]
    return '\n'.join(out).rstrip() + '\n'


def fork_of_problem(hits):
    """An open fork from a 'depends on choice' problem (`hits`: [(problem, where it was found)], one problem as several
    calls or steps found it): the problem's object (its two readings for a fork of readings) and count, what it moves,
    its text as the fact and its action as what the choice turns on; the problem in full in the report."""
    p = rs.merge([{**h, 'from': [src] if src else []} for h, src in hits])[0]
    count = rs._count_text(p)
    obj = (f'{p["fork"]["base"]} vs {p["fork"]["reading"]}' if p.get('fork') else p['object'])
    f = fork(f'{obj} ({p.get("measure") or "the maps"}{count})', rs.first_clause(p.get('means')) or '',
             [], facts=[p['text']], choose_by=rs.first_clause(p.get('action')) or '',
             key='step:' + ':'.join(map(str, rs.page_key(p))))
    f['read_problems'] = list(hits)
    return f


def _readings_agree(item):
    """A beside reading set against its base row by row with the same sign on every paired row and no other difference
    (presence, evidence across a cut, order)."""
    return (item.get('role') == 'beside' and (item.get('of') or 0) > 0 and item.get('agree') == item.get('of')
            and not any(item.get(k) for k in ('flipped', 'one_sided', 'unsettled', 'presence', 'cut', 'rank_flipped',
                                              'rank_one_sided')))


def agree_forks(readings):
    """The agree forks of a measure: each beside reading set against its base with the same sign on every paired row,
    one line with both readings' values."""
    out = []
    for item in readings or []:
        if not _readings_agree(item):
            continue
        base = next((x for x in readings if x['column'] == item.get('base') and x['where'] == item.get('base_where')
                     and x.get('role') == 'main'), None)
        if base is None:
            continue
        span = lambda x: rs.span(v for _, v in x['rows'])
        name = item.get('name') or item['column']
        out.append(fork(f'{base["column"]} or {name}', f'same sign in {item["agree"]} of {item["of"]} rows',
                        [(base['column'], span(base)), (name, span(item))], status='agree',
                        key=f'agree:{base["column"]}:{name}'))
    return out


def number(forks):
    """Numbers the open forks F1..Fk in their order; the settled and agree forks take their status as id."""
    k = 0
    for f in forks:
        if f['status'] == 'open':
            k += 1
            f['id'] = f'F{k}'
        else:
            f['id'] = f['status']
    return forks


def flat(heading, line2, gates, choices, lines, forks, files):
    """The result file of a measure or a comparison: Problems (the gates, rs.problem_lines), Choices, Result (its lines,
    then the open forks F1..Fk with the fork action once, the settled and agree sections) and Files."""
    number(forks)
    body = list(lines)
    opened = open_forks(forks)
    for f in opened:
        body += [''] + fork_lines(f, forks)
    if opened:
        body += ['', FORK_ACTION]
    rest = [f for f in forks if f['status'] != 'open']
    if rest:
        body += [''] + rest_lines(rest, forks)
    while body and not body[-1]:
        body.pop()
    return rs.render(heading, line2, gates, choices, body, files)


# --------------------------------------------------------------------------------------------------------- L1

def report(title, line2, gates, choices, design, readings, forks, steps, detail='', columns=None):
    """REPORT.md of a call given as records (L1): the page's records in full (every gate with its steps, each reading's
    note, each fork's note and the step problems it reads), the steps with their result files, then the query's detail
    (every listed value, every table)."""
    sections, agree = layout(readings, forks)
    out = [f'# {title}', line2, '',
           'The report of the call: every line of RESULT.md in full, the step problems each fork reads, the steps and '
           'every table. RESULT.md is the decision page (what changes the next step); this file is for reading on.', '']
    out += ['## Problems'] + (gate_lines(gates, forks, full=True) or ['(none)']) + ['']
    if choices:
        out += ['## Choices', *[f'- {c["text"]}' for c in choices], '']
    out += ['## Result']
    if design:
        out += [f'Design: {design.removeprefix("Design: ")}', '']
    for title_, rows, fs in sections:
        out.append(f'### {title_}')
        if rows:
            out += _table(title_, rows, (columns or {}).get(title_) or DEFAULT_COLUMNS)
            notes = [f'- {r["label"]}: {resolve(r["note"], forks)}' + (f' [{r["table"]}]' if r.get('table') else '')
                     for r in rows if r['note'] or r.get('table')]
            if notes:
                out += ['', *notes]
        for f in fs:
            out += [''] + fork_lines(f, forks, full=True)
        out.append('')
    out += rest_lines(agree, forks, full=True)
    if steps:
        out += ['## Steps', f'{len(steps)} steps (also steps.tsv):', '', '| step | measure | status | result file |',
                '|---|---|---|---|']
        out += [f'| {s["step"]} | {s["measure"]} | {s["status"]} | {s["result"]} |' for s in steps]
        out.append('')
    if detail:
        out += [str(detail).rstrip(), '']
    return '\n'.join(out).rstrip() + '\n'


def steps_tsv(steps):
    cols = ('step', 'measure', 'status', 'problems', 'result')
    return '\t'.join(cols) + '\n' + ''.join('\t'.join(str(s.get(c, '')).replace('\t', ' ') for c in cols) + '\n'
                                            for s in steps)


# ------------------------------------------------------------------------------------------------ run log

def stored_forks(forks):
    """The open forks as .problems.json keeps them (the run's PROBLEMS.md gathers them over calls)."""
    return [{'id': f.get('id'), 'key': f['key'], 'by': f['by'], 'changes': f['changes'], 'section': f['section'],
             'branches': f['branches']} for f in open_forks(forks)]


def runlog_forks(forks, width=160):
    """'open forks: F1 <by>, F2 <by>' for the run log line, cut at `width` with +N more."""
    parts, used = [], 0
    for i, f in enumerate(open_forks(forks)):
        part = f'{f.get("id") or "F?"} {f["by"]}'
        if parts and used + len(part) + 2 > width:
            return 'open forks: ' + ', '.join(parts) + f', +{len(open_forks(forks)) - i} more'
        parts.append(part)
        used += len(part) + 2
    return 'open forks: ' + ', '.join(parts) if parts else ''


def forks_section(calls):
    """The 'Open forks of this run' section of PROBLEMS.md: each open fork once per (call name, by, changes), with the
    calls that gave it and each call's branches with their numbers."""
    groups = {}
    for c in calls:
        for f in c.get('forks') or []:
            groups.setdefault((c.get('name'), f['by'], f['changes']), []).append((c, f))
    out = [f'## Open forks of this run ({len(groups)})',
           'Each reading a call read two or more ways with another conclusion on each branch, once per call name and '
           'fork, with every call\'s branches and numbers (its result file has the fork under the reading it splits). '
           'Give the branch the question asks for and say why, or each branch with its numbers.']
    for (name, by, changes), hits in groups.items():
        calls_ = ', '.join(str(c['call']) for c, _ in hits)
        out.append(f'- {by}' + (f' -> {changes}' if changes else '') + f' ({name}; call{"s" if len(hits) > 1 else ""} '
                   f'{calls_})')
        for c, f in hits:
            out.append(f'   call {c["call"]} {f.get("id") or ""}: '
                       + '; '.join(f'{b["name"]} {b["value"]}' for b in f['branches']) + f' ({c["result"]})')
    if not groups:
        out.append('(none)')
    return out
