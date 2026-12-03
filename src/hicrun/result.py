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

Readings (a measure's `readings:`): main, also and beside, each {column, table, where, answers, differs_by, of}, with
this call's values. An `also` reading is the main reading of another comparison the call makes (each stratum read
alone, every map against every other, the rows against a control): printed as a Main line, never set against the main
reading. A beside reading with `differs_by` is a fork: another way to read the reading named by `of` (a column; the
main reading when left out). A beside reading without it measures something else and is only read beside.
`change: true` says the readings are signed changes, so a fork of the other sign is a problem of kind 'depends on
choice'."""
import csv
import fnmatch
import io
import json
import math
import operator
import os
import re
from pathlib import Path

from . import blocks as bl, config

KINDS = ('failed jobs', 'left out', 'balance', 'resolution', 'depth', 'validity', 'depends on choice', 'design')
DECLARED_KINDS = ('validity', 'left out', 'design', 'depends on choice')
GENERIC = ('left out', 'balance', 'resolution')          # kinds that hold for maps, whatever measure reads them
WHEN = re.compile(r'^\s*([A-Za-z_]\w*)\s*(>=|<=|==|!=|>|<)\s*(-?\d+(?:\.\d+)?(?:[eE][-+]?\d+)?)\s*$')
WHEN_WORD = re.compile(r'^\s*([A-Za-z_]\w*)\s*(==|!=)\s*([A-Za-z_][\w.+-]*)\s*$')   # a parameter against a value
UNITS_PER_CONDITION = 'units_per_condition'   # reserved in `when`: the units of the row's condition in this call
SHOWN_ITEMS = 4


class AssetError(ValueError):
    """A definition field the runtime cannot read: the message names the file and the field."""


def problem(kind, object, text, means='', action='', n=None, of=None, unit='', items=(), measure='', source=None,
            fork=None):
    """`fork` (a 'depends on choice' found by setting two readings against each other): {'base', 'reading', 'kinds':
    [(kind, n, of, unit)]}, the two readings and how they differ (FORK_KINDS), for the run log line."""
    if kind not in KINDS:
        raise ValueError(f'problem kind {kind!r} is not one of {KINDS}')
    out = {'kind': kind, 'object': str(object), 'n': n, 'of': of, 'unit': unit, 'items': list(dict.fromkeys(items)),
           'text': ' '.join(str(text).split()), 'means': ' '.join(str(means or '').split()),
           'action': ' '.join(str(action or '').split()), 'from': [source] if source else [],
           'measure': measure if kind not in GENERIC else ''}
    if fork:
        out['fork'] = {'base': str(fork['base']), 'reading': str(fork['reading']),
                       'kinds': [tuple(k) for k in fork['kinds'] if k[1]]}
    return out


# the kinds of a step's problem a query may read both ways in its own result (a fork's `reads`, hicrun.page): a choice
# the data or the question settle ('depends on choice'), or a design fact whose remedy the query applies itself
# ('design'). A problem of any other kind (validity, failed jobs, maps left out, balancing, resolution, depth) always
# reaches the call's Problems.
CHECKABLE = ('depends on choice', 'design')


def turn_lines(steps):
    """The **turns without spread** part of a query's Result: each step reading read along the values of a choice
    (`across`) whose sign or order turns only where the call gives no spread on either side (a fact of the call, no
    problem), one line per measure and reading: the first step's numbers, the other steps that turn so named after it
    (their RESULT.md holds their numbers). `steps` [(step key, measure name, readings)]."""
    got = {}
    for key, name, items in steps:
        for item in items or []:
            if item.get('role') != 'across' or any(_across_evident(f) for f in item.get('forks') or []):
                continue
            text = _across_no_spread(item)
            if text:
                got.setdefault((name, item['name']), []).append((key, item, text))
    if not got:
        return []
    out = ['**turns without spread**: step readings at other values of a choice whose sign or order turns where this '
           'call gives no spread on either side (each value\'s numbers in the step\'s result file)']
    for (name, reading), hits in got.items():
        key, item, text = hits[0]
        more = [k for k, _, _ in hits[1:]]
        out.append(f'- {reading} ({name}, step {key}' + (f'; step {", step ".join(more)} turns too' if more else '')
                   + f'; {item["file"]}): {text}.')
    return out


# how two readings of one question differ, as the run log line names it
FORK_KINDS = ('opposite signs', 'units on opposite sides', 'apart under one only', 'found under one only',
              'evidence across the cut', 'order reversed', 'order under one only', 'signs differ, no spread')
NO_EVIDENCE = ('signs differ, no spread',)       # a fork the call cannot tell from noise


def first_clause(text):
    """A definition sentence up to its first colon, semicolon or full stop outside parentheses (a reading's `answers`
    named in a problem: what the reading answers, not every caution after it)."""
    text, depth = ' '.join(str(text or '').split()), 0
    for i, ch in enumerate(text):
        depth += (ch == '(') - (ch == ')')
        if depth == 0 and (ch in ':;' or (ch == '.' and text[i + 1:i + 2] in (' ', ''))):
            return text[:i].strip()
    return text.strip().rstrip('.')


def fork_head(base, base_answers, name, answers, choice):
    """'<base> (<what it answers>) and <name> (<what it answers>) are two ways to read one question, differing by
    <choice>': the first sentence of a 'depends on choice' found by setting two readings against each other. Each
    reading says what it answers, so neither reads as the error of the other and the question can pick one."""
    said = lambda a: first_clause(a) or 'read beside it'
    return (f'{base} ({said(base_answers)}) and {name} ({said(answers)}) are two ways to read one question, differing '
            f'by {choice}')


def fork_action(where, unit='rows'):
    """What to do about a fork with evidence on both sides: the agent gives the reading its question asks for, or both;
    the library names no preferred one (a source that read one is a reference on that reading's line, not a rule)."""
    return ('give the reading the question asks for and say why, or both where the question does not settle it; say '
            "which reading each claim uses; a source that read one of them is named on that reading's line, as a "
            f'reference (every {unit.rstrip("s")}: {where})')


def no_spread_action(where, with_spread=(), unit='rows'):
    """What to do about signs that differ where the call gives no spread: what would settle it, and that until then
    the sign is no direction under either reading."""
    cols = f' ({", ".join(with_spread)})' if with_spread else ''
    return (f'a reading with an interval{cols} or a call with units per condition settles it; until then a sign here '
            f'is no direction under either reading (every {unit.rstrip("s")}: {where})')


def _merge_fork(a, b):
    """The fork of two merged problems: the same two readings keep, per kind, the larger count."""
    if not a or not b or (a['base'], a['reading']) != (b['base'], b['reading']):
        return a or b
    kinds = {k[0]: k for k in a['kinds']}
    for k in b['kinds']:
        if k[0] not in kinds or k[1] > kinds[k[0]][1]:
            kinds[k[0]] = k
    return {**a, 'kinds': sorted(kinds.values(), key=lambda k: FORK_KINDS.index(k[0]) if k[0] in FORK_KINDS else 99)}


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
        if have.get('fork') or p.get('fork'):
            have['fork'] = _merge_fork(have.get('fork'), p.get('fork'))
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

OUTPUT_KEYS = {'file', 'columns', 'id_columns'}
READING_KEYS = {'column', 'table', 'where', 'answers', 'differs_by', 'of', 'sense', 'least_difference', 'test', 'ranks',
                'lower_bound', 'absent', 'found_when', 'against', 'why_empty', 'defined_where', 'neutral'}
# a reading of one table along the values of one choice (`readings.across`): the rows at each value of `by` set against
# the rows at the value the main reading uses (the call's value of `param`, or the fixed `at`)
ACROSS_KEYS = {'table', 'column', 'by', 'param', 'at', 'answers', 'of', 'where', 'differs_by', 'ranks', 'why_empty',
               'defined_where', 'lower_bound', 'neutral'}
TEST_KEYS = {'binomial', 'p', 'rows', 'blocks'}
AUTO_KEYS = {'rule', 'source', 'needs', 'fallback', 'fallback_means', 'means', 'scope'}
PROBLEM_KEYS = {'kind', 'when', 'object', 'count', 'facts', 'means', 'action', 'table', 'when_source'}


def check_record(record):
    """Refuse a malformed `readings:`, `problems:`, parameter `decision:` or `auto:` with the file and the field."""
    where = record.get('_path', record.get('name', '?'))

    def bad(field, why):
        raise AssetError(f'{where}: {field}: {why}')

    for table, spec in (record.get('outputs') or {}).items():
        ids = spec.get('id_columns') if isinstance(spec, dict) else None
        if ids is not None and (not isinstance(ids, list) or not all(isinstance(c, str) and c for c in ids)):
            bad(f'outputs.{table}.id_columns', 'a list of column names (the columns that name a row; every other '
                                               'text column is a fact of it)')
    readings = record.get('readings')
    if readings is not None:
        if not isinstance(readings, dict) or 'main' not in readings:
            bad('readings', 'a mapping with main: {column, answers} and optionally also: [...], beside: [...], '
                            'across: [...] and change: true')
        extra = set(readings) - {'main', 'also', 'beside', 'across', 'change'}
        if extra:
            bad('readings', f'unknown keys {sorted(extra)} (main, also, beside, across, change)')
        if 'change' in readings and not isinstance(readings['change'], bool):
            bad('readings.change', 'true or false')
        beside = readings.get('beside') or []
        if not isinstance(beside, list):
            bad('readings.beside', 'a list of readings')
        also = readings.get('also') or []
        if not isinstance(also, list):
            bad('readings.also', 'a list of readings (the main reading of another comparison the call makes)')
        tables = set(record.get('outputs') or {})
        listed = [('readings.main', readings['main']), *[(f'readings.also[{i}]', r) for i, r in enumerate(also)],
                  *[(f'readings.beside[{i}]', r) for i, r in enumerate(beside)]]
        for i, (field, r) in enumerate(listed):
            if not isinstance(r, dict) or not r.get('column'):
                bad(field, 'a mapping with column: (and answers:)')
            extra = set(r) - READING_KEYS
            if extra:
                bad(field, f'unknown keys {sorted(extra)} ({", ".join(sorted(READING_KEYS))})')
            if r.get('table') and tables and r['table'] not in tables:
                bad(f'{field}.table', f'{r["table"]!r} is not an output table ({", ".join(sorted(tables))})')
            if field.startswith('readings.also') and (r.get('differs_by') or r.get('of')):
                bad(field, 'an also reading answers another comparison, it is no fork: no differs_by: or of:')
            if 'against' in r:
                if not r.get('ranks'):
                    bad(f'{field}.against', 'a reading that sets its rows against one of them names ranks: too')
                if r['against'] not in (record.get('parameters') or {}):
                    bad(f'{field}.against', f'{r["against"]!r} is not a parameter of this measure (the parameter '
                                            f'whose value names the {r.get("ranks")} every other row is set against)')
            if 'where' in r and not isinstance(r['where'], dict):
                bad(f'{field}.where', 'a mapping {column: value or [values]}')
            if 'defined_where' in r and not isinstance(r['defined_where'], dict):
                bad(f'{field}.defined_where', 'a mapping {column: value or [values]}: the rows the value is defined on '
                                              '(an empty cell on another row is empty by definition)')
            fw = r.get('found_when')
            if fw is not None and (not isinstance(fw, dict) or set(fw) != {'column', 'at_least'}
                                   or not (num(fw['at_least']) is not None
                                           or fw['at_least'] in (record.get('parameters') or {}))):
                bad(f'{field}.found_when', '{column: the column of the value\'s evidence, at_least: a number or a '
                                           'parameter of the measure}')
            test = r.get('test')
            if test is not None:
                if not isinstance(test, dict) or set(test) - TEST_KEYS:
                    bad(f'{field}.test', f'a mapping of {", ".join(sorted(TEST_KEYS))}')
                blocks = test.get('blocks')
                if blocks is not None:
                    if not isinstance(blocks, dict) or set(blocks) - BLOCK_KEYS:
                        bad(f'{field}.test.blocks', f'a mapping of {", ".join(sorted(BLOCK_KEYS))}')
                    if not blocks.get('table') or not blocks.get('block'):
                        bad(f'{field}.test.blocks', 'table: (the item table) and block: (its column of blocks, e.g. '
                                                    'chrom) are needed')
                    if tables and blocks['table'] not in tables:
                        bad(f'{field}.test.blocks.table', f'{blocks["table"]!r} is not an output table '
                                                          f'({", ".join(sorted(tables))})')
                    pairs = ('a' in blocks or 'b' in blocks, 'count' in blocks, 'value' in blocks)
                    if sum(pairs) != 1 or (pairs[0] and not ('a' in blocks and 'b' in blocks)):
                        bad(f'{field}.test.blocks', 'one of: a: and b: (the items of each count, with test.binomial), '
                                                    'count: (the counted items, with test.rows; total: the items of '
                                                    'the total, every item of the row when left out), value: (a '
                                                    'column of one value per block, with ranks:)')
                    if pairs[0] and not test.get('binomial') or pairs[1] and not (test.get('rows') or {}).get('total') \
                            or pairs[2] and not r.get('ranks'):
                        bad(f'{field}.test.blocks', 'a:/b: go with test.binomial, count: with test.rows {count, total}, '
                                                    'value: with ranks:')
                    if blocks.get('nested') not in (None, 'rest'):
                        bad(f'{field}.test.blocks.nested', "'rest': a set nested in another is set against the rest of it")
            if 'of' in r:
                others = [x for x in [readings['main'], *also, *beside] if isinstance(x, dict) and x is not r]
                if i == 0 or not any(names_reading(r['of'], x) for x in others):
                    bad(f'{field}.of', 'the reading this one is a fork of: the column of one with no where:, or '
                        '{column:, where:} of one with where:'
                        + (f' ({", ".join(reading_name(x) for x in others)})' if others else ''))
                if not r.get('differs_by'):
                    bad(f'{field}.of', 'a fork says what it differs by: give differs_by: with of:')
        across = readings.get('across') or []
        if not isinstance(across, list):
            bad('readings.across', 'a list of readings along the values of one choice')
        params = record.get('parameters') or {}
        bases = [x for x in [readings['main'], *also, *beside] if isinstance(x, dict)]
        for i, a in enumerate(across):
            field = f'readings.across[{i}]'
            if not isinstance(a, dict) or not all(a.get(k) for k in ('table', 'column', 'by', 'answers')):
                bad(field, 'a mapping with table:, column:, by: (the column of the choice\'s value on each row), '
                           'answers: and param: or at:')
            extra = set(a) - ACROSS_KEYS
            if extra:
                bad(field, f'unknown keys {sorted(extra)} ({", ".join(sorted(ACROSS_KEYS))})')
            if tables and a['table'] not in tables:
                bad(f'{field}.table', f'{a["table"]!r} is not an output table ({", ".join(sorted(tables))})')
            if ('param' in a) == ('at' in a):
                bad(field, 'one of param: (the parameter whose value in this call is the main reading\'s value of by) '
                           'or at: (that value, when the choice is not a parameter)')
            if 'param' in a and a['param'] not in params:
                bad(f'{field}.param', f'{a["param"]!r} is not a parameter of this measure')
            if 'of' in a and not any(names_reading(a['of'], x) for x in bases):
                bad(f'{field}.of', 'the column of a reading with no where:, or {column:, where:} of one with where: ('
                    + ', '.join(reading_name(x) for x in bases) + ')')
            for k in ('where', 'defined_where'):
                if k in a and not isinstance(a[k], dict):
                    bad(f'{field}.{k}', 'a mapping {column: value or [values]}')
        of = {reading_key(r): reading_key(r['of']) for r in beside if isinstance(r, dict) and r.get('of')}
        for col in of:
            seen, x = [col], of[col]
            while x in of and x not in seen:
                seen.append(x)
                x = of[x]
            if x in seen:
                bad('readings.beside', f'the of: chain {" -> ".join(map(str, seen + [x]))} comes back to itself')
    refuse = record.get('refuse')
    if refuse is not None:
        params = record.get('parameters') or {}
        if not isinstance(refuse, list):
            bad('refuse', 'a list of {when:, say:}: parameter values refused at the call')
        for i, r in enumerate(refuse):
            if not isinstance(r, dict) or set(r) != {'when', 'say'} or not all(r.values()):
                bad(f'refuse[{i}]', 'a mapping with when: (parameters only) and say: (why, and what to pass)')
            for part in str(r['when']).split(' and '):
                m = WHEN.match(part) or WHEN_WORD.match(part)
                if not m or m.group(1) not in params:
                    bad(f'refuse[{i}].when', f'{part.strip()!r}: each part compares a parameter of this measure')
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
            if 'when_source' in p and not (isinstance(p['when_source'], str) and p['when_source'].strip()):
                bad(f'{field}.when_source', 'a sentence: where the numbers in when come from, or that none does')
            if 'facts' in p:
                columns = (record.get('summary') or {}).get('columns') or []
                if not isinstance(p['facts'], list) or not all(isinstance(c, str) and c for c in p['facts']):
                    bad(f'{field}.facts', 'a list of summary column names')
                unknown = [c for c in p['facts'] if columns and c not in columns]
                if unknown:
                    bad(f'{field}.facts', f'{unknown} are not summary columns ({", ".join(columns)})')
            if p['kind'] not in DECLARED_KINDS:
                bad(f'{field}.kind', f'{p["kind"]!r} is not one of {DECLARED_KINDS}')
            params = record.get('parameters') or {}
            for part in str(p['when']).split(' and '):
                word = WHEN_WORD.match(part)
                if word and not WHEN.match(part):
                    if word.group(1) not in params:
                        bad(f'{field}.when', f'{part.strip()!r}: {word.group(1)!r} is not a parameter of this measure '
                                             '(a word is compared with a parameter\'s value in this call)')
                    continue
                if not WHEN.match(part):
                    bad(f'{field}.when', f'{part.strip()!r} is not "<summary column> <op> <number>" (op one of > >= < '
                                         f'<= == !=; {UNITS_PER_CONDITION} for the units of the row\'s condition) or '
                                         '"<parameter> == <value>" (or !=); several joined by " and ")')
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


def g2(a, b):
    """Two values with as many significant digits as tell them apart (3 to 6): an order of 1.012 against 1.009 is not
    printed as 1.01 against 1.01."""
    for d in range(3, 7):
        if g(a, d) != g(b, d):
            break
    return g(a, d), g(b, d)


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


APART_ALPHA = 0.05        # a declared test sets values apart at the conventional 5 % level (as compartment_comparison)
EVEN_SO = ' not under 0.05 even with the items as independent'     # an exact test that cannot set them apart


def binomial_p(a, b):
    """Two-sided exact binomial p of count a against count b at equal odds (the probability of a split at least as
    uneven as this one), or None without two counts."""
    a, b = num(a), num(b)
    if a is None or b is None or a < 0 or b < 0:
        return None
    a, b = int(round(a)), int(round(b))
    n = a + b
    if n == 0:
        return 1.0
    k = min(a, b)
    tail = sum(math.exp(math.lgamma(n + 1) - math.lgamma(i + 1) - math.lgamma(n - i + 1) - n * math.log(2))
               for i in range(k + 1))
    return min(1.0, 2 * tail) if a != b else 1.0


