"""What a call found, kept as structure and rendered twice: the call's result file (RESULT.md, printed whole on stdout
when the agent's own call ends) and the card for people (CARD.md).

A problem is a dict:
  kind     one of KINDS: failed jobs, left out, balance, resolution, depth, validity, design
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

A choice is a dict {param, value, how, default, text}: how is 'changed' (the caller's), 'lab' (a laboratory default,
hicrun.settings; PROBLEMS.md lists it with the decisions), 'hicrun' (set by the runtime),
'resolved' (a default resolved for this call), 'rule' (an `auto` rule of the measure), 'default' (a parameter marked
`decision:`, at its default) or 'note' (a runtime decision named by its text).

Readings (a measure's `readings:`): main, also, beside and across, each {column, table, where, answers, differs_by,
of, basis}, with this call's values. An `also` reading is the main reading of another comparison the call makes (each
stratum read alone, every map against every other, the rows against a control). A beside reading with `differs_by` is
another way to read the reading named by `of` (a column; the main reading when left out); one without it measures
something else. The runtime prints the values; it judges nothing. Its one fact between two readings: where both are
signed (`change: true`, or each declares its `neutral` value), the rows of the other sign (sign_differences), written
in the row's third column as 'opposite sign to <reading>'."""
import csv
import fnmatch
import json
import re
from pathlib import Path


KINDS = ('failed jobs', 'left out', 'balance', 'resolution', 'depth', 'validity', 'design')
DECLARED_KINDS = ('validity', 'left out', 'design')
GENERIC = ('left out', 'balance', 'resolution')          # kinds that hold for maps, whatever measure reads them
WHEN = re.compile(r'^\s*([A-Za-z_]\w*)\s*(>=|<=|==|!=|>|<)\s*(-?\d+(?:\.\d+)?(?:[eE][-+]?\d+)?)\s*$')
WHEN_WORD = re.compile(r'^\s*([A-Za-z_]\w*)\s*(==|!=)\s*([A-Za-z_][\w.+-]*)\s*$')   # a parameter against a value
UNITS_PER_CONDITION = 'units_per_condition'   # reserved in `when`: the units of the row's condition in this call
SHOWN_ITEMS = 4


class AssetError(ValueError):
    """A definition field the runtime cannot read: the message names the file and the field."""


class MeasureError(ValueError):
    """A call the runtime refuses (an unknown parameter, a value outside its choices, an input it cannot bind): the
    message says what to pass."""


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


# --------------------------------------------------------------------------------------------- definition fields

# `basis`: columns of the reading's row printed in its third column, each with its interval (a share and its block
# interval, a permutation p and its BH q): numbers the recipe computed, beside the value
# `against`: {column, label}: the number the value is read against (its floor where nothing changed, the same reading
# within one condition), printed in the value's own sentence ('0.41 vs A among themselves 0.38'), not beside it
# `fork`: on a beside reading with differs_by, what choosing between it and the reading it reads another way turns on:
# two established readings of one thing (two denominators of one strength, two backgrounds of one change) that can
# disagree; a comparison or a page of group rows gives both and opens a fork where their direction state (by the row's
# interval where it gives one: fork_differences) or the order of the rows differs, and gives them in one sentence where
# they agree
READING_KEYS = {'column', 'table', 'where', 'answers', 'differs_by', 'of', 'absent', 'why_empty', 'neutral', 'basis',
                'against', 'fork', 'by_chromosome'}
# a reading of one table along the values of one choice (`readings.across`): one row per value of `by`, the value the
# main reading uses (the call's value of `param`, or the fixed `at`) marked
# `direction: true` on a signed across reading: the row of the reading it reads along says whether each row's direction
# state holds at every value of the choice (a flank comparison at several flank widths)
ACROSS_KEYS = {'table', 'column', 'by', 'param', 'at', 'answers', 'of', 'where', 'differs_by', 'why_empty', 'neutral',
               'basis', 'direction', 'value_notes'}
AUTO_KEYS = {'rule', 'source', 'needs', 'fallback', 'fallback_means', 'means', 'scope'}
PROBLEM_KEYS = {'kind', 'when', 'object', 'count', 'facts', 'means', 'action', 'table', 'when_source', 'registered_input'}


