"""Build the main, beside and across readings of a measure, including equal-depth branches and forks."""
from hicrun.definitions import names_reading, neutral_of, num, reading_base, reading_name
from hicrun.reading_rows import file_of, id_columns, matches, pair_key, paired_rows, reading_rows, sign_differences
from hicrun.reading_text import against_text, basis_text, labels_by_key
from hicrun.result_values import direction_state, fork_differences, is_number, same_value, with_interval


EQUAL_DEPTH_CHOICE = 'depth: full-depth maps or maps drawn to equal depth (depth_draws)'
DEPTH_NOTE = 'depth_dependent_readings'     # historical import, used only to identify the method note


def primary_at_equal_depth(record):
    """When both depths exist, which reading does the measure declare primary?"""
    return record.get('primary_depth') == 'equal_depth'


def fork_reads(base_rows, rows, keys, neutral_base, neutral, columns, group=False):
    """What a reading declared a fork of its base reads against it on the rows both give a value for (paired_rows,
    fork_differences, each value with its row's interval): {'reads': (base, it) on the rows whose direction state
    differs ('set=a higher', 'set=a interval across 0'), 'order': (base, it): the rows by value, where their order
    differs, 'agree': the state of the shared rows that agree ('set=a higher, set=b lower'): with no 'reads', every
    shared row}, each None where it does not apply; None where no row is shared."""
    got = paired_rows(base_rows, rows, keys)
    a = {pair_key(k, keys): with_interval(xr, columns[0], x) for k, x, _, xr, _ in got}
    b = {pair_key(k, keys): with_interval(vr, columns[1], v) for k, _, v, _, vr in got}
    differ, order = fork_differences(a, b, neutral_base, neutral)
    shared = [k for k in a if direction_state(a[k], neutral_base)[0] is not None
              and direction_state(b[k], neutral)[0] is not None]
    if not shared and not order:
        return None
    label = labels_by_key(list(a), group=group) if len(a) > 1 else {k: '' for k in a}

    def reads(d, n, ks):
        return ', '.join(f'{label[k]} {direction_state(d[k], n)[1]}'.strip() for k in ks)
    return {'reads': (reads(a, neutral_base, differ), reads(b, neutral, differ)) if differ else None,
            'order': tuple(' > '.join(label[k] for k in o) for o in order) if order else None,
            'agree': reads(a, neutral_base, [k for k in shared if k not in differ]) or None}


def direction_by_value(groups, column, by, keys, neutral, group=False):
    """Whether each row's direction state (direction_state, by its interval) holds at every value of a choice
    ({value: [(key, value, row)]}, the values in order): 'same direction at every flank (60000, 125000): condition=a
    higher, condition=b lower', or 'direction differs by flank (60000, 125000): condition=a higher at 60000, interval
    across 0 at 125000; condition=b higher at every flank'; '' with fewer than two values or no row with a value at two of them."""
    states = {}
    for v, rows in groups.items():
        for k, x, row in rows:
            st = direction_state(with_interval(row, column, x), neutral)
            if st[0] is not None:
                states.setdefault(pair_key(k, keys), {})[v] = st[1]
    states = {k: d for k, d in states.items() if len(d) > 1}
    if not states:
        return ''
    vals = ', '.join(v for v in groups if any(v in d for d in states.values()))
    label = labels_by_key(list(states), group=group) if len(states) > 1 else {k: '' for k in states}
    if all(len(set(d.values())) == 1 for d in states.values()):
        return f'same direction at every {by} ({vals}): ' + ', '.join(
            f'{label[k]} {next(iter(d.values()))}'.strip() for k, d in states.items())

    def row(k, d):
        words = list(dict.fromkeys(d.values()))
        if len(words) == 1:
            return f'{label[k]} {words[0]} at every {by}'.strip()
        return (f'{label[k]} ' + ', '.join(f'{w} at ' + ', '.join(v for v in d if d[v] == w) for w in words)).strip()
    return f'direction differs by {by} ({vals}): ' + '; '.join(row(k, d) for k, d in states.items())


