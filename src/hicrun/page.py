"""The decision page of a call: what the call found as three kinds of keyed records, and the files rendered from them.

  Gate     a problem of a hard kind (problems.KINDS: failed jobs, left out, balance, resolution, depth, validity, design): a
           reading cannot be read as it is, or the agent is to act (run again, leave objects out). Built by gate()
           (problems.problem with the kind checked and the facts as data). The call's Problems section holds gates only.
  Reading  one row of a Result table: a label of eight words or so, its value (with the numbers it rests on) and its
           basis or range (the third column: a test, an interval and what it is over, or a pointer). `conclusion` is
           what the row says (a direction, presence, an order), given by the asset from the recipe's columns, empty
           where the evidence does not settle it. `note` is the full line for the report.
  Fork     readings the asset declares as ways to read one thing (fork(by, readings=[keys], choose_by)):
           - status 'open': the page opens a fork only when every reading it names has a conclusion and they are not
             all the same; then it is numbered F1..Fk in page order and written under the section of its readings,
             each reading by its label with its conclusion (the numbers stay in the table). Otherwise it is not on the
             page: the readings stand side by side in their section. The core compares the conclusion strings; it
             computes nothing.
           - status 'settled': the call's data choose one way (`chosen`) for a reason (`why`): one line under the
             section of its readings, as prominent as a gate (the heading counts it, each reading it names points to
             it in its third column).

Every record has a key, unique in the call: one fact is written once.

Three renderings of the same records (no other text, so the three never disagree):
  L0  RESULT.md, printed whole on stdout (page()): the status line with the counts, Problems (gates, two lines each,
      self-contained), Choices in one line, Result (design line, a table per section with its forks under it) and one
      line of More.
  L1  REPORT.md (report()): every record in full (notes, each gate's steps), the steps and their result files, then
      the call's own detail (every listed value, every table).
  L2  values.tsv, the steps' tables and steps.tsv (one row per step: its measure, status and result file).

The run log line and PROBLEMS.md read the same records (hicrun.runlog): the gates and open forks are counted on the
run log line and gathered over the run's calls in PROBLEMS.md."""
from hicrun import config, problems

FORK_ACTION = 'Forks: give the reading the question asks for and say why, or each reading with its numbers.'
DEFAULT_COLUMNS = ('value', 'basis or range')
STATUSES = ('open', 'settled')


def _clean(text):
    return ' '.join(str(text or '').split())


def gate(kind, object, text, means='', action='', n=None, of=None, unit='', items=(), measure='', facts=None,
         table=''):
    """A problem of a hard kind (problems.KINDS): `text` says what this call found, with its numbers; `means` what it means for
    the readings (the page gives its first clause, the report all of it); `action` what can be done (a registered
    parameter value or call); `facts` {name: value} the numbers as data (for scripts: QueryResult.gates); `table` the
    file that lists every object."""
    if kind not in problems.KINDS:
        raise ValueError(f'gate: {kind!r} is no hard kind ({", ".join(problems.KINDS)}); readings read two ways are a fork')
    out = problems.problem(kind, object, text, means, action, n=n, of=of, unit=unit, items=items, measure=measure)
    out['facts'] = dict(facts or {})
    out['table'] = str(table or '')
    return out


def reading(label, value, basis='', section='', key=None, note='', table='', conclusion=''):
    """One row of a Result table (see the module docstring). `key` defaults to '<section>:<label>'."""
    label = _clean(label)
    if not label:
        raise ValueError('reading: a label is needed')
    return {'record': 'reading', 'key': str(key or f'{section}:{label}'), 'section': _clean(section), 'label': label,
            'value': _clean(value), 'basis': _clean(basis), 'note': _clean(note), 'table': str(table or ''),
            'conclusion': _clean(conclusion)}


def fork(by, readings, choose_by='', status='open', chosen='', why='', key=None, note=''):
    """Readings declared as ways to read one thing (see the module docstring). `by`: what differs between them (a
    parameter, a reading rule, a class set); `readings`: the keys of the reading records (two or more for an open
    fork); `choose_by`: what the choice turns on (the decision text of the parameter or the definition); `chosen` and
    `why` (status 'settled'): what this call's data choose, and the reason with its numbers."""
    if status not in STATUSES:
        raise ValueError(f"fork: status is one of {STATUSES}, got {status!r}")
    keys = [str(k) for k in readings or ()]
    if status == 'open' and len(keys) < 2:
        raise ValueError(f'fork {by!r}: an open fork names two or more readings (their keys)')
    if status == 'settled' and (not keys or not _clean(chosen) or not _clean(why)):
        raise ValueError(f'fork {by!r}: a settled fork names its readings, what the data choose (chosen=) and why')
    return {'record': 'fork', 'key': str(key or f'fork:{_clean(by)}'), 'by': _clean(by), 'readings': keys,
            'choose_by': _clean(choose_by), 'status': status, 'chosen': _clean(chosen), 'why': _clean(why),
            'note': _clean(note)}