def _check_beside_input(record, spec, bad):
    """A second per-sample summary made from another measure's input."""
    def name(value):
        return isinstance(value, str) and bool(value.strip())

    def clauses(field, when, params=None):
        items = when if isinstance(when, list) else [when]
        if not items or any(not isinstance(c, dict) or any(not name(k) or (params is not None and k not in params)
                                                         for k in c) for c in items):
            bad(field, 'a mapping of parameters to values or a list of such mappings')

    if not isinstance(spec, dict) or set(spec) - {'input', 'when', 'params', 'inherit', 'inputs', 'sources'}:
        bad('beside_input', 'a mapping with input, params, inherit, sources and optional when and inputs')
    if not name(spec.get('input')) or spec['input'] not in (record.get('inputs') or {}):
        bad('beside_input.input', 'must name a measure input')
    columns = (record.get('summary') or {}).get('columns') or []
    main = ((record.get('readings') or {}).get('main') or {}).get('column')
    if record.get('per') != 'sample' or main not in columns:
        bad('beside_input', 'requires a per-sample measure with its main column in the summary')
    params = record.get('parameters') or {}
    for key in ('params', 'inherit', 'inputs'):
        names = spec.get(key, [] if key == 'inputs' else None)
        if not isinstance(names, list) or not all(name(k) for k in names):
            bad(f'beside_input.{key}', 'a list of names')
    if set(spec['params']) - set(params):
        bad('beside_input.params', 'must name parameters of this measure')
    clauses('beside_input.when', spec.get('when', {}), params)
    if not isinstance(spec.get('sources'), dict) or not spec['sources']:
        bad('beside_input.sources', 'a mapping from each source measure to its companion')
    required = {'measure', 'column', 'answers', 'given_answers'}
    for source, rule in spec['sources'].items():
        field = f'beside_input.sources.{source}'
        if (not name(source) or not isinstance(rule, dict) or set(rule) - required - {'series', 'when'}
                or not all(name(rule.get(k)) for k in required)):
            bad(field, 'a source measure with measure, column, answers, given_answers and optional series and when')
        if rule['column'] in columns:
            bad(f'{field}.column', 'must be a new column beside the summary')
        if not isinstance(rule.get('series', False), bool):
            bad(f'{field}.series', 'true or false')
        clauses(f'{field}.when', rule.get('when', {}))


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
        pivot = spec.get('side_by_side') if isinstance(spec, dict) else None
        if pivot is not None and (not isinstance(pivot, dict) or set(pivot) - {'key', 'sample_labels'}
                                  or any(not isinstance(v, str) or not v for v in pivot.values())
                                  or pivot.get('key') not in (ids or [])):
            bad(f'outputs.{table}.side_by_side', 'key: a declared id column, with optional sample_labels: '
                                                'the sample registration field mapping each key value to a label')
    for key, spec in (record.get('made_by') or {}).items():
        each = (spec or {}).get('each') if isinstance(spec, dict) else None
        if each is not None and not (isinstance(each, dict) and len(each) == 1):
            bad(f'made_by.{key}.each', 'one {parameter: list parameter}: the input is made once per value of that list')
    joined = record.get('joined_inputs')
    if joined is not None and not (isinstance(joined, list) and len(joined) > 1
                                   and set(joined) <= set(record.get('inputs') or {})):
        bad('joined_inputs', 'two or more of the measure\'s inputs whose objects it joins (read on the chromosomes '
                             'every one of them covers)')
    companions = record.get('companion_tables')
    if companions is not None:
        inputs = set(record.get('inputs') or {})
        if not isinstance(companions, dict):
            bad('companion_tables', 'a mapping {input: {from: input, table: output table}}')
        for dest, spec in companions.items():
            if (dest not in inputs or not isinstance(spec, dict) or set(spec) != {'from', 'table'}
                    or spec['from'] not in inputs or not isinstance(spec['table'], str) or not spec['table']):
                bad(f'companion_tables.{dest}', 'an optional input bound from another input\'s MeasureResult table '
                                                '({from: <input>, table: <output table>})')
    compare = record.get('compare')
    if compare is not None and (not isinstance(compare, dict) or set(compare) - {'reference_spread', 'row_keys'}
                                or not all(isinstance(v, str) and v.strip() for v in compare.values())):
        bad('compare', 'a mapping with reference_spread or row_keys explanatory text')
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
                bad(field, 'an also reading answers another comparison, not another way to read the main one: no differs_by: or of:')
            if 'where' in r and not isinstance(r['where'], dict):
                bad(f'{field}.where', 'a mapping {column: value or [values]}')
            if 'basis' in r and not (isinstance(r['basis'], list) and all(isinstance(c, str) for c in r['basis'])):
                bad(f'{field}.basis', 'a list of columns of the reading\'s row, printed beside its value')
            if 'against' in r and not (isinstance(r['against'], dict) and set(r['against']) == {'column', 'label'}
                                       and all(isinstance(v, str) and v for v in r['against'].values())):
                bad(f'{field}.against', 'a mapping {column:, label:}: the column of the reading\'s row the value is read '
                                        'against, and what it is (\'{condition_a} among themselves\': a {column} '
                                        'takes the row\'s value)')
            if 'by_chromosome' in r:
                blocks = r['by_chromosome']
                columns = lambda v: (isinstance(v, list) and len(v) in (1, 2)
                                     and all(isinstance(c, str) and c for c in v))
                additive = lambda v: (isinstance(v, str) and bool(v)) or columns(v)
                if (i != 0 or not isinstance(blocks, dict)
                        or set(blocks) != {'table', 'keys', 'numerator', 'denominator'}
                        or not isinstance(blocks['table'], str) or blocks['table'] not in tables
                        or not columns(blocks['keys']) or not additive(blocks['numerator'])
                        or not additive(blocks['denominator'])):
                    bad(f'{field}.by_chromosome', 'on the main reading: an output table, one or two chromosome keys, '
                        'and numerator and denominator, each an additive column or [sum column, count column]')
            if 'neutral' in r and num(r['neutral']) is None:
                bad(f'{field}.neutral', 'the number a value is read against (0 for a difference, 1 for a ratio)')
            if 'fork' in r and not (field.startswith('readings.beside') and r.get('differs_by')
                                    and isinstance(r['fork'], str) and r['fork'].strip()):
                bad(f'{field}.fork', 'on a beside reading with differs_by: what choosing between it and the reading it '
                                     'reads another way turns on (text)')
            if 'of' in r:
                others = [x for x in [readings['main'], *also, *beside] if isinstance(x, dict) and x is not r]
                if i == 0 or not any(names_reading(r['of'], x) for x in others):
                    bad(f'{field}.of', 'the reading this one is another way to read: the column of one with no where:, or '
                        '{column:, where:} of one with where:'
                        + (f' ({", ".join(reading_name(x) for x in others)})' if others else ''))
                if not r.get('differs_by'):
                    bad(f'{field}.of', 'a reading of another says what it differs by: give differs_by: with of:')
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
            notes = a.get('value_notes', {})
            if not isinstance(notes, dict) or not all(isinstance(v, str) and v.strip() for v in notes.values()):
                bad(f'{field}.value_notes', 'a mapping from choice values to text')
            if ('param' in a) == ('at' in a):
                bad(field, 'one of param: (the parameter whose value in this call is the main reading\'s value of by) '
                           'or at: (that value, when the choice is not a parameter)')
            if 'param' in a and a['param'] not in params:
                bad(f'{field}.param', f'{a["param"]!r} is not a parameter of this measure')
            if 'of' in a and not any(names_reading(a['of'], x) for x in bases):
                bad(f'{field}.of', 'the column of a reading with no where:, or {column:, where:} of one with where: ('
                    + ', '.join(reading_name(x) for x in bases) + ')')
            if 'where' in a and not isinstance(a['where'], dict):
                bad(f'{field}.where', 'a mapping {column: value or [values]}')
            if 'direction' in a and not (a['direction'] is True and (readings.get('change') or 'neutral' in a)):
                bad(f'{field}.direction', 'true on a signed reading (change: true of the readings, or its neutral:): '
                                          'its base reading\'s row says whether each row\'s direction holds at every value')
        of = {reading_key(r): reading_key(r['of']) for r in beside if isinstance(r, dict) and r.get('of')}
        for col in of:
            seen, x = [col], of[col]
            while x in of and x not in seen:
                seen.append(x)
                x = of[x]
            if x in seen:
                bad('readings.beside', f'the of: chain {" -> ".join(map(str, seen + [x]))} comes back to itself')
    if 'beside_input' in record:
        _check_beside_input(record, record['beside_input'], bad)
    params = record.get('parameters') or {}

    def on_params(field, when):
        for part in str(when).split(' and '):
            m = WHEN.match(part) or WHEN_WORD.match(part)
            if not m or m.group(1) not in params:
                bad(field, f'{part.strip()!r}: each part compares a parameter of this measure')
    refuse = record.get('refuse')
    if refuse is not None:
        if not isinstance(refuse, list):
            bad('refuse', 'a list of {when:, say:}: parameter values refused at the call')
        for i, r in enumerate(refuse):
            if not isinstance(r, dict) or set(r) != {'when', 'say'} or not all(r.values()):
                bad(f'refuse[{i}]', 'a mapping with when: (parameters only) and say: (why, and what to pass)')
            on_params(f'refuse[{i}].when', r['when'])
    trans = record.get('balanced_trans')
    if trans is not None and trans is not True:
        if not isinstance(trans, list) or not trans:
            bad('balanced_trans', 'true, or a list of conditions on the parameters (one holding is enough): the calls '
                                  'that read trans contacts with the map\'s balancing weights')
        for i, when in enumerate(trans):
            on_params(f'balanced_trans[{i}]', when)
    scope = record.get('resolution_scope')
    if scope is not None and scope not in ('per_bin', 'aggregate'):
        bad('resolution_scope', "'per_bin' (local features governed by Rao et al. 2014 per-bin map resolution) or "
                                "'aggregate' (readings that pool across chromosomes, classes or many windows)")
    registered = record.get('registered_inputs') or {}
    if not isinstance(registered, dict):
        bad('registered_inputs', 'a mapping from input name to a registered set type and role')
    for name, spec in registered.items():
        field = f'registered_inputs.{name}'
        if name not in (record.get('inputs') or {}):
            bad(field, 'must name one of the measure inputs')
        if not isinstance(spec, dict) or not all(isinstance(spec.get(k), str) and spec[k] for k in ('type', 'role')):
            bad(field, 'needs a registered set type and role')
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
            if 'registered_input' in p and (not isinstance(p['registered_input'], str)
                                            or p['registered_input'] not in registered):
                bad(f'{field}.registered_input', 'must name an input in registered_inputs')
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
        if 'layers' in entry:
            bounds = entry['layers']
            if (not isinstance(bounds, dict) or set(bounds) != {'min', 'max'}
                    or not all(isinstance(bounds[k], int) and not isinstance(bounds[k], bool) and bounds[k] > 0
                               for k in ('min', 'max'))
                    or bounds['min'] > bounds['max']):
                bad(f'parameters.{name}.layers', 'a mapping {min: bp, max: bp} of positive integers (min <= max)')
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