def _depth_reading_rows(record, reading, values, equal, draws):
    """Read a projected summary mean when present, otherwise use the equal-depth branch itself."""
    summary = (record.get('summary') or {}).get('table')
    column = reading['column']
    projected = f'{column}_equal_depth'
    if draws > 1 and reading.get('table') in (None, summary) and any(projected in r for r in values):
        rows = [r for r in values if projected in r and matches(r, reading.get('where') or {})]
        spec = {**reading, 'column': projected, 'where': {}}
        return reading_rows(record, spec, rows, []), True
    return reading_rows(record, reading, *equal), False


def readings(record, values, jobs, equal=None, params=None, draws=1):
    """The call's readings: [{role, column, table, file, where, answers, differs_by, name, rows, basis, base, ...}]
    (main first), or [] when the measure declares none. `rows`: [(key, value)]; `basis`: the third-column text of each
    row (basis_text). An `also` reading (the main reading of another comparison the call makes) has role main and
    `also` set. A beside reading with `differs_by` names its `base` (reading_base); where both are signed (neutral_of),
    `opposite` lists its rows of the other sign and `paired` how many rows were set side by side (sign_differences).
    `equal`: (values rows, jobs) of the equal-depth branch: the main reading on maps drawn to equal depth is one more
    beside reading (differs by depth). Each `across` reading (one table along the values of a choice) is one item of
    role 'across' (across_reading)."""
    spec = record.get('readings')
    if not spec:
        return []
    change = bool(spec.get('change'))
    out = []
    group = record.get('per') == 'group'
    listed = [('main', spec['main']), *[('also', a) for a in spec.get('also') or []],
              *[('beside', b) for b in spec.get('beside') or []]]
    tags = {j.label for j in [*jobs, *(equal[1] if equal else [])]} if group else set()
    norm = lambda rows: [((tuple(x for x in k if not (x[0] in ('job', 'sample') and x[1] in tags))), *rest)
                         for k, *rest in rows]
    at_equal = equal is not None and primary_at_equal_depth(record)
    if at_equal:        # a declared reading of the equal-depth column is the main reading itself now
        listed = [(role, r) for role, r in listed if not str(r['column']).endswith('_equal_depth')]
    projected = set()
    full = {}
    for _, r in listed:
        if at_equal:
            raw, mean = _depth_reading_rows(record, r, values, equal, draws)
            full[id(r)] = norm(raw)
            if mean:
                projected.add(id(r))
        else:
            full[id(r)] = reading_rows(record, r, values, jobs)
    for role, r in listed:
        base = reading_base(spec, r) if role == 'beside' else None
        item = _item('main' if role == 'also' else role, r, record, full[id(r)], group)
        if role == 'beside' and item.get('side_by_side') and not item['rows']:
            continue
        item['also'] = role == 'also'
        item['depth'] = 'equal' if at_equal else None
        if base is not None:
            item['base'] = reading_name(base, full.get(id(base), ()))
            _set_signs(item, base, r, full[id(base)], full[id(r)], change)
        if at_equal and draws > 1:
            if id(r) in projected:
                item['projection'] = True
            else:
                item['depth_draw'] = f'draw 1 of {draws}'
                item['name'] += f' ({item["depth_draw"]})'
        out.append(item)
    for a in spec.get('across') or []:
        item = across_reading(record, spec, a, *(equal if at_equal else (values, jobs)), params, group, change)
        if at_equal:
            item['depth'] = 'equal'
            if draws > 1:
                item['depth_draw'] = f'draw 1 of {draws}'
                item['name'] += f' ({item["depth_draw"]})'
        out.append(item)
    if equal is not None:
        main = spec['main']
        other_values, other_jobs = (values, jobs) if at_equal else equal
        other, mean = ((reading_rows(record, main, other_values, other_jobs), False) if at_equal else
                       _depth_reading_rows(record, main, values, equal, draws))
        other = norm(other)
        depth = 'full depth' if at_equal else 'equal depth'
        item = _item('beside', {**main, 'answers': 'the main reading on the full-depth maps' if at_equal else
                                'the main reading on maps drawn to equal depth', 'differs_by': EQUAL_DEPTH_CHOICE},
                     record, other, group)
        item['equal'] = True
        item['depth'] = 'full' if at_equal else 'equal'
        item['name'] = f'{main["column"]} at {depth}'
        item['base'] = f'{main["column"]} at {"equal depth" if at_equal else "full depth"}'
        if not at_equal and draws > 1:
            if mean:
                item['projection'] = True
            else:
                item['depth_draw'] = f'draw 1 of {draws}'
                item['name'] += f' ({item["depth_draw"]})'
        _set_signs(item, main, main, norm(full[id(main)]), other, change)
        out.append(item)
    return out


