"""What a call found, kept as structure and rendered twice: the call's result file (RESULT.md, printed whole on stdout
when the agent's own call ends) and the card for people (CARD.md).

A problem is a dict:
  kind     one of KINDS: failed jobs, left out, balance, resolution, depth, validity, depends on choice, design
  object   what it is about (maps, balancing, arms, a parameter, a reading column)
  n, of    how many of how many (None when not counted); unit: what they count (samples, maps, arms, contrasts)
  items    the objects it holds for (sample names, regions), most affected first
  text     what happened in this call
  means    what it means for the reading
  action   what can be done: a registered parameter value, column or call
  from     where it comes from when not from this call itself (an input, an equal-depth branch, query steps)
  via      for a problem carried from an input: where it is written in full ({result, entry, n, of, items}: the input's
           result file, its run log line, and the counts there). Rendered as one line pointing there, unless this call
           found it too or its counts changed here
  measure  the measure that found it, for a measure-specific kind ('' for kinds that hold for maps whatever reads them)
Problems are merged by (kind, object, measure): one line per thing, whatever the number of objects or steps.

A choice is a dict {param, value, how, default, text}: how is 'changed' (the caller's), 'hicrun' (set by the runtime),
'resolved' (a default resolved for this call), 'rule' (an `auto` rule of the measure), 'fallback' (the rule could not
be used), 'default' (a parameter marked `decision:`, at its default) or 'note' (a runtime decision named by its text).

Readings (a measure's `readings:`): main and beside, each {column, table, where, answers, differs_by, of}, with this
call's values. A beside reading with `differs_by` is a fork: another way to read the reading named by `of` (a column;
the main reading when left out). A beside reading without it measures something else and is only read beside.
`change: true` says the readings are signed changes, so a fork of the other sign is a problem of kind 'depends on
choice'."""
import csv
import fnmatch
import json
import re
from pathlib import Path

KINDS = ('failed jobs', 'left out', 'balance', 'resolution', 'depth', 'validity', 'depends on choice', 'design')
DECLARED_KINDS = ('validity', 'left out', 'design', 'depends on choice')
GENERIC = ('left out', 'balance', 'resolution')          # kinds that hold for maps, whatever measure reads them
WHEN = re.compile(r'^\s*([A-Za-z_]\w*)\s*(>=|<=|==|!=|>|<)\s*(-?\d+(?:\.\d+)?(?:[eE][-+]?\d+)?)\s*$')
SHOWN_ITEMS = 4


class AssetError(ValueError):
    """A definition field the runtime cannot read: the message names the file and the field."""


def problem(kind, object, text, means='', action='', n=None, of=None, unit='', items=(), measure='', source=None):
    if kind not in KINDS:
        raise ValueError(f'problem kind {kind!r} is not one of {KINDS}')
    return {'kind': kind, 'object': str(object), 'n': n, 'of': of, 'unit': unit, 'items': list(dict.fromkeys(items)),
            'text': ' '.join(str(text).split()), 'means': ' '.join(str(means or '').split()),
            'action': ' '.join(str(action or '').split()), 'from': [source] if source else [],
            'measure': measure if kind not in GENERIC else ''}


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


# --------------------------------------------------------------------------------------------- definition fields

READING_KEYS = {'column', 'table', 'where', 'answers', 'differs_by', 'of'}
AUTO_KEYS = {'rule', 'source', 'needs', 'fallback', 'fallback_means', 'means', 'scope'}
PROBLEM_KEYS = {'kind', 'when', 'object', 'count', 'facts', 'means', 'action', 'table'}