def fisher_p(k1, n1, k2, n2):
    """Two-sided Fisher exact p of the shares k1/n1 against k2/n2 (the 2x2 table of counts and the rest), summing the
    tables no more likely than this one; None without four counts."""
    vals = [num(x) for x in (k1, n1, k2, n2)]
    if any(v is None or v < 0 for v in vals):
        return None
    k1, n1, k2, n2 = (int(round(v)) for v in vals)
    if k1 > n1 or k2 > n2:
        return None
    k, n = k1 + k2, n1 + n2
    lo, hi = max(0, k - n2), min(k, n1)
    logc = lambda a, b: math.lgamma(a + 1) - math.lgamma(b + 1) - math.lgamma(a - b + 1)
    prob = {x: math.exp(logc(n1, x) + logc(n2, k - x) - logc(n, k)) for x in range(lo, hi + 1)}
    here = prob.get(k1, 0)
    return min(1.0, sum(v for v in prob.values() if v <= here * (1 + 1e-7)))


# ------------------------------------------------------------------------------- evidence from independent blocks

BLOCK_KEYS = {'table', 'block', 'a', 'b', 'count', 'total', 'item', 'nested', 'value'}
WITHIN_MAP = 'within-map: chromosomes of one map paired, not biological replicates'
UNITS_PAIR = 2            # two units a condition: each unit's value, the ranges and whether the unit pairs agree


def _header(path):
    """The column names of a tab-separated item table."""
    with open(path, newline='') as handle:
        return next(csv.reader(handle, delimiter='\t'), [])


def _version(path):
    st = os.stat(path)
    return str(path), st.st_mtime_ns, st.st_size


def _first(options, header):
    """The first of a name or a list of names (columns) or selectors (mappings) the table can read: a column it has, a
    selector whose columns it has. None when it can read none."""
    for o in options if isinstance(options, list) else [options]:
        if isinstance(o, dict) and all(c in header for c in o):
            return o
        if isinstance(o, str) and o in header:
            return o
    return None


def _is(value, want, row):
    """An item's cell against a selector's value: {row: column} is the row's value of that column; a list, any of
    them; true and false read 'True', '1' and the like; numbers compare as numbers."""
    if isinstance(want, dict) and 'row' in want:
        want = row.get(want['row'])
    if isinstance(want, list):
        return any(_is(value, w, row) for w in want)
    if isinstance(want, bool):
        return (str(value).strip().lower() in ('true', '1', '1.0', 'yes')) == want
    if num(want) is not None and num(value) is not None:
        return num(want) == num(value)
    return str(value) == str(want)


def _jobs_of(row, jobs):
    """The jobs whose tables hold a row's items: the job its sample names (a per-sample measure), else every job."""
    named = [j for j in jobs if row.get('sample') is not None and getattr(j, 'label', None) == row.get('sample')]
    return named or list(jobs)


def _resolved(selector, row):
    """A selector with each {row: column} replaced by the row's value of that column."""
    return {c: (row.get(v['row']) if isinstance(v, dict) and 'row' in v else v) for c, v in selector.items()}


def _test_of(selector, col):
    """(column index, cell -> bool) of each column of a resolved selector; a cell's answer is kept per value."""
    out = []
    for c, want in selector.items():
        memo = {}

        def test(value, want=want, memo=memo):
            got = memo.get(value)
            if got is None:
                got = memo[value] = _is(value, want, {})
            return got
        out.append((col[c], test))
    return out


_ITEMS = {}


def block_items(spec, row, jobs):
    """The items of one row of a reading that declares `test.blocks`, from its item table in the row's jobs:
    {'counts': {block: [x, y]}, 'ids': {identity: (block, counted)}, 'block': column,
    'kind': 'counts' (a:, b:: x counts the items of a, y of b) or 'share' (count:, total:: x the counted items, y
    the items in the total), 'why': ''} or {'why': the reason there are no items}. Items belong to the row where every
    column the table shares with the row (an identifying one: not a number) holds the row's value; the selector columns
    and the block column are not matched. The items of every row of a table are gathered in one pass, kept per table
    version. None for a reading without `test.blocks`."""
    blocks = ((spec or {}).get('test') or {}).get('blocks')
    if not blocks:
        return None
    paths = [(getattr(j, 'tables', None) or {}).get(blocks['table']) for j in _jobs_of(row, jobs)
             if not getattr(j, 'error', '')]
    paths = [p for p in paths if p and Path(p).is_file()]
    if not paths:
        return {'why': f'no {blocks["table"]} table in this call'}
    kind = 'counts' if blocks.get('a') is not None else 'values' if blocks.get('value') else 'share'
    out = {'counts': {}, 'ids': {}, 'kind': kind, 'why': '', 'block': None}
    for path in paths:
        header = _header(path)
        col = {c: i for i, c in enumerate(header)}
        block = _first(blocks['block'], header)
        sel = ((_first(blocks['a'], header), _first(blocks['b'], header)) if kind == 'counts' else
               ({}, {}) if kind == 'values' and blocks['value'] in col else
               (None, None) if kind == 'values' else
               (_first(blocks.get('count') or {}, header), _first(blocks.get('total') or {}, header)))
        if block is None or None in sel:
            return {'why': f'{blocks["table"]} has no column ' + (str(blocks['block']) if block is None else
                                                                   'the selectors read')}
        out['block'] = block
        used = {block, *sel[0], *sel[1], *([blocks['value']] if kind == 'values' else [])}
        match = tuple(c for c in header if c not in used and c in row and row.get(c) not in (None, '')
                      and not is_number(row.get(c)) and not str(c).startswith('_'))
        ident = [col[c] for c in (blocks.get('item') or []) if c in col]
        first, second = _resolved(sel[0], row), _resolved(sel[1], row)
        key = (_version(path), match, repr(first), repr(second), block, tuple(ident), kind, blocks.get('value'))
        if key not in _ITEMS:
            if len(_ITEMS) > 64:
                _ITEMS.clear()
            _ITEMS[key] = _gather(path, len(header), col, match, block, ident, kind, first, second,
                                  col.get(blocks.get('value')))
        got = _ITEMS[key].get(tuple(str(row[c]) for c in match))
        if got is None:
            continue
        for b, (x, y) in got['counts'].items():
            have = out['counts'].setdefault(b, [0, 0])
            have[0] += x
            have[1] += y
        out['ids'].update(got['ids'])
    if not out['counts']:
        out['why'] = f'no item of this row in {blocks["table"]}'
    return out


def _tsv_rows(path):
    """The rows of a tab-separated file as csv.reader gives them: split on tabs and newlines when the file holds no
    quote and no carriage return (then the two read the same; three times faster on a million rows), else
    csv.reader. A blank line is [], as csv.reader gives it."""
    with open(path, newline='') as handle:
        text = handle.read()
    if '"' in text or '\r' in text:
        yield from csv.reader(io.StringIO(text), delimiter='\t')
        return
    for line in text.split('\n')[:-1] if text.endswith('\n') else text.split('\n'):
        yield line.split('\t') if line else []


def _gather(path, width, col, match, block, ident, kind, first, second, value=None):
    """{values of the match columns: {'counts', 'ids'}} of every item of a table, in one pass over the file (item tables
    run to a million rows): counts per block, and with `item:` the identity of each item in the total and whether it
    is counted."""
    pick = lambda idx: (lambda r: ()) if not idx else (lambda r, g=operator.itemgetter(*idx): (g(r),)) \
        if len(idx) == 1 else operator.itemgetter(*idx)
    group_of, ident_of = pick([col[c] for c in match]), pick(ident) if ident else None
    bi = col[block]
    t1, t2 = _test_of(first, col), _test_of(second, col)
    share = kind == 'share'
    out = {}
    pad = [''] * width
    reader = _tsv_rows(path)
    next(reader, None)
    for r in reader:
        if len(r) < width:
            if not r:
                continue
            r = r + pad[len(r):]
        f = all(t(r[i]) for i, t in t1) if len(t1) != 1 else t1[0][1](r[t1[0][0]])
        s = all(t(r[i]) for i, t in t2) if len(t2) != 1 else t2[0][1](r[t2[0][0]])
        if kind == 'values':           # one value per block (the mean where a block has several rows)
            v = num(r[value])
            if v is None:
                continue
            s = f = v
        elif not s and (share or not f):
            continue
        gk = group_of(r)
        group = out.get(gk)
        if group is None:
            group = out[gk] = {'counts': {}, 'ids': {}}
        x = group['counts'].get(r[bi])
        if x is None:
            x = group['counts'][r[bi]] = [0, 0]
        if kind == 'values':
            x[0] += v
            x[1] += 1
            continue
        x[0] += f
        if share:
            x[1] += 1
            if ident_of is not None:
                group['ids'][ident_of(r)] = (r[bi], f)
        else:
            x[1] += s
    return out


def _block_name(items):
    return {'chrom': 'chromosomes', 'chrom1': 'chromosomes', 'arm': 'arms'}.get(items.get('block'), 'blocks')


def least_of(spec, row=None, rows=()):
    """(the least difference a reading declares, its name): a number, or a column of the row (or, where the row lacks
    it, the first value of that column in `rows`: an effect row of compare reads the measure's rows); (None, '')."""
    least = (spec or {}).get('least_difference')
    if least is None:
        return None, ''
    if num(least) is not None:
        return abs(num(least)), g(least)
    for r in [row or {}, *rows]:
        if num(r.get(least)) is not None:
            return abs(num(r.get(least))), f'{g(r.get(least))} ({least})'
    return None, ''


def direction(spec, value, row):
    """The number whose sign is a reading's direction on a row: for a reading that declares `test: {binomial: [a, b]}`,
    which of its two counts is larger (a - b: the value may be one of the counts, as calls up against calls down);
    for a reading that declares its `neutral` value (1 for an observed/expected ratio), the value less it; else its
    value."""
    counts = ((spec or {}).get('test') or {}).get('binomial')
    if counts:
        a, b = num(row.get(counts[0])), num(row.get(counts[1]))
        if a is not None and b is not None:
            return a - b
    null = null_value(spec)
    if null and num(value) is not None:
        return num(value) - null
    return value


def null_value(spec):
    """The value a reading's own spread sets it apart from: its declared `neutral` value (1 for an observed/expected
    ratio, whose interval holding 1 is no enrichment), else 0."""
    v = num((spec or {}).get('neutral'))
    return 0.0 if v is None else v


def _block_share(spec, row):
    """(apart, text) of the block evidence of a reading's two counts on this row (`test.blocks` with a: and b:): the
    share of the first count over the blocks drawn (blocks.share_interval), apart when its interval leaves out 0.5;
    (None, why) without enough blocks or without the item table; None when the reading declares no blocks."""
    items = row.get('_items')
    if items is None or items.get('kind') not in ('counts', None):
        return None
    if items.get('why'):
        return None, f'no block evidence ({items["why"]})'
    a = (((spec or {}).get('test') or {}).get('binomial') or ['the first count'])[0]
    found = bl.share_interval({k: tuple(v) for k, v in items['counts'].items()})
    if found is None:
        return None, f'no block evidence (fewer than {bl.FEWEST} {_block_name(items)} hold the counts)'
    lo, hi, n = found
    apart = not (lo <= 0.5 <= hi)
    return apart, f'share of {a} {g(lo)} to {g(hi)} over {n} {_block_name(items)}' + ('' if apart else ' holds 0.5')


def _sign_parts(spec, row):
    """[(text, verdict)] of the reading's declared test of its value against 0 on this row: `test: {p: column}` decides
    (verdict p < 0.05); `test: {binomial: [a, b]}` is a description of the two counts (verdict None: an exact test
    takes the items as independent units, which bin pairs, boundaries and sites on one chromosome are not), and its
    `blocks` decide (the share of a over chromosome draws). The exact test is still necessary: counts it does not set
    apart with the items taken as independent are not apart (a percentile interval over a handful of items on a few
    blocks can leave out 0.5 where 5 against 2 is p=0.45). [] when it declares none or the row lacks its counts."""
    test = (spec or {}).get('test') or {}
    out = []
    if test.get('binomial'):
        a, b = test['binomial']
        p = binomial_p(row.get(a), row.get(b))
        if p is not None:       # necessary, not sufficient: counts not apart even as independent items are not apart
            out.append((f'{a} {g(row.get(a))} against {b} {g(row.get(b))}, binomial p={g(p)}'
                        + ('' if p < APART_ALPHA else EVEN_SO), None if p < APART_ALPHA else False))
        block = _block_share(spec, row)
        if block is not None:
            out.append((block[1], block[0]))
    if test.get('p'):
        p = num(row.get(test['p']))
        if p is not None:
            out.append((f'{test["p"]}={g(p)}' + ('' if p < APART_ALPHA else ' not under 0.05'), p < APART_ALPHA))
    return out


def _evidence(row, column, spec=None, rows=()):
    """[(text, verdict)] of the spread this call measured for the row's value of `column`: the least difference
    (verdict False under it), each interval (block interval first; True when it leaves out 0, or the reading's declared
    `neutral` value: 1 for a ratio), the values per unit of
    a compare row with FEWEST_UNITS or more a side (True when the sides do not overlap), the reading's declared test
    (`_sign_parts`). A verdict None is a description, not evidence. Each text that does not set the value apart says
    so ('holds 0'), so a line with several names the one that decided."""
    out = []
    least, name = least_of(spec, row, rows)
    v = num(row.get(column))
    null = null_value(spec)
    for lo, hi, what in intervals(row, column, named=True):
        holds = min(lo, hi) <= null <= max(lo, hi)
        out.append((f'{what} {g(lo)} to {g(hi)}' + (f' holds {g(null)}' if holds else ''), not holds, 'interval'))
    sides = _sides(row)
    if _enough(sides):
        a, b = sides
        apart = max(a) < min(b) or max(b) < min(a)
        out.append(('values ' + ', '.join(g(x) for x in a) + ' against ' + ', '.join(g(x) for x in b)
                    + ('' if apart else ' overlap'), apart))
    out += _sign_parts(spec, row)
    if least is not None and v is not None and abs(v - null) <= least:
        out.append((f'within the least difference {name}', False))
    bound = (spec or {}).get('lower_bound')
    if bound and v is None and (num(row.get(bound)) or 0) > 0:
        out.append((f'beyond the window: at least {g(row.get(bound))} ({bound})', None))
    return out


def row_evidence(record, row, jobs, column=None):
    """(apart, text) of one summary row for the measure's main reading, or the reading of `column` (the first with
    that column): `separated` and `spread_text` with the row's items in the reading's item table (`test.blocks`)."""
    spec = record.get('readings') or {}
    listed = [spec.get('main') or {}, *(spec.get('also') or []), *(spec.get('beside') or [])]
    reading = next((r for r in listed if column is None or r.get('column') == column), None) or {'column': column}
    items = block_items(reading, row, jobs)
    if items is not None:
        row = {**row, '_items': items}
    col = reading['column']
    return separated(row, col, reading), spread_text(row, col, reading)


def separated(row, column, spec=None, rows=()):
    """Whether this call's own evidence of spread keeps the row's value of `column` apart from 0 (`_evidence`): True
    when every part that is evidence sets it apart, False when one does not (an interval holds 0, the sides overlap,
    the block share holds 0.5, the value is within the reading's `least_difference`), None when the row gives no
    evidence (no interval, a range over fewer than FEWEST_UNITS library pairs, fewer than FEWEST_UNITS values a side,
    an exact test alone, fewer than three blocks). No other threshold: only the spread the call itself measured."""
    found = [p[1] for p in _evidence(row, column, spec, rows) if p[1] is not None]
    return None if not found else all(found)


def spread_text(row, column, spec=None, rows=()):
    """The spread `separated` read, as words: 'block interval -0.03 to 0.04 holds 0', 'values 0.1, 0.2 against 0.15',
    'only_A 594 against only_B 518, binomial p=0.024; share of only_A 0.479 to 0.589 over 22 chromosomes holds 0.5',
    'within the least difference 25000 (bin_size)'."""
    parts = _evidence(row, column, spec, rows)
    shown = [p for p in parts if p[2:] == ('interval',)][:2]
    text = '; '.join(p[0] for p in parts if p[2:] != ('interval',) or p in shown)
    verdicts = [p for p in parts if p[1] is not None]
    if any(p[1] for p in verdicts) and not all(p[1] for p in verdicts):
        # the parts disagree (a block interval holding 0 beside a permutation p under 0.05): say
        # which sets it apart, which does not, and the rule that judged it
        name = lambda t: re.split(r'[ =]-?\d', t, maxsplit=1)[0].strip()
        yes = ', '.join(dict.fromkeys(name(p[0]) for p in verdicts if p[1]))
        no = ', '.join(dict.fromkeys(name(p[0]) for p in verdicts if not p[1]))
        text += f' (not apart: {yes} sets it apart and {no} does not; a value is apart only where every one does)'
    return text


def short_spread(row, column, spec=None):
    """The spread a Result line gives beside a value: the descriptions (the counts and their exact test) and the first
    part that is evidence (block interval first, or the block share); the full text is in the problems."""
    out = []
    for part in _evidence(row, column, spec):
        out.append(part[0])
        if part[1] is not None:
            break
    return '; '.join(out)


def _row_share(spec, row):
    test = ((spec or {}).get('test') or {}).get('rows') or {}
    if test.get('total'):
        k, n = num(row.get(test['count'])), num(row.get(test['total']))
        return k / n if k is not None and n else None
    return None


