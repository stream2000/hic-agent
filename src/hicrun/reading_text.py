"""Format reading values, labels, intervals and pair matrices for result pages."""
import re
from collections import Counter

from hicrun.asset_rules import rule
from hicrun.definitions import num
from hicrun.reading_rows import POSITIONS
from hicrun.result_values import g, intervals, span


def interval_text(row, column, *, row_fallback=True):
    """'block interval -0.03 to 0.04' of the first interval a row gives for a column (intervals), or ''."""
    got = intervals(row, column, named=True, row_fallback=row_fallback)
    return f'{got[0][2]} {g(got[0][0])} to {g(got[0][1])}' if got else ''


def basis_text(row, column, spec=None):
    """The third column of a reading's row: its interval, then each `basis` column the reading names with its own
    interval (a share and its block interval, a permutation p and its BH q): numbers the recipe wrote, or a text the
    recipe wrote (the objects a joined reading left out), as written when not empty."""
    parts = [interval_text(row, column)]
    for c in (spec or {}).get('basis') or []:
        if num(row.get(c)) is not None:
            inner = interval_text(row, c, row_fallback=False)
            parts.append(f'{c} {g(row.get(c))}' + (f' ({inner})' if inner else ''))
        elif str(row.get(c) or '').strip() not in ('', 'nan', 'NaN', 'None'):     # a text basis: said as written
            parts.append(f'{c}: {row.get(c)}')
    return '; '.join(x for x in parts if x)


def against_text(row, spec):
    """'vs <label> <value>' of a reading's `against` on one row: the number its value is read against, said in the
    value's sentence (with its interval); where that cell is empty and the row gives `<column>_why_empty`, 'vs <label>:
    <why>'; else ''. A `{column}` in the label takes the row's value."""
    a = (spec or {}).get('against')
    if not a:
        return ''
    label = ' '.join(re.sub(r'\{(\w+)\}', lambda m: str(row.get(m.group(1)) or ''), a['label']).split())
    v = row.get(a['column'])
    if num(v) is not None:
        inner = interval_text(row, a['column'])
        return f'vs {label} {g(v)}' + (f' ({inner})' if inner else '')
    why = str(row.get(f'{a["column"]}_why_empty') or '').strip()
    return f'vs {label}: {why}' if why not in ('', 'nan', 'NaN', 'None') else ''


ACROSS_LISTED = 8          # rows of an across reading on the page; beyond it, the two ends and the main one


def across_rows(item):
    """[(label, value text, third column)] of an across reading: one row per value of its choice (the main reading's
    marked; up to ACROSS_LISTED values, else both ends and the main one), each value's numbers as a main reading gives
    its rows (reading_value: one row, the value and its basis; several, each sample or condition by name, ranked past a
    few), and where the rows at a value have the other sign than at the main value, that fact."""
    vals = item['values']
    if not vals:
        return [(item['name'], f'no value: no row of {item["file"]} holds it in this call', '')]
    shown = vals if len(vals) <= ACROSS_LISTED else \
        [vals[0], *([item['ref']] if item['ref'] not in (None, vals[0], vals[-1]) else []), vals[-1]]
    out = []
    for v in shown:
        rows = item['at_rows'][v]
        label = f'{item["column"]} at {item["by"]}={v}' + (' (main)' if v == item['ref'] else '')
        value, third = reading_value({'role': 'across', 'rows': [(k, x) for k, x, *_ in rows],
                                      'basis': [w or t for _, _, t, w in rows], 'group': item.get('group'),
                                      'id_columns': item.get('id_columns'),
                                      'why_empty': list(dict.fromkeys(w for *_, w in rows if w)),
                                      'absent': f'its rows in {item["file"]} are empty', 'file': item['file']})
        paired, other = item['opposite_at'].get(v, (0, []))
        fact = opposite_text(f'{item["by"]}={item["ref"]}', paired, other, keys=[k for k, *_ in rows])
        note = item.get('value_notes', {}).get(v)
        out.append((label, value, '; '.join(x for x in (third, note, fact) if x)))
    if len(shown) < len(vals):
        out.append((f'{item["column"]} at the other values of {item["by"]}',
                    f'{len(vals) - len(shown)} more values in {item["file"]}', ''))
    if item['ref'] is None:
        out.append((f'{item["column"]} at the main reading\'s value', f'no row at {item["choice"]} {item["at"]} in '
                    f'{item["file"]}', ''))
    return out