def check_record(record):
    """Refuse a malformed `readings:`, `problems:`, parameter `decision:` or `auto:` with the file and the field."""
    where = record.get('_path', record.get('name', '?'))

    def bad(field, why):
        raise AssetError(f'{where}: {field}: {why}')

    readings = record.get('readings')
    if readings is not None:
        if not isinstance(readings, dict) or 'main' not in readings:
            bad('readings', 'a mapping with main: {column, answers} and optionally beside: [...] and change: true')
        extra = set(readings) - {'main', 'beside', 'change'}
        if extra:
            bad('readings', f'unknown keys {sorted(extra)} (main, beside, change)')
        if 'change' in readings and not isinstance(readings['change'], bool):
            bad('readings.change', 'true or false')
        beside = readings.get('beside') or []
        if not isinstance(beside, list):
            bad('readings.beside', 'a list of readings')
        tables = set(record.get('outputs') or {})
        for i, r in enumerate([readings['main'], *beside]):
            field = 'readings.main' if i == 0 else f'readings.beside[{i - 1}]'
            if not isinstance(r, dict) or not r.get('column'):
                bad(field, 'a mapping with column: (and answers:)')
            extra = set(r) - READING_KEYS
            if extra:
                bad(field, f'unknown keys {sorted(extra)} ({", ".join(sorted(READING_KEYS))})')
            if r.get('table') and tables and r['table'] not in tables:
                bad(f'{field}.table', f'{r["table"]!r} is not an output table ({", ".join(sorted(tables))})')
            if 'where' in r and not isinstance(r['where'], dict):
                bad(f'{field}.where', 'a mapping {column: value or [values]}')
            if 'of' in r:
                bases = [x['column'] for x in [readings['main'], *beside] if isinstance(x, dict) and x is not r
                         and not x.get('where')]
                if i == 0 or r['of'] not in bases:
                    bad(f'{field}.of', 'the column of another reading (one with no where:) this one is a fork of'
                        + (f' ({", ".join(bases)})' if bases else ''))
                if not r.get('differs_by'):
                    bad(f'{field}.of', 'a fork says what it differs by: give differs_by: with of:')
        of = {r['column']: r['of'] for r in beside if isinstance(r, dict) and r.get('of') and not r.get('where')}
        for col in of:
            seen, x = [col], of[col]
            while x in of and x not in seen:
                seen.append(x)
                x = of[x]
            if x in seen:
                bad('readings.beside', f'the of: chain {" -> ".join(seen + [x])} comes back to itself')
    declared = record.get('problems')
    if declared is not None:
        if not isinstance(declared, list):
            bad('problems', 'a list of conditions')
        for i, p in enumerate(declared):
            field = f'problems[{i}]'
            if not isinstance(p, dict):
                bad(field, 'a mapping')
            extra = set(p) - PROBLEM_KEYS
            if extra:
                bad(field, f'unknown keys {sorted(extra)} ({", ".join(sorted(PROBLEM_KEYS))})')
            for k in ('kind', 'when', 'object', 'means', 'action'):
                if not p.get(k):
                    bad(f'{field}.{k}', 'missing')
            if 'facts' in p:
                columns = (record.get('summary') or {}).get('columns') or []
                if not isinstance(p['facts'], list) or not all(isinstance(c, str) and c for c in p['facts']):
                    bad(f'{field}.facts', 'a list of summary column names')
                unknown = [c for c in p['facts'] if columns and c not in columns]
                if unknown:
                    bad(f'{field}.facts', f'{unknown} are not summary columns ({", ".join(columns)})')
            if p['kind'] not in DECLARED_KINDS:
                bad(f'{field}.kind', f'{p["kind"]!r} is not one of {DECLARED_KINDS}')
            for part in str(p['when']).split(' and '):
                if not WHEN.match(part):
                    bad(f'{field}.when', f'{part.strip()!r} is not "<summary column> <op> <number>" (op one of > >= < '
                                         '<= == !=; several joined by " and ")')
    inputs = set(record.get('inputs') or {}) | set(record.get('references') or [])
    for name, entry in (record.get('parameters') or {}).items():
        if not isinstance(entry, dict):
            continue
        if 'decision' in entry and not isinstance(entry['decision'], str):
            bad(f'parameters.{name}.decision', 'one sentence: why this value, what the other one changes, when to change it')
        if 'auto' in entry:
            auto = entry['auto']
            if not isinstance(auto, dict) or not auto.get('rule'):
                bad(f'parameters.{name}.auto', 'a mapping with rule:, source:, needs: [inputs], fallback:')
            extra = set(auto) - AUTO_KEYS
            if extra:
                bad(f'parameters.{name}.auto', f'unknown keys {sorted(extra)} ({", ".join(sorted(AUTO_KEYS))})')
            needs = auto.get('needs') or []
            if not isinstance(needs, list):
                bad(f'parameters.{name}.auto.needs', 'a list of input or reference names')
            stray = [x for x in needs if x not in inputs]
            if stray:
                bad(f'parameters.{name}.auto.needs', f'{stray} are not inputs or references of this measure '
                                                     f'({", ".join(sorted(inputs)) or "none"}); a rule reads data, '
                                                     'never a comparison')
            if entry.get('default') != 'auto':
                bad(f'parameters.{name}.default', "a parameter with auto: has default 'auto'")
    return record


# ------------------------------------------------------------------------------------------------------- numbers

def is_number(x):
    try:
        float(x)
        return True
    except (TypeError, ValueError):
        return False


def num(x):
    try:
        v = float(x)
    except (TypeError, ValueError):
        return None
    return None if v != v else v


def g(x, digits=3):
    v = num(x)
    return str(x) if v is None else f'{v:.{digits}g}'


def size(bp):
    try:
        n = int(float(bp))
    except (TypeError, ValueError):
        return str(bp)
    return f'{n / 1e6:g} Mb' if n % 1_000_000 == 0 else f'{n / 1e3:g} kb' if n % 1000 == 0 else f'{n} bp'


def span(values):
    vals = [v for v in (num(x) for x in values) if v is not None]
    if not vals:
        return 'no value'
    lo, hi = min(vals), max(vals)
    return g(lo) if g(lo) == g(hi) else f'{g(lo)} to {g(hi)}'


def sign(x):
    v = num(x)
    return None if v is None or v == 0 else (v > 0)


ROW_INTERVALS = (('block_low', 'block_high'), ('ci_low', 'ci_high'), ('pair_min', 'pair_max'))


def _initials(column):
    words = [w for w in str(column).split('_') if w]
    return ''.join(w[0] for w in words) if len(words) > 1 else ''


FEWEST_UNITS = 3          # values a side below which a range is no evidence of spread (replicates_are_the_unit)