def rows_apart(spec, column, x, y, rows=(), universe=None, cache=None):
    """(apart, text, (value x, value y)) of two rows of one reading set against each other. The values are what orders
    them: the shares count/total of a declared `test: {rows: {count, total}}`, else the column. apart: False when
    their difference is within the reading's `least_difference`; else, from the first interval of each (block
    interval first: apart when they do not overlap) and the reading's block evidence (`test.blocks`: the difference of
    the two shares over chromosome draws, apart when its interval leaves out 0), all must set them apart; None when
    there is neither; 'shared' when the two sets hold the same items, or one is nested in the other: they are not
    ordered, except a set nested in another under `blocks.nested: rest`, set against the rest of the other. Two sets
    that overlap, each holding items of its own, are set against each other on the items each holds alone (the shared
    ones left out of both, their number said). The
    declared exact test (Fisher of the shares, or binomial of two counts) is a description where it is under 0.05: it
    takes the items as independent units; above 0.05 it keeps them not apart (necessary, not sufficient). `universe`, `cache`: the blocks of every row compared, and their draws, kept between pairs."""
    a, b = num(x.get(column)), num(y.get(column))
    if a is None or b is None:
        return None, '', (a, b)
    sa, sb = _row_share(spec, x), _row_share(spec, y)
    values = (sa, sb) if sa is not None and sb is not None else (a, b)
    test = ((spec or {}).get('test') or {}).get('rows') or {}
    blocks = ((spec or {}).get('test') or {}).get('blocks')
    ix, iy = x.get('_items'), y.get('_items')
    rest = ''
    if blocks and ix and iy and not ix.get('why') and not iy.get('why') and ix['ids'] and iy['ids']:
        shared = ix['ids'].keys() & iy['ids'].keys()
        inner = (ix, iy) if len(shared) == len(ix['ids']) else (iy, ix) if len(shared) == len(iy['ids']) else None
        if shared and inner is not None and len(shared) == len(inner[1]['ids']):
            return 'shared', 'the sets hold the same items: not ordered', values
        if shared and inner is not None and blocks.get('nested') != 'rest':
            return 'shared', 'one set lies inside the other: not ordered', values
        if shared and inner is None:
            # two sets that each hold items of their own (two screens that happen to share a few segments:
            # RAD21 1 of 222 with the control): each is read on the items it holds alone, the shared ones left out of
            # both, so the two samples do not overlap
            alone = []
            for mine, theirs in ((ix, iy), (iy, ix)):
                counts = {}
                for ident, (blk, counted) in mine['ids'].items():
                    if ident not in theirs['ids']:
                        c = counts.setdefault(blk, [0, 0])
                        c[0] += counted
                        c[1] += 1
                alone.append({**mine, 'counts': counts, 'rest': True})
            share = lambda it: sum(c[0] for c in it['counts'].values()) / max(1, sum(c[1] for c in it['counts'].values()))
            k = len(shared)
            alone_text = (f'on the items each holds alone ({k} shared left out: {k} of {len(ix["ids"])}, '
                          f'{k} of {len(iy["ids"])})')
            ix, iy = alone
            values, rest = (share(ix), share(iy)), 'both'
        elif shared:
            small, big = inner
            counts = {}
            for ident, (blk, counted) in big['ids'].items():
                if ident not in small['ids']:
                    c = counts.setdefault(blk, [0, 0])
                    c[0] += counted
                    c[1] += 1
            restful = {**big, 'counts': counts, 'rest': True}
            share_rest = sum(c[0] for c in counts.values()) / max(1, sum(c[1] for c in counts.values()))
            if big is iy:
                iy, values, rest = restful, (values[0], share_rest), 'y'
            else:
                ix, values, rest = restful, (share_rest, values[1]), 'x'
    least, name = least_of(spec, x, rows)
    if least is not None and abs(values[0] - values[1]) <= least:
        return False, f'difference within the least difference {name}', values
    found, texts = [], []
    if rest == 'both':
        texts.append(alone_text)
    elif rest:
        texts.append(f'set against the rest of {"the first" if rest == "x" else "the second"} set (its items not in '
                     'the other)')
    first_x, first_y = intervals(x, column, named=True)[:1], intervals(y, column, named=True)[:1]
    if first_x and first_y and not rest:
        (l1, h1, what), (l2, h2, _) = first_x[0], first_y[0]
        apart = max(l1, h1) < min(l2, h2) or max(l2, h2) < min(l1, h1)
        found.append(apart)
        texts.append(f'{what}s ' + ('apart' if apart else 'overlap'))
    if test.get('count'):
        if test.get('total'):
            if rest:
                kx, nx = (sum(c[i] for c in ix['counts'].values()) for i in (0, 1))
                ky, ny = (sum(c[i] for c in iy['counts'].values()) for i in (0, 1))
                p = fisher_p(kx, nx, ky, ny)
            else:
                p = fisher_p(x.get(test['count']), x.get(test['total']), y.get(test['count']), y.get(test['total']))
            kind = 'Fisher'
        else:
            p, kind = binomial_p(x.get(test['count']), y.get(test['count'])), 'binomial'
        if p is not None:       # a description where it is under 0.05; above it, not apart even as independent items
            texts.append(f'{kind} p={g(p)}' + ('' if p < APART_ALPHA else EVEN_SO))
            if p >= APART_ALPHA:
                found.append(False)
    if blocks and blocks.get('value'):
        # one value per chromosome of each row's map, used where the rows give no spread of their own (one map a
        # condition): within-map evidence, said so
        if first_x and first_y:
            pass
        elif not ix or not iy or ix.get('why') or iy.get('why'):
            texts.append(f'no block evidence ({(ix or {}).get("why") or (iy or {}).get("why") or "no items"})')
        else:
            mean = lambda c: {b: v[0] / v[1] for b, v in c.items() if v[1]}
            vx, vy = mean(ix['counts']), mean(iy['counts'])
            common = sorted(set(vx) & set(vy))
            if len(common) < bl.FEWEST:
                texts.append(f'no block evidence (fewer than {bl.FEWEST} {_block_name(ix)} hold both values)')
            else:
                d = [vx[b] - vy[b] for b in common]
                stats = [sum(wi * di for wi, di in zip(w, d)) / len(d) for w in bl.weights(len(d))]
                lo, hi = bl.quantile(stats, bl.TAIL), bl.quantile(stats, 1 - bl.TAIL)
                same = sum((v > 0) == (values[0] > values[1]) for v in d if v)
                if not (lo <= 0 <= hi) and (lo > 0) != (values[0] > values[1]):
                    # the mean over chromosomes points the other way from the values that order the rows (a
                    # genome-wide value weighs chromosomes by their bins): the two disagree on the direction, which is
                    # no evidence of either order and not an interval holding 0 (0.117 below 0.121, chromosome
                    # mean difference 0.0138 to 0.0829). No verdict, so no fork of order is read from it
                    texts.append(f'{same} of {len(d)} {_block_name(ix)} the same way; block interval of the mean '
                                 f'difference {g(lo)} to {g(hi)}, the other way from the values: the chromosomes and '
                                 'the values disagree on the order')
                else:
                    apart = not (lo <= 0 <= hi)
                    found.append(apart)
                    texts.append(f'{same} of {len(d)} {_block_name(ix)} the same way; block interval of the mean '
                                 f'difference {g(lo)} to {g(hi)}' + ('' if apart else ' holds 0'))
    elif blocks:
        if not ix or not iy or ix.get('why') or iy.get('why'):
            texts.append(f'no block evidence ({(ix or {}).get("why") or (iy or {}).get("why") or "no items"})')
        else:
            names = sorted(universe if universe is not None else set(ix['counts']) | set(iy['counts']))
            cache = {} if cache is None else cache
            draws_of = lambda it: (cache.setdefault(id(it), bl.draws({k: tuple(v) for k, v in it['counts'].items()}, names))
                                   if not it.get('rest') else bl.draws({k: tuple(v) for k, v in it['counts'].items()}, names))
            dx, dy = draws_of(ix), draws_of(iy)
            got = bl.difference_interval({k: tuple(v) for k, v in ix['counts'].items()},
                                         {k: tuple(v) for k, v in iy['counts'].items()}, names, dx, dy)
            if got is None:
                texts.append(f'no block evidence (fewer than {bl.FEWEST} {_block_name(ix)} hold the items)')
            else:
                lo, hi, n = got
                apart = not (lo <= 0 <= hi)
                found.append(apart)
                texts.append(f'share difference {g(lo)} to {g(hi)} over {n} {_block_name(ix)}'
                             + ('' if apart else ' holds 0'))
    return (None if not found else all(found)), '; '.join(texts), values


# ------------------------------------------------------------------------------------------------------ declared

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


def declared_problems(record, rows, params=None, units=None, choices=None):
    """The measure's `problems:` judged on each row of the summary (one per sample, or per sample and set), each
    condition as one problem: in how many rows it holds, the total of its count column and the rows with most, and
    this call's value of each `facts` column (a range over the rows where it holds), the facts to judge it by.
    `params`: this call's parameters (a `when` part `<parameter> == <value>`); `units`: {condition: units} of this
    call and {sample: condition}, read as `units_per_condition` (the units of the row's condition; a row of no one
    condition, a group row, takes the fewest of any condition). Both are known before any job: rendering only.
    A 'depends on choice' met by a parameter's value is a decision not set, not a fork (admit('declared')): it is no
    problem, and with `choices` (a list) it is added there as the parameter's Choices line with the same facts."""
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
        if not admit('declared', spec=spec, record=record):
            if choices is not None:
                param = next(m.group(1) for part in str(spec['when']).split(' and ')
                             for m in [WHEN_WORD.match(part)] if m and not WHEN.match(part))
                choices.append({'param': param, 'value': (params or {}).get(param), 'how': 'default', 'default': None,
                                'text': f'{param} = {(params or {}).get(param)!r}, a decision not set: {text} '
                                        f'{spec["means"][0].upper()}{spec["means"][1:].rstrip(".")}. -> {spec["action"]}',
                                'decision': first_sentence(spec['means'])})
            continue
        out.append(problem(spec['kind'], spec['object'], text, spec['means'], spec['action'], n=len(hit),
                           of=len(judged), unit=per, items=ranked, measure=record['name']))
    return out


def with_unset(choices, unset):
    """The call's choices with each decision not set (declared_problems) said on its parameter's line: appended to the
    line the parameter already has, else a line of its own."""
    out = [dict(c) for c in choices]
    for u in unset:
        have = next((c for c in out if c.get('param') == u['param']), None)
        if have is None:
            out.append(u)
            continue
        tail = u['text'].split(', a decision not set: ', 1)[-1]
        have['text'] += f'; a decision not set: {tail}'
        have.setdefault('decision', u['decision'])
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
                                'text': f'{name} = auto: the recipe did not report its choice{rule}', **decision_of(entry)})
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
                                    f'samples{rule}{table}', **decision_of(entry)})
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
                        'text': f'{name} = auto: {_chosen_text(info)}{rule}{table}', **decision_of(entry)})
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


def param_choices(record, params, changed, given, resolved, shown=(), why=None, jobs=()):
    """Choices of the caller and of the definition: changed parameters (the caller's, or set by hicrun), defaults
    resolved for this call, parameters left at 'auto' that hicrun resolved, parameters marked `decision:`. A parameter
    a job's recipe could not use (facts `not_read: {param: reason}`, e.g. the column it reads is not in the input)
    says so on its line: `; not read: <reason>`, with how many jobs when only some."""
    out = _param_choices(record, params, changed, given, resolved, shown, why)
    for choice in out:
        reasons = [str(((getattr(j, 'facts', None) or {}).get('not_read') or {}).get(choice['param']) or '') for j in jobs]
        hit = [r for r in reasons if r]
        if not hit:
            continue
        said = '; '.join(dict.fromkeys(hit))
        choice['not_read'] = said
        choice['text'] += f'; not read: {said}' + (f' (in {len(hit)} of {len(reasons)} jobs)' if len(hit) < len(reasons)
                                                   else '')
    return out


def _param_choices(record, params, changed, given, resolved, shown=(), why=None):
    out = []
    spec = record.get('parameters') or {}
    for name, c in changed.items():
        how = 'changed' if name in given else 'hicrun'
        reason = (why or {}).get(name)
        text = (f'{name} = {c["value"]!r} ({given_text(c["default"])})' if how == 'changed' else
                f'{name} = {c["value"]!r} (set by hicrun' + (f': {reason}' if reason else '') + f'; default {c["default"]!r})')
        out.append({'param': name, 'value': c['value'], 'how': how, 'default': c['default'], 'text': text,
                    **decision_of(spec.get(name), how == 'changed')})
    for line in resolved or []:
        out.append({'param': str(line).split(' ', 1)[0], 'value': None, 'how': 'resolved', 'default': None,
                    'text': str(line)})
    named = {c['param'] for c in out} | set(shown)
    for name, entry in spec.items():
        if not isinstance(entry, dict) or name in named:
            continue
        if name in given:
            if entry.get('decision'):        # given at its default: still a decision this call took
                out.append({'param': name, 'value': params.get(name), 'how': 'default', 'default': entry.get('default'),
                            'text': f'{name} = {params.get(name)!r} (your value, the default; a decision: hic describe '
                                    f'{record["name"]} --detail)', **decision_of(entry)})
            continue
        if entry.get('default') == 'auto' and params.get(name) not in ('auto', None):
            out.append({'param': name, 'value': params[name], 'how': 'resolved', 'default': 'auto',
                        'text': f'{name} = auto -> {params[name]!r}'})
        elif entry.get('decision'):
            out.append({'param': name, 'value': params.get(name), 'how': 'default', 'default': entry.get('default'),
                        'text': f'{name} = {params.get(name)!r} (default; a decision: hic describe {record["name"]} --detail)',
                        **decision_of(entry)})
    return out


def first_sentence(text):
    """A definition's text up to its first full stop outside parentheses."""
    text, depth = ' '.join(str(text or '').split()), 0
    for i, ch in enumerate(text):
        depth += (ch == '(') - (ch == ')')
        if depth == 0 and ch == '.' and text[i + 1:i + 2] in (' ', ''):
            return text[:i + 1]
    return text


def decision_of(entry, wanted=True):
    """{'decision': <the first sentence of a parameter's `decision:`>} for a choice of a parameter marked as a decision
    (PROBLEMS.md lists these choices), else {}."""
    if not wanted or not isinstance(entry, dict) or not entry.get('decision'):
        return {}
    return {'decision': first_sentence(entry['decision'])}


def is_decision(choice):
    """A choice PROBLEMS.md lists under the decisions the claims rest on: a parameter marked `decision:` (at its default
    or changed by the caller), a library decision with its reason, an `auto` rule's choice or its fallback. Defaults
    resolved for the call and the runtime's own settings are not."""
    return bool(choice.get('decision')) or choice.get('how') in ('rule', 'fallback')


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


POSITIONS = ('start', 'end', 'pos', 'position', 'start1', 'end1', 'start2', 'end2')   # coordinates that name a row
FLAGS = ('true', 'false')


def positional(row):
    """Whether a row sits at a position (a bin, a boundary, a pixel): it has a numeric coordinate column."""
    return any(is_number(row.get(c)) for c in POSITIONS)


def _row_key(row, skip):
    """The columns that name a row: its text columns (sample, contrast, chrom, set) and, on a row at a position, its
    coordinates (start, end, pos ...), so rows of two tables pair bin by bin (insulation_track: a key without
    start paired 10.0 Mb against 17.5 Mb). On a row at a position a True/False column is a flag of the bin (evaluable,
    is_boundary), not its name, and is left out. Other numbers are values, not names."""
    at = positional(row)
    out = []
    for k, v in row.items():
        if k in skip or v in (None, '') or k.endswith('_equal_depth') or str(k).startswith('_'):
            continue
        if is_number(v):
            if at and k in POSITIONS:
                f = float(v)
                out.append((k, str(int(f)) if f.is_integer() else str(v)))
            continue
        if at and str(v).strip().lower() in FLAGS:
            continue
        out.append((k, str(v)))
    return tuple(sorted(out))


def id_columns(record, table):
    """The columns an output table declares as the names of its rows (`id_columns:` of its entry in `outputs:`), or
    None when it declares none (then every text column names a row, _row_key). A text column not declared there is a
    fact of the row (a list of regions, a note): it never stands in the row's label or pairs rows."""
    ids = ((record.get('outputs') or {}).get(table) or {}).get('id_columns') if table else None
    return None if ids is None else [str(c) for c in ids]


def _pattern(v):
    return any('*' in str(x) for x in (v if isinstance(v, list) else [v]))


def _why_columns(record):
    """The `why_empty` columns of a measure's readings: text that says why a value is empty, not a name of the row (a
    reason set on some rows only would otherwise tell them apart and stand in their labels)."""
    readings = record.get('readings') or {}
    listed = [readings.get('main') or {}, *[r for role in ('also', 'beside', 'across') for r in readings.get(role) or []]]
    return {r['why_empty'] for r in listed if isinstance(r, dict) and isinstance(r.get('why_empty'), str)}


def reading_rows(record, spec, values, jobs, evidence=False):
    """[(key, value)] of one reading: from the call's values.tsv rows (the summary table) or each job's table. A `where`
    column given as a pattern ('vs *') stays in the key, so the rows say which value they matched. With `evidence`,
    [(key, value, separated, spread, row)]: whether the row's own spread keeps the value apart from 0, that spread, and
    the row itself (its intervals and counts, to set two rows against each other)."""
    summary = (record.get('summary') or {}).get('table')
    table, col, where = spec.get('table') or summary, spec['column'], spec.get('where') or {}
    skip = {col, *[k for k, v in where.items() if not _pattern(v)], *_why_columns(record)}

    ids = id_columns(record, table)
    if ids is not None and table == summary:
        # the summary's own columns that are not declared names are facts; the registry's fields beside them (condition,
        # unit, replicate) still name the row
        skip = skip | (set((record.get('summary') or {}).get('columns') or []) - set(ids))

    def one(key, r, row_jobs):
        if not evidence:
            return key, r.get(col)
        items = block_items(spec, r, row_jobs)
        if items is not None:          # the row's items in the reading's item table, for its block evidence
            r = {**r, '_items': items}
        return key, r.get(col), separated(r, col, spec), spread_text(r, col, spec), r
    if table == summary and not where:
        return [one(_row_key(r, skip), r, jobs) for r in values if col in r]
    out = []
    for job in jobs:
        path = (getattr(job, 'tables', None) or {}).get(table)
        if getattr(job, 'error', '') or not path or not Path(path).is_file():
            continue
        with open(path) as handle:
            for r in csv.DictReader(handle, delimiter='\t'):
                if col in r and _matches(r, where):
                    # a `<column>_why_empty` says why a cell is empty: a reason, not a name of the row
                    why = {c for c in r if c.endswith('_why_empty')}
                    facts = {c for c in r if c not in ids} if ids is not None and table != summary else set()
                    out.append(one((('job', job.label),) + _row_key(r, skip | why | facts), r, [job]))
    return out


def has_direction(reading, full=()):
    """Whether a reading's sign is a direction to set against another reading's: it declares a test of its value
    (`test`: against 0, or two counts), or its rows in this call give an interval of the value (read against 0). A
    level read on its own scale with neither (a log2 insulation score, relative to the chromosome's mean; an
    eigenvector value) has a sign that is no direction, so two readings of it are set against each other by presence
    and order only, unless the measure declares its readings signed changes (`change: true`)."""
    return bool((reading or {}).get('test')) or any(intervals(row, reading['column']) for *_, row in full)


def fork_base(spec, reading):
    """The reading a fork is another way to read (its `of`, else the main reading), or None for a beside reading with no
    `differs_by`: it measures something else."""
    if not reading.get('differs_by'):
        return None
    if reading.get('of'):
        return next((x for x in [spec['main'], *(spec.get('also') or []), *(spec.get('beside') or [])]
                     if x is not reading and names_reading(reading['of'], x)), spec['main'])
    return spec['main']


def names_reading(of, reading):
    """Whether a reading's `of` names `reading`: a column names the reading of that column with no where:, a mapping
    {column:, where:} the reading of that column with that where: (two readings of one column, rows apart)."""
    if isinstance(of, dict):
        return reading.get('column') == of.get('column') and (reading.get('where') or {}) == (of.get('where') or {})
    return reading.get('column') == of and not reading.get('where')


def reading_key(reading):
    """A reading (or an `of` naming one) as a key: its column, with its where: when it has one."""
    if not isinstance(reading, dict):
        return reading
    where = reading.get('where') or {}
    return reading.get('column') if not where else (reading.get('column'), json.dumps(where, sort_keys=True))


def reading_name(reading):
    """A reading (or an `of` naming one) as text: its column, with `rows <where>` when it has where:."""
    if not isinstance(reading, dict):
        return str(reading)
    where = reading.get('where') or {}
    return str(reading.get('column')) + (f' (rows {", ".join(f"{k}={v}" for k, v in where.items())})' if where else '')


EQUAL_DEPTH_CHOICE = 'depth: full-depth maps or maps drawn to equal depth (depth_draws)'
DEPTH_NOTE = 'depth_dependent_readings'     # a measure naming this method note reads its counts at equal depth


def found_at(spec, record, params=None):
    """(evidence column, threshold, its name) of a reading's `found_when` (a value counts as found only where its
    evidence column is at least the threshold: a number, or a parameter of the measure at this call's value), or
    None."""
    fw = (spec or {}).get('found_when')
    if not fw:
        return None
    least = fw['at_least']
    if num(least) is not None:
        return fw['column'], num(least), g(least)
    value = (params or {}).get(least, ((record.get('parameters') or {}).get(least) or {}).get('default'))
    return (fw['column'], num(value), f'{least} {g(value)}') if num(value) is not None else None