def check_keys(readings, forks):
    """One key per record; every reading a fork names is a reading of the call."""
    seen = {}
    for r in list(readings) + list(forks):
        if r['key'] in seen:
            raise ValueError(f'two records share the key {r["key"]!r}: one fact is one record')
        seen[r['key']] = r
    have = {r['key'] for r in readings}
    for f in forks:
        missing = [k for k in f['readings'] if k not in have]
        if missing:
            raise ValueError(f'fork {f["by"]!r} names readings the call does not give: {missing}')


# ------------------------------------------------------------------------------------------------------- layout

def opens(f, by_key):
    """Whether an open fork is on the page: every reading it names has a conclusion and they are not all the same."""
    said = [by_key[k]['conclusion'] for k in f['readings'] if k in by_key]
    return f['status'] == 'open' and len(said) == len(f['readings']) and all(said) and len(set(said)) > 1


def shown(readings, forks):
    """The forks on the page, in order: the open forks whose readings' conclusions differ (opens), and the settled
    forks. The other forks declared readings that agree, or one without a conclusion: the readings stand side by side
    and no fork is written."""
    by_key = {r['key']: r for r in readings}
    return [f for f in forks if f['status'] == 'settled' or opens(f, by_key)]


def layout(readings, forks):
    """Group records in section order. Each fork follows the section of its last reading."""
    rows, under = {}, {}
    by_key = {}
    for r in readings:
        by_key[r['key']] = r['section']
        rows.setdefault(r['section'], []).append(r)
    for f in forks:
        under.setdefault(by_key[f['readings'][-1]], []).append(f)
    return [(section, group, under.get(section, [])) for section, group in rows.items()]


def finalize(readings, forks):
    """Select and number a call's forks before any output reads its status.

    Keep the declarations untouched. The result object, card, report and log all read the same copies.
    Fork IDs follow section order, even when the declarations list them in a different order.
    """
    readings = [dict(r) for r in readings]
    forks = list(forks)
    check_keys(readings, forks)
    forks = [dict(f) for f in shown(readings, forks)]
    pointers = {}
    k = 0
    for _, _, fs in layout(readings, forks):
        for f in fs:
            if f['status'] == 'open':
                k += 1
                f['id'] = f'F{k}'
            else:
                f['id'] = 'settled'
            for key in f['readings']:
                pointers.setdefault(key, []).append(f'{f["id"]} below')
    for r in readings:
        r['pointer'] = ', '.join(dict.fromkeys(pointers.get(r['key'], [])))
    return readings, forks


def open_forks(forks):
    return [f for f in forks if f['status'] == 'open']


def settled_forks(forks):
    return [f for f in forks if f['status'] == 'settled']


def status(gates, forks, failed=False):
    """'ok', or '<g> problem(s)' (', <f> open fork(s)' where the call has open forks, ', <s> settled' where its data
    chose a way: a count of 0 is not printed after the problems, which are always counted), or 'failed'."""
    if failed:
        return 'failed'
    g, f, s = len(gates), len(open_forks(forks)), len(settled_forks(forks))
    if not g and not f and not s:
        return 'ok'
    return (f'{g} problem' + ('s' if g != 1 else '') + (f', {f} open fork' + ('s' if f != 1 else '') if f else '')
            + (f', {s} settled' if s else ''))


def heading(kind, name, gates, forks, failed=False):
    f = len(open_forks(forks))
    return f'# {kind} {name}: {status(gates, forks, failed)}' + (f' (F1-F{f} in Result)' if f > 1 else
                                                         ' (F1 in Result)' if f == 1 else '')


# --------------------------------------------------------------------------------------------------------- L0

def _cell(text):
    return str(text or '').replace('|', '/').strip()