def intervals(row, column, named=False):
    """[(low, high)] this row gives for its value of `column`, block interval first: `<column>_block_low/_high`, then
    `<column>_low/_high` and `<column>_ci_low/_high`, each also with the column's initials (md_block_low for
    median_difference); else the row's own `block_low/high`, `ci_low/high` or `pair_min/max` (the range over library
    pairs), read as the interval of the row's one value (a contrast row, a compare row). A block interval comes first
    because the object bootstrap behind `<column>_low/_high` treats the objects as independent. A range over fewer
    than FEWEST_UNITS library pairs (`n_pairs`) is two values, not an interval, and is left out. `named`: [(low, high,
    what)], what = 'block interval', 'interval', 'CI' or 'library pairs'."""
    what = {'_block_low': 'block interval', '_low': 'interval', '_ci_low': 'CI', 'block_low': 'block interval',
            'ci_low': 'CI', 'pair_min': 'library pairs'}
    out = []
    stems = list(dict.fromkeys(x for x in (column, _initials(column)) if x))
    for kind in ('_block', '', '_ci'):
        for stem in stems:
            lo, hi = f'{stem}{kind}_low', f'{stem}{kind}_high'
            a, b = num(row.get(lo)), num(row.get(hi))
            if a is not None and b is not None:
                out.append((a, b, what[f'{kind}_low']))
    if not out:
        pairs = num(row.get('n_pairs'))
        for lo, hi in ROW_INTERVALS:
            if lo == 'pair_min' and pairs is not None and pairs < FEWEST_UNITS:
                continue
            a, b = num(row.get(lo)), num(row.get(hi))
            if a is not None and b is not None:
                out.append((a, b, what[lo]))
    return out if named else [(a, b) for a, b, _ in out]


def _sides(row):
    """(reference values, condition values) of a compare row's `values` column, or None."""
    try:
        vals = json.loads(row.get('values') or '')
        return [float(x) for x in vals['reference']], [float(x) for x in vals['condition']]
    except (TypeError, ValueError, KeyError, AttributeError):
        return None


def _enough(sides):
    """A compare row's values per unit are evidence of spread only with FEWEST_UNITS or more on each side: two values a
    side are a range, not a spread (replicates_are_the_unit: fewer than three units a side, no test)."""
    return bool(sides) and min(len(sides[0]), len(sides[1])) >= FEWEST_UNITS


def separated(row, column):
    """Whether this call's own evidence of spread keeps the row's value of `column` apart from 0: True when every
    interval the row gives for it excludes 0 and, for a compare row with FEWEST_UNITS or more values a side, the two
    sides do not overlap; False when an interval holds 0 or the sides overlap; None when the row gives neither (no
    interval, a range over fewer than FEWEST_UNITS library pairs, fewer than FEWEST_UNITS values a side). No other
    threshold: only the spread the call itself measured."""
    found = []
    for lo, hi in intervals(row, column):
        found.append(not (min(lo, hi) <= 0 <= max(lo, hi)))
    sides = _sides(row)
    if _enough(sides):
        a, b = sides
        found.append(max(a) < min(b) or max(b) < min(a))
    return None if not found else all(found)


def spread_text(row, column):
    """The spread `separated` read, as words: 'block interval -0.03 to 0.04', 'values 0.1, 0.2 against 0.15'."""
    parts = [f'{what} {g(lo)} to {g(hi)}' for lo, hi, what in intervals(row, column, named=True)[:2]]
    sides = _sides(row)
    if _enough(sides):
        parts.append('values ' + ', '.join(g(x) for x in sides[0]) + ' against ' + ', '.join(g(x) for x in sides[1]))
    return '; '.join(parts)


# ------------------------------------------------------------------------------------------------------ declared

def _holds(cond, row):
    for part in str(cond).split(' and '):
        col, op, value = WHEN.match(part).groups()
        x = num(row.get(col))
        if x is None:
            return None
        y = float(value)
        if not {'>': x > y, '>=': x >= y, '<': x < y, '<=': x <= y, '==': x == y, '!=': x != y}[op]:
            return False
    return True


def declared_problems(record, rows):
    """The measure's `problems:` judged on each row of the summary (one per sample, or per sample and set), each
    condition as one problem: in how many rows it holds, the total of its count column and the rows with most, and
    this call's value of each `facts` column (a range over the rows where it holds), the facts to judge it by."""
    out = []
    per = 'samples' if len({r.get('sample') for r in rows}) == len(rows) else 'rows'
    for spec in record.get('problems') or []:
        judged = [(r, _holds(spec['when'], r)) for r in rows]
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
        text = (f'{col}: {g(total)} {spec["object"]} in {len(hit)} of {len(judged)} {per}' if col else
                f'{spec["when"]} in {len(hit)} of {len(judged)} {per}')
        if col and len(hit) > 1:
            text += ' (most in ' + ', '.join(f'{k} {g(counts[k])}' for k in ranked[:3]) + ')'
        text += '.'
        if spec.get('facts'):      # the facts to judge it by, on the rows where the condition holds
            text += ' ' + '; '.join(f'{c} {span(r.get(c) for r in hit)}' for c in spec['facts']) + '.'
        text += f' Every one: {spec["table"]}.' if spec.get('table') else ''
        out.append(problem(spec['kind'], spec['object'], text, spec['means'], spec['action'], n=len(hit),
                           of=len(judged), unit=per, items=ranked, measure=record['name']))
    return out


# ------------------------------------------------------------------------------------------------------- choices