def _found(at, value, row):
    """(found, why) of a reading's value on a row: a value, and under `found_when` its evidence at least the
    threshold; why names the evidence of a value not counted as found."""
    if num(value) is None:
        return False, ''
    if not at:
        return True, ''
    column, least, name = at
    ev = num(row.get(column))
    if ev is not None and ev >= least:
        return True, ''
    return False, f'{column} {g(row.get(column))}, under {name}: not counted as found'


def readings(record, values, jobs, equal=None, params=None, batch_of=None):
    """The call's readings: [{role, column, table, file, where, answers, differs_by, base, rows, agree, of, ...}] (main
    first), or [] when the measure declares none. An `also` reading (the main reading of another comparison the call
    makes) has role main and `also` set; it is set against nothing. Each fork (a beside reading with `differs_by`) is
    set against its base reading (`_set_against`): its sign where both are signed changes, whether it has a value
    where the base has one on the same row (counted as found under its `found_when`, with `params` the call's
    parameters), and, where either declares `ranks`, the order of its rows. `equal`: (values rows, jobs) of the
    equal-depth branch: the main reading on maps drawn to equal depth is set against the main reading as one more fork
    (differs by depth), not printed as a Beside line. `params` also names the row a reading sets its rows `against`.
    `batch_of` ({sample or condition: registered batches}, batches_of): rows of a `ranks` reading are ordered within a
    batch only. Each `across` reading (one table along the values of a choice) comes after the reading it reads along,
    as one item of role 'across' (`_across`)."""
    spec = record.get('readings')
    if not spec:
        return []
    out = []
    group = record.get('per') == 'group'
    listed = [('main', spec['main']), *[('also', a) for a in spec.get('also') or []],
              *[('beside', b) for b in spec.get('beside') or []]]
    tags = {j.label for j in [*jobs, *(equal[1] if equal else [])]} if group else set()
    norm = lambda rows: [((tuple(x for x in k if not (x[0] in ('job', 'sample') and x[1] in tags))), *rest)
                         for k, *rest in rows]
    at_equal = equal is not None and DEPTH_NOTE in (record.get('methods') or [])
    if at_equal:        # a declared reading of the equal-depth column is the main reading itself now
        listed = [(role, r) for role, r in listed if not str(r['column']).endswith('_equal_depth')]
    if at_equal:        # the measure reads its counts at equal depth: every reading on the drawn maps, full depth beside
        full = {id(r): norm(reading_rows(record, r, *equal, evidence=True)) for _, r in listed}
    else:
        full = {id(r): reading_rows(record, r, values, jobs, evidence=True) for _, r in listed}
    summary = (record.get('summary') or {}).get('table')
    for role, r in listed:
        base = fork_base(spec, r) if role == 'beside' else None
        item = _item('main' if role == 'also' else role, r, record, full[id(r)], base, group, params, batch_of)
        item['also'] = role == 'also'
        _found_rows(item, r, record, full[id(r)], params)
        item['base_is_main'] = base is spec['main']
        item['depth'] = 'equal' if at_equal else None
        if base is not None:
            same_table = (r.get('table') or summary) == (base.get('table') or summary)
            # signed: changes; the same column under another `where`; or two readings that each declare their neutral
            # value (`neutral`: an O/E above or below 1 is a direction, whichever column holds it)
            signed = spec.get('change') or (has_direction(base, full[id(base)]) and (
                (r['column'] == base['column'] and same_table and (r.get('where') or {}) != (base.get('where') or {}))
                or (num(r.get('neutral')) is not None and num(base.get('neutral')) is not None)))
            _set_against(item, base, r, full[id(base)], full[id(r)], signed, same_table,
                         (found_at(base, record, params), found_at(r, record, params)), batch_of)
        out.append(item)
    for a in spec.get('across') or []:
        item = _across(record, spec, a, *(equal if at_equal else (values, jobs)), params, group, batch_of)
        if at_equal:
            item['depth'] = 'equal'
        out.append(item)
    if equal is not None:
        main = spec['main']
        other_values, other_jobs = (values, jobs) if at_equal else equal
        other = norm(reading_rows(record, main, other_values, other_jobs, evidence=True))
        depth = 'full depth' if at_equal else 'equal depth'
        item = _item('beside', {**main, 'answers': 'the main reading on the full-depth maps' if at_equal else
                                'the main reading on maps drawn to equal depth', 'differs_by': EQUAL_DEPTH_CHOICE},
                     record, other, main, group, None, batch_of)
        item['equal'] = True
        _found_rows(item, main, record, other, params)
        item['depth'] = 'full' if at_equal else 'equal'
        item['name'] = f'{main["column"]} at {depth}'
        _set_against(item, main, main, norm(full[id(main)]), other,
                     bool(spec.get('change')) or has_direction(main, [*full[id(main)], *other]), True,
                     (found_at(main, record, params),) * 2, batch_of)
        out.append(item)
    return out


def _found_rows(item, r, record, full, params):
    """A reading with `found_when`: its threshold (found_at), the parameter that sets it with that parameter's level and
    source, and each row's evidence value, for the Result line and the problems that name them."""
    at = found_at(r, record, params)
    item['found'] = at
    if not at:
        return
    least = r['found_when']['at_least']
    spec = ((record.get('parameters') or {}).get(least) or {}) if num(least) is None else {}
    item['found_param'] = least if spec else None
    item['found_source'] = ', '.join(x for x in (f'level {spec["level"]}' if spec.get('level') else '',
                                                f'source {first_clause(spec["source"])}' if spec.get('source') else '')
                                     if x) if spec else ''
    item['evidence'] = [num(row.get(at[0])) for *_, row in full]


def _row_p(r, record, full):
    """(p column, [p of each row]) a reading's rows carry: its declared test's p, else the one p column the measure's
    `p_counts` names in these rows that shares the reading's first word (edge_fold: p_edge), else the only one; (None, [])
    when none. A row with no interval but its own p (a null model's) is not a row with no spread."""
    rows = [row for *_, row in full]
    cols = [((r.get('test') or {}).get('p'))] if (r.get('test') or {}).get('p') else \
        [c for c in (record.get('p_counts') or {}) if any(num(row.get(c)) is not None for row in rows)]
    cols = [c for c in cols if c]
    word = str(r['column']).split('_')[0]
    pick = [c for c in cols if word and word in str(c).split('_')] or (cols if len(cols) == 1 else [])
    if not pick:
        return None, []
    return pick[0], [num(row.get(pick[0])) for row in rows]


def _item(role, r, record, full, base, group, params=None, batch_of=None):
    against = (params or {}).get(r['against']) if r.get('against') and r.get('ranks') else None
    skipped = []
    order = _order(r, full, batch_of, skipped) if r.get('ranks') and (role == 'main' or r.get('differs_by')) else []
    return {'role': role, 'column': r['column'], 'table': r.get('table'), 'file': _file_of(record, r.get('table')),
            'where': r.get('where') or {}, 'answers': r.get('answers', ''), 'differs_by': r.get('differs_by', ''),
            'absent': r.get('absent', ''), 'base': base['column'] if base else None, 'base_where': (base or {}).get('where') or {},
            'rows': [(k, v) for k, v, *_ in full], 'spread': [short_spread(row, r['column'], r) for *_, row in full],
            'apart': [s for _, _, s, _, _ in full],
            'p': [num(row.get(((r.get('test') or {}).get('p')) or '')) for *_, row in full],
            'test_p': (r.get('test') or {}).get('p'),
            'sense': r.get('sense') or 'same', 'ranks': r.get('ranks'), 'group': group,
            'counts': bool(((r.get('test') or {}).get('binomial')) or ((base or {}).get('test') or {}).get('binomial')),
            'order': order, 'cross_batch': len(skipped),
            'within_map': _within_map(r, full),
            'against': (r['against'], str(against)) if against not in (None, '', []) else None,
            'sex': sex_rows(r, full) if role == 'main' else [],
            'why_empty': list(dict.fromkeys(str(row.get(r['why_empty'])) for _, v, *_, row in full
                                            if num(v) is None and row.get(r['why_empty']) not in (None, '', 'nan')))
            if r.get('why_empty') else [],
            'agree': None, 'of': None, 'flipped': [], 'one_sided': [], 'unsettled': [], 'unknown': [], 'agree_within': [],
            'presence': [], 'cut': [], 'present_of': 0, 'rank_flipped': [], 'rank_one_sided': [], 'pairs_of': 0,
            'rank_unsettled': [], 'unpaired': 0, 'found': None, 'found_param': None, 'found_source': '', 'evidence': [],
            'row_p': _row_p(r, record, full), 'null': null_of(r)}


ACROSS_COMPARED = 12       # values of an across reading compare runs the design on; beyond it, none (said so)
ACROSS_LISTED = 8          # values an across line names one by one; beyond it, the two ends and the main one


def same_value(x, y):
    """Whether two values of a choice are one: as numbers when both are (0.2 and '0.20'), else as words."""
    a, b = num(x), num(y)
    if a is not None and b is not None:
        return abs(a - b) <= 1e-9 * max(1.0, abs(a), abs(b))
    return str(x) == str(y)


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
        v = x[4].get(by)
        if v not in (None, '') and str(v).lower() != 'nan':
            groups.setdefault(str(v), []).append(x)
    if groups and all(num(v) is not None for v in groups):
        return dict(sorted(groups.items(), key=lambda kv: num(kv[0])))
    return groups


def _across(record, spec, a, values, jobs, params, group, batch_of):
    """One `across` reading (readings.across): the table's rows grouped by the value of `by`; the rows at every other
    value are set against the rows at the value the main reading uses (`across_at`), row by row on their names, as a
    fork is set against its base (`_set_against`: sign where the reading has a direction, presence, order), each value
    one fork. No row at that value: nothing is set against it, the line says so."""
    by = a['by']
    rows = reading_rows(record, {**a, 'where': dict(a.get('where') or {})}, values, jobs, evidence=True)
    groups = across_values(rows, by)
    at = across_at(a, record, params)
    ref = next((v for v in groups if same_value(v, at)), None)
    implied = None
    # ranks: false declares the values other scales or subsets, not choices: an order that turns along them is what the
    # reading shows, not a choice to report both ways (compare sets the effect at each value against the main one)
    if ref is not None and 'ranks' not in a and not spec.get('change') and not has_direction(a, groups[ref]):
        rows, implied = _with_conditions(rows, values)       # a level: its conditions are ordered within each group
        groups = across_values(rows, by)
    base = across_of(spec, a)
    choice = a.get('param') or by
    file = _file_of(record, a['table'])
    item = {'role': 'across', 'column': a['column'], 'table': a['table'], 'file': file, 'where': a.get('where') or {},
            'answers': a['answers'], 'by': by, 'param': a.get('param'), 'at': at, 'ref': ref,
            'differs_by': a.get('differs_by') or f'{choice} (the values in {file}, column {by})',
            'name': f'{a["column"]} across {choice}', 'choice': choice, 'base': base['column'],
            'base_where': base.get('where') or {}, 'base_answers': base.get('answers', ''), 'group': group,
            'values': list(groups), 'at_rows': {v: [(k, val, short_spread(row, a['column'], a))
                                                    for k, val, _, _, row in groups[v]] for v in groups},
            'forks': [], 'signed': False, 'rows': [(k, v) for k, v, *_ in rows], 'per': record.get('per'),
            'ranked': bool(a.get('ranks') or implied), 'rank_by': a.get('ranks') or implied,
            'scales': a.get('ranks') is False}
    if ref is None:
        return item
    keys = {a['column'], by, *(a.get('where') or {})}
    item['row_keys'] = {k: _strip(k, keys) for k, *_ in rows}
    order = {'ranks': implied, 'order_no_spread': True} if implied else {'order_no_spread': True}
    rspec = {**a, 'where': {**(a.get('where') or {}), by: ref}, **order}
    item['signed'] = signed = bool(spec.get('change')) or has_direction(rspec, groups[ref])
    for v, full in groups.items():
        if v == ref:
            continue
        vspec = {**a, 'where': {**(a.get('where') or {}), by: v}, 'differs_by': item['differs_by'], **order}
        fork = _item('beside', vspec, record, full, rspec, group, params, batch_of)
        _set_against(fork, rspec, vspec, groups[ref], full, signed, True, (None, None), batch_of)
        fork['value'] = v
        item['forks'].append(fork)
    return item


def _with_conditions(rows, values):
    """(rows, 'condition') with each row's key naming the condition of its sample, where every row is one sample's
    (its job, or a sample column) and values.tsv gives each sample's condition, two conditions at least: a level with no
    direction is then set against along a choice by the order of its conditions within each group of rows (a class,
    a set), the order a change between them reads. Else (rows, None): presence only."""
    cond = {str(r.get('sample')): str(r.get('condition')) for r in values or []
            if r.get('sample') not in (None, '') and r.get('condition') not in (None, '')}
    if len(set(cond.values())) < 2:
        return rows, None
    out = []
    for k, *rest in rows:
        d = dict(k)
        if 'condition' in d:
            out.append((k, *rest))
            continue
        sample = d.get('job', d.get('sample'))
        if sample is None or str(sample) not in cond:
            return rows, None
        out.append((k + (('condition', cond[str(sample)]),), *rest))
    return out, 'condition'


def _values_named(item, mark=True):
    """The values of an across reading, the main reading's marked, up to ACROSS_LISTED (then both ends and the main)."""
    vals = item['values']
    said = lambda v: f'{v} (main)' if mark and v == item['ref'] else str(v)
    if len(vals) <= ACROSS_LISTED:
        return ', '.join(said(v) for v in vals)
    keep = [vals[0], *([item['ref']] if item['ref'] not in (None, vals[0], vals[-1]) else []), vals[-1]]
    return f'{len(vals)} values, ' + ', '.join(said(v) for v in keep) + ' among them'


def _fork_differs(f):
    return bool(f['flipped'] or f['one_sided'] or f['unsettled'] or f['presence'] or f['rank_flipped']
                or f['rank_one_sided'] or f.get('rank_unsettled'))


# the kinds of an across fork this call's evidence sets apart (a problem); the others ('unsettled', 'rank_unsettled')
# are signs or orders that turn where the call gives no spread on either side: a fact line of the Result, with every
# turned row's numbers, no problem
ACROSS_EVIDENT = ('flipped', 'one_sided', 'presence', 'rank_flipped', 'rank_one_sided')


def _across_evident(f):
    return any(f.get(k) for k in ACROSS_EVIDENT)


def _across_no_spread(item):
    """The turns of an across reading where this call gives no spread on either side, as text: each value they turn at,
    then every turned row (its value at the main reading's value and at the other) and every turned pair of an order
    (both numbers each side); '' when none turns so."""
    forks = [f for f in item['forks'] if f.get('unsettled') or f.get('rank_unsettled')]
    if not forks:
        return ''
    ref, choice = item['ref'], item['choice']
    label = _labels(list(dict.fromkeys(item['row_keys'].values())), group=item.get('group'))
    rows = []
    for f in forks:
        for k, a, ta, b, tb in f.get('unsettled') or []:
            name = label.get(item['row_keys'].get(k, k), 'row')
            rows.append(f'{name} {g(a)} at {ref} (main), {g(b)} at {f["value"]}')
    pairs = [(f, e) for f in forks for e in f.get('rank_unsettled') or []]
    turned = [f'{_pair_name(f, *e[0], e[1])} at {ref} (main) ({", ".join(g2(*e[4]))}), '
              f'{"above" if e[5] > 0 else "below"} at {f["value"]} ({", ".join(g2(*e[8]))})' for f, e in pairs]
    what = []
    if rows:
        what.append('signs ' + _listed(rows, AGAINST_SHOWN))
    if turned:
        what.append(f'the order of {item.get("rank_by")}: ' + _listed(turned, AGAINST_SHOWN)
                    + (' (a condition of several samples: their mean)' if any('units' in (e[2], e[6]) for _, e in pairs)
                       else ''))
    return (f'turns at {", ".join(str(f["value"]) for f in forks)} of {len(item["forks"])} values against {choice} {ref} '
            f'where this call gives no spread on either side: ' + '; '.join(what))


def across_branches(item):
    """(what turns, [(branch name, its numbers)]) of an across reading's turns where this call gives no spread on either
    side (the same rows as _across_no_spread): the main reading's value first, then each value it turns at; None when
    none turns so. A fork of the decision page (hicrun.page)."""
    forks = [f for f in item['forks'] if f.get('unsettled') or f.get('rank_unsettled')]
    if not forks:
        return None
    ref, choice = item['ref'], item['choice']
    label = _labels(list(dict.fromkeys(item['row_keys'].values())), group=item.get('group'))
    main, other, ranked = [], {}, False
    for f in forks:
        for k, a, ta, b, tb in f.get('unsettled') or []:
            name = label.get(item['row_keys'].get(k, k), 'row')
            main.append(f'{name} {g(a)}')
            other.setdefault(f['value'], []).append(f'{name} {g(b)}')
        for e in f.get('rank_unsettled') or []:
            ranked = True
            main.append(f'{_pair_name(f, *e[0], e[1])} ({", ".join(g2(*e[4]))})')
            other.setdefault(f['value'], []).append(f'{_pair_name(f, *e[0], e[5])} ({", ".join(g2(*e[8]))})')
    what = (f'order of {item.get("rank_by")}' if ranked else f'sign of {item["name"]}') + ', no spread on either side'
    return what, [(f'{choice} {ref} (main)', _listed(dict.fromkeys(main), AGAINST_SHOWN)),
                  *[(f'{choice} {v}', _listed(vs, AGAINST_SHOWN)) for v, vs in other.items()]]


def across_line(item):
    """The Result line of an across reading: its values (the main reading's marked), each value's numbers (one row:
    the value and its spread; several: their range), and how the rows at the other values set against those at the
    main reading's value: the same sign at how many values, the values that differ (Problems has them in full)."""
    vals = item['values']
    where = f' rows {_where_text(item["where"])}' if item['where'] else ''
    head = (f'{item["name"]} ({item["file"]}, {item["column"]}{where}; the main reading uses {item["choice"]} '
            f'{item["ref"] if item["ref"] is not None else item["at"]})')
    if not vals:
        return f'{head}: no value: no row of {item["file"]} holds it in this call. Answers: {item["answers"]}'
    one = all(len(item['at_rows'][v]) == 1 for v in vals) and len(vals) <= ACROSS_LISTED

    def at(v):
        rows = item['at_rows'][v]
        mark = ' (main)' if v == item['ref'] else ''
        if one:
            _, val, t = rows[0]
            return f'{v}{mark} {g(val)}' + (f' ({t})' if t else '')
        valued = sum(num(x) is not None for _, x, _ in rows)       # the rows that hold a value, not every row
        return f'{v}{mark} {span(x for _, x, _ in rows)}' + (f' over {valued} rows' if valued > 1 else '')
    shown = vals if len(vals) <= ACROSS_LISTED else [vals[0], *([item['ref']] if item['ref'] not in (None, vals[0], vals[-1])
                                                                else []), vals[-1]]
    text = f'{head}: ' + '; '.join(at(v) for v in shown) + (f' ({len(vals)} values)' if len(shown) < len(vals) else '')
    forks = item['forks']
    if item['ref'] is None:
        text += (f'. No row at the main reading\'s value ({item["choice"]} {item["at"]}), so no value is set '
                 'against it')
    elif forks:
        base = f'at {item["choice"]} {item["ref"]}'
        if item['signed']:
            same = [f for f in forks if f['of'] and f['agree'] == f['of']]
            text += f'. Same sign as {base} in every row at {len(same)} of {len(forks)} values'
        differ = [f for f in forks if _fork_differs(f)]
        # the order of rows is set against where the across reading declares ranks, or (a level with no direction)
        # by the conditions of its samples within each group of rows
        pairs = max((f.get('pairs_of') or 0 for f in forks), default=0) if item.get('ranked') else 0
        if pairs and not item['signed']:
            kept = lambda f: f['pairs_of'] - len(f['rank_flipped']) - len(f['rank_one_sided']) \
                - len(f.get('rank_unsettled') or [])
            text += (f'. Order of {item["rank_by"]} within each group as {base}: '
                     + _listed((f'{f["value"]} in {kept(f)} of {f["pairs_of"]} pairs' for f in forks), ACROSS_LISTED))
        evident = [f for f in differ if _across_evident(f)]
        if evident:
            text += ('; differs at ' + ', '.join(str(f['value']) for f in evident) + ' (a fork below)')
        unsettled = _across_no_spread(item)
        if unsettled:
            text += f'; {unsettled}'
        elif not differ and not item['signed']:
            text += (f'. No value differs from {item["choice"]} {item["ref"]} in presence' + (' or order' if pairs else '')
                     + (f'; a level per sample has no direction here and no order of conditions was set against'
                        + (' (the values are other scales, not choices)' if item.get('scales') else '')
                        + f': compare sets the effect at each value against the effect at {item["ref"]}'
                        if item.get('per') in ('sample', 'group') and not pairs else ''))
        cross = max((f.get('cross_batch') or 0 for f in forks), default=0)
        if cross:
            text += f'. {cross} pairs across registered batches not ordered'
    return f'{text}. Answers: {item["answers"]}'