def opposite_text(base, paired, other, table='', keys=()):
    """'opposite sign to <base>' (one row set side by side, of the other sign), 'opposite sign to <base> in k of N rows:
    <rows>' (several), or '' (none of the other sign). The rows are named as among all the reading's rows (`keys`),
    so a single one is named by what tells it from the rest."""
    if not other:
        return ''
    if paired == 1:
        return f'opposite sign to {base}'
    every = list(keys) or [k for k, *_ in other]
    label = dict(zip(every, row_labels(every)))
    names = [label.get(k) or row_labels([k])[0] for k, *_ in other]
    shown = ', '.join(names[:SIGN_SHOWN_ROWS]) + (f', +{len(names) - SIGN_SHOWN_ROWS} more' if len(names) > SIGN_SHOWN_ROWS
                                                  else '')
    return f'opposite sign to {base} in {len(other)} of {paired} rows: {shown}' + (f' ({table})' if table else '')


def ranked_text(item, shown=4):
    """(numbers, [group lines]) of a reading with more than `shown` rows that its row keys tell apart: the rows ranked
    by value with both ends named, each with its interval and basis columns. No row is called unexpected: the library
    does not know which rows the question expects. A main reading whose rows carry a by cell ('fold=a; contrast=X;
    feature=y': a measure's `by` columns in order) gets one line per group of all its by columns but the last, each
    with the ends of its rows. None when the keys do not tell the rows apart or name positions (a track's bins, whose
    extremes are no comparison the call was asked for): the range then."""
    keys = item.get('display_keys') or [k for k, _ in item['rows']]
    if len(set(keys)) < len(keys) or any(n in POSITIONS for k in keys for n, _ in k):
        return None         # rows not told apart, or rows at positions (a track's bins): their ends name no comparison
    labels = row_labels(keys, group=item.get('group'))
    basis = list(item.get('basis') or []) + [''] * len(keys)
    against = list(item.get('against') or []) + [''] * len(keys)
    idx = [i for i, (_, v) in enumerate(item['rows']) if num(v) is not None]
    if not idx:
        return None
    numbers = f'{len(keys)} rows' + (f', {len(keys) - len(idx)} with no value' if len(idx) < len(keys) else '')
    entries = [(labels[i], item['rows'][i][1], basis[i], against[i]) for i in idx]
    if _one_row_a_condition(keys):     # the conditions the call names, each one, in the call's order
        numbers += '; by condition in the call\'s order: ' + ', '.join(_entry(*e) for e in entries)
    elif (by_cond := _by_condition([keys[i] for i in idx], entries, item.get('id_columns'))) is not None:
        numbers += '; by condition in the call\'s order: ' + by_cond
    else:
        numbers += '; ' + _ends(entries, max(shown, ROWS_LISTED))
    groups = {}
    if item['role'] == 'main':
        for i in idx:
            _, by = _by_parts(keys[i])
            if len(by) > 1:
                groups.setdefault(tuple(by[:-1]), []).append((i, by[-1]))
    lines = []
    if len(groups) > 1 and any(len(m) > 1 for m in groups.values()):
        item_name = next(iter(groups.values()))[0][1][0]
        names = ', '.join(n for n, _ in next(iter(groups)))
        numbers += f'. By {names} ({len(groups)} groups), the ends of each group\'s rows by {item_name}'
        for gk, members in groups.items():
            lines.append(f'{" ".join(f"{n}={v}" for n, v in gk)}: {len(members)} rows, '
                         + _ends([(part[1], item['rows'][i][1], basis[i], against[i]) for i, part in members], shown))
    return numbers, lines