def _facts_choices(jobs, param):
    """{chosen: {value: count}, of, fallback: [labels], reasons, table, jobs} from the jobs' facts `choices[param]`, or
    from a plain facts[param] string (the value each job used), or None."""
    out = {'chosen': {}, 'of': '', 'total': 0, 'fallback': [], 'reasons': [], 'table': '', 'jobs': 0, 'notes': []}
    found = False
    for job in jobs:
        facts = getattr(job, 'facts', None) or {}
        spec = (facts.get('choices') or {}).get(param)
        if spec is None and isinstance(facts.get(param), str):
            spec = {'chosen': facts[param]}
        if spec is None:
            continue
        found = True
        out['jobs'] += 1
        chosen = spec.get('chosen')
        if isinstance(chosen, dict):
            for v, c in chosen.items():
                out['chosen'][str(v)] = out['chosen'].get(str(v), 0) + (num(c) or 0)
            out['total'] += num(spec.get('of')) or sum(num(c) or 0 for c in chosen.values())
        elif chosen is not None:
            out['chosen'][str(chosen)] = out['chosen'].get(str(chosen), 0) + 1
            out['total'] += 1
            out['of'] = out['of'] or 'samples'
        out['of'] = out['of'] or spec.get('unit') or (spec['of'] if isinstance(spec.get('of'), str) else '')
        if spec.get('fallback'):
            out['fallback'].append(job.label)
        if spec.get('reason') and spec['reason'] not in out['reasons']:
            out['reasons'].append(spec['reason'])
        for k in ('unranked_means', 'means'):
            if spec.get(k):
                out['notes'].append(f'{job.label}: {spec[k]}')
        out['table'] = out['table'] or spec.get('table') or ''
    return out if found else None


def _chosen_text(info):
    total = info['total'] or sum(info['chosen'].values())
    ranked = sorted(info['chosen'].items(), key=lambda kv: -kv[1])
    unit = info['of'] or ('samples' if info['jobs'] else '')
    if len(ranked) == 1:
        return f'{ranked[0][0]} in every one of {g(total)} {unit}'.strip()
    first, rest = ranked[0], ranked[1:]
    return (f'{first[0]} in {g(first[1])} of {g(total)} {unit}, ' + ', '.join(f'{v} in {g(c)}' for v, c in rest)).strip()


def rule_choices(record, params, given, jobs):
    """(choices, problems) of the parameters left at 'auto': what the measure's rule (`auto:`) or the recipe chose, from
    the jobs' facts; a rule that could not be used gives a validity problem."""
    choices, problems = [], []
    for name, entry in (record.get('parameters') or {}).items():
        if not isinstance(entry, dict) or name in given or params.get(name) != 'auto':
            continue
        auto = entry.get('auto') or {}
        info = _facts_choices(jobs, name)
        rule = f' (rule: {auto["rule"]})' if auto.get('rule') else ''
        if info is None:
            if auto:
                choices.append({'param': name, 'value': 'auto', 'how': 'rule', 'default': 'auto',
                                'text': f'{name} = auto: the recipe did not report its choice{rule}'})
            continue
        table = f'. Every one: {info["table"]}' if info['table'] else ''
        if info['notes']:
            table += '. ' + '; '.join(info['notes'][:3]) + (f'; +{len(info["notes"]) - 3} more' if len(info['notes']) > 3 else '')
        if info['fallback'] and auto:
            fb = auto.get('fallback')
            reason = '; '.join(info['reasons'][:2]) + (f' (+{len(info["reasons"]) - 2} more on the card)'
                                                        if len(info['reasons']) > 2 else '') or 'its inputs were missing'
            choices.append({'param': name, 'value': fb, 'how': 'fallback', 'default': 'auto',
                            'text': f'{name} = auto: {reason} -> {fb} in {len(info["fallback"])} of {info["jobs"]} '
                                    f'samples{rule}{table}'})
            other = [c for c in entry.get('choices') or [] if c not in ('auto', fb)]
            needs = auto.get('needs') or []
            problems.append(problem(
                'validity', name, f'The {name} rule could not be used ({reason}), so {name}={fb!r} was used.',
                auto.get('fallback_means') or auto.get('means') or f'the rule exists because {fb} is not always right: '
                f'{auto["rule"]}',
                '; '.join([*([', '.join(f'{x}=<...>' for x in needs) + ' lets the rule run'] if needs else []),
                           *([f'{name}={o!r}' for o in other])]),
                n=len(info['fallback']), of=info['jobs'], unit='samples', items=info['fallback'],
                measure=record['name']))
            if len(info['fallback']) == info['jobs']:
                continue
        choices.append({'param': name, 'value': 'auto', 'how': 'rule', 'default': 'auto',
                        'text': f'{name} = auto: {_chosen_text(info)}{rule}{table}'})
    return choices, problems


NUMBER = re.compile(r'(?<![A-Za-z_\d.])[-+]?\d+(?:\.\d+)?(?:e[-+]?\d+)?(?![A-Za-z_\d])')


def same_text_merged(texts):
    """Texts that differ only in their numbers (one finding per sample, each with its own values) as one text, each
    number given as its range over them; texts of another form stay apart, in order. The numbers per sample stay in
    the tables and on the card."""
    groups = {}
    for text in texts:
        groups.setdefault(NUMBER.sub('#', text), []).append(text)
    out = []
    for form, members in groups.items():
        if len(set(members)) == 1:
            out.append(members[0])
            continue
        columns = list(zip(*[NUMBER.findall(t) for t in members]))
        pieces = form.split('#')
        text = pieces[0]
        for values, piece in zip(columns, pieces[1:]):
            nums = sorted(values, key=float)
            text += (nums[0] if nums[0] == nums[-1] else f'{nums[0]} to {nums[-1]}') + piece
        out.append(text)
    return out