OF_FIELD = {'presence': 'present_of', 'rank_flipped': 'pairs_of', 'rank_one_sided': 'pairs_of',
            'rank_unsettled': 'pairs_of'}   # each kind's rows


def across_action(item):
    return (f'give the value of {item["choice"]} the question asks for and say why, or the reading at each value where '
            f'the question does not settle it; say which value each claim uses (every row at every value: '
            f'{item["file"]})')


def across_problems(record, items):
    """One 'depends on choice' per across reading whose rows at another value read otherwise than at the main reading's
    value, by the same kinds as a fork (`flipped_problems`): signs (both apart, one apart only, or no spread), a value
    under one and none under the other, the order of `ranks` rows. It says what both answer, which value the main
    reading uses, how many values differ by each kind, and every row that differs with its number and spread at every
    value, the main one marked. A reading whose only turns are where this call gives no spread on either side raises
    none: its Result line says them with every number (`_across_no_spread`)."""
    out = []
    for item in items:
        if item.get('role') != 'across':
            continue
        differ = [f for f in item['forks'] if _fork_differs(f)]
        if not any(_across_evident(f) for f in differ):
            continue
        choice, ref, n = item['choice'], item['ref'], len(item['forks'])
        base = next((x for x in items if x.get('role') == 'main' and x['column'] == item['base']
                     and x['where'] == item['base_where']), None)
        head = fork_head(f'The main reading {item["column"]} at {choice} {ref}',
                         item['base_answers'] or (base or {}).get('answers'),
                         f'{item["column"]} at the other values of {choice} in {item["file"]}', item['answers'],
                         item['differs_by'])
        kinds = [('opposite signs', 'flipped', 'opposite signs, both apart from 0'),
                 ('apart under one only', 'one_sided', 'a change apart from 0 at one of the two values only'),
                 ('found under one only', 'presence', 'a value at one and none at the other'),
                 ('order reversed', 'rank_flipped', 'the rows ordered the other way, both apart'),
                 ('order under one only', 'rank_one_sided', 'an order at one of the two values only'),
                 ('signs differ, no spread', 'unsettled', 'signs that differ where this call gives no spread for one '
                                                          'or both, so it cannot tell whether either is beyond noise'),
                 ('order turns, no spread', 'rank_unsettled', f'the order of {item.get("rank_by")} within a group '
                                                              'turned where this call gives no spread on either side')]
        texts, counts, keys = [], [], []
        for kind, field, said in kinds:
            hit = [f for f in item['forks'] if f[field]]
            counts.append((kind, len(hit), n, 'values'))
            if not hit:
                continue
            texts.append(f'{said} against {choice} {ref} at {len(hit)} of {n} values ('
                         + '; '.join(f'{f["value"]}: {len(f[field])} of {f[OF_FIELD.get(field, "of")]} '
                                     + ('pairs' if field.startswith('rank') else 'rows') for f in hit) + ')')
            for f in hit:
                keys += [item['row_keys'].get(x[0], x[0]) for x in f[field] if not field.startswith('rank')]
        keys = list(dict.fromkeys(keys))
        label = _labels(list(dict.fromkeys(item['row_keys'].values())), group=item.get('group'))
        by_row = {}
        for v in item['values']:
            for k, val, t in item['at_rows'][v]:
                by_row.setdefault(item['row_keys'].get(k, k), []).append((v, val, t))
        rows_text = '; '.join(f'{label.get(k, "row")} ' + ', '.join(
            f'at {v}{" (main)" if v == ref else ""} {g(val)}' + (f' ({t})' if t else '') for v, val, t in by_row.get(k, []))
                              for k in keys)
        unsettled = [(f, e) for f in differ for e in f.get('rank_unsettled') or []]
        turned = _listed((f'{_pair_name(f, *e[0], e[1])} at {ref} (main) ({", ".join(g2(*e[4]))}), '
                          f'{"above" if e[5] > 0 else "below"} at {f["value"]} ({", ".join(g2(*e[8]))})'
                          for f, e in unsettled), AGAINST_SHOWN)
        if any('units' in (e[2], e[6]) for _, e in unsettled):
            turned += ' (a condition of several samples: their mean)'
        means = []
        if any(f['flipped'] for f in differ):
            means.append(f'the direction depends on {choice}')
        if any(f['one_sided'] for f in differ):
            means.append(f'a claim of a change there holds at some values of {choice} only; not apart is not evidence '
                         'of no change')
        if any(f['presence'] for f in differ):
            means.append(f'whether a value is found there depends on {choice}')
        if any(f['rank_flipped'] or f['rank_one_sided'] for f in differ):
            means.append(f'the order depends on {choice}')
        if any(f['unsettled'] for f in differ) and not means:
            means.append(f'whether the direction depends on {choice} is not known from this call')
        texts = [t[0].upper() + t[1:] for t in texts]
        if any(f.get('rank_unsettled') for f in differ):
            means.append(f'the order of {item.get("rank_by")} depends on {choice} where this call gives no spread: '
                         f'report the order at each value of {choice}, not one as the finding')
        text = (f'{head}: {texts[0][0].lower()}{texts[0][1:]}.' + ''.join(f' {t}.' for t in texts[1:])
                + (f' The rows that differ, at every value: {rows_text}.' if rows_text else '')
                + (f' The pairs that turn: {turned}.' if turned else ''))
        out.append(problem(
            'depends on choice', item['name'], text, '; '.join(means), across_action(item),
            n=len(differ), of=n, unit='values', items=[f'{choice}={f["value"]}' for f in differ],
            measure=record.get('name', ''),
            fork={'base': f'{item["column"]} at {choice} {ref}', 'reading': item['name'], 'kinds': counts}))
    return out


def null_of(spec):
    """The value a reading's evidence sets it apart from, as printed: '0.5' for two counts judged by their block share
    (`test: {binomial: [a, b], blocks: {a: ...}}`: apart when the share of a over the blocks leaves out 0.5,
    _block_share), the reading's declared `neutral` value (1 for an observed/expected ratio), else '0'. A fork
    sentence names it (a share of 0.98 to 0.991 was printed 'apart from 0')."""
    test = (spec or {}).get('test') or {}
    if test.get('binomial') and (test.get('blocks') or {}).get('a') is not None:
        return '0.5'
    return g(null_value(spec)) if num((spec or {}).get('neutral')) is not None else '0'


SEX_CHROMOSOME = re.compile(r'^(chr)?[XYZW]$', re.I)
AUTOSOME = re.compile(r'^(chr)?\d+[A-Za-z]?$', re.I)


def sex_lean(counts):
    """The counts of a reading's two kinds of items (`test.blocks` a: and b:) on the sex chromosomes against the
    autosomes, where they lean the other way: {sex: [(chromosome, a, b)], autosomes: (a, b), auto_interval: (low, high,
    n) or None, with_interval: the same over every block, share: the sex chromosomes' items over all}, or None. They
    lean the other way where the autosomes' counts are apart from equal over their blocks, a sex chromosome's larger
    count is the other one and its exact binomial is under 0.05 (a description: one chromosome gives no interval)."""
    sex = [(b, x, y) for b, (x, y) in counts.items() if SEX_CHROMOSOME.match(str(b)) and (x or y)]
    auto = {b: tuple(v) for b, v in counts.items() if AUTOSOME.match(str(b))}
    if not sex or not auto:
        return None
    ax, ay = sum(v[0] for v in auto.values()), sum(v[1] for v in auto.values())
    inside = bl.share_interval(auto)
    if not inside or inside[0] <= 0.5 <= inside[1] or ax == ay:
        return None
    against = [(b, x, y) for b, x, y in sex if (x > y) != (ax > ay) and x != y and (binomial_p(x, y) or 1) < APART_ALPHA]
    if not against:
        return None
    total = sum(x + y for x, y in counts.values())
    return {'sex': against, 'autosomes': (ax, ay), 'auto_interval': inside,
            'with_interval': bl.share_interval({b: tuple(v) for b, v in counts.items()}),
            'share': sum(x + y for _, x, y in against) / total if total else None}


def sex_rows(spec, full):
    """[(row key, sex_lean)] of the rows of a reading whose items lean the other way on a sex chromosome."""
    out = []
    for k, _, _, _, row in full:
        items = row.get('_items') or {}
        if items.get('kind') == 'counts' and not items.get('why') and items.get('counts'):
            lean = sex_lean(items['counts'])
            if lean:
                lean['names'] = ((spec.get('test') or {}).get('binomial') or ['the first count', 'the second count'])
                lean['table'] = spec['test']['blocks']['table']
                out.append((k, lean))
    return out


def sex_problems(record, items):
    """One problem per reading whose items on a sex chromosome lean against the autosomes (`sex_lean`): whether the
    sex chromosomes are read with the autosomes is a choice the data make matter (one X in male cells, X inactivation,
    dosage compensation), and the library does not make it: the reading keeps every chromosome the call gave, and the
    problem gives the counts of each part (kind 3 of the decision points: exposed, with the facts to judge it)."""
    out = []
    for item in items:
        if not item.get('sex'):
            continue
        a, b = item['sex'][0][1]['names'][:2]
        label = _labels([k for k, _ in item['rows']], group=item.get('group'))
        parts = []
        whole = lambda x: str(int(x)) if float(x).is_integer() else g(x)
        for k, lean in item['sex'][:3]:
            sx = ', '.join(f'{c} {a} {whole(x)} against {b} {whole(y)}' for c, x, y in lean['sex'])
            ai, wi = lean['auto_interval'], lean['with_interval']
            parts.append((f'{label.get(k, "row")}: ' if len(item['rows']) > 1 else '')
                         + f'{sx} (the other way; one chromosome, no interval), autosomes '
                         f'{whole(lean["autosomes"][0])} against {whole(lean["autosomes"][1])} (share of {a} {g(ai[0])} to '
                         f'{g(ai[1])} over {ai[2]} chromosomes)'
                         + (f'; with the sex chromosomes in, {g(wi[0])} to {g(wi[1])}'
                            + (' holds 0.5' if wi[0] <= 0.5 <= wi[1] else '') if wi else '')
                         + (f'; they hold {g(100 * lean["share"], 2)} % of the items' if lean['share'] is not None
                            else ''))
        chroms = 'chroms' in (record.get('parameters') or {})
        name = item.get('name') or item['column']
        out.append(problem(
            'depends on choice', f'sex chromosomes in {name}',
            f'The sex chromosomes read against the autosomes in {len(item["sex"])} of {len(item["rows"])} rows: '
            + '; '.join(parts) + '.',
            'whether the sex chromosomes are read with the autosomes is a choice these counts make matter (one X in '
            'male cells, X inactivation, dosage compensation); the main reading keeps every chromosome given',
            'report the autosomes and the sex chromosomes apart' + (' (chroms=autosomes reads the autosomes alone)'
                                                                     if chroms else '')
            + f'; every item with its chromosome is in {_file_of(record, item["sex"][0][1]["table"])}',
            n=len(item['sex']), of=len(item['rows']), unit='rows',
            items=[label.get(k, 'row') for k, _ in item['sex']], measure=record.get('name', '')))
    return out


def _within_map(spec, full):
    """Where the order of a `ranks` reading rests on the chromosomes of one map a condition (`test.blocks.value`,
    rows with no interval of their own): within-map evidence, not biological replicates. Judged on the pairs the order
    sets against each other, the values with one row in their group (a value with several rows, replicates, is no
    pair of the order: compare reads it), not for the whole call (two conditions of 17 with two maps left the
    other 15 read by chromosomes with no within-map head). {} when no pair is within one map, else
    {'one': conditions with one map in an ordered group, 'more': those with several, not in the order}."""
    blocks = ((spec.get('test') or {}).get('blocks') or {})
    if not spec.get('ranks') or not blocks.get('value'):
        return {}
    one, more = set(), set()
    for gk, members in _rank_groups(spec, full).items():
        values = [v for v, _ in members]
        if len(set(values)) > 1 and all(values.count(v) == UNITS_PAIR for v in values):
            continue                                       # two units a condition: _unit_pairs
        single = [(v, row) for v, row in members if values.count(v) == 1]
        if len(single) > 1 and any((row.get('_items') or {}).get('kind') == 'values'
                                   and not intervals(row, spec['column']) for _, row in single):
            one |= {v for v, _ in single}
            more |= {v for v in values if values.count(v) > 1}
    return {'one': sorted(one, key=str), 'more': sorted(more, key=str)} if one else {}


def _rank_groups(spec, full):
    """{group: [(ranks value, row)]} of a `ranks` reading's rows with a value, grouped as `_rank_pairs` groups them."""
    keys = set(spec.get('where') or {}) | {spec['column']}
    rows = [(dict(_strip(k, keys)), row) for k, v, _, _, row in full if num(v) is not None]
    ranks = spec['ranks']
    if not rows or any(ranks not in d for d, _ in rows):
        return {}
    names = list(dict.fromkeys(n for d, _ in rows for n in d if n != ranks))
    follows = {n for n in names if all(len({d.get(n) for d, _ in rows if d[ranks] == r}) == 1
                                       for r in {d[ranks] for d, _ in rows})}
    units = {n for n in names if n in ('sample', 'unit', 'job') and n not in follows}
    groups = {}
    for d, row in rows:
        groups.setdefault(tuple((n, d.get(n)) for n in names if n not in follows and n not in units), []).append(
            (d[ranks], row))
    return groups


def _within_each_other(a, row_a, col_a, b, row_b, col_b, flip=False):
    """Whether each of two readings' values lies in the other's first interval (block interval first): then a value
    apart from 0 under one and not under the other is no difference between them (the difference between significant
    and not significant is not itself significant: Gelman & Stern 2006, Am Stat 60:328-331). False when either has no
    interval (a count read by its blocks, a declared p alone): those are set against each other as before."""
    a, b = num(a), num(b)
    ia, ib = intervals(row_a, col_a)[:1], intervals(row_b, col_b)[:1]
    if a is None or b is None or not ia or not ib:
        return False
    (la, ha), (lb, hb) = sorted(ia[0]), sorted(ib[0])
    if flip:                                  # the fork's sign read the other way
        b, (lb, hb) = -b, (-hb, -lb)
    return lb <= a <= hb and la <= b <= ha


def _set_against(item, base, fork, base_full, fork_full, signed, same_table, found=(None, None), batch_of=None):
    """Set a fork against its base reading, row by row (rows paired on their key without the two readings' columns and
    `where` columns), each judged on its own spread (`separated`):
      signed (both are signed changes): in how many paired rows the sign agrees (`sense: opposite` reads the fork's
        sign the other way), and the rows of the other direction: flipped (both apart from 0, or one or both with no
        spread in this call: `unknown` names those sides, 'base' or 'fork') or one_sided (one apart from 0, the other's interval
        holding 0); rows where neither is apart from 0 have no direction to set against each other and are left out;
      presence (same table): rows where one reading finds a value and the other none: its cell is empty, or under its
        `found_when` (`found`: each one's evidence column and threshold) its evidence is under the threshold; a row
        missing from one table, a reading with no value on any row (not made in this call: an input not given), a
        failed job, a cell empty beyond the window (`lower_bound`) or on a row that cannot be read (not_evaluable) is
        not one;
      rows the key does not tell apart (`unpaired`): no fork is judged;
      ranks (either declares it): pairs of rows whose order is reversed with both apart (rank_flipped), or reversed with
        one apart and the other not (rank_one_sided)."""
    keys = set(base.get('where') or {}) | set(fork.get('where') or {}) | {base['column'], fork['column']}
    narrower = {k: v for k, v in (fork.get('where') or {}).items() if k not in (base.get('where') or {})}
    picked = [x for x in base_full if _matches(x[4], narrower)] if narrower else []
    if picked:      # a fork read on some rows of its base (flank strength on the across-flanks rows): those rows, by name
        base_full, keys = picked, keys - set(narrower)
    flip = fork.get('sense') == 'opposite'
    shared = [sum(1 for n in c.values() if n > 1) for c in (_key_counts(base_full, keys), _key_counts(fork_full, keys))]
    if any(shared):          # rows the key does not tell apart cannot be paired: no fork is judged, the line says so
        item['unpaired'] = max(shared)
        return
    main = {}
    for k, v, s, t, row in base_full:
        main.setdefault(_strip(k, keys), (v, s, t, row))
    pairs = [(k, *main[_strip(k, keys)], v, s, t, row) for k, v, s, t, row in fork_full if _strip(k, keys) in main]
    if signed:
        da = lambda x: sign(direction(base, x[1], x[4]))      # the base's direction on a pair, and the fork's (aligned)
        db = lambda x: None if sign(direction(fork, x[5], x[8])) is None else (sign(direction(fork, x[5], x[8])) != flip)
        both = [x for x in pairs if da(x) is not None and db(x) is not None]
        item['of'] = len(both)
        item['agree'] = sum(da(x) == db(x) for x in both)
        for x in both:
            k, a, sa, ta, _, b, sb, tb, _ = x
            if {sa, sb} == {True, False}:    # apart from 0 under one reading only, whatever the signs
                if _within_each_other(a, x[4], base['column'], b, x[8], fork['column'], flip):
                    item['agree_within'].append((k, sa is True))      # not a difference between the readings
                else:
                    item['one_sided'].append((k, a, ta, b, tb, sa is True))
                continue
            kind = admit('sign', values=[(1 if da(x) else -1, sa), (1 if db(x) else -1, sb)])
            if kind is None:
                continue                     # same direction, or no direction on either side
            if kind == 'opposite signs':
                item['flipped'].append((k, a, ta, b, tb))
                continue
            item['unsettled'].append((k, a, ta, b, tb))      # other signs, and no spread for one or both
            for side, s in (('base', sa), ('fork', sb)):     # named by side: the two may share a column (where:)
                if s is None and side not in item['unknown']:
                    item['unknown'].append(side)
    made = lambda i: any(num(x[i]) is not None for x in pairs)      # a reading with no value on any row: not made
    if same_table and made(1) and made(5):
        item['present_of'] = len(pairs)
        ev = lambda at, row: f'{at[0]} {g(row.get(at[0]))}' if at and num(row.get(at[0])) is not None else ''
        for k, a, _, ta, ra, b, _, tb, rb in pairs:
            (fa, wa), (fb, wb) = _found(found[0], a, ra), _found(found[1], b, rb)
            item.setdefault('found_rows', []).append((k, fa, fb))     # for the first found along a series (onsets)
            if fa != fb and num(a) is not None and num(b) is not None:
                # both readings give a value and only one's evidence reaches the threshold: they differ in how far the
                # value stands above its noise, not in whether it was measured
                item['cut'].append((k, a, ev(found[0], ra), fa, b, ev(found[1], rb), fb))
                continue
            if fa != fb:
                row, spec = (ra, base) if not fa else (rb, fork)
                if not admit('empty', row=row, reading=spec):
                    continue                 # empty by definition (beyond the window, a row that cannot be read, a
                    #                          row the reading is not defined on): not a value not found
                with_ev = lambda v, w, t, at, row: w or (', '.join(x for x in (ev(at, row), t) if x) if num(v) is not None
                                                         else t)
                item['presence'].append((k, a, with_ev(a, wa, ta, found[0], ra), b, with_ev(b, wb, tb, found[1], rb)))
    ranks = base.get('ranks') or fork.get('ranks')
    if ranks:
        item['rank_by'] = ranks
        skipped = []
        mine = {p[:3]: p[3:] for p in _rank_pairs(base, base_full, ranks, keys, batch_of, skipped)}
        theirs = {p[:3]: p[3:] for p in _rank_pairs(fork, fork_full, ranks, keys, batch_of)}
        item['cross_batch'] = max(item.get('cross_batch') or 0, len(skipped))
        common = [p for p in mine if p in theirs]
        item['pairs_of'] = len(common)
        for p in common:
            (oa, apart_a, ta, va), (ob, apart_b, tb, vb) = mine[p], theirs[p]
            if flip:
                ob = -ob
            if oa and ob and oa != ob and apart_a in (None, 'units') and apart_b in (None, 'units') \
                    and (base.get('order_no_spread') or fork.get('order_no_spread')):
                # along a choice (across), an order that turns where neither side has a spread in this call: as two
                # signs that differ with no spread, it cannot be told from noise and is said with both numbers (two
                # units a side, no test: their means)
                item['rank_unsettled'].append((p, oa, apart_a, ta, va, ob, apart_b, tb, vb))
                continue
            if oa == 0 or ob == 0 or oa == ob or (apart_a is not True and apart_b is not True) \
                    or 'shared' in (apart_a, apart_b):          # sets that share items are not ordered
                continue
            entry = (p, oa, apart_a, ta, va, ob, apart_b, tb, vb)
            if apart_a is True and apart_b is True:
                item['rank_flipped'].append(entry)
            elif False in (apart_a, apart_b):
                item['rank_one_sided'].append(entry)


