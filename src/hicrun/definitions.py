"""Measure definitions shared by the catalog, the input binder and the reading code.

This module interprets asset fields without loading a catalog, running a job or rendering a result.
"""
import json
import re


class AssetError(ValueError):
    """A definition field the runtime cannot read: the message names the file and the field."""


class MeasureError(ValueError):
    """A call the runtime refuses (an unknown parameter, a value outside its choices, an input it cannot bind): the
    message says what to pass."""


DECLARED_KINDS = ('validity', 'left out', 'design')
WHEN = re.compile(r'^\s*([A-Za-z_]\w*)\s*(>=|<=|==|!=|>|<)\s*(-?\d+(?:\.\d+)?(?:[eE][-+]?\d+)?)\s*$')
WHEN_WORD = re.compile(r'^\s*([A-Za-z_]\w*)\s*(==|!=)\s*([A-Za-z_][\w.+-]*)\s*$')   # a parameter against a value
UNITS_PER_CONDITION = 'units_per_condition'   # reserved in `when`: the units of the row's condition in this call


class InputRules:
    """Read the conventions in inputs: once for all jobs of a call.

    A named set of files is passed intact to each sample. A file bound by content is copied under
    its digest so its job can be reused across different source folders.
    """
    def __init__(self, record):
        inputs = record.get('inputs') or {}
        text = {key: str(value).lower() for key, value in inputs.items()}
        self.optional = {k for k, v in text.items() if 'optional' in v}
        self.named = {k for k, v in text.items() if v.startswith('named files')}
        self.by_content = {k for k, v in text.items() if 'by content' in v}
        self.dicts = self.named | {k for k, v in text.items() if '{' in v}
        self.lists = {k for k, v in inputs.items() if 'a list' in str(v)}


ENTRY_FORMS = 'each entry a path, a group result, or a one-sample result'


def input_form(record, key):
    """The Python forms input `key` of a measure takes, as _measure binds them (_bind, _bind_named, _one_table and the
    group branch): the definition page prints it under the input and an argument error names it."""
    rules = InputRules(record)
    per_sample = record.get('per', 'sample') == 'sample'
    if key in ('map', 'maps'):
        return 'no keyword: hicrun binds the maps of samples= (each sample\'s registered map at resolution=)'
    if key == 'hic' and per_sample:
        return 'no keyword: hicrun binds each sample\'s .hic from the registry'
    if key in rules.named:
        form = '{name: table} (' + ENTRY_FORMS + ('), the same dict for every sample\'s job' if per_sample else ')')
    elif per_sample:
        form = ('a path (one file for every sample), {sample: path} (each sample\'s own file), or a result (a '
                'per-sample result: each sample\'s own table; a group result: its one table)')
    else:
        form = ('a path, or a result (a per-sample result: every sample\'s table; a group result: its one table)'
                + (', or a list of paths' if key in rules.lists else '')
                + (f', or {{name: table}} ({ENTRY_FORMS})' if key in rules.dicts else ''))
    table = (record.get('input_tables') or {}).get(key)
    if isinstance(table, str):
        form += f'; a result is read through its {table} table'
    if key in (record.get('registered_inputs') or {}):
        form += '; a registered name for this assembly (the sole match is bound automatically)'
    if key in rules.by_content:
        form += '; a path is bound by its content (a copy named by what it holds)'
    made = (record.get('made_by') or {}).get(key)
    if made:
        form += f'; left out, made by {made["measure"]} with this call\'s parameters'
    return form


def num(x):
    try:
        v = float(x)
    except (TypeError, ValueError):
        return None
    return None if v != v else v


def _pattern(v):
    return any('*' in str(x) for x in (v if isinstance(v, list) else [v]))


def _where_text(where, rows=()):
    """`column=value` of a reading's `where`; a pattern ('vs *') is given as the values its rows matched."""
    parts = []
    for k, v in where.items():
        if _pattern(v):
            seen = list(dict.fromkeys(dict(key).get(k) for key, *_ in rows if dict(key).get(k) is not None))
            v = ', '.join(seen) if seen else v
        parts.append(f'{k}={v}')
    return ', '.join(parts)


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


def neutral_of(spec, change=False):
    """The value a reading's sign is read against: its `neutral` (1 for a ratio), 0 for a signed change (`change:
    true` of the readings), else None: a level read on its own scale has a sign that is no direction."""
    if num((spec or {}).get('neutral')) is not None:
        return num(spec['neutral'])
    return 0.0 if change else None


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

    if record.get('primary_depth', 'full_depth') not in ('equal_depth', 'full_depth'):
        bad('primary_depth', 'equal_depth or full_depth when both readings are available')
    if not isinstance(record.get('pair_matrix', False), bool):
        bad('pair_matrix', 'a boolean for a symmetric similarity score')
    if record.get('pair_matrix') and (record.get('per') != 'group' or not isinstance(record.get('readings'), dict)
                                      or not record['readings'].get('main')):
        bad('pair_matrix', 'a group measure with a main reading')
    if 'comparison_check' in record:
        name = record['comparison_check']
        if not isinstance(name, str) or not name.isidentifier():
            bad('comparison_check', 'the name of a comparison rule')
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
        if not isinstance(entry.get('render_only', False), bool):
            bad(f'parameters.{name}.render_only', 'a boolean for a setting used only when drawing')
        if 'decision' in entry and not isinstance(entry['decision'], str):
            bad(f'parameters.{name}.decision', 'one sentence: why this value, what the other one changes, when to change it')
        if 'layers' in entry:
            bounds = entry['layers']
            if (not isinstance(bounds, dict) or set(bounds) - {'select'} != {'min', 'max'}
                    or not isinstance(bounds.get('select', ''), str)
                    or ('select' in bounds and not bounds['select'].isidentifier())
                    or not all(isinstance(bounds[k], int) and not isinstance(bounds[k], bool) and bounds[k] > 0
                               for k in ('min', 'max'))
                    or bounds['min'] > bounds['max']):
                bad(f'parameters.{name}.layers', 'positive min and max in bp (min <= max) and an optional select rule')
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