def given_text(default):
    """How a value the caller set is shown beside it: a change of a default, or a value for a parameter that has none
    (default None: the question sets it, such as a layer or a flank)."""
    return 'your value; default None' if default is None else f'your change; default {default!r}'


def param_choices(record, params, changed, given, resolved, shown=(), why=None):
    """Choices of the caller and of the definition: changed parameters (the caller's, or set by hicrun), defaults
    resolved for this call, parameters left at 'auto' that hicrun resolved, parameters marked `decision:`."""
    out = []
    spec = record.get('parameters') or {}
    for name, c in changed.items():
        how = 'changed' if name in given else 'hicrun'
        reason = (why or {}).get(name)
        text = (f'{name} = {c["value"]!r} ({given_text(c["default"])})' if how == 'changed' else
                f'{name} = {c["value"]!r} (set by hicrun' + (f': {reason}' if reason else '') + f'; default {c["default"]!r})')
        out.append({'param': name, 'value': c['value'], 'how': how, 'default': c['default'], 'text': text})
    for line in resolved or []:
        out.append({'param': str(line).split(' ', 1)[0], 'value': None, 'how': 'resolved', 'default': None,
                    'text': str(line)})
    named = {c['param'] for c in out} | set(shown)
    for name, entry in spec.items():
        if not isinstance(entry, dict) or name in named or name in given:
            continue
        if entry.get('default') == 'auto' and params.get(name) not in ('auto', None):
            out.append({'param': name, 'value': params[name], 'how': 'resolved', 'default': 'auto',
                        'text': f'{name} = auto -> {params[name]!r}'})
        elif entry.get('decision'):
            out.append({'param': name, 'value': params.get(name), 'how': 'default', 'default': entry.get('default'),
                        'text': f'{name} = {params.get(name)!r} (default; a decision: hic describe {record["name"]})'})
    return out


# ------------------------------------------------------------------------------------------------------ readings

def _file_of(record, table):
    summary = (record.get('summary') or {}).get('table')
    if not table or table == summary:
        return 'values.tsv'
    return ((record.get('outputs') or {}).get(table) or {}).get('file') or f'{table} table'


def _matches(row, where):
    """A row matches when each `where` column has one of the values; a value with * is a pattern ('vs *')."""
    for k, v in (where or {}).items():
        allowed = [str(x) for x in (v if isinstance(v, list) else [v])]
        if not any(fnmatch.fnmatchcase(str(row.get(k)), a) if '*' in a else str(row.get(k)) == a for a in allowed):
            return False
    return True


def _row_key(row, skip):
    return tuple(sorted((k, str(v)) for k, v in row.items()
                        if k not in skip and v not in (None, '') and not is_number(v) and not k.endswith('_equal_depth')))


def _pattern(v):
    return any('*' in str(x) for x in (v if isinstance(v, list) else [v]))


def reading_rows(record, spec, values, jobs, evidence=False):
    """[(key, value)] of one reading: from the call's values.tsv rows (the summary table) or each job's table. A `where`
    column given as a pattern ('vs *') stays in the key, so the rows say which value they matched. With `evidence`,
    [(key, value, separated, spread)]: whether the row's own spread keeps the value apart from 0, and that spread."""
    summary = (record.get('summary') or {}).get('table')
    table, col, where = spec.get('table') or summary, spec['column'], spec.get('where') or {}
    skip = {col, *[k for k, v in where.items() if not _pattern(v)]}
    one = ((lambda key, r: (key, r.get(col), separated(r, col), spread_text(r, col))) if evidence else
           (lambda key, r: (key, r.get(col))))
    if table == summary and not where:
        return [one(_row_key(r, skip), r) for r in values if col in r]
    out = []
    for job in jobs:
        path = (getattr(job, 'tables', None) or {}).get(table)
        if getattr(job, 'error', '') or not path or not Path(path).is_file():
            continue
        with open(path) as handle:
            for r in csv.DictReader(handle, delimiter='\t'):
                if col in r and _matches(r, where):
                    out.append(one((('job', job.label),) + _row_key(r, skip), r))
    return out


def fork_base(spec, reading):
    """The reading a fork is another way to read (its `of`, else the main reading), or None for a beside reading with no
    `differs_by`: it measures something else."""
    if not reading.get('differs_by'):
        return None
    if reading.get('of'):
        return next((x for x in [spec['main'], *(spec.get('beside') or [])]
                     if x['column'] == reading['of'] and not x.get('where')), spec['main'])
    return spec['main']