PAIR_MATRIX_MAPS = 12      # a reading over pairs of maps is printed map by map up to this many maps
PAIR_LOWEST_MAPS = 3       # above it, the maps least like the others by name


def pair_matrix(item):
    """Interpret an explicitly selected similarity reading as (ordered names, value(a, b)).
    Two rows for one unordered pair, including opposite directions, cannot form this matrix."""
    keys = [dict(k) for k, _ in item['rows']]
    if len(keys) < 2 or not all({'sample_a', 'sample_b'} <= set(k) for k in keys):
        return None
    pairs = {}
    for k, (_, v) in zip(keys, item['rows']):
        pair = frozenset((str(k['sample_a']), str(k['sample_b'])))
        if len(pair) != 2 or pair in pairs:
            return None
        pairs[pair] = num(v)
    names = list(dict.fromkeys(n for k in keys for n in (str(k['sample_a']), str(k['sample_b']))))

    def value(a, b):
        return pairs.get(frozenset((a, b)))
    return rule('pair_matrix').clustered(names, value), value


def pair_matrix_rows(item):
    """(headings, [(map, {heading: cell})]) of a pair reading up to PAIR_MATRIX_MAPS maps, map by map in clustered
    order (the diagonal '—'); None otherwise."""
    return matrix_rows(pair_matrix(item))


def matrix_rows(found):
    if found is None or len(found[0]) > PAIR_MATRIX_MAPS:
        return None
    order, value = found
    return order, [(a, {b: '—' if a == b else g(value(a, b)) if value(a, b) is not None else 'no value'
                        for b in order}) for a in order]


def pair_order_text(item):
    """'<n> maps, clustered order: a, b, ...; least like the others (mean with them): x 0.81, ...' of a pair reading of
    more than PAIR_MATRIX_MAPS maps; None otherwise."""
    return order_text(pair_matrix(item))


def order_text(found):
    if found is None or len(found[0]) <= PAIR_MATRIX_MAPS:
        return None
    order, value = found
    strategy = rule('pair_matrix')
    low = strategy.least_like(order, value)[:PAIR_LOWEST_MAPS]
    return (f'{len(order)} maps, clustered order ({strategy.METHOD}): {", ".join(order)}; {strategy.RANKING}: '
            + ', '.join(f'{a} {g(mean)}' for a, mean in low))


def _empty_reasons(reasons):
    """Collect repeated 'shared clause, observation: explanation' around the distinct observations."""
    groups = {}
    for reason in reasons:
        body, colon, end = reason.rpartition(': ')
        start, comma, detail = body.rpartition(', ')
        if colon and comma:
            groups.setdefault((start + comma, colon + end), []).append(detail)
        else:
            groups.setdefault(('', ''), []).append(reason)
    return '; '.join(start + '; '.join(details) + end for (start, end), details in groups.items())


def reading_value(item, shown=4, failed=False):
    """(value, third column) of one reading on the page: one row, its value and its basis (basis_text); up to `shown`
    rows, each by name with its value and basis; more, the rows ranked with both ends named (`ranked_text`), or their
    range when the keys do not tell the rows apart. A reading with no value (no row, or only empty cells) says why
    (`failed`: the call's jobs failed, else the reading's `absent` text, else no row of its table holds it). The third
    column adds the rows of the other sign than the reading's base, where both are signed (opposite_text)."""
    vals = [v for _, v in item['rows']]
    third = ''
    empty = not vals or all(v is None or str(v).strip() in ('', 'nan', 'NaN') for v in vals)
    if empty:
        value = ('no value: the jobs failed (Problems: failed jobs)' if failed else
                 'no value: ' + _empty_reasons(item['why_empty']) if item.get('why_empty') and item['role'] == 'across' else
                 'no value: ' + '; '.join(item['why_empty'][:2]) if item.get('why_empty') else
                 f'no value: {item["absent"]}' if item.get('absent') else
                 f'no value: no row of {item["file"]} holds it in this call')
    elif len(vals) == 1:
        against = (item.get('against') or [''])[0]
        value, third = g(vals[0]) + (f' {against}' if against else ''), (item.get('basis') or [''])[0]
    elif len(vals) > shown and (ranked := ranked_text(item, shown)) is not None:
        numbers, groups = ranked
        value = '; '.join([numbers, *groups])
    elif len(vals) <= shown:
        labels = row_labels((k for k, _ in item['rows']), group=item.get('group'))
        basis = list(item.get('basis') or []) + [''] * len(vals)
        against = list(item.get('against') or []) + [''] * len(vals)
        value = ', '.join(_entry(name, v, t, a) for name, (_, v), t, a in zip(labels, item['rows'], basis, against))
    else:
        value = f'{span(vals)} over {len(vals)} rows'
    fact = opposite_text(item['base'], item['paired'], item['opposite'], 'sign_differs.tsv' if item['paired'] > 1
                         else '', keys=[k for k, _ in item['rows']]) if item.get('base') else ''
    return value, '; '.join(x for x in (third, fact) if x)