def _key_counts(full, keys):
    counts = {}
    for k, *_ in full:
        counts[_strip(k, keys)] = counts.get(_strip(k, keys), 0) + 1
    return counts


def not_evaluable(row):
    """Whether a row says it cannot be read: `evaluable` false (an edge bin of an insulation track, a bin a draw left
    with too few contacts) or a `not_evaluable` reason. Its empty cell is no value not found."""
    return str(row.get('evaluable', '')).strip().lower() in ('false', '0') or bool(str(row.get('not_evaluable') or '').strip())


# ------------------------------------------------------------------------------------------- admission of forks

ADMIT_RULES = ('sign', 'empty', 'order', 'declared')


def admit(rule, **facts):
    """Whether a candidate enters Problems as a 'depends on choice', by one of four rules kept in this one place, so
    that a measure's readings, compare's forks, a reading along the values of a choice (`across`) and a query's own
    forks judge alike:
      'sign' (values=[(value, separated), ...]: one row's value under two or more choices, `separated` as `separated`
        gives it: True apart from 0, False not, None no spread in this call): the strongest of 'opposite signs' (two
        values of other signs, both apart), 'apart under one only' (one apart, another not), 'signs differ, no spread'
        (other signs where one or both give no spread), or None: the signs agree, or no value of the other sign is
        apart from 0. A sign turn between values that hold 0 is no fork.
      'empty' (row=, reading=): whether an empty cell is a value not found (True), or empty by definition (False): the
        row lies outside the reading's `defined_where`, says it cannot be read (`evaluable` false, a `not_evaluable`
        reason), its `why_empty` column says why, or its `lower_bound` column says the value lies beyond the window.
      'order' (x=, y=, batch_of={value: {batches}}): whether two rows are ordered against each other: not when both
        have registered batches and share none (a design compares within a batch).
      'declared' (spec=, record=): whether a measure's declared problem of kind 'depends on choice' is one: not when its
        `when` is met by a parameter's value (`band == None`): a decision not set is no fork; it is said on the
        parameter's Choices line."""
    if rule == 'sign':
        return _admit_sign(facts['values'])
    if rule == 'empty':
        return _admit_empty(facts['row'], facts.get('reading') or {})
    if rule == 'order':
        return _admit_order(facts['x'], facts['y'], facts.get('batch_of'))
    if rule == 'declared':
        return _admit_declared(facts['spec'], facts.get('record') or {})
    raise ValueError(f'admit: rule {rule!r} is not one of {ADMIT_RULES}')


def _admit_sign(values):
    found = set()
    vals = list(values)
    for i, (a, sa) in enumerate(vals):
        for b, sb in vals[i + 1:]:
            if {sa, sb} == {True, False}:
                found.add('apart under one only')
                continue
            da, db = sign(a), sign(b)
            if da is None or db is None or da == db:
                continue
            if sa is not True and sb is not True and False in (sa, sb):
                continue                     # no direction on either side
            found.add('opposite signs' if sa is True and sb is True else 'signs differ, no spread')
    return next((k for k in ('opposite signs', 'apart under one only', 'signs differ, no spread') if k in found), None)


def _admit_empty(row, reading):
    bound = reading.get('lower_bound')
    if bound and (num(row.get(bound)) or 0) > 0:
        return False                         # empty because it lies beyond the window
    if not_evaluable(row):
        return False                         # the row says it cannot be read there (an edge bin)
    if reading.get('why_empty') and row.get(reading['why_empty']) not in (None, '', 'nan'):
        return False                         # its row says why it is empty
    if reading.get('defined_where') and not _matches(row, reading['defined_where']):
        return False                         # the reading has no value on such a row (oe_pooled on a trans row)
    return True


def _admit_order(x, y, batch_of):
    a, b = (set((batch_of or {}).get(str(v)) or ()) for v in (x, y))
    return not (a and b and not a & b)


def _admit_declared(spec, record):
    if spec.get('kind') != 'depends on choice':
        return True
    params = record.get('parameters') or {}
    return not any(WHEN_WORD.match(part) and not WHEN.match(part) and WHEN_WORD.match(part).group(1) in params
                   for part in str(spec.get('when', '')).split(' and '))


def batches_of(samples, field='batch'):
    """{sample name or condition: {registered batches}} of a call's samples, for admit('order'); {} when they span
    fewer than two batches (then every pair is ordered, as before)."""
    out, seen = {}, set()
    for s in samples or []:
        b = s.stratum(field) if hasattr(s, 'stratum') else None
        if not b:
            continue
        seen.add(str(b))
        for k in (s.name, s.condition):
            out.setdefault(str(k), set()).add(str(b))
    return out if len(seen) > 1 else {}


def _rank_pairs(spec, full, ranks, keys=(), batch_of=None, skipped=None):
    """[(group, x, y, order, apart, text, (value x, value y))] of the pairs of rows a reading sets against each other by
    its `ranks` column: rows whose keys agree on every column but `ranks` and the columns that only follow it (the
    sample of each condition, one per condition), each `ranks` value once in its group (several rows of one value,
    replicates, are a comparison for compare). order: 1 when x is above y, -1 below, 0 equal. With `batch_of`
    ({value: registered batches}), two values of no common batch are not ordered (admit('order')); each such
    pair is appended to `skipped`."""
    rows = [(dict(_strip(k, keys)), v, row) for k, v, _, _, row in full if num(v) is not None]
    if not rows or any(ranks not in d for d, _, _ in rows):
        return []
    names = list(dict.fromkeys(n for d, _, _ in rows for n in d if n != ranks))
    follows = {n for n in names if all(len({d.get(n) for d, _, _ in rows if d[ranks] == r}) == 1
                                       for r in {d[ranks] for d, _, _ in rows})}
    # the sample and unit of a ranked value that has several are its replicates, not a group of their own
    units = {n for n in names if n in ('sample', 'unit', 'job') and n not in follows}
    groups = {}
    for d, v, row in rows:
        gk = tuple((n, d.get(n)) for n in names if n not in follows and n not in units)
        groups.setdefault(gk, []).append((d[ranks], num(v), row))
    out = []
    universe = {b for _, _, row in rows for b in ((row.get('_items') or {}).get('counts') or {})}
    cache = {}
    for gk, members in groups.items():
        values = [m[0] for m in members]
        if len(set(values)) > 1 and all(values.count(v) == UNITS_PAIR for v in values):
            for p in _unit_pairs(gk, members):
                if admit('order', x=p[1], y=p[2], batch_of=batch_of):
                    out.append(p)
                elif skipped is not None:
                    skipped.append(p[:3])
            continue
        if spec.get('order_no_spread') and any(values.count(v) > 1 for v in values):
            # along a choice, a level with no spread: the conditions are ordered by the mean of their samples (one
            # sample for some, several for others), a description, never apart
            out += _mean_pairs(gk, members, batch_of, skipped)
            continue
        members = sorted((m for m in members if values.count(m[0]) == 1), key=lambda m: str(m[0]))
        for i, (x, _, rx) in enumerate(members):
            for y, _, ry in members[i + 1:]:
                if not admit('order', x=x, y=y, batch_of=batch_of):
                    if skipped is not None:
                        skipped.append((gk, x, y))
                    continue
                apart, text, (a, b) = rows_apart(spec, spec['column'], rx, ry, [m[2] for m in members], universe, cache)
                if a is None or b is None:
                    continue
                out.append((gk, x, y, (a > b) - (a < b), apart, text, (a, b)))
    return out


def _mean_pairs(gk, members, batch_of=None, skipped=None):
    """Pairs of `ranks` values ordered by the mean of each value's rows: (group, x, y, order, 'units', '', (mean x,
    mean y))."""
    by = {}
    for v, x, _ in members:
        by.setdefault(v, []).append(x)
    names, out = sorted(by, key=str), []
    for i, x in enumerate(names):
        for y in names[i + 1:]:
            if not admit('order', x=x, y=y, batch_of=batch_of):
                if skipped is not None:
                    skipped.append((gk, x, y))
                continue
            ma, mb = sum(by[x]) / len(by[x]), sum(by[y]) / len(by[y])
            out.append((gk, x, y, (ma > mb) - (ma < mb), 'units', '', (ma, mb)))
    return out


def _unit_pairs(gk, members):
    """Pairs of `ranks` values with two units each (replicates_are_the_unit: n = 2 a side, no test): each unit's
    value, whether the two ranges overlap and in how many of the four unit pairs the order is the same; the verdict is
    'units', a description, never apart."""
    by = {}
    for v, x, _ in members:
        by.setdefault(v, []).append(x)
    out = []
    names = sorted(by, key=str)
    for i, x in enumerate(names):
        for y in names[i + 1:]:
            a, b = sorted(by[x]), sorted(by[y])
            ma, mb = sum(a) / len(a), sum(b) / len(b)
            o = (ma > mb) - (ma < mb)
            cross = [(u > w) - (u < w) for u in a for w in b]
            same = sum(c == o for c in cross) if o else 0
            overlap = not (a[-1] < b[0] or b[-1] < a[0])
            text = (f'{same} of {len(cross)} unit pairs the same way; {x} {", ".join(g(u) for u in a)}, {y} '
                    f'{", ".join(g(u) for u in b)}; ranges {"overlap" if overlap else "apart"}; 2 units a side: no test')
            out.append((gk, x, y, o, 'units', text, (ma, mb)))
    return out


def _order(spec, full, batch_of=None, skipped=None):
    """The order of a `ranks` reading's rows in this call, by its own evidence: [(group, x, y, order, apart, text)]."""
    return [p[:6] for p in _rank_pairs(spec, full, spec['ranks'], set(spec.get('where') or {}) | {spec['column']},
                                       batch_of, skipped)]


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


GROUP_NAMES = ('contrast', 'condition', 'reference', 'condition_a', 'condition_b', 'set', 'class')   # a group row, in order


def _labels(keys, most=3, group=False):
    """{row key: label}: the identifying columns whose value differs between these rows (a set, a contrast, a class
    pair, a sample), as `column=value`, a by cell ('fold=a; feature=x') read as its columns; a job or sample name alone
    stands for itself. Columns the rows share say nothing about which row it is and are left out, and so are those
    after the first ones that tell the rows apart. `group` (a group measure, whose job and sample name is its tag,
    'group' or the call's label): a row nothing tells apart is named by what it is (its contrast, condition, reference,
    set or class), not by that tag."""
    keys = list(dict.fromkeys(keys))
    split = {k: tuple(_by_parts(k)[0]) for k in keys}          # a by cell read as its columns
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
        parts = [d[n] if n in ('job', 'sample') else f'{n}={d[n]}' for n in differ if d.get(n) is not None]
        if not parts and group:
            parts = [f'{n}={d[n]}' for n in GROUP_NAMES if d.get(n) not in (None, '')][:most]
        out[k] = ' '.join(parts) or d.get('job') or d.get('sample') or 'row'
    return out


def _row_labels(keys, group=False):
    """[label] of rows in order: `_labels`, and where two rows share a label (rows the key does not tell apart) each
    with its place among them ('#1', '#2'), so a value and its interval stay with their row."""
    keys = list(keys)
    label = _labels(keys, group=group)
    names = [label[k] for k in keys]
    seen, out = {}, []
    for name in names:
        seen[name] = seen.get(name, 0) + 1
        out.append(f'{name} #{seen[name]}' if names.count(name) > 1 else name)
    return out


def _pair_name(item, gk, x, y, order=None):
    """'set=A above set=B' (order 1), 'below' (-1), or 'set=A, set=B' (no order), within its group when it has one."""
    col = item.get('rank_by') or item['ranks'] or 'row'
    within = ' '.join(str(v) if n in ('job', 'sample') else f'{n}={v}' for n, v in gk if v not in (None, ''))
    x, y = f'{col}={x}', f'{col}={y}'
    text = f'{x}, {y}' if order is None else f'{x} {"above" if order > 0 else "below"} {y}'
    return (f'{within}: ' if within else '') + text


AGAINST_SHOWN = 8          # rows named against the row a parameter picks: a screen of perturbations runs to dozens
FORK_SHOWN = 12            # rows a fork sentence names one by one: a table of 253 chromosome pairs ran to 10 kB


def _listed(parts, most=FORK_SHOWN):
    """The first `most` of a fork sentence's rows, '; '-joined, and how many more there are."""
    parts = list(parts)
    return '; '.join(parts[:most]) + (f'; +{len(parts) - most} more' if len(parts) > most else '')


def against_text(item, most=AGAINST_SHOWN):
    """Every row of a `ranks` reading set against the one its `against` parameter names (a negative control, the
    background set the question names), by this call's own evidence: the rows above it, below it, not apart from it
    and sharing items with it, each with its evidence, apart ones first; '' without an `against` value."""
    if not item.get('against'):
        return ''
    param, ref = item['against']
    col = item['ranks']
    mine = [p for p in item['order'] if ref in (str(p[1]), str(p[2]))]
    seen = {str(v) for k, _ in item['rows'] for n, v in k if n == col}
    head = f'Against {col}={ref} ({param})'
    if not mine:
        return (f'{head}: no row of this call has {col}={ref}' + (f' (rows: {", ".join(sorted(seen)[:6])})' if seen
                                                                  else ''))
    rows = []
    for gk, x, y, o, apart, t in mine:
        other, above = (y, o < 0) if str(x) == ref else (x, o > 0)
        if str(x) == ref:           # the pair's evidence reads x minus y: said here as the row minus the one named
            t = _flip_differences(t)
        within = ' '.join(str(v) if n in ('job', 'sample') else f'{n}={v}' for n, v in gk if v not in (None, ''))
        name = (f'{within}: ' if within else '') + f'{col}={other}'
        verdict = ('shared' if apart == 'shared' else 'units' if apart == 'units' else
                   ('above' if above else 'below') if apart is True and o else 'not apart')
        rows.append((verdict, name, t))
    order = {'above': 0, 'below': 1, 'units': 2, 'not apart': 3, 'shared': 4}
    rows.sort(key=lambda r: order[r[0]])
    said = {'above': 'above', 'below': 'below', 'units': 'by units', 'not apart': 'not apart',
            'shared': 'shares items: not set against it'}
    shown = [f'{n} {said[v]} ({t or "no interval, no test"})' for v, n, t in rows[:most]]
    count = {v: sum(r[0] == v for r in rows) for v in order}
    tally = ', '.join(f'{n} {v}' for v, n in count.items() if n)
    rest = f'; +{len(rows) - most} more' if len(rows) > most else ''
    return f'{head}, {len(rows)} rows ({tally}): ' + '; '.join(shown) + rest


DIFFERENCE = re.compile(r'(difference )(-?[\d.]+(?:e[-+]?\d+)?) to (-?[\d.]+(?:e[-+]?\d+)?)')


def _flip_differences(text):
    """An evidence text of x against y read as y against x: each 'difference <low> to <high>' becomes its negative."""
    neg = lambda v: g(-float(v)) if float(v) else '0'
    return DIFFERENCE.sub(lambda m: f'{m.group(1)}{neg(m.group(3))} to {neg(m.group(2))}', text or '')


def _without_against(item):
    """The item with the pairs its against line gives taken out, for the order of the other pairs."""
    if not item.get('against'):
        return item
    ref = item['against'][1]
    return {**item, 'order': [p for p in item['order'] if ref not in (str(p[1]), str(p[2]))]}


def order_text(item, most=3):
    """The order of a `ranks` reading's rows by this call's own evidence: pairs apart first, then pairs not apart."""
    units = [p for p in item['order'] if p[4] == 'units']
    apart = [p for p in item['order'] if p[4] is True and p[3] != 0]
    not_apart = [p for p in item['order'] if p[4] not in (True, 'shared', 'units')]
    shared = [p for p in item['order'] if p[4] == 'shared']
    within = item.get('within_map')
    # one map a condition: chromosomes of each map paired, a direction over chromosomes and not a test (said so in the
    # head); two units a condition: the unit values and how many unit pairs agree, no test
    no = 'no direction over chromosomes' if within else 'not apart'
    shown_units, rest_ = units[:most], max(0, most - len(units))
    shown_apart = apart[:rest_]
    shown_not = not_apart[:max(0, rest_ - len(shown_apart))]
    parts = [f'{_pair_name(item, gk, x, y, o)} ({t})' for gk, x, y, o, _, t in shown_units + shown_apart]
    parts += [f'{_pair_name(item, gk, x, y)} {no} ({t or "no interval, no test"})' for gk, x, y, o, _, t in shown_not]
    hidden = [(len(units) - len(shown_units), 'by units'),
              (len(apart) - len(shown_apart), 'with a direction' if within else 'apart'),
              (len(not_apart) - len(shown_not), 'without' if within else 'not apart')]
    more = sum(n for n, _ in hidden)
    rest = (' (' + ', '.join(f'{n} {w}' for n, w in hidden if n or w != 'by units') + ')' if more > 0 else '')
    # how many orders the hidden pairs settle, so no hidden pair is read as one
    tail = (f'; +{more} more pairs{rest}' if more > 0 else '') + (
        f'; {len(shared)} pair{"s" if len(shared) > 1 else ""} of sets sharing items not ordered '
        f'({", ".join(_pair_name(item, gk, x, y) for gk, x, y, *_ in shared[:2])}'
        + (f', +{len(shared) - 2} more' if len(shared) > 2 else '') + ')' if shared else '')
    head = f'Order by {item["ranks"]}' + (f' ({WITHIN_MAP})' if within else ' (2 units a condition: no test)'
                                          if units and not apart and not not_apart else '')
    if not parts and shared:
        return f'{head}: every pair of sets shares items' + tail
    return f'{head}: ' + '; '.join(parts) + tail if parts else ''


