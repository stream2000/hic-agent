"""Build, merge and carry problems and evaluate the conditions declared by measures."""
from hicrun.definitions import UNITS_PER_CONDITION, WHEN, WHEN_WORD, num
from hicrun.result_values import g, span


KINDS = ('failed jobs', 'left out', 'balance', 'resolution', 'depth', 'validity', 'design')
GENERIC = ('left out', 'balance', 'resolution')          # kinds that hold for maps, whatever measure reads them
SHOWN_ITEMS = 4


def problem(kind, object, text, means='', action='', n=None, of=None, unit='', items=(), measure='', source=None):
    if kind not in KINDS:
        raise ValueError(f'problem kind {kind!r} is not one of {KINDS}')
    out = {'kind': kind, 'object': str(object), 'n': n, 'of': of, 'unit': unit, 'items': list(dict.fromkeys(items)),
           'text': ' '.join(str(text).split()), 'means': ' '.join(str(means or '').split()),
           'action': ' '.join(str(action or '').split()), 'from': [source] if source else [],
           'measure': measure if kind not in GENERIC else ''}
    return out


def first_clause(text):
    """A definition sentence up to its first colon, semicolon or full stop outside parentheses (a reading's `answers`
    named in a problem: what the reading answers, not every caution after it)."""
    text, depth = ' '.join(str(text or '').split()), 0
    for i, ch in enumerate(text):
        depth += (ch == '(') - (ch == ')')
        if depth == 0 and (ch in ':;' or (ch == '.' and text[i + 1:i + 2] in (' ', ''))):
            return text[:i].strip()
    return text.strip().rstrip('.')


def key(p):
    return (p['kind'], p['object'], p.get('measure', ''))


def merge(problems):
    """One problem per (kind, object, measure), in kind order: the objects and the sources of the merged ones join."""
    out = {}
    for p in problems:
        k = key(p)
        if k not in out:
            out[k] = {**p, 'items': list(p.get('items') or []), 'from': list(p.get('from') or []),
                      'via': list(p.get('via') or [])}
            continue
        have = out[k]
        have['items'] = list(dict.fromkeys(have['items'] + list(p.get('items') or [])))
        if not have['from'] and p.get('from'):
            have['from'] = ['']              # found here first, carried as well
        for x in p.get('from') or []:
            if x not in have['from']:
                have['from'].append(x)
        have['via'] = list(have.get('via') or []) + [v for v in p.get('via') or []
                                                      if v.get('result') not in {w.get('result') for w in have.get('via') or []}]
        if not p.get('from') and have['from'] and '' not in have['from']:
            have['from'].insert(0, '')       # found here as well
        if p.get('n') is not None and have.get('n') is not None and p['n'] > have['n']:
            # the larger count's text: the head and the text name the same objects (14 of 14 maps over a
            # text naming 2)
            have.update({k: p[k] for k in ('text', 'means', 'action') if p.get(k)})
        for f in ('n', 'of'):
            if p.get(f) is not None and (have.get(f) is None or p[f] > have[f]):
                have[f] = p[f]
    order = {k: i for i, k in enumerate(KINDS)}
    return sorted(out.values(), key=lambda p: (order.get(p['kind'], 99), bool(p['from']) and '' not in p['from']))


def carried(problems, source, result=None, entry=None):
    """The problems of an input or a step, as they reach the call that read it: their source replaced by `source`.
    With `result` (the input's result file) and `entry` (its run log line), each keeps where it is written in full:
    the input's file, or, for one the input itself only pointed to, the file it pointed to."""
    out = []
    for p in problems:
        q = {**p, 'from': [source], 'items': list(p.get('items') or [])}
        if result is not None:
            q['via'] = [dict(v) for v in p['via']] if pointer(p) else [
                {'result': str(result), 'entry': entry, 'n': p.get('n'), 'of': p.get('of'),
                 'items': len(p.get('items') or [])}]
        else:
            q['via'] = []
        out.append(q)
    return out


def pointer(p):
    """True when a carried problem is shown as one line pointing to the result that holds it in full: not found by this
    call as well, and with the same counts as there."""
    if not p.get('via') or not p.get('from') or '' in p['from']:
        return False
    here = (p.get('n'), p.get('of'), len(p.get('items') or []))
    return any((v.get('n'), v.get('of'), v.get('items')) == here for v in p['via'])


def _holds(cond, row, params=None):
    for part in str(cond).split(' and '):
        if not WHEN.match(part):                 # a parameter against a word: this call's value of it
            col, op, value = WHEN_WORD.match(part).groups()
            if (str((params or {}).get(col)) == value) != (op == '=='):
                return False
            continue
        col, op, value = WHEN.match(part).groups()
        x = num(row.get(col))
        if x is None:
            return None
        y = float(value)
        if not {'>': x > y, '>=': x >= y, '<': x < y, '<=': x <= y, '==': x == y, '!=': x != y}[op]:
            return False
    return True