def intervals(row, column, named=False, *, row_fallback=True):
    """[(low, high)] this row gives for its value of `column`, block interval first: `<column>_block_low/_high`, then
    `<column>_low/_high` and `<column>_ci_low/_high`, each also with the column's initials (md_block_low for
    median_difference); else the row's own `block_low/high`, `ci_low/high` or `pair_min/max` (the range over library
    pairs), read as the interval of the row's one value (a contrast row, a compare row). A block interval comes first
    because the object bootstrap behind `<column>_low/_high` treats the objects as independent. A range over fewer
    than FEWEST_UNITS library pairs (`n_pairs`) is two values, not an interval, and is left out. `named`: [(low, high,
    what)], what = 'block interval', 'interval', 'CI' or 'library pairs'. Set row_fallback=False for
    supporting columns that cannot inherit the row's main interval."""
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
    if not out and row_fallback:
        pairs = num(row.get('n_pairs'))
        for lo, hi in ROW_INTERVALS:
            if lo == 'pair_min' and pairs is not None and pairs < FEWEST_UNITS:
                continue
            a, b = num(row.get(lo)), num(row.get(hi))
            if a is not None and b is not None:
                out.append((a, b, what[lo]))
    return out if named else [(a, b) for a, b, _ in out]


WITHIN_MAP = 'within-map: chromosomes of one map paired, not biological replicates'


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


# ------------------------------------------------------------------------------------------------------- choices

def _facts_choices(jobs, param):
    """{chosen: {value: count}, of, table, jobs, notes} from the jobs' facts `choices[param]`, or from a plain
    facts[param] string (the value each job used), or None."""
    out = {'chosen': {}, 'of': '', 'total': 0, 'table': '', 'jobs': 0, 'notes': []}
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
    """The choices of the parameters left at 'auto' with a rule (`auto:`): what the recipe chose, from the jobs'
    facts."""
    choices = []
    for name, entry in (record.get('parameters') or {}).items():
        if not isinstance(entry, dict) or name in given or params.get(name) != 'auto':
            continue
        auto = entry.get('auto') or {}
        info = _facts_choices(jobs, name)
        if info is None:
            continue
        rule = f' (rule: {auto["rule"]})' if auto.get('rule') else ''
        table = f'. Every one: {info["table"]}' if info['table'] else ''
        if info['notes']:
            table += '. ' + '; '.join(info['notes'][:3]) + (f'; +{len(info["notes"]) - 3} more' if len(info['notes']) > 3 else '')
        choices.append({'param': name, 'value': 'auto', 'how': 'rule', 'default': 'auto',
                        'text': f'{name} = auto: {_chosen_text(info)}{rule}{table}', **decision_of(entry)})
    return choices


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
        if c.get('lab_default'):         # a laboratory default (hicrun.settings): said beside the parameter, with why
            from hicrun.settings import lab_text
            out.append({'param': name, 'value': c['value'], 'how': 'lab', 'default': c['default'],
                        'text': lab_text(name, c),
                        'decision': f'a laboratory default (hic settings history {record["name"]}.{name})'})
            continue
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
    or changed by the caller), a library decision with its reason, an `auto` rule's choice, a full-depth reading the
    data put in question (depth_check_choice). Defaults resolved for the call and the runtime's own settings are not."""
    return bool(choice.get('decision')) or choice.get('how') in ('rule', 'data')


def depth_check_choice(check, ratio, param, value, default, on, what='', of=''):
    """The Choices record of a reading made at full depth (`param` at `value`, its full-depth value) when the compared
    maps differ in depth by at least the ratio its definition checks from: `check: {ratio, source}`, under a measure's
    depth_sensitive or on a query's depth parameter, where the library has measured from which depth ratio the reading
    moves with depth. Settled by the data: the line prints the ratio and the call that reads at equal depth. `what`
    says which maps the ratio sets against each other when it is not the call's deepest over its shallowest; `of`
    names the measure or query whose definition page holds the check's source. None below that ratio, or without a
    check."""
    if not check or not is_number(ratio) or float(ratio) <= 1 or float(ratio) < float(check.get('ratio') or 1):
        return None
    fact = (f'maps differ in depth: {g(ratio, 2)}×' + (f' ({what})' if what else '')
            + f'; rerun with {param}={on} to read at equal depth')
    mine = value != default
    return {'param': param, 'value': value, 'how': 'changed' if mine else 'data', 'default': default, 'fact': fact,
            'text': f'{param} = {value!r} (' + (given_text(default) if mine else 'default') + '; the data decide): '
                    f'the compared maps differ {g(ratio, 2)}× in depth' + (f' ({what})' if what else '')
                    + f', at or over the {g(check.get("ratio"))}× from which this reading moves with depth '
                    f'(the evidence: hic describe {of or "<name>"} --detail); {param}={on} reads it at equal depth',
            'decision': f'read at full depth although the compared maps differ {g(ratio, 2)}× in depth, at or over the '
                        f'{g(check.get("ratio"))}× from which this reading moves with depth.'}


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