BY_CELL = re.compile(r'^\w+=[^;]*(?:; \w+=[^;]*)+$')     # a key cell naming several by columns: 'fold=a; feature=x'
BH_ALPHA = 0.05


def bh_q(ps):
    """Benjamini-Hochberg q of each p (Benjamini & Hochberg 1995, J R Stat Soc B 57:289-300), None where p is None: the
    step-up adjusted p over the p values given, the family being the rows of one reading in one call."""
    given = sorted((p, i) for i, p in enumerate(ps) if p is not None)
    q, low = [None] * len(ps), 1.0
    for rank in range(len(given), 0, -1):
        p, i = given[rank - 1]
        low = min(low, p * len(given) / rank)
        q[i] = min(1.0, low)
    return q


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


def _entry(name, v, spread, q):
    inner = '; '.join(x for x in (spread, f'q {g(q)}' if q is not None else '') if x)
    return f'{name} {g(v)}' + (f' ({inner})' if inner else '')


def _ends(rows, shown):
    """'highest a, b; lowest c, d' of [(name, value, spread, q)] sorted by value (highest first): every row when they
    are `shown` or fewer, else shown // 2 at each end (the rows a Result line lists in full, split between the two)."""
    rows = sorted(rows, key=lambda r: -num(r[1]))
    if len(rows) <= shown:
        return 'by value ' + ', '.join(_entry(*r) for r in rows)
    k = max(1, shown // 2)
    return ('highest ' + ', '.join(_entry(*r) for r in rows[:k]) + '; lowest '
            + ', '.join(_entry(*r) for r in rows[::-1][:k]))


def _apart_text(flags, null='0'):
    """'k apart from 0' (or from the reading's `neutral` value) of the rows' own evidence (separated), with the rows
    not apart and those with no spread."""
    yes, no, none = (sum(1 for f in flags if f is x) for x in (True, False, None))
    if yes == no == 0:
        return 'no spread on any row'
    return f'{yes} apart from {null}' + (f', {no} not' if no else '') + (f', {none} with no spread' if none else '')


CONDITIONS_LISTED = 12     # a reading with one row a condition lists every condition up to this many


def _one_row_a_condition(keys):
    """Whether each row of a reading is one condition of the call (its key names a condition, each condition once),
    with no more than CONDITIONS_LISTED of them: the conditions are what the question names, so each is listed."""
    conds = [dict(_by_parts(k)[0]).get('condition') for k in keys]
    return 1 < len(conds) <= CONDITIONS_LISTED and None not in conds and len(set(conds)) == len(conds)


FOUND_LISTED = 8           # a reading with found_when lists each row with a value, with its evidence, up to this many


def _found_counts(item):
    """'k found (<evidence> at least <threshold>), j with a value under it, m with no value' of a reading with
    `found_when`: the same rule the problems use, so a value under the threshold is not counted as found."""
    col, least, name = item['found']
    ev = list(item.get('evidence') or []) + [None] * len(item['rows'])
    has = [i for i, (_, v) in enumerate(item['rows']) if num(v) is not None]
    reach = [i for i in has if ev[i] is not None and ev[i] >= least]
    return (f'{len(reach)} found ({col} at least {name}), {len(has) - len(reach)} with a value under it, '
            f'{len(item["rows"]) - len(has)} with no value')


def _found_text(item):
    """A reading with `found_when` and FOUND_LISTED or fewer rows with a value: the counts, then each row with a value
    and its evidence (said under the threshold where it is), in the call's order."""
    col, least, name = item['found']
    ev = list(item.get('evidence') or []) + [None] * len(item['rows'])
    labels = _row_labels((k for k, _ in item['rows']), group=item.get('group'))
    shown = [f'{labels[i]} {g(v)} ({col} {g(ev[i]) if ev[i] is not None else "none"}'
             + ('' if ev[i] is not None and ev[i] >= least else ', under it') + ')'
             for i, (_, v) in enumerate(item['rows']) if num(v) is not None]
    return f'{len(item["rows"])} rows, {_found_counts(item)}' + (': ' + '; '.join(shown) if shown else '')


def ranked_text(item, shown=4):
    """(numbers, [group lines]) of a reading with more than `shown` rows that its row keys tell apart: the rows ranked
    by value, how many are apart from 0 by their own evidence, the rows at both ends each with its spread (the first
    part that is evidence, as a row listed in full gives it), and the BH q of each listed row with the count at
    q <= 0.05 when every row has the p of the reading's declared test. No row is called unexpected: the library does
    not know which rows the question expects. A main reading whose rows carry a by cell ('fold=a; contrast=X;
    feature=y': a measure's `by` columns in order) gets one line per group of all its by columns but the last, each
    with the ends of its rows. None when the keys do not tell the rows apart or name positions (a track's bins, whose
    extremes are no comparison the call was asked for): the range then."""
    keys = [k for k, _ in item['rows']]
    if len(set(keys)) < len(keys) or any(n in POSITIONS for k in keys for n, _ in k):
        return None         # rows not told apart, or rows at positions (a track's bins): their ends name no comparison
    labels = _row_labels(keys, group=item.get('group'))
    spread = list(item.get('spread') or []) + [''] * len(keys)
    apart = list(item.get('apart') or []) + [None] * len(keys)
    ps = list(item.get('p') or []) + [None] * len(keys)
    idx = [i for i, (_, v) in enumerate(item['rows']) if num(v) is not None]
    if not idx:
        return None
    with_p = item.get('test_p') and all(ps[i] is not None for i in idx)
    q = bh_q([ps[i] if i in set(idx) else None for i in range(len(keys))]) if with_p else [None] * len(keys)
    pcol, rps = item.get('row_p') or (None, [])
    rps = list(rps) + [None] * len(keys)
    if pcol and not with_p:      # a row with no interval but its own p: the p is its evidence
        spread = [t or (f'{pcol} {g(rps[i])}' if rps[i] is not None else '') for i, t in enumerate(spread)]
    flags = [apart[i] for i in idx]
    numbers = f'{len(keys)} rows, ' + (f'no interval on any row, {pcol} on each' if pcol and all(f is None for f in flags)
                                       and any(rps[i] is not None for i in idx) else _apart_text(flags, item.get('null', '0')))
    missing = len(keys) - len(idx)
    if item.get('found'):
        numbers += ', ' + _found_counts(item)
    elif missing:
        numbers += f', {missing} with no value'
    entries = [(labels[i], item['rows'][i][1], spread[i], q[i]) for i in idx]
    if _one_row_a_condition(keys):     # the conditions the call names, each one, in the call's order
        numbers += '; by condition in the call\'s order: ' + ', '.join(_entry(*e) for e in entries)
    else:
        numbers += '; ' + _ends(entries, shown)
    if with_p:
        passed = sum(1 for i in idx if q[i] <= BH_ALPHA)
        numbers += (f'; BH q <= {g(BH_ALPHA)} in {passed} of {len(idx)} ({item["test_p"]}, Benjamini & Hochberg 1995; '
                    'q is printed beside each row listed)')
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
        numbers += f'. By {names} ({len(groups)} groups): the ends of each group\'s rows by {item_name}, on the lines below'
        for gk, members in groups.items():
            flags = [apart[i] for i, _ in members]
            lines.append(f'  {" ".join(f"{n}={v}" for n, v in gk)}: {len(members)} rows, {_apart_text(flags, item.get("null", "0"))}; '
                         + _ends([(part[1], item['rows'][i][1], spread[i], q[i]) for i, part in members], shown))
    return numbers, lines


def reading_line(item, shown=4, failed=False):
    """One reading with this call's values: each row's value (up to `shown` rows; the main reading's with the first
    interval its row gives), else the rows ranked with both ends named (`ranked_text`), or their range when the keys
    do not tell the rows apart; a reading with no value (no row, or only empty cells) says why (`failed`: the call's
    jobs failed, else the reading's `absent` text: when it is not made and what to do, else no row of its table holds
    it). A main reading that declares `ranks` says the order of its rows that this call's evidence settles, and the
    pairs it does not."""
    vals = [v for _, v in item['rows']]
    where = f' rows {_where_text(item["where"], item["rows"])}' if item['where'] else ''
    head = f'{item.get("name") or item["column"]} ({item["file"]}{where})'
    groups = []
    empty = not vals or all(v is None or str(v).strip() in ('', 'nan', 'NaN') for v in vals)
    if empty:
        numbers = ('no value: the jobs failed (Problems: failed jobs)' if failed else
                   'no value: ' + '; '.join(item['why_empty'][:2]) if item.get('why_empty') else
                   f'no value: {item["absent"]}' if item.get('absent') else
                   f'no value: no row of {item["file"]} holds it in this call')
    elif item.get('found') and sum(num(v) is not None for v in vals) <= FOUND_LISTED:
        numbers = _found_text(item)
    elif len(vals) > shown and (ranked := ranked_text(item, shown)) is not None:
        numbers, groups = ranked
    elif len(vals) <= shown:
        labels = _row_labels((k for k, _ in item['rows']), group=item.get('group'))
        spread = (item.get('spread') or []) if item['role'] == 'main' else []
        spread = spread + [''] * (len(vals) - len(spread))
        numbers = ', '.join(f'{name} {g(v)}' + (f' ({t})' if t else '')
                            for name, (_, v), t in zip(labels, item['rows'], spread))
    else:
        numbers = f'{span(vals)} over {len(vals)} rows'
    text = f'{head}: {numbers}'
    if item.get('against'):
        text += f'. {against_text(item)}'
    if item.get('order') and order_text(_without_against(item)):
        text += f'. {order_text(_without_against(item))}'
    if item.get('cross_batch') and item['role'] == 'main':
        text += (f'. {item["cross_batch"]} pairs of rows in no common registered batch are not ordered (a design '
                 'compares within a batch)')
    if item['answers'] and not (empty and item.get('absent') and not failed):     # absent says when it is made
        text += f'. Answers: {item["answers"]}'
    if item['role'] == 'beside' and item.get('unpaired'):
        base = ('the main reading' if item.get('base_is_main', True) else
                item['base'] + (f' rows {_where_text(item["base_where"])}' if item['base_where'] else ''))
        text += (f'. Not set against {base}: {item["unpaired"]} keys hold more than one row (the rows\' names do not '
                 'tell them apart), so no row can be paired with its own and no fork is judged')
    if item['role'] == 'beside' and item['of']:     # set against its base: the main reading, or the reading its `of` names
        base = ('the main reading' if item.get('base_is_main', True) else
                item['base'] + (f' rows {_where_text(item["base_where"])}' if item['base_where'] else ''))
        counts = item.get('counts')
        text += (f'. Same direction as {base} in {item["agree"]} of {item["of"]} (its sign reads the other way)'
                 if item.get('sense') == 'opposite' else
                 f'. Same direction as {base} in {item["agree"]} of {item["of"]} (which of the two counts is larger)'
                 if counts else f'. Same sign as {base} in {item["agree"]} of {item["of"]}')
        within = item.get('agree_within') or []
        if within:              # apart from 0 under one only, yet each inside the other's interval: said here, no problem
            under = sum(1 for _, base_apart in within if base_apart)
            names = _row_labels([k for k, _ in within], group=item.get('group'))[:2]
            who = (f'{base} only' if under == len(within) else 'this reading only' if not under else
                   f'{base} only in {under}, this reading only in {len(within) - under}')
            text += (f'. In {len(within)} of {item["of"]} rows ({", ".join(names)}'
                     + (f', +{len(within) - 2} more' if len(within) > 2 else '')
                     + f') apart from {item.get("null", "0")} under {who}, the two agree within their intervals (not a '
                       'difference between '
                       'the readings)')
    return '\n'.join([text, *groups])


def _missing(file):
    return f'no value (empty in {file})'


_BLOCKS_OF = re.compile(r'\d+ of (\d+) (?:chromosomes|arms|blocks) the same way')


def unit_kind(record, items, measure=''):
    """([choice], [problem]) of the units an order by condition rests on in this call, where a `ranks` reading has
    fewer than three units a condition (replicates_are_the_unit; a data-dependent decision the library makes from the
    design alone and says): one map a condition, the chromosomes of each map paired (a direction over chromosomes,
    with the block interval of genomic_objects_not_independent), or two units a condition (each unit's value, the
    ranges and how many unit pairs agree). Three or more units a condition: the test over units, as before (nothing
    here). The problem keeps that there is no test over units and says what the reading shows and what it does not."""
    choices, problems = [], []
    for item in items:
        if not item.get('order') or item.get('role') != 'main':
            continue
        col = item.get('name') or item['column']
        if item.get('within_map'):
            n = max((int(m.group(1)) for *_, t in item['order'] for m in [_BLOCKS_OF.search(t or '')] if m),
                    default=None)
            wm = item['within_map']
            more = (f'; {", ".join(map(str, wm["more"][:3]))}' + (f' +{len(wm["more"]) - 3} more' if len(wm['more']) > 3 else '')
                    + f' with more than one map are not in that order (compare reads them)') if wm['more'] else ''
            inner = f'{len(wm["one"])} conditions{more}' if wm['more'] else ''
            which = f' ({inner})' if inner else ''
            choices.append({'param': 'units', 'value': 'chromosomes', 'how': 'design', 'default': None,
                            'text': f'units: chromosomes of one map (1 map a condition' + (f': {inner}' if inner else '')
                                    + f') for the order by '
                                    f'{item["ranks"]} of {col}' + (f' ({n} chromosomes)' if n else '')})
            problems.append(problem(
                'design', 'units of the order', f'One map a condition{which}: the order by {item["ranks"]} of {col} pairs the chromosomes '
                'of each map (a block interval over chromosomes); there is no test over biological units.',
                'it shows whether the difference between these maps runs through the genome, not a few chromosomes; '
                'it does not show whether another sample or library of the condition would show it',
                'say it as a difference between these two maps; that it holds for the condition needs biological '
                'replicates (replicates_are_the_unit)', measure=measure))
        elif any(p[4] == 'units' for p in item['order']):
            choices.append({'param': 'units', 'value': 'units', 'how': 'design', 'default': None,
                            'text': f'units: 2 a condition for the order by {item["ranks"]} of {col} (each unit\'s '
                                    'value, the ranges and the unit pairs that agree; no test)'})
    return choices, problems


def series_of(samples):
    """{'by', 'time', 'of': {sample: (by value, time value)}} of the registered series (`series: {by, time}` of the
    dataset: a time course in each batch) over a call's samples; None when the registration declares none or the
    samples do not carry it."""
    ds = next((x.dataset for x in samples or [] if getattr(x, 'dataset', None) is not None), None)
    spec = (ds.record.get('series') or {}) if ds is not None else {}
    by, time = spec.get('by'), spec.get('time')
    if not by or not time:
        return None
    of = {x.name: (str(x.record.get(by)), x.record.get(time)) for x in samples
          if x.record.get(by) not in (None, '') and x.record.get(time) not in (None, '')}
    return {'by': by, 'time': time, 'of': of} if of else None


def _onsets(item, series):
    """{by value: ((time, sample) first found under the base, the same under the fork)} along the registered series,
    in each `by` where the two differ (None where a reading finds none there); {} without a series."""
    if not series or not item.get('found_rows'):
        return {}
    groups = {}
    for k, fa, fb in item['found_rows']:
        d = dict(_by_parts(k)[0])
        at = series['of'].get(str(d.get('job') or d.get('sample')))
        if at is not None:
            groups.setdefault(at[0], []).append((at[1], str(d.get('job') or d.get('sample')), fa, fb))
    order = lambda t: (0, float(t), '') if num(t) is not None else (1, 0.0, str(t))
    out = {}
    for by, rows in sorted(groups.items()):
        rows.sort(key=lambda x: (order(x[0]), x[1]))
        first = [next(((t, smp) for t, smp, *f in rows if f[i]), None) for i in (0, 1)]
        if (first[0] or (None,))[0] != (first[1] or (None,))[0]:
            out[by] = tuple(first)
    return out


def flipped_problems(record, items, series=None):
    """A fork that reads otherwise than its base reading where it counts, as one problem each (`readings`):
      rows where both are apart from 0 and point opposite ways (or where the call gives no spread for one or both,
        said so), and rows where one is apart from 0 and the other is not (a change under one choice, none under the
        other); rows where neither is apart from 0 are not a fork of direction and give no problem;
      rows where one has a value and the other none (found under one choice, not under the other);
      rows where both give a value and only one's evidence reaches its `found_when` threshold (evidence across the
        cut: the evidence values and the threshold's level and source are printed, the cut is the measure's own);
      pairs of rows of a `ranks` reading whose order is reversed with both apart, or reversed with one apart and the
        other not (an order under one choice, none under the other); pairs apart under neither give no problem.
    With a registered series (`series`, series_of), a fork of found / not found also names, in each `by` where they
    differ, the first `time` at which each reading finds a value (the onset each reading gives).
    The equal-depth reading of the main one is a fork like these, by depth. Each problem says what each reading
    answers and that they are two ways to read one question (fork_head), then only what this call's evidence shows,
    with no sentence that settles the choice for the agent; the action is fork_action, or no_spread_action
    where only signs with no spread differ. Every row of each kind is named in the text, none cut (the rows
    beyond 3 were dropped with no mark, '4 of 136 pairs' naming 3)."""
    out = []
    for item in items:
        if item['role'] != 'beside' or not (item['flipped'] or item['one_sided'] or item['unsettled'] or item['presence']
                                            or item['cut'] or item['rank_flipped'] or item['rank_one_sided']):
            continue
        main = next((x for x in items if x['column'] == item['base'] and x['where'] == item['base_where']
                     and not x.get('equal')), items[0])
        keys = list(dict.fromkeys([k for k, *_ in item['flipped']] + [k for k, *_ in item['one_sided']]
                                  + [k for k, *_ in item['unsettled']] + [k for k, *_ in item['presence']]
                                  + [k for k, *_ in item['cut']]))
        label = _labels([k for k, _ in item['rows']] + keys, group=item.get('group'))
        where = lambda x: f' rows {_where_text(x["where"], x["rows"])}' if x['where'] else ''
        base_name = f'{main["column"]}{where(main)}'
        first = ('The main reading ' if main['role'] == 'main' else 'The reading ') + base_name
        name = item.get('name') or f'{item["column"]}{where(item)}'
        choice = item['differs_by'] or 'the choice between the two readings'
        opposite = item.get('sense') == 'opposite'
        head = fork_head(first, main.get('answers'), name, item['answers'], choice)
        texts, means = [], []

        def both(a, ta, b, tb):
            return f'{g(a)}' + (f' ({ta})' if ta else '') + f' against {g(b)}' + (f' ({tb})' if tb else '')
        # the value each reading's evidence sets it apart from (0.5 for a share of two counts over blocks)
        null_a, null_b = main.get('null', '0'), item.get('null', '0')
        nulls = null_a if null_a == null_b else f'its own null ({main["column"]} {null_a}, {name} {null_b})'
        if item['flipped']:
            shown = _listed(f'{label[k]} {both(*rest)}' for k, *rest in item['flipped'])
            texts.append((f'they point opposite ways (the sign of {name} reads the other way, so the same sign is the '
                          'other direction)' if opposite else 'opposite signs')
                         + f' in {len(item["flipped"])} of {item["of"]} rows, both apart from {nulls} ({shown})')
            means.append(f'the direction depends on {choice}')
        if item['one_sided']:
            def pair(a, ta, b, tb, apart):      # the text of the side not apart names what does not set it apart
                off = lambda t, null: '' if re.search(r'holds -?[\d.]|not under|overlap|within the least', t or '') else \
                    ('; ' if t else '') + f'not apart from {null}'
                x, y = ((f', apart from {null_a}', off(tb, null_b)) if apart else
                        (off(ta, null_a), f', apart from {null_b}'))
                return f'{g(a)} ({ta}{x}) against {g(b)} ({tb}{y})'.replace('(; ', '(').replace('()', '')
            shown = _listed(f'{label[k]} {pair(*rest)}' for k, *rest in item['one_sided'])
            n = len(item['one_sided'])
            texts.append(f'a change apart from {nulls} under one of them only in {n} of {item["of"]} rows ({shown})')
            means.append(f'a claim of a change there holds under one of the two choices only ({choice}); not apart is '
                         'not evidence of no change')
        sides = {'base': base_name, 'fork': name}
        if item['unsettled']:
            shown = _listed(f'{label[k]} {both(*rest)}' for k, *rest in item['unsettled'])
            n = len(item['unsettled'])
            texts.append(f'signs that differ in {n} of {item["of"]} rows where this call gives no spread for '
                         f'{" and ".join(sides[x] for x in item["unknown"]) or "one of them"} (no interval, no values '
                         'per unit), so it '
                         f'cannot tell whether either sign is beyond noise ({shown})')
            means.append(f'whether the direction depends on {choice} is not known from this call')
        cuts = [x for x in (main, item) if x.get('found')]
        cut_name = '; '.join(dict.fromkeys(x['found'][2] for x in cuts))
        cut_source = '; '.join(dict.fromkeys(f'{x["found_param"]}: {x["found_source"]}' for x in cuts
                                             if x.get('found_param') and x.get('found_source')))
        params = list(dict.fromkeys(x['found_param'] for x in cuts if x.get('found_param')))
        if item['presence']:
            def found(a, ta, b, tb):
                fa = g(a) + (f' ({ta})' if ta else '') if num(a) is not None else _missing(main['file'])
                fb = g(b) + (f' ({tb})' if tb else '') if num(b) is not None else _missing(item['file'])
                return f'{fa} against {fb}'
            shown = _listed(f'{label[k]} {found(*rest)}' for k, *rest in item['presence'])
            rule = (f' (found: {", ".join(dict.fromkeys(x["found"][0] for x in cuts))} at least {cut_name}'
                    + (f'; {cut_source}' if cut_source else '')
                    + (f'; {", ".join(f"{q}=" for q in params)} changes it' if params else '') + ')') if cuts else ''
            texts.append(f'a value under one and none under the other in {len(item["presence"])} of '
                         f'{item["present_of"]} rows{rule} ({shown})')
            means.append(f'whether a value is found there depends on {choice}' + (' and on the threshold' if cuts else ''))
        if item['cut']:
            def across(a, ea, fa, b, eb, fb):
                return (f'{g(a)} ({ea or "no evidence value"}{", reaches it" if fa else ", under it"}) against {g(b)} '
                        f'({eb or "no evidence value"}{", reaches it" if fb else ", under it"})')
            shown = '; '.join(f'{label[k]} {across(*rest)}' for k, *rest in item['cut'])
            texts.append(f'in {len(item["cut"])} of {item["present_of"]} rows both give a value and only one\'s '
                         f'evidence reaches {cut_name}' + (f' ({cut_source})' if cut_source else '') + f' ({shown})')
            means.append('the two readings differ in how far the value stands above its noise, not in whether it was '
                         'measured; the cut is the measure\'s own'
                         + (f' ({", ".join(f"{q}=" for q in params)} changes it)' if params else '')
                         + ', so the evidence values are the reading')
        onsets = _onsets(item, series) if (item['presence'] or item['cut']) else {}
        if onsets:
            at = lambda x: f'{series["time"]} {g(x[0])} ({x[1]})' if x else 'none'
            texts.append(f'first found along {series["time"]} in each {series["by"]} where the two differ: '
                         + '; '.join(f'{series["by"]} {b}: {main["column"]} at {at(x)}, {name} at {at(y)}'
                                     for b, (x, y) in onsets.items()))
            means.append(f'the first {series["time"]} at which it is found depends on {choice}: report both')
        ranked = item['rank_flipped'] + item['rank_one_sided']
        if ranked:
            def orders(p, oa, apart_a, ta, va, ob, apart_b, tb, vb):
                gk, x, y = p
                ma = 'apart' if apart_a is True else 'not apart'
                mb = 'apart' if apart_b is True else 'not apart'
                return (f'{_pair_name(item, gk, x, y, oa)} under {main["column"]} ({g(va[0])} against {g(va[1])}; '
                        f'{ta or "no interval"}, {ma}) and {"above" if ob > 0 else "below"} under {name} '
                        f'({g(vb[0])} against {g(vb[1])}; {tb or "no interval"}, {mb})')
            if item['rank_flipped']:
                shown = '; '.join(orders(*e) for e in item['rank_flipped'])
                texts.append(f'the rows ordered by {item["rank_by"]} the other way in {len(item["rank_flipped"])} of '
                             f'{item["pairs_of"]} pairs, both apart ({shown})')
                means.append(f'the order depends on {choice}')
            def one_order(p, oa, apart_a, ta, va, ob, apart_b, tb, vb):
                # the side not apart has no order: its values are named, not read as the other way round (for example
                # 0.0994 against 0.0992 holding 0, or a block interval leaning the same way and holding 0)
                gk, x, y = p
                if apart_a is True:
                    on, o, t, v, off, to, vo = main['column'], oa, ta, va, name, tb, vb
                else:
                    on, o, t, v, off, to, vo = name, ob, tb, vb, main['column'], ta, va
                return (f'{_pair_name(item, gk, x, y, o)} under {on} ({g(v[0])} against {g(v[1])}; {t or "no interval"},'
                        f' apart) and not apart under {off} ({g(vo[0])} against {g(vo[1])}; {to or "no interval"})')
            if item['rank_one_sided']:
                shown = '; '.join(one_order(*e) for e in item['rank_one_sided'])
                texts.append(f'{len(item["rank_one_sided"])} of {item["pairs_of"]} pairs ordered under one choice only: '
                             f'apart under one of them, not apart under the other ({shown})')
                means.append(f'whether there is an order depends on {choice}')
        texts = [t[0].upper() + t[1:] for t in texts]
        text = f'{head}: {texts[0][0].lower()}{texts[0][1:]}.' + ''.join(f' {t}.' for t in texts[1:])
        items_shown = [label[k] for k in keys] + [_pair_name(item, *e[0]) for e in ranked]
        unit, of = ('rows', item['of'] if item['of'] is not None else item['present_of']) if keys else ('pairs', item['pairs_of'])
        kinds = [('opposite signs', len(item['flipped']), item['of'], 'rows'),
                 ('apart under one only', len(item['one_sided']), item['of'], 'rows'),
                 ('found under one only', len(item['presence']), item['present_of'], 'rows'),
                 ('evidence across the cut', len(item['cut']), item['present_of'], 'rows'),
                 ('order reversed', len(item['rank_flipped']), item['pairs_of'], 'pairs'),
                 ('order under one only', len(item['rank_one_sided']), item['pairs_of'], 'pairs'),
                 ('signs differ, no spread', len(item['unsettled']), item['of'], 'rows')]
        fork = {'base': base_name, 'reading': name, 'kinds': kinds}
        evidence = item['flipped'] or item['one_sided'] or item['presence'] or item['cut'] or ranked
        with_spread = [x for side, x in (('base', base_name), ('fork', name)) if side not in item['unknown']]
        out.append(problem(
            'depends on choice', item.get('name') or (item['column'] + (f' {_where_text(item["where"], item["rows"])}'
                                                                        if item['where'] else '')),
            text, '; '.join(means),
            fork_action(item['file'], unit) if evidence else no_spread_action(item['file'], with_spread, unit),
            n=len(items_shown), of=max(of or 0, len(items_shown)), unit=unit, items=items_shown, measure=record['name'],
            fork=fork))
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


def fork_text(fork):
    """'<base> vs <reading>, opposite signs 1/6, apart under one only 2/6' of a fork problem: the two readings and
    each way they differ with its count (pairs said so; rows and contrasts are the plain count)."""
    kinds = ', '.join(f'{k} {n}/{of}' + (' pairs' if unit == 'pairs' else '') for k, n, of, unit in fork['kinds'])
    return f'{fork["base"]} vs {fork["reading"]}' + (f', {kinds}' if kinds else '')


def runlog_problems(problems, width=RUNLOG_PROBLEMS):
    """The problems on the call's run log line, in the order RESULT.md lists them (a line cut at `width` keeps
    the problem RESULT.md puts first): kind and object of each (with its count), and for a 'depends on choice' found
    between two readings the two readings and how they differ (`fork_text`); one carried from an input marked with the
    call it comes from (its run log line) or the input's name; cut at `width` with +N more."""
    parts = []
    for p in problems:
        n = f' {p["n"]}/{p["of"]} {p["unit"]}'.rstrip() if p.get('n') is not None and p.get('of') else ''
        text = f'{p["kind"]}: ' + (fork_text(p['fork']) if p.get('fork') else f'{p["object"]}{n}')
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
    out += ['', config.assets_text()]          # which asset set made this result
    return '\n'.join(out).rstrip() + '\n'


# ------------------------------------------------------------------------------------------- the run's problems

PAGE_SECTIONS = ('To handle', 'This run cannot tell', 'Holds for the maps, whatever reads them',
                 'Decisions your claims rest on')
PAGE_SAID = {
    'To handle': 'Each says what in this run\'s data changes how a reading is read, for which objects, with the numbers, '
                 'and what can be done.',
    'This run cannot tell': 'Two readings whose signs differ where the call gives no spread (no interval, no values '
                            'per unit): no reading of this run tells either sign from noise. Each says what would.',
    'Holds for the maps, whatever reads them': 'Facts of the maps (resolution, balancing, maps left out), the same '
                                               'for every measure that reads them.',
    'Decisions your claims rest on': 'The parameters marked as decisions that the calls used (at their default or '
                                     'as you set them) and the rules the library applied, with the calls; hic '
                                     'describe <name> --detail gives each in full.'}


def page_key(p):
    """Two problems of the run are one when they agree on kind, object and measure, and for a fork on its two
    readings."""
    fork = p.get('fork') or {}
    return (p['kind'], p['object'], p.get('measure') or '', fork.get('base', ''), fork.get('reading', ''))


def page_section(hits):
    """The section of one problem of the run, from every call's copy of it: a fact of the maps (GENERIC kinds); a fork
    whose only difference in every call is signs with no spread; else one to handle."""
    p = hits[0]['p']
    if p['kind'] in GENERIC:
        return PAGE_SECTIONS[2]
    forks = [h['p'].get('fork') for h in hits]
    if all(forks) and all(f['kinds'] and all(k[0] in NO_EVIDENCE for k in f['kinds']) for f in forks):
        return PAGE_SECTIONS[1]
    return PAGE_SECTIONS[0]


def _calls_text(numbers):
    numbers = sorted(dict.fromkeys(numbers))
    return ('call ' if len(numbers) == 1 else 'calls ') + ', '.join(map(str, numbers))


def _page_count(hits):
    """The largest count of the copies (n of of unit), and the objects of every copy, none left out."""
    ns = [h['p'] for h in hits if h['p'].get('n') is not None and h['p'].get('of')]
    best = max(ns, key=lambda p: (p['n'], p['of'])) if ns else None
    count = f', {best["n"]} of {best["of"]} {best.get("unit") or ""}'.rstrip() if best else ''
    items = list(dict.fromkeys(str(x) for h in hits for x in h['p'].get('items') or []))
    sep = '; ' if any(', ' in x for x in items) else ', '      # pairs of rows are named 'a, b'
    return count + (': ' + sep.join(items) if items else '')


def _said(p):
    """A problem's text, what it means and what can be done, as one paragraph."""
    out = p.get('text') or ''
    if p.get('means'):
        out += f' {p["means"][0].upper()}{p["means"][1:]}' + ('' if p['means'].endswith('.') else '.')
    if p.get('action'):
        out += f' -> {p["action"]}'
    return out.strip()


def _page_entry(hits, number=None):
    """One problem of the run: head (kind, object, measure, count and objects, the calls), then what it says. Copies
    that say the same (a carried one points to the input's result, which says it in full) are one paragraph naming
    their calls; copies that say it with other rows or numbers are one line each, with their calls."""
    p = hits[0]['p']
    measure = f' in {p["measure"]}' if p.get('measure') else ''
    own = [h for h in hits if not h['p'].get('carried')] or hits
    carried = sorted({h['call'] for h in hits if h['p'].get('carried')} - {h['call'] for h in own})
    calls = _calls_text(h['call'] for h in own) + (f' (carried to {_calls_text(carried)})' if carried else '')
    obj = p['object'] if not p.get('fork') else f'{p["fork"]["base"]} vs {p["fork"]["reading"]}'
    head = f'{p["kind"].capitalize()} ({obj}{measure}{_page_count(hits)}; {calls}).'
    variants = {}
    for h in own:
        variants.setdefault(_said(h['p']), []).append(h)
    lead = f'{number}. ' if number is not None else '- '
    if len(variants) == 1:
        (said, hs), = variants.items()
        return [f'{lead}{head} {said}', f'   Full text: call {hs[0]["call"]}, {hs[0]["result"]}.']
    out = [f'{lead}{head} The calls say it with their own rows and numbers:']
    for said, hs in variants.items():
        out.append(f'   - {_calls_text(h["call"] for h in hs)}: {said} (full text: {hs[0]["result"]})')
    return out


def _decision_lines(calls):
    """One line per decision the calls used: the measure or query, the choice as the call wrote it, its calls, and the
    first sentence of the decision."""
    groups = {}
    for c in calls:
        for d in c.get('decisions') or []:
            key = (d.get('of'), d.get('param'), repr(d.get('value')), d.get('how'),
                   d.get('text') if d.get('how') in ('rule', 'fallback') else '')
            groups.setdefault(key, {'d': d, 'calls': []})['calls'].append(c['call'])
    out = []
    for g in groups.values():
        d = g['d']
        out.append(f'- {d.get("of")}: {d.get("text")}; {_calls_text(g["calls"])}.'
                   + (f' Decision: {d["decision"]}' if d.get('decision') else ''))
    return out


def problems_page(calls):
    """PROBLEMS.md of a run from the calls .problems.json holds (hicrun.runlog): every problem the calls raised once,
    keyed by page_key, in four sections (PAGE_SECTIONS): to handle; forks this run cannot tell (signs differ, no
    spread); facts of the maps; the decisions the calls used. Within a section in kind order (KINDS), then by count;
    nothing is cut. Each problem names the calls that raised it (run log numbers; a carried copy is named as carried)
    and the result file that holds it in full."""
    groups = {}
    for c in calls:
        for p in c.get('problems') or []:
            groups.setdefault(page_key(p), []).append({'call': c['call'], 'result': c['result'], 'p': p})
    order = {k: i for i, k in enumerate(KINDS)}

    def rank(hits):
        p = hits[0]['p']
        most = max([h['p'].get('n') or 0 for h in hits]
                   + [k[1] for h in hits for k in (h['p'].get('fork') or {}).get('kinds') or []])
        return order.get(p['kind'], 99), -most, min(h['call'] for h in hits)
    sections = {s: [] for s in PAGE_SECTIONS}
    for hits in sorted(groups.values(), key=rank):
        sections[page_section(hits)].append(hits)
    decisions = _decision_lines(calls)
    last = calls[-1]['call'] if calls else 0
    n = sum(len(v) for v in sections.values())
    out = [f'# Problems of this run ({n}; updated after call {last})',
           'Every problem the calls of this run raised, once, and the library\'s decisions they used. Each names the '
           'calls that raised it (the run log numbers in RUNLOG.md) and the result file that holds it in full. This '
           'file is written again when each call ends; `hic problems` prints it.', '']
    for s in PAGE_SECTIONS[:3]:
        out += [f'## {s} ({len(sections[s])})', PAGE_SAID[s]]
        for i, hits in enumerate(sections[s], 1):
            out += _page_entry(hits, i if s == PAGE_SECTIONS[0] else None)
        if not sections[s]:
            out.append('(none)')
        out.append('')
    s = PAGE_SECTIONS[3]
    out += [f'## {s} ({len(decisions)})', PAGE_SAID[s], *(decisions or ['(none)'])]
    if any(c.get('forks') for c in calls):      # the open forks of calls given as records (hicrun.page)
        from hicrun import page
        out += ['', *page.forks_section(calls)]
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


def result_rows(rows):
    """The row the Result line reads for each contrast: its primary row; where no row is primary and the first row has
    no effect (the all-strata rank-sum with n <= 2 a side, 5 vs 0 over two batches), its within-stratum row
    when there is one (each stratum's effect and how many share the sign). Display only: the forks read primary_rows."""
    within = {r.get('contrast', ''): r for r in rows if r.get('design') == 'within_stratum' and num(r.get('effect')) is not None}
    return [within.get(r.get('contrast', ''), r) if str(r.get('primary', '')).lower() != 'true'
            and num(r.get('effect')) is None else r for r in primary_rows(rows)]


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
    if r.get('design') == 'within_stratum' and r.get('stratum_effects'):
        try:
            each = ', '.join(f'{k} {g(v)}' for k, v in json.loads(r['stratum_effects']).items())
        except (TypeError, ValueError, AttributeError):
            each = r['stratum_effects']
        parts.append(f'per stratum {each}; {r.get("n_same_sign", "")} of {r.get("n_strata", "")} share the sign of the mean')
    return f'{head}; ' + ', '.join(parts)


def unit_side(r):
    """Where a primary row's condition units lie against the range of its reference units (its `values`), for a row
    with no test: 'above' or 'below' when the units outside the range all lie on that side, 'inside' when every unit
    lies inside it, 'both' when units lie outside on both sides; None when the row has a p, no values or one reference
    unit (no range). The units' own evidence where the row gives no spread (n <= 2 a side)."""
    if num(r.get('p')) is not None or not r.get('values'):
        return None
    try:
        vals = json.loads(r['values'])
        ref = [float(x) for x in vals['reference']]
        cond = [float(x) for x in vals['condition']]
    except (TypeError, ValueError, KeyError):
        return None
    if len(ref) < 2 or not cond or min(ref) == max(ref):
        return None
    sides = {'above' if v > max(ref) else 'below' for v in cond if v > max(ref) or v < min(ref)}
    return 'inside' if not sides else sides.pop() if len(sides) == 1 else 'both'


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