def gate_lines(gates, forks, full=False):
    """Problems: each gate in two lines (head with the numbers and what it means; the action), self-contained. A gate
    carried from an input with the same counts there is one line pointing to the input's result. `full` (the report):
    also the steps it came from and its facts."""
    lines = []
    for i, p in enumerate(gates, 1):
        count = problems.count_text(p)
        items = p.get('items') or []
        shown_ = (': ' + ', '.join(map(str, items[:problems.SHOWN_ITEMS])) + (f', +{len(items) - problems.SHOWN_ITEMS} more'
                                                                        if len(items) > problems.SHOWN_ITEMS else '')) if items else ''
        if problems.pointer(p) and not full:
            where = '; '.join(f'run log line {v["entry"]}, {v["result"]}' if v.get('entry') else v['result']
                              for v in p['via'][:2])
            lines.append(f'{i}. {p["kind"].capitalize()} ({p["object"]}{count}{shown_}): the same problem as in its '
                         f'input, written in full there ({where}).')
            continue
        means = ' '.join(str(p.get('means') or '').split())
        head = f'{i}. {p["kind"].capitalize()} ({p["object"]}{count}{shown_}). {p["text"]}'
        if means:
            head = head.rstrip() + ('' if head.rstrip().endswith('.') else '.') + f' {means[0].upper()}{means[1:]}' \
                + ('' if means.endswith('.') else '.')
        lines.append(head)
        action = p.get('action') or ''
        if action or p.get('table'):
            lines.append(f'   -> {action}' + (f' [{p["table"]}]' if p.get('table') else ''))
        if full:
            srcs = [s for s in p.get('from') or [] if s]
            if srcs:
                lines.append('   From ' + ('this call and ' if '' in (p.get('from') or []) else '') + '; '.join(srcs)
                             + '.')
            if p.get('facts'):
                lines.append('   Facts: ' + ', '.join(f'{k} {v}' for k, v in p['facts'].items()) + '.')
    return lines


def choices_line(choices):
    """The Choices section in one line: the values the caller set, then the decisions at their default."""
    mine = [c for c in choices if c.get('how') == 'changed']
    data = [c for c in choices if c.get('how') == 'data']
    default = [c for c in choices if c.get('how') == 'default']
    rest = [c for c in choices if c not in mine and c not in data and c not in default]
    # a choice may carry one fact the call found that the decision turns on (`fact`: the maps' depth ratio beside
    # depth_draws=0), printed with it: the line is where the decision is read, REPORT.md has its full text
    val = lambda c: (c['value'] if isinstance(c['value'], str) else repr(c['value'])) \
        + (f' [{c["fact"]}]' if c.get('fact') else '')
    parts = []
    if mine:
        parts.append(', '.join(f'{c["param"]}={val(c)}' for c in mine) + ' (yours)')
    if data:
        # a default the data put in question (result.depth_check_choice): its fact says what to rerun
        parts.append(', '.join(f'{c["param"]}={val(c)}' for c in data) + ' (default, the data decide)')
    if default:
        parts.append(', '.join(f'{c["param"]}={val(c)}' for c in default) + ' (default, a decision)')
    parts += [c['text'] for c in rest]
    return '; '.join(parts)


def _third(r):
    return '; '.join(x for x in (r.get('basis'), r.get('pointer')) if x)


def _table(rows, columns):
    by_key = {r['key']: r for r in rows}
    rows = [r for r in rows if not r.get('hidden')]
    if any('cells' in r for r in rows):
        headings = list(columns)
        third = bool(headings[-1])
        shown = headings if third else headings[:-1]
        out = ['| ' + ' | '.join(_cell(c) for c in shown) + ' |', '|' + '---|' * len(shown)]
        for row in rows:
            cells = []
            for name in headings[2:-1]:
                value, key = row['cells'].get(name, ('', None))
                cells.append('; '.join(filter(None, (value, by_key.get(key, {}).get('pointer')))))
            values = [row['label'], row['value'], *cells]
            out.append('| ' + ' | '.join(_cell(x) for x in values + ([_third(row)] if third else [])) + ' |')
        return out
    col2, col3 = columns
    third = any(_third(r) for r in rows)
    out = ['| reading | ' + col2 + (f' | {col3}' if third else '') + ' |', '|---|---|' + ('---|' if third else '')]
    for r in rows:
        out.append(f'| {_cell(r["label"])} | {_cell(r["value"])}' + (f' | {_cell(_third(r))}' if third else '') + ' |')
    return out


def fork_lines(f, by_key, forks, full=False):
    """An open fork: '<id> open: <by>: "<label>" <conclusion>, ...' (the numbers stay in the table), and what the
    choice turns on; a settled fork: 'settled: <by>: <chosen>. <why>'. `full` (the report): its note."""
    if f['status'] == 'settled':
        named = ', '.join(f'"{by_key[k]["label"]}"' for k in f['readings'])
        out = [f'settled: {f["by"]}: {f["chosen"]}. {f["why"]}'.rstrip()
               + ('' if f['why'].endswith('.') else '.') + f' (Readings: {named}.)']
    else:
        out = [f'{f["id"]} open: {f["by"]}: '
               + ', '.join(f'"{by_key[k]["label"]}" {by_key[k]["conclusion"]}' for k in f['readings'])]
        if f['choose_by']:
            out.append(f'  choose by: {f["choose_by"]}')
    if full and f.get('note'):
        out.append(f'  note: {f["note"]}')
    return out