GROUP_NAMES = ('contrast', 'condition', 'reference', 'condition_a', 'condition_b', 'set', 'class')   # a group row, in order


def labels_by_key(keys, most=3, group=False):
    """{row key: label}: the identifying columns whose value differs between these rows (a set, a contrast, a class
    pair, a sample), as `column=value`, a by cell ('fold=a; feature=x') read as its columns; a job or sample name alone
    stands for itself. Columns the rows share say nothing about which row it is and are left out, and so are those
    after the first ones that tell the rows apart. `group` (a group measure, whose job and sample name is its tag,
    'group' or the call's label): a row nothing tells apart is named by what it is (its contrast, condition, reference,
    set or class), not by that tag."""
    keys = list(dict.fromkeys(keys))
    split = {k: tuple(_by_parts(k)[0]) for k in keys}          # a by cell read as its columns
    if keys and all({'chrom', 'start'} <= set(dict(split[k])) for k in keys):      # rows at positions: chr1:10-20
        def at(d):
            return f'{d["chrom"]}:{d["start"]}' + (f'-{d["end"]}' if d.get('end') is not None else '')
        split = {k: (('position', at(dict(v))), *[(n, x) for n, x in v if n not in ('chrom', 'start', 'end')])
                 for k, v in split.items()}
    names = list(dict.fromkeys(name for k in keys for name, _ in split[k]))
    differ = [n for n in names if len({dict(split[k]).get(n) for k in keys}) > 1]
    for i in range(1, min(most, len(differ)) + 1):     # the first columns that tell the rows apart (pair, not its roles)
        if len({tuple(dict(split[k]).get(n) for n in differ[:i]) for k in keys}) == len(keys):
            differ = differ[:i]
            break
    differ = differ[:most]
    out = {}
    for k in keys:
        d = dict(split[k])
        parts = [d[n] if n in ('job', 'sample', 'position') else f'{n}={d[n]}' for n in differ if d.get(n) is not None]
        if not parts and group:
            parts = [f'{n}={d[n]}' for n in GROUP_NAMES if d.get(n) not in (None, '')][:most]
        out[k] = ' '.join(parts) or d.get('job') or d.get('sample') or 'row'
    return out


def row_labels(keys, group=False):
    """[label] of rows in order: `labels_by_key`, and where two rows share a label (rows the key does not tell apart) each
    with its place among them ('#1', '#2'), so a value and its interval stay with their row."""
    keys = list(keys)
    label = labels_by_key(keys, group=group)
    names = [label[k] for k in keys]
    counts = Counter(names)
    seen, out = {}, []
    for name in names:
        seen[name] = seen.get(name, 0) + 1
        out.append(f'{name} #{seen[name]}' if counts[name] > 1 else name)
    return out


SIGN_SHOWN_ROWS = 5        # rows of the other sign a third column names; every one is in sign_differs.tsv


BY_CELL = re.compile(r'^\w+=[^;]*(?:; \w+=[^;]*)+$')     # a key cell naming several by columns: 'fold=a; feature=x'