def refused(record, params):
    """The `say` of the first `refuse:` entry this call's parameters meet, or None: a combination of values the recipe
    cannot read, refused at the call (before any map is converted or job runs), with what to pass."""
    for r in record.get('refuse') or []:
        if _holds(r['when'], params, params):
            return ' '.join(str(r['say']).split())
    return None


def reads_balanced_trans(record, params):
    """Whether this call reads trans contacts with the map's balancing weights, as the measure declares it
    (`balanced_trans:` true, or conditions on its parameters, one holding is enough). Genome-wide ICE that did not
    converge leaves such a reading without weights; a measure that reads cis contacts only, or raw trans counts, is not
    touched by it."""
    spec = record.get('balanced_trans')
    return spec is True or any(_holds(when, params, params) for when in spec or [])


def _fact(values):
    """A fact column over the rows where a problem holds: the range of its numbers, else its words (a test's name and
    why it was not made, a design), each once."""
    values = list(values)
    if any(num(v) is not None for v in values):
        return span(values)
    words = list(dict.fromkeys(str(v) for v in values if v not in (None, '') and str(v) != 'nan'))
    return ', '.join(words[:3]) + (f' (+{len(words) - 3} more)' if len(words) > 3 else '') if words else 'no value'


WHEN_SAID = {'>': 'above', '>=': 'at least', '<': 'below', '<=': 'at most', '==': 'is', '!=': 'is not'}


def when_words(cond):
    """A declared problem's `when` written as words ('band is None and band_high_bp above 1000000'), for a problem
    with no count column whose text would otherwise be the raw expression."""
    out = []
    for part in str(cond).split(' and '):
        m = WHEN.match(part) or WHEN_WORD.match(part)
        if not m:
            out.append(part.strip())
            continue
        col, op, value = m.groups()
        out.append(f'{col} {WHEN_SAID.get(op, op)} {value}')
    return ' and '.join(out)


def declared_problems(record, rows, params=None, units=None):
    """The measure's `problems:` judged on each row of the summary (one per sample, or per sample and set), each
    condition as one problem: in how many rows it holds, the total of its count column and the rows with most, and
    this call's value of each `facts` column (a range over the rows where it holds), the facts to judge it by.
    `params`: this call's parameters (a `when` part `<parameter> == <value>`); `units`: {condition: units} of this
    call and {sample: condition}, read as `units_per_condition` (the units of the row's condition; a row of no one
    condition, a group row, takes the fewest of any condition). Both are known before any job: rendering only."""
    out = []
    per = 'samples' if len({r.get('sample') for r in rows}) == len(rows) else 'rows'
    unit_counts, condition_of = (units or ({}, {}))
    if unit_counts:
        fewest = min(unit_counts.values())
        rows = [{**r, UNITS_PER_CONDITION: unit_counts.get(r.get('condition') or condition_of.get(r.get('sample')),
                                                           fewest)} for r in rows]
    for spec in record.get('problems') or []:
        judged = [(r, _holds(spec['when'], r, params)) for r in rows]
        judged = [(r, h) for r, h in judged if h is not None]
        hit = [r for r, h in judged if h]
        if not hit:
            continue
        col = spec.get('count')
        counts = {}
        for r in hit:
            label = ' '.join(str(r.get(k)) for k in ('sample', 'set') if r.get(k) not in (None, ''))
            counts[label] = num(r.get(col)) if col else None
        ranked = sorted(counts, key=lambda k: -(counts[k] or 0))
        total = sum(v for v in counts.values() if v)
        source = f' ({" ".join(spec["when_source"].split())})' if spec.get('when_source') else ''
        text = (f'{col}: {g(total)} {spec["object"]} in {len(hit)} of {len(judged)} {per}{source}' if col else
                f'{spec["object"]}: {when_words(spec["when"])}{source} in {len(hit)} of {len(judged)} {per}')
        if col and len(hit) > 1:
            text += ' (most in ' + ', '.join(f'{k} {g(counts[k])}' for k in ranked[:3]) + ')'
        text += '.'
        if spec.get('facts'):      # the facts to judge it by, on the rows where the condition holds
            text += ' ' + '; '.join(f'{c} {_fact(r.get(c) for r in hit)}' for c in spec['facts']) + '.'
        if UNITS_PER_CONDITION in spec['when'] and unit_counts:
            text += ' Units per condition in this call: ' + '; '.join(f'{c} {n}' for c, n in unit_counts.items()) + '.'
        text += f' Every one: {spec["table"]}.' if spec.get('table') else ''
        out.append(problem(spec['kind'], spec['object'], text, spec['means'], spec['action'], n=len(hit),
                           of=len(judged), unit=per, items=ranked, measure=record['name']))
    return out


def count_text(p):
    return f', {p["n"]} of {p["of"]} {p["unit"]}'.rstrip() if p.get('n') is not None and p.get('of') else ''