def _display_ids(key, row, ids):
    """Include numeric identifiers in condition groups without changing the keys used to pair readings."""
    if not ids:
        return key
    fields = dict(key)
    return key + tuple((n, str(row[n])) for n in ids if n not in fields and is_number(row.get(n)))


def _item(role, r, record, full, group):
    where = r.get('where') or {}
    item = {'role': role, 'column': r['column'], 'table': r.get('table'), 'file': file_of(record, r.get('table')),
            'where': where, 'answers': r.get('answers', ''), 'differs_by': r.get('differs_by', ''),
            'absent': r.get('absent', ''), 'group': group, 'base': None, 'opposite': [], 'paired': 0, 'fork': '', 'fork_reads': None,
            'name': reading_name(r, full),
            'rows': [(k, v) for k, v, _ in full], 'basis': [basis_text(row, r['column'], r) for *_, row in full],
            'against': [against_text(row, r) for *_, row in full],
            'why_empty': list(dict.fromkeys(str(row.get(r['why_empty'])) for _, v, row in full
                                            if num(v) is None and row.get(r['why_empty']) not in (None, '', 'nan')))
            if r.get('why_empty') else []}
    table = r.get('table') or (record.get('summary') or {}).get('table')
    item['id_columns'] = id_columns(record, table)
    if item['id_columns']:
        item['display_keys'] = [_display_ids(k, row, item['id_columns']) for k, _, row in full]
    pivot = ((record.get('outputs') or {}).get(table) or {}).get('side_by_side')
    if pivot:
        ids = list(dict.fromkeys(['sample', 'condition', *id_columns(record, table)]))
        item['side_by_side'] = pivot
        item['side_rows'] = [{k: row[k] for k in ids if row.get(k) not in (None, '')} for _, _, row in full]
    return item


def _set_signs(item, base, r, base_full, full, change):
    """The rows of `item` (reading r) whose sign differs from its base reading's on the same row, where both are signed
    (neutral_of); a reading read on some rows of its base (flank strength on the across-flanks rows) is paired on
    those rows by name. A signed reading declared a fork of its base (its `fork`: what the choice turns on) also gets
    what the two read where they differ (fork_reads) in `fork_reads`; a level has no direction and the order of its
    maps is no change: compare reads its change and opens the fork there."""
    nb, nr = neutral_of(base, change), neutral_of(r, change)
    keys = set(base.get('where') or {}) | set(r.get('where') or {}) | {base['column'], r['column']}
    narrower = {k: v for k, v in (r.get('where') or {}).items() if k not in (base.get('where') or {})}
    picked = [x for x in base_full if matches(x[2], narrower)] if narrower else []
    if picked:
        base_full, keys = picked, keys - set(narrower)
    item['fork'] = r.get('fork', '')
    if nb is None or nr is None:
        return          # a level read on its own scale: no direction, and its rows (maps) no order of changes; compare reads its change
    if r.get('fork'):
        item['fork_reads'] = fork_reads(base_full, full, keys, nb, nr, (base['column'], r['column']), item['group'])
    item['paired'], item['opposite'] = sign_differences(base_full, full, keys, nb, nr)