def _by_parts(key):
    """The (name, value) parts of a row key, a by cell ('fold=a; contrast=X; feature=y') read as its columns in order;
    (parts, the by parts or [])."""
    parts, by = [], []
    for n, v in key:
        if isinstance(v, str) and BY_CELL.match(v):
            cell = [tuple(x.split('=', 1)) for x in v.split('; ')]
            parts += cell
            by = cell
        else:
            parts.append((n, v))
    return parts, by


def _entry(name, v, basis='', against=''):
    """'name value' of one row, the number it is read against in the same sentence (against_text), its basis after."""
    empty = v is None or str(v).strip() in ('', 'nan', 'NaN', 'None')
    return (f'{name} {"no value" if empty else g(v)}' + (f' {against}' if against and not empty else '')
            + (f' ({basis})' if basis else ''))


def _ends(rows, shown):
    """'highest a, b; lowest c, d' of [(name, value, basis)] sorted by value (highest first): every row when they
    are `shown` or fewer, else shown // 2 at each end (the rows a Result line lists in full, split between the two)."""
    rows = sorted(rows, key=lambda r: -num(r[1]))
    if len(rows) <= shown:
        return 'by value ' + ', '.join(_entry(*r) for r in rows)
    k = max(1, shown // 2)
    return ('highest ' + ', '.join(_entry(*r) for r in rows[:k]) + '; lowest '
            + ', '.join(_entry(*r) for r in rows[::-1][:k]))


CONDITIONS_LISTED = 12     # a reading with one row a condition lists every condition up to this many
ROWS_LISTED = 8            # a reading of up to this many rows (not grouped by condition) lists every row by value
ROWS_A_CONDITION = 3       # a condition with up to this many rows lists each; more, their range and count
ROWS_A_CONDITION_ENDS = 2  # ... and the rows at each end of that range by name


def _by_condition(keys, entries, ids=None):
    """'WT 2.34 to 3.01 (5 rows); ΔHDAC8 rep1 2.92, rep2 2.73; ...' of rows that carry their condition, two to
    CONDITIONS_LISTED conditions and more rows than conditions (samples, or samples by chromosome): each condition in
    the call's order (the order of its first row), its rows by name with value and basis up to ROWS_A_CONDITION, else
    the range of its values and their count. The conditions are what the question compares, so none is left out the
    way the two ends of a ranking leave out the middle. A row keeps the label the whole reading gives it (`entries`),
    less its condition, which heads its group: a sample the whole reading names stays named inside its condition, not
    cut to the one column that tells the condition's own rows apart (one run's page: 'ΔPDS5A batch=B2 1.83' had lost the
    sample PDS5AKO_G1_rep2 the 12-06 page named). A column=value part that every row of the condition names alike is
    said once after the condition ('ΔHDAC8 batch=B1: HDAC8KO_G1_rep1 2.92, HDAC8KO_G1_rep2 2.73'), and one that both
    rows at an end of a range name after 'lowest' or 'highest' (_shared_parts); the sample and every part that differs
    stay on the row. None when a row has no condition."""
    fields = [dict(_by_parts(k)[0]) for k in keys]
    conds = [d.get('condition') for d in fields]
    if None in conds or not 1 < len(set(conds)) <= CONDITIONS_LISTED or len(set(conds)) == len(conds):
        return None
    if ids is None:
        # Without declared ids, infer only text keys that distinguish rows of the same sample.
        by_sample = {}
        for d in fields:
            sample = d.get('sample') or d.get('job')
            if sample:
                by_sample.setdefault(sample, []).append(d)
        ids = [n for n in dict.fromkeys(n for d in fields for n in d)
               if any(len({d.get(n) for d in rows}) > 1 for rows in by_sample.values())]
    sets = [n for n in ids if n not in ('sample', 'job', 'condition') and len({d.get(n) for d in fields}) > 1]
    groups = [(c, tuple((n, d[n]) for n in sets if n in d)) for c, d in zip(conds, fields)]
    parts = []
    for c, identifiers in dict.fromkeys(groups):
        mine = [(k, e) for k, e, x in zip(keys, entries, groups) if x == (c, identifiers)]
        own = re.compile(rf'(?:^| )condition={re.escape(str(c))}(?= |$)')
        names = [own.sub('', e[0]).strip() for _, e in mine]
        if not all(names) or len(set(names)) < len(names):        # the condition alone named them: their own labels
            names = row_labels([k for k, _ in mine])
        shared, names = _shared_parts([k for k, _ in mine], names)
        for column, value in identifiers:
            tag = f'{column}={value}'
            if not re.search(rf'(?:^| ){re.escape(tag)}(?= |$)', shared):
                shared = f'{tag} {shared}'.strip()
                names = [re.sub(rf'(?:^| ){re.escape(tag)}(?= |$)', '', n).strip() for n in names]
        head = f'{c} {shared}:' if shared else c
        if len(mine) <= ROWS_A_CONDITION:
            parts.append(f'{head} ' + ', '.join(_entry(n, *e[1:]) for n, (_, e) in zip(names, mine)))
        else:
            # the range, and the rows at its ends by name (the two at each end, as a ranking names them), so a row the
            # whole reading would rank at an end keeps its name inside its condition
            vals = [num(e[1]) for _, e in mine]
            ranked = sorted(((k, n, *e[1:]) for k, n, (_, e) in zip([k for k, _ in mine], names, mine)),
                            key=lambda r: num(r[2]))
            ends = ROWS_A_CONDITION_ENDS
            parts.append(f'{head} {g(min(vals))} to {g(max(vals))} ({len(vals)} rows; '
                         + _end_rows('lowest', ranked[:ends]) + '; ' + _end_rows('highest', ranked[::-1][:ends]) + ')')
    return '; '.join(parts)


def _end_rows(end, rows):
    """'lowest batch=B2: rep4 2.34, rep3 2.6' of [(key, name, value, basis)] at one end of a condition's range: a
    column=value part every one of them names is said once after `end` (_shared_parts)."""
    shared, names = _shared_parts([r[0] for r in rows], [r[1] for r in rows])
    return (f'{end} {shared}: ' if shared else f'{end} ') + ', '.join(_entry(n, *rest) for (_, _, *rest), n in
                                                                      zip(rows, names))


def _shared_parts(keys, names):
    """(shared, names): the column=value parts that every row of a group (two rows or more) names alike, printed once
    for the group ('batch=B1'), and each row's name without them ('batch=B1 HDAC8KO_G1_rep1' -> 'HDAC8KO_G1_rep1'). A
    part is the row key's own column and value (not its job, sample or position, which name the row itself), found in
    each name as a whole word group once; names that would be left empty or no longer told apart keep every part."""
    if len(names) < 2:
        return '', names
    split = [dict(_by_parts(k)[0]) for k in keys]
    common = [(n, v) for n, v in _by_parts(keys[0])[0] if n not in ('job', 'sample', 'position', 'condition')
              and v not in (None, '') and all(d.get(n) == v for d in split)]
    said, out = [], list(names)
    for n, v in common:
        part = re.compile(rf'(?:^| ){re.escape(f"{n}={v}")}(?= |$)')
        if not all(len(part.findall(x)) == 1 for x in out):
            continue
        cut = [' '.join(part.sub(' ', x).split()) for x in out]
        if not all(cut) or any(x.startswith('#') for x in cut) or len(set(cut)) < len(cut):
            continue
        said.append(f'{n}={v}')
        out = cut
    return ' '.join(said), out


def _one_row_a_condition(keys):
    """Whether each row of a reading is one condition of the call (its key names a condition, each condition once),
    with no more than CONDITIONS_LISTED of them: the conditions are what the question names, so each is listed."""
    conds = [dict(_by_parts(k)[0]).get('condition') for k in keys]
    return 1 < len(conds) <= CONDITIONS_LISTED and None not in conds and len(set(conds)) == len(conds)