def reading_rows(record, spec, values, jobs):
    """[(key, value, row)] of one reading: from the call's values.tsv rows (the summary table) or each job's table. A
    `where` column given as a pattern ('vs *') stays in the key, so the rows say which value they matched."""
    summary = (record.get('summary') or {}).get('table')
    table, col, where = spec.get('table') or summary, spec['column'], spec.get('where') or {}
    skip = {col, *[k for k, v in where.items() if not _pattern(v)], *_why_columns(record)}

    ids = id_columns(record, table)
    if ids is not None and table == summary:
        # the summary's own columns that are not declared names are facts; the registry's fields beside them (condition,
        # unit, replicate) still name the row
        skip = skip | (set((record.get('summary') or {}).get('columns') or []) - set(ids))
    if table == summary and not where:
        return [(_row_key(r, skip), r.get(col), r) for r in values if col in r]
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
                    out.append(((('job', job.label),) + _row_key(r, skip | why | facts), r.get(col), r))
    return out


def reading_base(spec, reading):
    """The reading a beside reading is another way to read (its `of`, else the main reading), or None for a beside
    reading with no `differs_by`: it measures something else."""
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


def reading_name(reading, rows=()):
    """A reading (or an `of` naming one) as text: its column, with `rows <where>` when it has where: (a pattern given
    as the values its `rows` matched). The one name of a reading on every page."""
    if not isinstance(reading, dict):
        return str(reading)
    where = reading.get('where') or {}
    return str(reading.get('column')) + (f' rows {_where_text(where, rows)}' if where else '')


EQUAL_DEPTH_CHOICE = 'depth: full-depth maps or maps drawn to equal depth (depth_draws)'
DEPTH_NOTE = 'depth_dependent_readings'     # a measure naming this method note reads its counts at equal depth


def neutral_of(spec, change=False):
    """The value a reading's sign is read against: its `neutral` (1 for a ratio), 0 for a signed change (`change:
    true` of the readings), else None: a level read on its own scale has a sign that is no direction."""
    if num((spec or {}).get('neutral')) is not None:
        return num(spec['neutral'])
    return 0.0 if change else None


def side(value, neutral):
    """+1 above the neutral value, -1 below, None for no value or one at it exactly."""
    v = num(value)
    if v is None or neutral is None or v == neutral:
        return None
    return 1 if v > neutral else -1


def paired_rows(base_rows, rows, keys):
    """[(key, base value, value, base row, row)] of two readings on the rows both name once: paired on their keys
    without the two readings' columns and `where` columns (`keys`); keys that name more than one row pair nothing."""
    counts = [_key_counts(base_rows, keys), _key_counts(rows, keys)]
    base = {_strip(k, keys): (v, *rest[:1]) for k, v, *rest in base_rows if counts[0][_strip(k, keys)] == 1}
    return [(k, base[_strip(k, keys)][0], v, (base[_strip(k, keys)][1:] or [None])[0], (rest[:1] or [None])[0])
            for k, v, *rest in rows if counts[1][_strip(k, keys)] == 1 and _strip(k, keys) in base]


def sign_differences(base_rows, rows, keys, neutral_base, neutral):
    """(paired, [(key, base value, value)]) of two signed readings: the rows paired on their keys (paired_rows), and
    those of the other sign, each against its own neutral value. A row missing from either reading, with no value or
    at its neutral value is not counted. A fact, not a judgement: how far each value is from its neutral value is in
    its interval."""
    paired, other = 0, []
    for k, x, v, *_ in paired_rows(base_rows, rows, keys):
        a, b = side(x, neutral_base), side(v, neutral)
        if a is None or b is None:
            continue
        paired += 1
        if a != b:
            other.append((k, x, v))
    return paired, other


DIRECTION_WORDS = {1: 'higher', -1: 'lower', 0: 'unchanged'}


def direction(value, neutral=0.0):
    """+1 above the neutral value, -1 below, 0 at it exactly (no change), None where there is no value (or no neutral
    value: a level read on its own scale has no direction)."""
    v = num(value)
    return None if v is None or neutral is None else (v > neutral) - (v < neutral)


def direction_state(value, neutral=0.0):
    """(state, word) of a signed value, or of (value, (low, high)) where the row gives an interval: by the interval
    where there is one (1 'higher' above the neutral value, -1 'lower' below it, 0 'interval across <neutral>' where it
    holds it), else by the value (0 'unchanged' at the neutral value exactly); (None, 'no value') where there is none."""
    v, iv = value if isinstance(value, tuple) else (value, None)
    d = direction(v, neutral)
    if d is None:
        return None, 'no value'
    if iv:
        lo, hi = iv[:2]
        d = 1 if lo > neutral else -1 if hi < neutral else 0
        return d, DIRECTION_WORDS[d] if d else f'interval across {g(neutral)}'
    return d, DIRECTION_WORDS[d]


def with_interval(row, column, value=None):
    """(value, (low, high)) of a row's value of `column` with the first interval it gives (intervals: what the page
    prints beside it), or the bare value where it gives none: what direction_state reads."""
    got = intervals(row or {}, column)
    v = (row or {}).get(column) if value is None else value
    return (v, got[0]) if got else v


def fork_differences(a, b, neutral_a=0.0, neutral_b=0.0):
    """How two readings of one thing ({key: value, or (value, interval)} each: a contrast, a stratum, a row of a group
    table) read the keys both give a value for: ([keys whose direction state differs], (keys in the order of a, in the
    order of b) or None). The rule of a fork, the same for every reading declared one: the direction state of each
    (direction_state: by its interval where it has one, against its own neutral value) differs, so 0 or an interval
    across 0 against a change differs and two intervals across 0 do not; a key missing or without a value on either
    side is left out; the order by value is one finding for all the keys, given where some pair of them falls the
    other way round (a tie against an order is no reversal)."""
    point = lambda x: num(x[0] if isinstance(x, tuple) else x)
    both = [k for k in a if k in b and point(a[k]) is not None and point(b[k]) is not None]
    differ = [k for k in both if direction_state(a[k], neutral_a)[0] != direction_state(b[k], neutral_b)[0]] \
        if None not in (neutral_a, neutral_b) else []
    x, y = ({k: point(d[k]) for k in both} for d in (a, b))
    flips = any((x[i] - x[j]) * (y[i] - y[j]) < 0 for n, i in enumerate(both) for j in both[n + 1:])
    order = tuple(tuple(sorted(both, key=lambda k: -d[k])) for d in (x, y)) if flips else None
    return differ, order