def readings(record, values, jobs):
    """The call's readings: [{role, column, table, file, where, answers, differs_by, base, rows, agree, of}] (main
    first), or [] when the measure declares none. A fork (a beside reading with `differs_by`) that is its base
    reading's column of the same table in other rows (`where`: another background, another class rule), or any fork
    with `change: true`, carries in how many paired rows its sign agrees with its base reading, and the paired rows of
    the other sign, judged on each row's own spread (`separated`):
      flipped    both apart from 0 (or one or both with no spread in this call: `unknown` names those readings),
                 as (key, base value, its spread, value, its spread);
      one_sided  one apart from 0, the other's interval holding 0: a change under one choice and none under the other.
    Rows where neither is apart from 0, or one holds 0 and the other has no spread, have no direction to set against
    each other and are left out."""
    spec = record.get('readings')
    if not spec:
        return []
    out = []
    listed = [('main', spec['main']), *[('beside', b) for b in spec.get('beside') or []]]
    full = {id(r): reading_rows(record, r, values, jobs, evidence=True) for _, r in listed}
    rows_of = {k: [(key, v) for key, v, _, _ in rows] for k, rows in full.items()}
    for role, r in listed:
        rows = rows_of[id(r)]
        base = fork_base(spec, r) if role == 'beside' else None
        item = {'role': role, 'column': r['column'], 'table': r.get('table'), 'file': _file_of(record, r.get('table')),
                'where': r.get('where') or {}, 'answers': r.get('answers', ''), 'differs_by': r.get('differs_by', ''),
                'base': base['column'] if base else None, 'base_where': (base or {}).get('where') or {},
                'rows': rows, 'spread': [t.split('; ')[0] for _, _, _, t in full[id(r)]],
                'agree': None, 'of': None, 'flipped': [], 'one_sided': [], 'unknown': []}
        base_rows = full.get(id(base)) if base else None
        if base_rows and (spec.get('change') or (r['column'] == base['column']
                                                 and (r.get('table') or None) == (base.get('table') or None)
                                                 and (r.get('where') or {}) != (base.get('where') or {}))):
            keys = set(base.get('where') or {}) | set(r.get('where') or {})
            main = {}
            for k, v, s, t in base_rows:
                main.setdefault(_strip(k, keys), (v, s, t))
            pairs = [(k, *main[_strip(k, keys)], v, s, t) for k, v, s, t in full[id(r)] if _strip(k, keys) in main]
            signed = [x for x in pairs if sign(x[1]) is not None and sign(x[4]) is not None]
            item['of'] = len(signed)
            item['agree'] = sum(sign(a) == sign(b) for _, a, _, _, b, _, _ in signed)
            for k, a, sa, ta, b, sb, tb in signed:
                if sign(a) == sign(b) or (sa is not True and sb is not True and False in (sa, sb)):
                    continue                     # same sign, or no direction on either side
                if False in (sa, sb):            # (key, base value, its spread, value, its spread, base is apart)
                    item['one_sided'].append((k, a, ta, b, tb, sa is True))
                    continue
                item['flipped'].append((k, a, ta, b, tb))
                for name, s in ((base['column'], sa), (r['column'], sb)):
                    if s is None and name not in item['unknown']:
                        item['unknown'].append(name)
        out.append(item)
    return out


def _strip(k, keys):
    return tuple(x for x in k if x[0] not in keys)


def _where_text(where, rows=()):
    """`column=value` of a reading's `where`; a pattern ('vs *') is given as the values its rows matched."""
    parts = []
    for k, v in where.items():
        if _pattern(v):
            seen = list(dict.fromkeys(dict(key).get(k) for key, *_ in rows if dict(key).get(k) is not None))
            v = ', '.join(seen) if seen else v
        parts.append(f'{k}={v}')
    return ', '.join(parts)


def _labels(keys, most=3):
    """{row key: label}: the identifying columns whose value differs between these rows (a set, a contrast, a class
    pair, a sample), as `column=value`; a job or sample name alone stands for itself. Columns the rows share say
    nothing about which row it is and are left out."""
    keys = list(dict.fromkeys(keys))
    names = list(dict.fromkeys(name for k in keys for name, _ in k))
    differ = [n for n in names if len({dict(k).get(n) for k in keys}) > 1][:most]
    out = {}
    for k in keys:
        d = dict(k)
        parts = [d[n] if n in ('job', 'sample') else f'{n}={d[n]}' for n in differ if d.get(n) is not None]
        out[k] = ' '.join(parts) or d.get('job') or d.get('sample') or 'row'
    return out


def _row_labels(keys):
    """[label] of rows in order: `_labels`, and where two rows share a label (rows the key does not tell apart) each
    with its place among them ('#1', '#2'), so a value and its interval stay with their row."""
    keys = list(keys)
    label = _labels(keys)
    names = [label[k] for k in keys]
    seen, out = {}, []
    for name in names:
        seen[name] = seen.get(name, 0) + 1
        out.append(f'{name} #{seen[name]}' if names.count(name) > 1 else name)
    return out


def reading_line(item, shown=4, failed=False):
    """One reading with this call's values: each row's value (up to `shown` rows; the main reading's with the first
    interval its row gives), else their range over the rows; a reading with no value says why (`failed`: the call's jobs failed, else no row of its table holds it)."""
    vals = [v for _, v in item['rows']]
    where = f' rows {_where_text(item["where"], item["rows"])}' if item['where'] else ''
    head = f'{item["column"]} ({item["file"]}{where})'
    if not vals:
        numbers = ('no value: the jobs failed (Problems: failed jobs)' if failed else
                   f'no value: no row of {item["file"]} holds it in this call')
    elif len(vals) <= shown:
        labels = _row_labels(k for k, _ in item['rows'])
        spread = (item.get('spread') or []) if item['role'] == 'main' else []
        spread = spread + [''] * (len(vals) - len(spread))
        numbers = ', '.join(f'{name} {g(v)}' + (f' ({t})' if t else '')
                            for name, (_, v), t in zip(labels, item['rows'], spread))
    else:
        numbers = f'{span(vals)} over {len(vals)} rows'
    text = f'{head}: {numbers}'
    if item['answers']:
        text += f'. Answers: {item["answers"]}'
    if item['role'] == 'beside' and item['of']:
        text += f'. Same sign as the main reading in {item["agree"]} of {item["of"]}'
    return text