ACROSS_COMPARED = 12       # values of an across reading compare runs the design on; beyond it, none (said so)


def across_at(a, record, params=None):
    """The value of an across reading's `by` that the main reading uses: `at`, else the call's value of `param` (its
    default when the call left it)."""
    if 'at' in a:
        return a['at']
    return (params or {}).get(a['param'], ((record.get('parameters') or {}).get(a['param']) or {}).get('default'))


def across_of(spec, a):
    """The reading an across reading reads along the values of its choice: the one its `of` names, else the main."""
    return next((x for x in [spec['main'], *(spec.get('also') or []), *(spec.get('beside') or [])]
                 if a.get('of') and names_reading(a['of'], x)), spec['main'])


def across_values(rows, by):
    """{value: rows} of an across table by its `by` column, the values in number order when all are numbers."""
    groups = {}
    for x in rows:
        v = x[2].get(by)
        if v not in (None, '') and str(v).lower() != 'nan':
            groups.setdefault(str(v), []).append(x)
    if groups and all(num(v) is not None for v in groups):
        return dict(sorted(groups.items(), key=lambda kv: num(kv[0])))
    return groups


def across_reading(record, spec, a, values, jobs, params, group, change):
    """One `across` reading (readings.across): the table's rows grouped by the value of `by`, each value one row on the
    page; the value the main reading uses (`across_at`) is marked. Where the reading is signed (neutral_of), the rows at
    every other value whose sign differs from the rows at the main value, row by row on their names
    (sign_differences)."""
    by = a['by']
    rows = reading_rows(record, {**a, 'where': dict(a.get('where') or {})}, values, jobs)
    groups = across_values(rows, by)
    # A per-sample job's side table can omit the condition carried on its summary.
    conditions = {r['sample']: r['condition'] for r in values if r.get('sample') and r.get('condition')}

    ids = id_columns(record, a['table'])

    def display_key(key, row):
        key = _display_ids(key, row, ids)
        fields = dict(key)
        sample = fields.get('job')
        if not group and sample in conditions and 'condition' not in fields:
            return (*key, ('condition', conditions[sample]))
        return key

    at = across_at(a, record, params)
    ref = next((v for v in groups if same_value(v, at)), None)
    base = across_of(spec, a)
    choice = a.get('param') or by
    file = file_of(record, a['table'])
    item = {'role': 'across', 'column': a['column'], 'table': a['table'], 'file': file, 'where': a.get('where') or {},
            'answers': a['answers'], 'by': by, 'param': a.get('param'), 'at': at, 'ref': ref, 'choice': choice,
            'differs_by': a.get('differs_by') or f'{choice} (the values in {file}, column {by})',
            'name': f'{a["column"]} across {choice}', 'base': reading_name(base), 'group': group,
            'values': list(groups), 'per': record.get('per'), 'opposite_at': {},
            'id_columns': ids,
            'value_notes': {str(k): v for k, v in a.get('value_notes', {}).items()},
            'at_rows': {v: [(display_key(k, row), val, basis_text(row, a['column'], a), _why(row, a))
                            for k, val, row in groups[v]]
                        for v in groups},
            'rows': [(k, v) for k, v, _ in rows]}
    neutral = neutral_of(a, change)
    keys = {a['column'], by, *(a.get('where') or {})}
    item['direction'] = direction_by_value(groups, a['column'], by, keys, neutral, group) \
        if a.get('direction') and neutral is not None else ''
    if ref is None or neutral is None:
        return item
    for v, full in groups.items():
        if v != ref:
            item['opposite_at'][v] = sign_differences(groups[ref], full, keys, neutral, neutral)
    return item


def _why(row, a):
    """The reason a row of an across reading gives for its empty value (its `why_empty` column), or ''."""
    why = row.get(a['why_empty']) if a.get('why_empty') else None
    return '' if why in (None, '') or str(why) == 'nan' else str(why)