def fork_reads(base_rows, rows, keys, neutral_base, neutral, columns, group=False):
    """What a reading declared a fork of its base reads against it on the rows both give a value for (paired_rows,
    fork_differences, each value with its row's interval): {'reads': (base, it) on the rows whose direction state
    differs ('set=a higher', 'set=a interval across 0'), 'order': (base, it): the rows by value, where their order
    differs, 'agree': the state of the shared rows that agree ('set=a higher, set=b lower'): with no 'reads', every
    shared row}, each None where it does not apply; None where no row is shared."""
    got = paired_rows(base_rows, rows, keys)
    a = {_strip(k, keys): with_interval(xr, columns[0], x) for k, x, _, xr, _ in got}
    b = {_strip(k, keys): with_interval(vr, columns[1], v) for k, _, v, _, vr in got}
    differ, order = fork_differences(a, b, neutral_base, neutral)
    shared = [k for k in a if direction_state(a[k], neutral_base)[0] is not None
              and direction_state(b[k], neutral)[0] is not None]
    if not shared and not order:
        return None
    label = _labels(list(a), group=group) if len(a) > 1 else {k: '' for k in a}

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
                states.setdefault(_strip(k, keys), {})[v] = st[1]
    states = {k: d for k, d in states.items() if len(d) > 1}
    if not states:
        return ''
    vals = ', '.join(v for v in groups if any(v in d for d in states.values()))
    label = _labels(list(states), group=group) if len(states) > 1 else {k: '' for k in states}
    if all(len(set(d.values())) == 1 for d in states.values()):
        return f'same direction at every {by} ({vals}): ' + ', '.join(
            f'{label[k]} {next(iter(d.values()))}'.strip() for k, d in states.items())

    def row(k, d):
        words = list(dict.fromkeys(d.values()))
        if len(words) == 1:
            return f'{label[k]} {words[0]} at every {by}'.strip()
        return (f'{label[k]} ' + ', '.join(f'{w} at ' + ', '.join(v for v in d if d[v] == w) for w in words)).strip()
    return f'direction differs by {by} ({vals}): ' + '; '.join(row(k, d) for k, d in states.items())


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