def flipped_problems(record, items):
    """A fork whose sign differs from its base reading where it counts, as one problem each: rows where both are
    apart from 0 and of opposite signs (or where the call gives no spread for one or both, said so), and rows where
    one is apart from 0 and the other is not (a change under one choice, none under the other). Rows where neither is
    apart from 0 are not a fork of direction and give no problem (`readings`)."""
    out = []
    for item in items:
        if item['role'] != 'beside' or not (item['flipped'] or item['one_sided']):
            continue
        main = next((x for x in items if x['column'] == item['base'] and x['where'] == item['base_where']), items[0])
        keys = [k for k, *_ in item['flipped']] + [k for k, *_ in item['one_sided']]
        label = _labels([k for k, _ in item['rows']] + keys)
        where = lambda x: f' rows {_where_text(x["where"], x["rows"])}' if x['where'] else ''
        first = ('The main reading ' if main['role'] == 'main' else 'The reading ') + f'{main["column"]}{where(main)}'
        other = f'{item["column"]}{where(item)} ({item["answers"] or "read beside it"})'
        choice = item['differs_by'] or 'the choice between the two readings'
        texts, means = [], []
        if item['flipped']:
            def both(a, ta, b, tb):
                return f'{g(a)}' + (f' ({ta})' if ta else '') + f' against {g(b)}' + (f' ({tb})' if tb else '')
            shown = '; '.join(f'{label[k]} {both(*rest)}' for k, *rest in item['flipped'][:3])
            texts.append(f'{first} and {other} have opposite signs in {len(item["flipped"])} of {item["of"]} ({shown}).')
            if item['unknown']:
                texts.append(f'This call gives no spread (no interval, no values per unit) for {" and ".join(item["unknown"])}, '
                             'so it cannot tell whether the sign is beyond noise there.')
            means.append(f'the direction depends on {choice}')
        if item['one_sided']:
            def pair(a, ta, b, tb, apart):
                x, y = (', apart from 0', ', holds 0') if apart else (', holds 0', ', apart from 0')
                return f'{g(a)} ({ta}{x}) against {g(b)} ({tb}{y})'
            shown = '; '.join(f'{label[k]} {pair(*rest)}' for k, *rest in item['one_sided'][:3])
            n = len(item['one_sided'])
            texts.append((f'{first} and {other} differ in whether there is a change in {n} of {item["of"]} rows'
                          if not item['flipped'] else
                          f'In {n} more row{"s" if n > 1 else ""} they differ in whether there is a change')
                         + f': one is apart from 0, the interval of the other holds 0 ({shown}).')
            means.append(f'whether there is a change depends on {choice}')
        out.append(problem(
            'depends on choice', item['column'] + (f' {_where_text(item["where"], item["rows"])}' if item['where'] else ''),
            ' '.join(texts), '; '.join(means) + '; both readings are defined, neither is an error',
            f'report both and say which reading each claim uses ({item["file"]})',
            n=len(keys), of=item['of'], unit='rows', items=[label[k] for k in keys], measure=record['name']))
    return out


# ------------------------------------------------------------------------------------------------------- render

def status(problems, failed=False):
    if failed:
        return 'failed'
    return 'ok' if not problems else f'{len(problems)} problem' + ('s' if len(problems) > 1 else '')


def _count_text(p):
    return f', {p["n"]} of {p["of"]} {p["unit"]}'.rstrip() if p.get('n') is not None and p.get('of') else ''


def problem_lines(problems, pointers=True):
    """The Problems section. A problem carried from an input is one line pointing to the input's result file, which
    holds it in full (`pointers`; the card for people writes every problem in full)."""
    lines = []
    for i, p in enumerate(problems, 1):
        count = _count_text(p)
        items = p.get('items') or []
        shown = (': ' + ', '.join(map(str, items[:SHOWN_ITEMS])) + (f', +{len(items) - SHOWN_ITEMS} more'
                                                                     if len(items) > SHOWN_ITEMS else '')) if items else ''
        if pointers and pointer(p):
            srcs = [s for s in p['from'] if s]
            where = '; '.join(f'run log line {v["entry"]}, {v["result"]}' if v.get('entry') else v['result']
                              for v in p['via'][:2])
            lines.append(f'{i}. {p["kind"].capitalize()} ({p["object"]}{count}{shown}). From '
                         + '; '.join(srcs[:3]) + (f'; +{len(srcs) - 3} more' if len(srcs) > 3 else '')
                         + f': the same problem, written in full there ({where}).')
            continue
        head = f'{i}. {p["kind"].capitalize()} ({p["object"]}{count}{shown}). {p["text"]}'
        if p.get('means'):
            head += f' {p["means"][0].upper()}{p["means"][1:]}' + ('' if p['means'].endswith('.') else '.')
        lines.append(head)
        if p.get('action'):
            lines.append(f'   -> {p["action"]}')
        srcs = [s for s in p.get('from') or [] if s]
        if srcs:
            lines.append('   From ' + ('this call and ' if '' in (p.get('from') or []) else '') + '; '.join(srcs[:4])
                         + (f'; +{len(srcs) - 4} more' if len(srcs) > 4 else '') + '.')
    return lines