def result_lines(design, sections, readings, forks, columns=None, full=False):
    """The Result section: design line, one table per section with its forks under it, the fork action once."""
    by_key = {r['key']: r for r in readings}
    out = []
    if design:
        out += [f'Design: {design.removeprefix("Design: ")}', '']
    for title, rows, fs in sections:
        out.append(f'### {title}')
        if rows:
            out += _table(rows, (columns or {}).get(title) or DEFAULT_COLUMNS)
            if full:
                notes = [f'- {r["label"]}: {r["note"]}' + (f' [{r["table"]}]' if r.get('table') else '')
                         for r in rows if r['note'] or r.get('table')]
                if notes:
                    out += ['', *notes]
        for f in fs:
            out += [''] + fork_lines(f, by_key, forks, full)
        out.append('')
    if open_forks(forks):
        out += [FORK_ACTION, '']
    return out


def page(kind, name, line2, gates, choices, design, readings, forks, more, columns=None, failed=False):
    """RESULT.md of a measure, a comparison or a query, given the records from finalize() (L0, printed whole
    on stdout). The asset set is named when it differs from the one the run log's head names."""
    from hicrun import runlog
    sections = layout(readings, forks)
    out = [heading(kind, name, gates, forks, failed), line2, '']
    if gates:
        out += ['## Problems', *gate_lines(gates, forks), '']
    if choices:
        out += ['## Choices', choices_line(choices), '']
    body = result_lines(design, sections, readings, forks, columns)
    if body:
        out += ['## Result', *body]
    if more:
        out += ['## More', ' - '.join(f'{f} ({what})' if what else f for f, what in more), '']
    assets = config.assets_text()
    if assets != runlog.head_assets():          # the run log's head names the set of the run; another is named here
        out += [assets]
    return '\n'.join(out).rstrip() + '\n'


# --------------------------------------------------------------------------------------------------------- L1

def report(title, line2, gates, choices, design, readings, forks, steps, detail='', columns=None):
    """REPORT.md of a call given as records (L1): the page's records in full (every gate with its steps, each reading's
    note, each fork's note), the steps with their result files, then the call's detail (every listed value, every
    table)."""
    sections = layout(readings, forks)
    out = [f'# {title}', line2, '',
           'The report of the call: every line of RESULT.md in full, the steps and every table. RESULT.md is the '
           'decision page (what changes the next step); this file is for reading on.', '']
    out += ['## Problems'] + (gate_lines(gates, forks, full=True) or ['(none)']) + ['']
    if choices:
        out += ['## Choices', *[f'- {c["text"]}' for c in choices], '']
    out += ['## Result', *result_lines(design, sections, readings, forks, columns, full=True)]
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

def stored_forks(forks, readings=()):
    """The open forks as .problems.json keeps them (the run's PROBLEMS.md gathers them over calls): each reading as a
    branch, its label and its conclusion."""
    by_key = {r['key']: r for r in readings}
    return [{'id': f.get('id'), 'key': f['key'], 'by': f['by'],
             'branches': [{'name': by_key[k]['label'], 'value': by_key[k]['conclusion']} if k in by_key
                          else {'name': k, 'value': ''} for k in f.get('readings') or []]}
            for f in open_forks(forks)]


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
    """The 'Open forks of this run' section of PROBLEMS.md: each open fork once per (call name, by), with the calls
    that gave it and each call's readings with their conclusions."""
    groups = {}
    for c in calls:
        for f in c.get('forks') or []:
            groups.setdefault((c.get('name'), f['by']), []).append((c, f))
    out = [f'## Open forks of this run ({len(groups)})',
           'Readings an asset declared as ways to read one thing, whose conclusions differ, once per call name and fork, '
           'with every call\'s readings (its result file has the fork under the readings it names). Give the reading '
           'the question asks for and say why, or each reading with its numbers.']
    for (name, by), hits in groups.items():
        calls_ = ', '.join(str(c['call']) for c, _ in hits)
        out.append(f'- {by} ({name}; call{"s" if len(hits) > 1 else ""} {calls_})')
        for c, f in hits:
            out.append(f'   call {c["call"]} {f.get("id") or ""}: '
                       + '; '.join(f'{b["name"]} {b["value"]}' for b in f['branches']) + f' ({c["result"]})')
    if not groups:
        out.append('(none)')
    return out