def _depth_reading_rows(record, reading, values, equal, draws):
    """Read a projected summary mean when present, otherwise use the equal-depth branch itself."""
    summary = (record.get('summary') or {}).get('table')
    column = reading['column']
    projected = f'{column}_equal_depth'
    if draws > 1 and reading.get('table') in (None, summary) and any(projected in r for r in values):
        rows = [r for r in values if projected in r and _matches(r, reading.get('where') or {})]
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
    role 'across' (_across)."""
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
    at_equal = equal is not None and DEPTH_NOTE in (record.get('methods') or [])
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
        item = _across(record, spec, a, *(equal if at_equal else (values, jobs)), params, group, change)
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
    item = {'role': role, 'column': r['column'], 'table': r.get('table'), 'file': _file_of(record, r.get('table')),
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
    picked = [x for x in base_full if _matches(x[2], narrower)] if narrower else []
    if picked:
        base_full, keys = picked, keys - set(narrower)
    item['fork'] = r.get('fork', '')
    if nb is None or nr is None:
        return          # a level read on its own scale: no direction, and its rows (maps) no order of changes; compare reads its change
    if r.get('fork'):
        item['fork_reads'] = fork_reads(base_full, full, keys, nb, nr, (base['column'], r['column']), item['group'])
    item['paired'], item['opposite'] = sign_differences(base_full, full, keys, nb, nr)


ACROSS_COMPARED = 12       # values of an across reading compare runs the design on; beyond it, none (said so)
ACROSS_LISTED = 8          # rows of an across reading on the page; beyond it, the two ends and the main one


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
        v = x[2].get(by)
        if v not in (None, '') and str(v).lower() != 'nan':
            groups.setdefault(str(v), []).append(x)
    if groups and all(num(v) is not None for v in groups):
        return dict(sorted(groups.items(), key=lambda kv: num(kv[0])))
    return groups


def _across(record, spec, a, values, jobs, params, group, change):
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
    file = _file_of(record, a['table'])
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
    label = dict(zip(every, _row_labels(every)))
    names = [label.get(k) or _row_labels([k])[0] for k, *_ in other]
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
    labels = _row_labels(keys, group=item.get('group'))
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


def _clustered(names, value):
    """`names` in the leaf order of an average-linkage clustering on 1 - value(a, b), as scipy's linkage(method=
    'average') and leaves_list give it (the order the library's heatmap draws): each join puts the cluster of the lower
    id first, a map's id its place in `names`, a joined cluster's the next free one. A pair with no value counts as the
    farthest pair."""
    known = [v for i, a in enumerate(names) for b in names[i + 1:] if (v := value(a, b)) is not None]
    far = 1 - min(known, default=0)
    members = {i: [n] for i, n in enumerate(names)}
    ids = {i: i for i in members}          # scipy's cluster id of each slot
    formed = len(names)
    dist = {}
    for i, a in enumerate(names):
        for j in range(i + 1, len(names)):
            v = value(a, names[j])
            dist[i, j] = far if v is None else 1 - v
    while len(members) > 1:
        (i, j) = min(dist, key=lambda ij: (dist[ij], ij))
        ni, nj = len(members[i]), len(members[j])
        for k in members:
            if k not in (i, j):     # average linkage: the size-weighted mean of the two distances
                dist[min(i, k), max(i, k)] = (ni * dist[min(i, k), max(i, k)] + nj * dist[min(j, k), max(j, k)]) / (ni + nj)
        first, second = (i, j) if ids[i] < ids[j] else (j, i)
        members[i] = members[first] + members[second]
        members.pop(j)
        ids[i], formed = formed, formed + 1
        dist = {ij: v for ij, v in dist.items() if j not in ij}
    return next(iter(members.values()))


def pair_matrix(item):
    """A reading whose rows are pairs of maps (sample_a, sample_b; one row a pair): (maps in clustered order,
    value(a, b)), else None. The order is _clustered's."""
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
    return _clustered(names, value), value


def pair_matrix_rows(item):
    """(headings, [(map, {heading: cell})]) of a pair reading up to PAIR_MATRIX_MAPS maps, map by map in clustered
    order (the diagonal '—'); None otherwise."""
    found = pair_matrix(item)
    if found is None or len(found[0]) > PAIR_MATRIX_MAPS:
        return None
    order, value = found
    return order, [(a, {b: '—' if a == b else g(value(a, b)) if value(a, b) is not None else 'no value'
                        for b in order}) for a in order]


def pair_order_text(item):
    """'<n> maps, clustered order: a, b, ...; least like the others (mean with them): x 0.81, ...' of a pair reading of
    more than PAIR_MATRIX_MAPS maps; None otherwise."""
    found = pair_matrix(item)
    if found is None or len(found[0]) <= PAIR_MATRIX_MAPS:
        return None
    order, value = found
    means = {}
    for a in order:
        got = [v for b in order if b != a and (v := value(a, b)) is not None]
        if got:
            means[a] = sum(got) / len(got)
    low = sorted(means, key=means.get)[:PAIR_LOWEST_MAPS]
    return (f'{len(order)} maps, clustered order (average linkage on 1 - value): {", ".join(order)}; least like '
            'the others (mean with them): ' + ', '.join(f'{a} {g(means[a])}' for a in low))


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
        labels = _row_labels((k for k, _ in item['rows']), group=item.get('group'))
        basis = list(item.get('basis') or []) + [''] * len(vals)
        against = list(item.get('against') or []) + [''] * len(vals)
        value = ', '.join(_entry(name, v, t, a) for name, (_, v), t, a in zip(labels, item['rows'], basis, against))
    else:
        value = f'{span(vals)} over {len(vals)} rows'
    fact = opposite_text(item['base'], item['paired'], item['opposite'], 'sign_differs.tsv' if item['paired'] > 1
                         else '', keys=[k for k, _ in item['rows']]) if item.get('base') else ''
    return value, '; '.join(x for x in (third, fact) if x)


def _key_counts(full, keys):
    counts = {}
    for k, *_ in full:
        counts[_strip(k, keys)] = counts.get(_strip(k, keys), 0) + 1
    return counts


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
            names = _row_labels([k for k, _ in mine])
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


# ------------------------------------------------------------------------------------------------------ problems


def _count_text(p):
    return f', {p["n"]} of {p["of"]} {p["unit"]}'.rstrip() if p.get('n') is not None and p.get('of') else ''


RUNLOG_PROBLEMS = 240          # characters of the problems on a run log line before +N more


def runlog_problems(problems, width=RUNLOG_PROBLEMS):
    """The problems on the call's run log line, in the order RESULT.md lists them (a line cut at `width` keeps
    the problem RESULT.md puts first): kind and object of each (with its count); one carried from an input marked with
    the call it comes from (its run log line) or the input's name; cut at `width` with +N more."""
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


# ------------------------------------------------------------------------------------------- the run's problems

PAGE_SECTIONS = ('To handle', 'Holds for the maps, whatever reads them', 'Decisions your claims rest on')
PAGE_SAID = {
    'To handle': 'Each says what in this run\'s data changes how a reading is read, for which objects, with the numbers, '
                 'and what can be done.',
    'Holds for the maps, whatever reads them': 'Facts of the maps (resolution, balancing, maps left out), the same '
                                               'for every measure that reads them.',
    'Decisions your claims rest on': 'The parameters marked as decisions that the calls used (at their default or '
                                     'as you set them) and the rules the library applied, with the calls; hic '
                                     'describe <name> --detail gives each in full.'}


def page_key(p):
    """Two problems of the run are one when they agree on kind, object and measure."""
    return (p['kind'], p['object'], p.get('measure') or '')


def page_section(hits):
    """The section of one problem of the run: a fact of the maps (GENERIC kinds), else one to handle."""
    return PAGE_SECTIONS[1] if hits[0]['p']['kind'] in GENERIC else PAGE_SECTIONS[0]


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
    head = f'{p["kind"].capitalize()} ({p["object"]}{measure}{_page_count(hits)}; {calls}).'
    variants = {}
    for h in own:
        variants.setdefault(_said(h['p']), []).append(h)
    lead = f'{number}. ' if number is not None else '- '
    if len(variants) == 1:
        (said, hs), = variants.items()
        return [f'{lead}{head} {said}', f'   Full text: call {hs[0]["call"]}, {hs[0]["result"]}.']
    # what it means and what can be done, when every call says the same, is printed once after the calls' own lines
    tails = {_said({'means': h['p'].get('means'), 'action': h['p'].get('action')}) for h in own}
    tail = next(iter(tails)) if len(tails) == 1 and all(h['p'].get('text') for h in own) else ''
    out = [f'{lead}{head} The calls say it with their own rows and numbers'
           + ('; what it means and what can be done is the same for each, after them:' if tail else ':')]
    for said, hs in variants.items():
        own_text = hs[0]['p']['text'].strip() if tail else said
        out.append(f'   - {_calls_text(h["call"] for h in hs)}: {own_text} (full text: {hs[0]["result"]})')
    if tail:
        out.append(f'   For each: {tail}')
    return out


def _decision_lines(calls):
    """One line per decision the calls used: the measure or query, the choice as the call wrote it, its calls, and the
    first sentence of the decision."""
    groups = {}
    for c in calls:
        for d in c.get('decisions') or []:
            key = (d.get('of'), d.get('param'), repr(d.get('value')), d.get('how'),
                   d.get('text') if d.get('how') == 'rule' else '')
            groups.setdefault(key, {'d': d, 'calls': []})['calls'].append(c['call'])
    out = []
    for g in groups.values():
        d = g['d']
        out.append(f'- {d.get("of")}: {d.get("text")}; {_calls_text(g["calls"])}.'
                   + (f' Decision: {d["decision"]}' if d.get('decision') else ''))
    return out


def _strata_section(calls):
    """Count contrasts by the size of their changes, independently of the problems they raised."""
    lines = []
    all_strata = some = none = older = 0
    for c in calls:
        for row in c.get('strata', []):
            if isinstance(row, str):  # earlier run records kept only the sentence
                older += 1
                text = row
            else:
                text = row['text']
                if row['larger'] == row['of']:
                    all_strata += 1
                elif row['larger']:
                    some += 1
                else:
                    none += 1
            label = f' ({c["label"]})' if c.get('label') else ''
            lines.append(f'- Call {c["call"]} {c["name"]}{label}: {text}')
    if not lines:
        return []
    counts = (f'Changes larger than the reference spread in all strata: {all_strata}, '
              f'in some: {some}, in none: {none}.')
    if older:
        counts += f' Earlier contrasts without recorded counts: {older}.'
    return ['', f'## Changes within strata and differences at the reference ({len(lines)})', counts, '', *lines]


def problems_page(calls):
    """PROBLEMS.md of a run from the calls .problems.json holds (hicrun.runlog): every problem the calls raised once,
    keyed by page_key, in three sections (PAGE_SECTIONS): to handle; facts of the maps; the decisions the calls used;
    then the open forks of calls given as records (hicrun.page). Within a section in kind order (KINDS), then by count;
    nothing is cut. Each problem names the calls that raised it (run log numbers; a carried copy is named as carried)
    and the result file that holds it in full."""
    groups = {}
    for c in calls:
        for p in c.get('problems') or []:
            groups.setdefault(page_key(p), []).append({'call': c['call'], 'result': c['result'], 'p': p})
    order = {k: i for i, k in enumerate(KINDS)}

    def rank(hits):
        p = hits[0]['p']
        most = max(h['p'].get('n') or 0 for h in hits)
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
    for s in PAGE_SECTIONS[:2]:
        out += [f'## {s} ({len(sections[s])})', PAGE_SAID[s]]
        for i, hits in enumerate(sections[s], 1):
            out += _page_entry(hits, i if s == PAGE_SECTIONS[0] else None)
        if not sections[s]:
            out.append('(none)')
        out.append('')
    s = PAGE_SECTIONS[2]
    out += [f'## {s} ({len(decisions)})', PAGE_SAID[s], *(decisions or ['(none)'])]
    out += _strata_section(calls)
    if any(c.get('forks') for c in calls):      # the open forks of calls given as records (hicrun.page)
        from hicrun import page
        out += ['', *page.forks_section(calls)]
    return '\n'.join(out).rstrip() + '\n'


# ---------------------------------------------------------------------------------------------------- compare

def primary_rows(rows):
    """The primary row for each row key and contrast, or the first row where no row is primary."""
    out = {}
    for r in rows:
        c = (r.get('row_key'), r.get('contrast', ''))
        is_primary = str(r.get('primary', '')).lower() == 'true'
        if c not in out or (is_primary and str(out[c].get('primary', '')).lower() != 'true'):
            out[c] = r
    return list(out.values())


P_COLUMNS = ('p', 'p_less', 'p_greater', 'q_bh', 'p_parametric')     # read only from a primary row


def compared_row(comparison, condition):
    """The row a query reads for one condition of a comparison (a CompareResult; None or a message when it was not
    made): its primary row; with none (no test estimates the effect: one unit a side, or strata that separate the
    conditions) its first row for the effect, its p values left out, so a p and what is read from it (tested, a
    direction) come from a primary row only. {} when the condition was not compared."""
    if comparison is None or isinstance(comparison, str) or getattr(comparison, 'by_key', None):
        return {}
    rows = [r for r in comparison.rows if r.get('contrast', '').startswith(condition + ' vs')]
    primary = [r for r in rows if str(r.get('primary', '')).lower() == 'true']
    if primary:
        return primary[0]
    return {k: v for k, v in rows[0].items() if k not in P_COLUMNS} if rows else {}


def result_rows(rows):
    """The row the Result line reads for each contrast: its primary row; where no row is primary and the first row has
    no effect (the all-strata rank-sum with n <= 2 a side, 5 vs 0 over two batches), its within-stratum row
    when there is one (each stratum's effect and how many share the sign). The test, beside and across rows of a
    comparison's page all read it."""
    key = lambda r: (r.get('row_key'), r.get('contrast', ''))
    within = {key(r): r for r in rows if r.get('design') == 'within_stratum' and num(r.get('effect')) is not None}
    return [within.get(key(r), r) if str(r.get('primary', '')).lower() != 'true'
            and num(r.get('effect')) is None else r for r in primary_rows(rows)]


def stratum_effects(comparison, condition):
    """Components of the reported estimate. A paired mean has its own components. The rank-sum
    rows carry Hodges-Lehmann shifts with their own intervals. Return {} with fewer than two strata."""
    if comparison is None or isinstance(comparison, str):
        return {}
    main = compared_row(comparison, condition)
    if main.get('stratum_effects'):
        effects = json.loads(main['stratum_effects'])
        return dict(sorted(effects.items())) if len(effects) >= 2 else {}
    out = {}
    for r in comparison.rows:
        if (r.get('contrast', '').startswith(condition + ' vs') and r.get('design') in ('stratum', 'stratum_effect')
                and str(r.get('scope', '')).startswith('stratum ') and num(r.get('effect')) is not None):
            out.setdefault(r['scope'][len('stratum '):], num(r['effect']))
    return out if len(out) >= 2 else {}


def stratum_effects_text(effects, mean, field, digits=3):
    """'by batch RS1 -0.234, RS2 +0.736; same sign in 1 of 2': each stratum's effect and how many share the sign of
    the pooled effect `mean`; '' without effects."""
    if not effects:
        return ''
    same = sum(1 for v in effects.values() if mean and v and (v > 0) == (mean > 0))
    return (f'by {field or "stratum"} ' + ', '.join(f'{s} {v:+.{digits}g}' for s, v in effects.items())
            + (f'; same sign in {same} of {len(effects)}' if mean else ''))


def order_texts(order, digits=3):
    """(trend, steps, largest) of a comparison's ordered conditions (CompareResult.order): the trend test over the
    registry order with its p and floors, each step's effect (over all units, then inside each stratum; the strata
    missing one of its two levels named), and which step is the largest (in how many strata; equal ones tied);
    ('', '', '') without an order."""
    if not order:
        return '', '', ''
    t = order.get('trend') or {}
    f = lambda x: f'{x:+.{digits}g}' if num(x) is not None else 'none'
    if num(t.get('p')) is not None:
        trend = (f'tau {f(t.get("effect"))}, two-sided p {g(t["p"])} (minimum {g(t.get("p_floor"))}), one-sided rise p '
                 f'{g(t.get("p_greater"))} / fall p {g(t.get("p_less"))} (minimum {g(t.get("p_floor_one_sided"))}); '
                 f'{t.get("test")}')
    else:
        trend = f'{t.get("test") or "no test"}' + (f' ({t["note"]})' if t.get('note') else '')
    steps = order.get('steps') or []
    field = order.get('strata_field')
    text = ', '.join(f'{x["step"]} {f(x.get("effect"))}' + (f' (no {field} {", ".join(x["strata_missing"])} with both)'
                                                          if x.get('strata_missing') else '') for x in steps)
    strata = list(dict.fromkeys(s for x in steps for s in (x.get('by_stratum') or {})))
    if strata:
        text += f'; by {field}: ' + '; '.join(
            f'{s} ' + ', '.join(f((x.get('by_stratum') or {}).get(s)) for x in steps) for s in strata)
    big = order.get('largest') or {}
    largest = ''
    if big.get('step'):
        largest = (f'largest steps {big["step"]} (tied)' if big.get('tied') else f'largest step {big["step"]}') + (
            f' in {big["strata"]} of {big["of"]} ({field})' if big.get('of') and big.get('strata') else '')
    return trend, text, largest


def _permutation_mode(r):
    """How the null distribution was computed, including rows written with only the method name."""
    exact = str(r.get('exact', '')).lower()
    method = r.get('method') or ''
    if exact in ('true', 'false'):
        return 'exact' if exact == 'true' else 'Monte Carlo'
    if method.endswith('_mc'):
        return 'Monte Carlo'
    if method.endswith('_exact') or method.endswith('(exact)'):
        return 'exact'
    return ''


def compare_p_text(r):
    """Directional tails and the two-sided test, with their reported floors and a parametric note when supplied."""
    parts = []
    if num(r.get('p')) is not None:
        mode = _permutation_mode(r)
        floor_label = {'exact': 'minimum p', 'Monte Carlo': 'sampling floor'}.get(mode, 'p floor')
        two = f'two-sided p {g(r["p"])}'
        if num(r.get('p_floor')) is not None:
            two += f' ({floor_label} {g(r["p_floor"])})'
        if mode:
            parts.append(f'{mode} permutation')
        parts.append(two)
        tails = [f'{direction} {g(r[key])}' for key, direction in
                 (('p_less', 'condition < reference'), ('p_greater', 'condition > reference'))
                 if num(r.get(key)) is not None]
        if tails:
            one = 'one-sided p ' + ', '.join(tails)
            if num(r.get('p_floor_one_sided')) is not None:
                one += f' ({floor_label} {g(r["p_floor_one_sided"])})'
            parts.append(one)
        if num(r.get('q_bh')) is not None:
            parts.append(f'q {g(r["q_bh"])}')
    else:
        parts.append('no p' + (f' ({r["note"]})' if r.get('note') else ''))
    if num(r.get('p_parametric')) is not None:
        test = r.get('parametric_test')
        parts.append(f'(parametric p {g(r["p_parametric"])}' + (f', {test})' if test else ')'))
    return ', '.join(parts)


def compare_effect_text(r):
    effect = f'effect {g(r.get("effect", ""))}'
    interval = interval_text(r, 'effect')
    return f'{effect} ({interval})' if interval else effect


def test_row_text(r):
    """One comparison row with the test, unit counts, effect and p-values."""
    test = r.get('test') or 'no test'
    if _permutation_mode(r) and test.startswith('exact '):
        test = test[len('exact '):]
    head = f'{r.get("contrast", "")}: {test}'
    n = f'n {r.get("n_reference", "")}/{r.get("n_condition", "")}' + (f' {r["p_counts"]}' if r.get('p_counts') else '')
    parts = [n, compare_effect_text(r), compare_p_text(r)]
    if r.get('paired_in_unpaired') and str(r.get('method', '')).startswith(('rank_sum_samples', 'van_elteren')):
        parts[1] += (' (weighted Hodges-Lehmann shifts)' if r.get('design') == 'strata' else ' (Hodges-Lehmann shift)')
    if r.get('stratum_weights') and r.get('stratum_effects'):
        effects = json.loads(r['stratum_effects'])
        weights = json.loads(r['stratum_weights'])
        scale = 'log2 ' if r.get('effect_kind') == 'log2_ratio' else ''
        parts.append(f'mean {scale}differences by stratum (weight in parentheses) ' + ', '.join(
            f'{s} {g(v)} ({g(weights[s])})' for s, v in sorted(effects.items())))
    if r.get('design') == 'within_stratum' and r.get('stratum_effects'):
        try:
            each = ', '.join(f'{k} {g(v)}' for k, v in json.loads(r['stratum_effects']).items())
        except (TypeError, ValueError, AttributeError):
            each = r['stratum_effects']
        parts.append(f'per stratum {each}; {r.get("n_same_sign", "")} of {r.get("n_strata", "")} share the sign of the mean')
    return f'{head}; ' + ', '.join(parts)


def _range_values(r):
    """(reference unit values, condition unit values) of a comparison row that holds them, else None."""
    if not r.get('values'):
        return None
    try:
        vals = json.loads(r['values'])
        ref = [float(x) for x in vals['reference']]
        cond = [float(x) for x in vals['condition']]
    except (TypeError, ValueError, KeyError):
        return None
    return (ref, cond) if ref and cond else None


def reference_positions(r):
    """[(value, 'above it' | 'below it' | 'inside it' | 'equal to it')] of each condition unit against the range of
    the row's reference units, or [] when the row does not hold their values."""
    got = _range_values(r)
    if got is None:
        return []
    ref, cond = got
    lo, hi = min(ref), max(ref)

    def where(v):
        if v > hi:
            return 'above it'
        if v < lo:
            return 'below it'
        return 'equal to it' if lo == hi else 'inside it'
    return [(v, where(v)) for v in cond]


def reference_range_text(r, reference, beside=()):
    """Where each condition unit's value lies against the range of reference units, when the row holds their values.
    `beside`: the rows that read the same contrast over other reference units (every batch, or every pair); where the
    units lie elsewhere against one of their ranges, both positions are one sentence that leads the cell ('KO 2.7, 2.8
    above the reference WT range of stratum B2 (2 to 2.5) and inside that of all units, batch not controlled (2 to 3;
    the row below)'; units placed apart name each value with its place: 'KO 2.7 inside, 1.8 below ...'), so the
    position on the primary row is not read alone."""
    got = _range_values(r)
    if got is None:
        return ''
    ref, cond = got
    lo, hi = min(ref), max(ref)
    name = str(r.get('contrast', '')).split(' vs ')[0] or 'condition'
    span = (f'{g(lo)} (one unit: no range)' if lo == hi else f'{", ".join(g(x) for x in sorted(ref))} (range {g(lo)} to {g(hi)})')
    mine = reference_positions(r)
    differ = [o for o in beside if (theirs := reference_positions(o)) and [w for _, w in theirs] != [w for _, w in mine]]
    if differ:
        def where(pos):
            words = [w.replace(' it', '') for _, w in pos]
            return words[0] if len(set(words)) == 1 else ', '.join(f'{g(v)} {w}' for (v, _), w in zip(pos, words))
        lead = (', '.join(g(v) for v in cond) + ' ') if len({w for _, w in mine}) == 1 else ''
        parts = [f'{where(mine)} the reference {reference} range of {r.get("scope") or "this row"} ({g(lo)} to {g(hi)})']
        for o in differ:
            o_ref = _range_values(o)[0]
            parts.append(f'{where(reference_positions(o))} that of {o.get("scope") or o.get("differs_by")} '
                         f'({g(min(o_ref))} to {g(max(o_ref))}; the row below)')
        return (f'{name} {lead}' + ' and '.join(parts)
                + f'; values: reference {reference} {span}')
    return (f'values: reference {reference} {span}; {name} '
            + ', '.join(f'{g(v)} {w}' for v, w in mine))


def design_line(design):
    units = '; '.join(f'{c} {len(u)}' for c, u in design['units'].items())
    pairs = len(design.get('pairs') or [])
    return (f'Design: units per condition {units}; strata {design.get("strata_field") or "none"}; registered pairs '
            f'{pairs}' + (f'; within {design["within"]}' if design.get('within') else '')
            + (f'; compared on {design["level"]}' if design.get('level') else '')
            + ''.join(f'; {c}: {batch_text(b, design["reference"])}' for c, b in (design.get('batches') or {}).items())
            + '.')


def batch_text(b, reference):
    """The batch facts of one contrast compare.py wrote (facts batches): where each side lies when the strata do not
    hold both alike, the units across strata left out of the stratified test, the units with no stratum, the pairs
    across strata, and what the primary test reads."""
    f, parts, unknown = b['field'], [], b.get('unregistered') or {}

    def lies(side, name):
        known = ', '.join(b[side]) or 'none'
        return (f'{name} in {f} {known}' + (' only' if len(b[side]) == 1 and side not in unknown else '')
                + (' where registered' if side in unknown else ''))
    if b.get('rule') or unknown:
        parts.append(f'{lies("condition", b["compared"])}, {lies("reference", reference)}')
    if b.get('across'):
        parts.append(f'{", ".join(b["across"])} with libraries in more than one {f}, left out of the {f} test')
    for side, names in (b.get('unregistered') or {}).items():
        parts.append(f'no {f} for {len(names)} {side} unit(s) ({", ".join(names)})')
    if b.get('pairs_across'):
        parts.append(f'{b["pairs_across"]} registered pair(s) with their libraries in different {f} values, beside the test')
    tested = b['tested']
    return ', '.join(parts) + (' (no row is primary)' if tested == 'no primary test' else
                               f' (the primary test reads {tested})')