RUNLOG_PROBLEMS = 240          # characters of the problems on a run log line before +N more


def runlog_problems(problems, width=RUNLOG_PROBLEMS):
    """The problems on the call's run log line: kind and object of each (with its count), one carried from an input
    marked with the call it comes from (its run log line) or the input's name; cut at `width` with +N more."""
    parts = []
    for p in problems:
        n = f' {p["n"]}/{p["of"]} {p["unit"]}'.rstrip() if p.get('n') is not None and p.get('of') else ''
        text = f'{p["kind"]}: {p["object"]}{n}'
        if p.get('via') and '' not in (p.get('from') or []):
            entries = list(dict.fromkeys(v['entry'] for v in p['via'] if v.get('entry')))
            text += (', from call ' + ', '.join(map(str, entries[:3])) if entries else
                     ', from ' + ', '.join(s.split(' (')[0] for s in p['from'][:2] if s))
        parts.append(' '.join(text.replace('—', '-').split()))
    out, used = [], 0
    for i, part in enumerate(parts):
        if out and used + len(part) + 2 > width:
            return '; '.join(out) + f'; +{len(parts) - i} more'
        out.append(part)
        used += len(part) + 2
    return '; '.join(out)


def render(heading, line2, problems, choices, result_lines, files):
    out = [heading, line2, '']
    if problems:
        out += ['## Problems', *problem_lines(problems), '']
    if choices:
        out += ['## Choices', *[f'- {c["text"]}' for c in choices], '']
    if result_lines:
        out += ['## Result', *result_lines, '']
    if files:
        width = max(len(f) for f, _ in files) + 2
        out += ['## Files', *[f'{f.ljust(width)}{what}' for f, what in files]]
    return '\n'.join(out).rstrip() + '\n'


def columns_text(columns, limit=8):
    names = [str(c) for c in columns]
    return ', '.join(names[:limit]) + (f', ... ({len(names)} columns)' if len(names) > limit else '')


# ---------------------------------------------------------------------------------------------------- compare

def primary_rows(rows):
    """Each contrast's primary row (or its first row when none is primary), in contrast order."""
    out = {}
    for r in rows:
        c = r.get('contrast', '')
        is_primary = str(r.get('primary', '')).lower() == 'true'
        if c not in out or (is_primary and str(out[c].get('primary', '')).lower() != 'true'):
            out[c] = r
    return list(out.values())


def test_row_text(r):
    """One primary test row: test, n and what n counts, effect, p, smallest p the design allows, q."""
    head = f'{r.get("contrast", "")}: {r.get("test", "") or "no test"}'
    n = f'n {r.get("n_reference", "")}/{r.get("n_condition", "")}' + (f' {r["p_counts"]}' if r.get('p_counts') else '')
    p = r.get('p', '')
    parts = [n, f'effect {g(r.get("effect", ""))}']
    if num(p) is not None:
        parts += [f'p {g(p)}', f'q {g(r.get("q_bh", ""))}']
        floor = num(r.get('p_floor'))
        if floor is not None:
            parts.append(f'p floor {g(floor)}' + (' (no p below it is possible with these units)' if floor >= 0.05 else ''))
    else:
        parts.append('no p' + (f' ({r["note"]})' if r.get('note') else ''))
    return f'{head}; ' + ', '.join(parts)


def reference_range_text(r, reference):
    """For a primary row with no test (n <= 2 units on a side), where each condition unit's value lies against the
    range of the reference units: inside it, above it or below it (equal to it with one reference unit). A description
    on the values the row holds (its `values` column), with no threshold and no verdict; '' when the row has a p or no
    values."""
    if num(r.get('p')) is not None or not r.get('values'):
        return ''
    try:
        vals = json.loads(r['values'])
        ref = [float(x) for x in vals['reference']]
        cond = [float(x) for x in vals['condition']]
    except (TypeError, ValueError, KeyError):
        return ''
    if not ref or not cond:
        return ''
    lo, hi = min(ref), max(ref)
    name = str(r.get('contrast', '')).split(' vs ')[0] or 'condition'

    def where(v):
        if v > hi:
            return 'above it'
        if v < lo:
            return 'below it'
        return 'equal to it' if lo == hi else 'inside it'
    span = (f'{g(lo)} (one unit: no range)' if lo == hi else f'{", ".join(g(x) for x in sorted(ref))} (range {g(lo)} to {g(hi)})')
    return (f'values: reference {reference} {span}; {name} '
            + ', '.join(f'{g(v)} {where(v)}' for v in cond))


def design_line(design):
    units = '; '.join(f'{c} {len(u)}' for c, u in design['units'].items())
    pairs = len(design.get('pairs') or [])
    return (f'Design: units per condition {units}; strata {design.get("strata_field") or "none"}; registered pairs '
            f'{pairs}' + (f'; within {design["within"]}' if design.get('within') else '')
            + (f'; compared on {design["level"]}' if design.get('level') else '') + '.')
