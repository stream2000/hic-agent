"""Select the rows and units for each comparison and run the registered comparison recipe."""
import csv
import hashlib
import json
import math
from pathlib import Path

from hicrun import catalog, compare_page, config, design as study_design, ledger, maps, problems as gates, readings
from hicrun import result_values as rv, run, runlog
from hicrun.artifacts import atomic_text
from hicrun.asset_rules import rule
from hicrun.call_result import CompareResult, MeasureResult, REGISTRY_FIELDS, example_call, summary_rows
from hicrun.data import dataset as load_dataset
from hicrun.definitions import MeasureError, _pattern, num, reading_base, reading_name
from hicrun.maps import DEPTH_COLUMNS, EQUAL
from hicrun.reading_rows import file_of, id_columns, matches, reading_rows


def _pair_columns(pair_by):
    """The key columns of pair_by: ('chrom',) or ('chrom1', 'chrom2') for a table with one row per chromosome pair."""
    cols = tuple(pair_by) if isinstance(pair_by, (list, tuple)) else (pair_by,)
    if not 1 <= len(cols) <= 2 or not all(isinstance(c, str) and c for c in cols):
        raise MeasureError(f'compare: pair_by={pair_by!r}: one column (chrom) or two (chrom1, chrom2)')
    return cols


def _pair_name(pair_by):
    return '_'.join(_pair_columns(pair_by))


def _values_from(values, column, pair_by=None, weight=None, where=None, reference=None):
    """({sample: value}, column) of the compared table; with `pair_by` (a column such as chrom, or two such as chrom1,
    chrom2), ({sample: None}, column, its rows as [{sample, key, value, weight}]): compare.py makes each sample's value
    the mean of its rows (weighted by the column `weight`, else equal) and pairs the change by key. A chromosome is
    keyed by one spelling for every sample."""
    if weight is not None and pair_by is None:
        raise MeasureError('compare: weight= weighs the rows of a table read with pair_by=; give pair_by too')
    if pair_by is not None:
        cols = _pair_columns(pair_by)
        if isinstance(values, (MeasureResult, dict)):
            raise MeasureError(f'compare: pair_by={pair_by!r} reads a table with one row per sample and '
                               f'{" and ".join(cols)} (a TSV path, your own table or a per-chromosome table of a '
                               'measure), not a MeasureResult or a dict')
        with open(values) as handle:
            rows = list(csv.DictReader(handle, delimiter='\t'))
        if not rows:
            raise MeasureError('compare: no values (an empty table)')
        rows = _compare_filter(rows, where)
        need = ['sample', *cols, *([weight] if weight else [])]
        if any(c not in rows[0] for c in need):
            raise MeasureError(f'compare: pair_by={pair_by!r}' + (f', weight={weight!r}' if weight else '')
                               + f' needs the columns {", ".join(need)}; the table has {list(rows[0])}')
        if column is None:
            skip = {'sample', *cols, weight, 'condition', 'unit', 'replicate', 'cohort', 'batch', 'series'}
            numeric = [k for k in rows[0] if k not in skip and rv.is_number(rows[0][k])]
            if len(numeric) != 1:
                raise MeasureError(f'compare: name the value column (value=...); numeric columns: {numeric}')
            column = numeric[0]
        if column not in rows[0]:
            raise MeasureError(f'compare: no value column {column!r}; the table has {list(rows[0])}')
        keyed, pairs = {}, []
        chrom_columns = {'chrom', 'chrom1', 'chrom2'}.intersection(cols)
        aliases = {r[c] for r in rows for c in chrom_columns}
        # Prefer a prefixed spelling when both spellings are present. Use the table's spelling otherwise.
        spellings = {}
        for name in sorted(aliases, key=lambda name: (not name.lower().startswith('chr'), name)):
            spellings.setdefault(maps.bare_chrom(name), name)
        seen_chroms = {}
        for r in rows:
            key_parts = []
            for c in cols:
                name = r[c]
                if c not in chrom_columns:
                    key_parts.append(name)
                    continue
                bare = maps.bare_chrom(name)
                previous = seen_chroms.setdefault((r['sample'], bare), name)
                if name != previous:
                    raise MeasureError(f'compare: sample {r["sample"]} uses both chromosome names {previous!r} and '
                                       f'{name!r}; give one spelling per chromosome within each sample')
                key_parts.append(spellings[bare])
            key = key_parts[0] if len(cols) == 1 else tuple(key_parts)
            v = float(r[column]) if rv.is_number(r[column]) else float('nan')
            if key in keyed.setdefault(r['sample'], {}):
                _compare_where_error(values, column, rows, where, f'two rows of sample {r["sample"]} at '
                                     f'{" ".join(cols)} {key}', identity=('sample', *cols), args={'pair_by': pair_by, 'weight': weight, 'reference': reference})
            keyed[r['sample']][key] = v
            w = float(r[weight]) if weight and rv.is_number(r[weight]) else (float('nan') if weight else 1.0)
            pairs.append({'sample': r['sample'], 'key': list(key_parts), 'value': v, 'weight': w})
        if all(p['value'] != p['value'] for p in pairs):
            raise _all_empty(column)
        return dict.fromkeys(keyed), column, pairs
    if isinstance(values, MeasureResult):
        rows = values.values()
        if column is not None and not any(column in r for r in rows):
            # The per-sample column can be in the job summary outside the values.tsv projection.
            summary = summary_rows(values, {}, column=column)
            if any(column in r for r in summary):
                rows = summary
    elif isinstance(values, dict):
        rows = [{'sample': k, column or 'value': v} for k, v in values.items()]
    else:
        with open(values) as handle:
            rows = list(csv.DictReader(handle, delimiter='\t'))
    if not rows:
        raise MeasureError('compare: no values (an empty table)')
    rows = _compare_filter(rows, where)
    if column is None:
        skip = {'sample', 'condition', 'unit', 'replicate', 'cohort', 'batch', 'series', 'study_sample', 'paired_control',
                *DEPTH_COLUMNS}
        numeric = [k for k in rows[0] if k not in skip and EQUAL not in k and rv.is_number(rows[0][k])]
        if len(numeric) != 1:
            raise MeasureError(f'compare: name the value column (value=...); numeric columns: {numeric}')
        column = numeric[0]
    if 'sample' not in rows[0]:
        raise MeasureError('compare: the table needs a sample column (registry sample names)')
    if not any(column in r for r in rows):
        raise MeasureError(f'compare: no value column {column!r}; the table has {list(rows[0])}')
    if len({r['sample'] for r in rows}) != len(rows):
        _compare_where_error(values, column, rows, where, 'several rows per sample',
                             args={'reference': reference})
    out = {r['sample']: float(r[column]) if rv.is_number(r.get(column)) else float('nan') for r in rows}
    if all(v != v for v in out.values()):
        raise _all_empty(column)
    return out, column


COMPARE_PAGE_ROWS = 12  # visible row-key × contrast rows on a comparison page
COMPARE_UNIT_PROBLEMS = {'one unit a condition', 'units', 'units field'}


def _compare_filter(rows, where):
    if not where:
        return rows
    available = dict.fromkeys(c for row in rows for c in row)
    unknown = where.keys() - available.keys()
    if unknown and rows:
        raise MeasureError(f'compare: where= names unknown columns {sorted(unknown)}; the table has {list(available)}')
    selected = [row for row in rows if matches(row, where)]
    if not selected:
        raise MeasureError(f'compare: where={where!r} selects no rows')
    return selected


def _compare_where_error(source, column, rows, where, why, identity=('sample',), keys=None, args=None):
    """Report which columns tell the rows apart and give a filter selecting their first key."""
    by = {}
    for row in rows:
        by.setdefault(tuple(row.get(c) for c in identity), []).append(row)
    if keys is None:
        keys = [c for c in rows[0] if c not in (*identity, column) and
                any(len({r.get(c) for r in group}) > 1 for group in by.values())]
    names = '; '.join(f'{c}: {", ".join(repr(v) for v in dict.fromkeys(r.get(c) for r in rows))}' for c in keys)
    if not keys:
        raise MeasureError(f'compare: {why}; give one row per {" and ".join(identity)}')
    first = next((r for r in rows if all(r.get(c) is not None for c in keys)), rows[0])
    chosen = {**(where or {}), **{c: first[c] for c in keys if c in first}}
    given = {'value': column, **(args or {}), 'where': chosen}
    first_arg = 'result' if isinstance(source, MeasureResult) else source
    call = example_call('compare', first_arg, given, complete=True, include_none=('strata',))
    if isinstance(source, MeasureResult):
        call = call.replace("hic.compare('result',", "hic.compare(result,", 1)
    raise MeasureError(f'compare: {why}; distinguishing columns and values: {names}. Try `{call}`')


def _reading_source(values, reading, column):
    """Read raw keyed records, including numeric IDs and IDs omitted from the values.tsv projection."""
    summary = (values.record.get('summary') or {}).get('table')
    table = reading.get('table') or summary
    rows = values.values() if table == summary else []
    needed = [*(id_columns(values.record, table) or []), *(reading.get('where') or {})]
    if rows and any(column in r for r in rows) and all(all(c in r for c in needed) for r in rows):
        return [r for r in rows if column in r]
    if values.per != 'sample':
        return rows
    return [{**row, 'sample': sample} for sample, path in values.tables(table).items()
            for row in _read_tsv(path) if column in row]


def _read_tsv(path):
    with open(path) as handle:
        return list(csv.DictReader(handle, delimiter='\t'))


def _declared_readings(spec):
    return [spec.get('main') or {}, *(spec.get('beside') or []), *(spec.get('also') or [])]


def _reading_scope(rows, reading, ids, where, eligible=None):
    """Filter key columns row by row and let a fact on any compared sample show the whole key."""
    scope = reading.get('where') or {}
    keyed = {c: v for c, v in scope.items() if c in ids or not ids}
    facts = {c: v for c, v in scope.items() if c not in keyed}
    row_key = lambda row: tuple(row.get(c) for c in ids)
    named = (facts and any(c in (where or {}) and not _pattern(where[c]) for c in ids)
             and len({row_key(row) for row in rows}) == 1)
    rows = [row for row in rows if matches(row, keyed)]
    if not facts or named:
        return rows
    visible = {row_key(row) for row in rows
               if (eligible is None or row.get('sample') in eligible) and matches(row, facts)}
    return [row for row in rows if row_key(row) in visible]


def _keyed_values(values, column, where, samples, ds, reference, conditions, level):
    if not isinstance(values, MeasureResult):
        return None
    record = values.record
    summary = (record.get('summary') or {}).get('table')
    spec = record.get('readings') or {}
    base = _depth_base(column)[-1]
    reading = next((r for r in _declared_readings(spec)
                    if r.get('column') == base), {})
    table = reading.get('table') or summary
    ids = [c for c in (id_columns(record, table) or []) if c != 'sample']
    if not ids:
        return None
    rows = _reading_source(values, reading, column) if column else values.values()
    if not rows:
        return None
    selected = {s if isinstance(s, str) else s.name for s in samples} if samples else None
    eligible = set()
    names = set()
    wanted = ({conditions} if isinstance(conditions, str) else set(conditions or ())) | {reference}
    level = (ds.record.get('series') or {}).get('time') if level == 'series' else level
    if level:
        named_levels = {s.condition: s.stratum(level) for s in ds.samples() if s.record.get(level) not in (None, '')}
        wanted = {str(named_levels.get(c, c)) for c in wanted}
    for sample in ds.samples():
        names.add(sample.name)
        if selected is not None and sample.name not in selected:
            continue
        if level and sample.record.get(level) in (None, ''):
            continue
        if conditions and (sample.stratum(level) if level else sample.condition) not in wanted:
            continue
        eligible.add(sample.name)
    rows = [r for r in rows if r.get('sample') in eligible or (r.get('sample') not in names and selected is None)]
    rows = _compare_filter(rows, where)
    # a declared key left blank on every row (a measure that read one set, as one site set) keys nothing in this
    # call: one key, today's path; blank on some rows only is refused below
    ids = [c for c in ids if any(r.get(c) not in (None, '') for r in rows)]
    rows = _reading_scope(rows, reading, ids, where, eligible)
    if not rows:
        raise MeasureError('compare: no values for the selected samples and conditions')
    if column is None:
        skip = {'sample', 'condition', 'unit', 'replicate', 'cohort', 'batch', 'series', *REGISTRY_FIELDS,
                *DEPTH_COLUMNS, *ids}
        numeric = [c for c in rows[0] if c not in skip and EQUAL not in c and rv.is_number(rows[0][c])]
        if len(numeric) != 1:
            raise MeasureError(f'compare: name the value column (value=...); numeric columns: {numeric}')
        column = numeric[0]
    groups = {}
    for r in rows:
        if any(r.get(c) in (None, '') for c in ids):
            raise MeasureError(f'compare: {table} has an empty declared row key in {ids} for sample {r.get("sample")!r}')
        key = tuple((c, r[c]) for c in ids)
        by = groups.setdefault(key, {})
        sample = r.get('sample')
        if sample in by:
            _compare_where_error(values, column, rows, where, f'duplicate row key {dict(key)!r} for sample {sample!r}',
                                 identity=('sample', *ids))
        by[sample] = float(r[column]) if rv.is_number(r.get(column)) else float('nan')
    return column, groups


def _key_values(values, reading, column, key, where=None, samples=None):
    """Intersect row identity, the caller's filter, and the reading's own scope."""
    rows = _reading_source(values, reading, column)
    given = where or {}
    # A filter on the main table may refer to a fact absent from a related table; the key still aligns them.
    shared = {c: v for c, v in given.items() if rows and c in rows[0]}
    table = reading.get('table') or (values.record.get('summary') or {}).get('table')
    ids = id_columns(values.record, table)
    if ids is not None:
        key = tuple((c, v) for c, v in key if c in ids)
    rows = [r for r in rows if (samples is None or r.get('sample') in samples) and matches(r, shared)]
    by = {}
    for row in _reading_scope(rows, reading, ids or (), given):
        if not all(row.get(c) == v for c, v in key):
            continue
        sample = row.get('sample')
        if sample in by:
            return {}, f'several rows per sample for {dict(key)!r}'
        by[sample] = float(row[column]) if rv.is_number(row.get(column)) else float('nan')
    return by, 'no value for this row key'


def _chromosome_input(values, column, key, rows):
    """Read a sample's additive chromosome blocks at the exact key of its main reading."""
    if not isinstance(values, MeasureResult) or values.per != 'sample':
        return {}
    source = values
    if column.endswith(EQUAL):
        # A projected value can average several independently drawn results.
        if len(values.equal_depth) != 1:
            return {}
        source = values.equal_depth[0]
        column = _depth_base(column)[-1]
    main = (source.record.get('readings') or {}).get('main') or {}
    spec = main.get('by_chromosome')
    if main.get('column') != column or not spec:
        return {}
    declarations = {c: [spec[c]] if isinstance(spec.get(c), str) else spec.get(c) for c in ('numerator', 'denominator')}
    keys = spec.get('keys')
    if (not isinstance(keys, list) or len(keys) not in (1, 2) or
            any(not isinstance(v, list) or len(v) not in (1, 2) for v in declarations.values())):
        raise MeasureError('compare: by_chromosome needs table, one or two keys, and additive numerator and denominator')
    columns = set(declarations['numerator'] + declarations['denominator'])
    tables = source.tables(spec['table'])
    blocks = []
    for row in rows:
        sample = row['sample']
        if sample not in tables or not math.isfinite(row['value']):
            continue
        sample_blocks = []
        for r in _read_tsv(tables[sample]):
            if not all(r.get(c) == v for c, v in (key or ())):
                continue
            if not matches(r, main.get('where') or {}):
                continue
            if not all(r.get(c) for c in keys) or any(num(r.get(c)) is None or
                                                     not math.isfinite(float(r[c])) for c in columns):
                return {}
            sample_blocks.append({'sample': sample, 'condition': row['condition'],
                                  'chromosomes': [maps.bare_chrom(r[c]) for c in keys],
                                  'totals': {c: float(r[c]) for c in sorted(columns)}})
        if not sample_blocks:
            return {}
        blocks.extend(sample_blocks)
    return {'chromosomes': blocks, 'by_chromosome': declarations} if blocks else {}


def _compare_depth(values, compared):
    if not isinstance(values, MeasureResult):
        return {}
    rows = {s.name: values.depth[s.name] for s in compared if values.depth.get(s.name)}
    shares = {name: value for name, row in rows.items()
              if (value := num(row.get('trans_share_nuclear'))) is not None and math.isfinite(value)}
    return {'depth': shares, 'depth_rows': rows}


class _AllEmpty(MeasureError):
    """compare on a column with no value in any row: refused at the top call; a beside or across reading that has
    none in this call is listed as not compared instead (Q47: between_oe has no value at band=all)."""


def _all_empty(column):
    return _AllEmpty(f'compare: {column} is empty in every row; nothing to compare'
                        + (' (the measure redone on drawn maps gave it no value: its CARD.md, Equal depth, says why)'
                           if EQUAL in column else ''))


EFFECT_KINDS = ('difference', 'log2_ratio')     # compare.py's effect: the condition's minus the reference's, of the
                                                # values or of their log2 (positive values only)


def _main_reading(values):
    """The main reading column of a MeasureResult when its measure declares one in its summary (values.tsv), else None."""
    spec = ((values.record.get('readings') or {}).get('main') or {}) if isinstance(values, MeasureResult) else {}
    summary = (values.record.get('summary') or {}).get('table') if isinstance(values, MeasureResult) else None
    if spec.get('column') and (not spec.get('where') and spec.get('table') in (None, summary)
                               or id_columns(values.record, spec.get('table') or summary)):
        return spec['column']
    return None


def _depth_base(column):
    """(column,) or (column, the full-depth column) of an equal-depth twin <column>_equal_depth."""
    return (column, column[:-len(EQUAL)]) if str(column).endswith(EQUAL) else (column,)


def _main_at_equal_depth(values):
    """`<main>_equal_depth` when the measure reads its main reading at equal depth and this
    call has that column (the compared maps differ in depth): the column the measure's Result gives as its main
    reading, so compare's default reads the same; else None."""
    main = _main_reading(values)
    if main is None or not readings.primary_at_equal_depth(values.record):
        return None
    twin = main + EQUAL
    return twin if any(rv.is_number(r.get(twin)) for r in values.values()) else None


def evaluate(run_job, values, ds, value=None, reference=None, conditions=None, strata='auto', effect_kind='difference',
             samples=None, label=None, units='registry', within=None, level=None, _side=False, pair_by=None,
             weight=None, where=None):
    """Compare one value between conditions with the registry's design: units, strata, registered pairs.
    `values`: a MeasureResult (its values.tsv, or an explicitly named column of its job summary), a TSV path with a
    `sample` column (your own table too), or
    {sample: value}. `reference`: the reference condition; `conditions`: the ones compared with it (default: all
    others that have values). `strata`: 'auto' (cohort, batch or series when the samples span several), a registry
    field name, or None. `units`: 'registry' (the registered unit field; a registered pair member or a library with no
    unit registered is its own unit, said on the card), 'pooled' (a condition's replicate libraries with no registered
    unit averaged into one unit), 'samples' (every library its own unit), or a registry field name.
    `within`: a registry field (batch, series, cohort, or 'series' for the registry's declared series) inside which the
    effect is formed: each value with both sides gives one effect, combined over them (exact sign-flip over the strata
    when there are >= 3 with distinct units); it is the primary row. Without it the same rows are added when the
    other rows give no test. `level`: a registry field compared instead of the condition (for a time course whose
    condition names carry the batch: level='minutes_after_release', within='batch'; reference and conditions are then
    values of that field, or condition names, which are read as their samples' value). `pair_by`: a column of the
    table (chrom) whose keys are paired between the two sides of each contrast: the sample value is the mean over its
    keys, and each contrast adds the paired change per key (inside each stratum first) with its median, its signs and
    an interval over draws of the keys (within-map: the keys of one map are not replicates). Two columns (chrom1,
    chrom2: one row per chromosome pair, as trans contacts) pair the rows by chromosome pair, and the interval is the
    delete-one-chromosome jackknife of the change (a chromosome and every pair it is in left out at a time, both maps).
    `where`: {column: value or pattern} filters rows before comparison. Declared row keys are compared together,
    with one BH family across their primary tests. A TSV can be filtered to one row per sample or pair.
    `weight`: a column weighing the rows in a sample's mean (pixels, contacts); each row with equal weight by default.
    Where each stratum holds one unit a side, each contrast also gives the difference between strata at the reference
    beside the change in each stratum. If no stratum exceeds that spread, the call reports a validity problem.
    compare.py computes the yardstick, the sample means and the paired change with its interval. They are columns
    of comparison.tsv (and paired_<pair_by>.tsv), and its facts hand the summaries this call prints."""
    if effect_kind not in EFFECT_KINDS:
        given = dict(value=value, reference=reference, conditions=conditions, samples=samples, label=label,
                     effect_kind='log2_ratio' if 'ratio' in str(effect_kind) else 'difference')
        raise MeasureError(f'compare: effect_kind={effect_kind!r} is not one of {list(EFFECT_KINDS)} (\'difference\', '
                           'the default: the condition\'s value minus the reference\'s; \'log2_ratio\': the same on '
                           'log2 values, for positive values). For example: '
                           + example_call('compare', values, {k: v for k, v in given.items() if v is not None}))
    if isinstance(ds, str):
        ds = load_dataset(ds)
    default = (_main_at_equal_depth(values) or _main_reading(values)) if value is None else None
    defaulted = default is not None
    pairs, row_key, side_key = None, None, None
    compare_value = value or default
    if where is not None and (not isinstance(where, dict) or not all(isinstance(k, str) for k in where)):
        raise MeasureError('compare: where= takes a dictionary of column names and values or patterns')
    if isinstance(values, dict) and where:
        raise MeasureError('compare: where= filters a MeasureResult or TSV; a value dictionary has one row per sample')
    if pair_by is not None:
        by_sample, column, pairs = _values_from(values, compare_value, pair_by, weight, where=where, reference=reference)
    else:
        if weight is not None:
            raise MeasureError('compare: weight= weighs the rows of a table read with pair_by=; give pair_by too')
        keyed = _keyed_values(values, compare_value, where, samples, ds, reference, conditions, level)
        if keyed is not None:
            column, groups = keyed
            if len(groups) > 1:
                return _compare_keyed(run_job, values, ds, column, groups, where, reference, conditions, strata,
                                      effect_kind, samples, label, units, within, level, defaulted)
            row_key, by_sample = next(iter(groups.items()))
            raw_rows = values.values()
            raw_samples = {r.get('sample') for r in raw_rows}
            if (not where and len(raw_rows) == len(raw_samples) and raw_samples
                    and all(column in r and all(r.get(c) == v for c, v in row_key) for r in raw_rows)
                    and not any(r.get('where') and r['column'] == _depth_base(column)[-1]
                                for r in _declared_readings(values.record.get('readings') or {}))):
                by_sample, column = _values_from(values, compare_value)
            else:
                side_key = row_key
            if all(v != v for v in by_sample.values()):
                raise _all_empty(column)
        else:
            by_sample, column = _values_from(values, compare_value, where=where, reference=reference)
    rows, design, compared = study_design.read(ds, by_sample, reference, conditions, strata, samples, units, within,
                                               level)
    reference, conditions, field_name = design['reference'], design['conditions'], design['strata_field']
    within, level = design['within'], design['level']
    params = {'reference': reference, 'conditions': list(conditions), 'effect_kind': effect_kind,
              'value_name': column, 'seed': 0}
    if field_name:
        params['strata_field'] = field_name
    if within:
        params['within'] = True
    if design.get('order'):
        params['order'] = design['order']
    if pairs is not None:
        params['pair_by'] = list(_pair_columns(pair_by))
    chromosomes = _chromosome_input(values, column, row_key, rows) if pairs is None and not _side else {}
    blocks = chromosomes.get('chromosomes')
    if blocks:
        params['by_chromosome'] = chromosomes['by_chromosome']
    identity = [rows, params] + ([blocks] if blocks else []) + ([weight, pairs] if pairs is not None else [])
    if where or side_key is not None:
        identity.append({'where': where, 'row_key': side_key})
    key = hashlib.sha256(json.dumps(identity, sort_keys=True, default=str).encode()).hexdigest()[:10]
    job = run_job('compare', label or column, 'compare.py', {'rows': rows, **({'pairs': pairs} if pairs else {}),
                                                       **({'chromosomes': blocks} if blocks else {})}, params, {}, cores=1, context={'dataset': ds.name, 'strata': field_name})
    if job.error:
        raise MeasureError(job.error)
    folder = config.work() / 'compare' / f'{run.path_name(label) + "-" if label else ""}{run.path_name(column)}-{key}'
    folder.mkdir(parents=True, exist_ok=True)
    with open(job.tables['comparison']) as handle:
        table = list(csv.DictReader(handle, delimiter='\t'))
    # whole files only: two calls of the same comparison (a hand-started one beside a query's) share this folder
    atomic_text(folder / 'comparison.tsv', Path(job.tables['comparison']).read_text())
    atomic_text(folder / 'units.tsv', Path(job.tables['units']).read_text())
    for name in ('paired', 'order'):
        if name in job.tables:
            atomic_text(folder / Path(job.tables[name]).name, Path(job.tables[name]).read_text())
    design = {'value': column, **design, 'pair_by': None if pair_by is None else _pair_name(pair_by), 'weight': weight,
              'batches': (job.facts or {}).get('batches') or {}, 'units_across': (job.facts or {}).get('units_across')}
    out = CompareResult(folder, table, design, yardstick=(job.facts or {}).get('yardstick') or {},
                        paired=(job.facts or {}).get('paired') or {}, order=(job.facts or {}).get('order'),
                        chromosome_ranges=(job.facts or {}).get('chromosome_ranges') or {},
                        **(_compare_depth(values, compared) if not _side else {}))
    args = dict(reference=reference, conditions=list(conditions), strata=strata, effect_kind=effect_kind,
                samples=samples, units=units, within=within, level=level)
    if not _side and isinstance(values, MeasureResult) and values.record.get('readings'):
        _compare_beside(run_job, out, values, ds, column, args, label, key=side_key, where=where,
                        samples={s.name for s in compared})
    _compare_findings(out, values, column, args, strata, field_name, defaulted, compared, where=where)
    return _finish(out, column, label, ds, compared, job)


def _compare_keyed(run_job, values, ds, column, groups, where, reference, conditions, strata, effect_kind, samples, label,
                   units, within, level, defaulted):
    """Bind the design for each row key and pass every reading to one comparison job."""
    pool = dict.fromkeys(s for group in groups.values() for s in group)
    rows, design, compared = study_design.read(ds, pool, reference, conditions, strata, samples, units, within, level)
    reference, conditions = design['reference'], design['conditions']
    if not conditions:
        raise MeasureError('compare: no conditions to compare with the reference')
    args = dict(reference=reference, conditions=conditions, strata=strata, effect_kind=effect_kind, samples=samples,
                units=units, within=design['within'], level=design['level'])
    page_rows = len(groups) * len(conditions)
    if page_rows > COMPARE_PAGE_ROWS:
        retry = {**args, 'strata': design['strata_field'], 'label': label}
        if samples:
            retry['samples'] = [s if isinstance(s, str) else s.name for s in samples]
        _compare_where_error(values, column, [dict(k) for k in groups], where,
                             f'{page_rows} row key × contrast rows exceed the page limit of {COMPARE_PAGE_ROWS} rows',
                             keys=[c for c, _ in next(iter(groups))],
                             args=retry)
    field_name = design['strata_field']
    conditions_of = {r['sample']: r['condition'] for r in rows}
    out = CompareResult(None, [], {'value': column, **design}, **_compare_depth(values, compared))
    plan = _compare_beside_plan(out, values, column, keyed=True, multiple=True) if values.record.get('readings') else None
    parts, metadata = [], {}

    def add_part(sub, key, by_sample, reading, col, main):
        available = {conditions_of[s] for s, v in by_sample.items() if s in conditions_of and math.isfinite(v)}
        kept = [c for c in conditions if c in available]
        if reference not in available or not kept:
            return
        per_key = {s: v for s, v in by_sample.items() if s in conditions_of and math.isfinite(v)}
        bound, local, selected = study_design.read(ds, per_key, reference, kept, field_name, samples, units,
                                                    None, level)
        local['within'] = design['within']
        params = {'reference': reference, 'conditions': kept, 'effect_kind': effect_kind, 'value_name': col, 'seed': 0}
        if field_name:
            params['strata_field'] = field_name
        if design['within']:
            params['within'] = True
        if local['order']:
            params['order'] = local['order']
        group = str(len(parts))
        payload = _chromosome_input(values, column, key, bound) if main else {}
        parts.append({'group': group, 'key': json.dumps(dict(key), ensure_ascii=False), 'reading': reading,
                      'main': main, 'params': params, 'rows': bound, **payload})
        metadata[group] = (sub, local, selected, main)

    for key, by_sample in groups.items():
        sub = out.by_key[key] = CompareResult(None, [], out.design)
        add_part(sub, key, by_sample, column, column, True)
        if not plan:
            continue
        reruns, across_source, current, across = plan
        for name, reading, differs, source, col, why in reruns:
            if not differs:
                continue
            out.differs_by[name] = differs
            side = sub.beside[name] = CompareResult(None, [], out.design)
            if reading.get('fork'):
                sub.choose_by[name] = reading['fork']
            if source is not None:
                by, why = _key_values(source, reading, col, key, where, by_sample)
                if by:
                    add_part(side, key, {s: v for s, v in by.items() if s in by_sample}, name, col, False)
            sub.not_compared[name] = why
        for a in across:
            spec = across_source.record
            item = readings.across_reading(spec, spec['readings'], a, across_source.values(),
                              list(across_source.jobs.values()), across_source.params, across_source.per == 'group',
                              bool(spec['readings'].get('change')))
            if a.get('_depth_draw'):
                item['name'] += f' ({a["_depth_draw"]})'
            if across_source.per != 'sample' or item['ref'] is None or len(item['values']) > readings.ACROSS_COMPARED:
                out.not_compared[item['name']] = f'its values are in {item["file"]}'
                continue
            series = sub.across[item['name']] = {**item, 'subs': {}}
            for v in item['values']:
                name = f'{item["name"]}: {item["choice"]}={v}' + (' (main)' if v == item['ref'] else '')
                side = series['subs'][v] = CompareResult(None, [], out.design)
                reading = {**a, 'where': {**(a.get('where') or {}), item['by']: v}}
                by, why = _key_values(across_source, reading, a['column'], key, where, by_sample)
                if by:
                    add_part(side, key, {s: x for s, x in by.items() if s in by_sample}, name, a['column'], False)
    if not any(part['main'] for part in parts):
        raise MeasureError(f'compare: no row key has values for {reference!r} and a compared condition')
    identity = [parts, list(groups), where, reference, conditions]
    key = hashlib.sha256(json.dumps(identity, sort_keys=True, default=str).encode()).hexdigest()[:10]
    job = run_job('compare', label or column, 'compare.py', {'comparisons': parts}, {'value_name': column},
                  {}, cores=1, context={'dataset': ds.name, 'strata': field_name})
    if job.error:
        raise MeasureError(job.error)
    folder = out.folder = config.work() / 'compare' / f'{run.path_name(label) + "-" if label else ""}{run.path_name(column)}-{key}'
    folder.mkdir(parents=True, exist_ok=True)
    for name in ('comparison', 'units'):
        atomic_text(folder / f'{name}.tsv', Path(job.tables[name]).read_text())
    grouped = {}
    for row in _read_tsv(out.path):
        grouped.setdefault(row['group'], []).append(row)
    out.design['family_size'] = job.facts['family_size']
    out.rows = [r for group, (_, _, _, main) in metadata.items() if main for r in grouped[group]]
    _compare_findings(out, values, column, args, strata, field_name, defaulted, compared, where=where)
    unit_problems = {}
    for group, (sub, local, selected, main) in metadata.items():
        facts = job.facts['sections'][group]
        sub.folder = folder
        sub.rows = grouped[group]
        sub.design = {'value': column, **local, 'batches': facts.get('batches') or {},
                      'units_across': facts.get('units_across')}
        sub.yardstick = facts.get('yardstick') or {}
        sub.order = facts.get('order')
        sub.chromosome_ranges = facts.get('chromosome_ranges') or {}
        if main:
            sub.compare_notes = out.compare_notes
            _compare_findings(sub, None, column, args, strata, field_name, False, selected)
            key_text = compare_page.format_key(json.loads(sub.rows[0]['row_key']).items())
            for problem in sub.problems:
                if problem['object'] in COMPARE_UNIT_PROBLEMS:
                    signature = (problem['kind'], problem['object'], problem['text'])
                    counts = ', '.join(f'{c} {len(u)}' for c, u in local['units'].items())
                    unit_problems.setdefault(signature, []).append((key_text, counts, problem))
                else:
                    out.problems.append({**problem, 'object': f'{key_text} · {problem["object"]}'})
    global_problems = {(p['kind'], p['object'], p['text']) for p in out.problems}
    for signature, affected in unit_problems.items():
        if signature in global_problems:
            continue
        problem = affected[0][2]
        details = (': ' + '; '.join(f'{key} (units: {counts})' for key, counts, _ in affected)
                   if len(affected) < len(groups) else '')
        out.problems.append({**problem, 'text': f'{problem["text"]} Affects {len(affected)} of {len(groups)} row keys{details}.',
                             'n': len(affected), 'of': len(groups), 'unit': 'row keys',
                             'items': [key for key, _, _ in affected]})
    return _finish(out, column, label, ds, compared, job)


def _finish(out, column, label, ds, compared, job):
    compare_page.write(out, column, label)
    ledger.append(kind='compare', value=column, folder=str(out.folder), dataset=ds.name, assembly=ds.assembly,
                  samples={s.name: s.condition for s in compared}, design=out.design, job=job.ledger_id,
                  problems=[{k: p[k] for k in ('kind', 'object', 'n', 'of')} for p in out.problems])
    return out


def _compare_findings(out, values, column, args, strata, field_name, defaulted, compared, where=None):
    """Collect the problems and choices of a comparison, including those inherited from its input."""
    design, choices = out.design, []
    problems = study_design.unit_problems(design, compared, any(num(r.get('p')) is not None for r in out.rows))
    problems += study_design.one_unit_problems(design['units'])
    if isinstance(values, MeasureResult):
        out.compare_notes = values.record.get('compare') or {}
    within_yardstick = [c for c, y in out.yardstick.items() if not y['larger']]
    if within_yardstick:
        field = next(iter(out.yardstick.values()))['field']
        problems.append(gates.problem(
            'validity', f'difference between {field}',
            f'In {", ".join(within_yardstick)}, the change is larger than the difference between {field} at '
            f'{design["reference"]} in no {field}: '
            + '; '.join(f'{c}: {", ".join(f"{s} {rv.g(v)}" for s, v in out.yardstick[c]["effects"].items())} '
                        f'against {rv.g(out.yardstick[c]["spread"])}' for c in within_yardstick) + '.',
            f'on these maps the change is no larger than the {field} difference: a change of this size is seen '
            f'between {field} at the reference alone',
            f'say that the change is within the {field} difference (comparison.tsv strata_larger); more maps per '
            f'{field} would give a test', n=len(within_yardstick), of=len(out.yardstick), unit='contrasts',
            items=within_yardstick, measure='compare'))
    separated = {c: b for c, b in design.get('batches', {}).items() if b.get('rule') == 'separated'}
    if separated:
        field = next(iter(separated.values()))['field']
        mates = '; '.join(f'{b["compared"]} with {", ".join(b["same_batch"])}' for b in separated.values()
                          if b.get('same_batch'))
        mates = f' ({mates})' if mates else ''
        problems.append(gates.problem(
            'design', f'{field} and condition',
            f'The {field} separates the conditions in ' + '; '.join(
                f'{c} ({b["compared"]} in {field} {", ".join(b["condition"])}, {design["reference"]} in '
                f'{", ".join(b["reference"])})' for c, b in separated.items()) + f'. No test estimates the condition '
            f'apart from the {field}: the rows describe, none is primary and none enters the BH family.',
            f'the difference between the conditions is also a difference between {field} values',
            f'compare inside a {field} that holds both conditions{mates}, or say that the difference is the condition '
            f'and the {field} together', n=len(separated), of=len(design.get('conditions') or []) or None,
            unit='contrasts', items=list(separated), measure='compare'))
    # Apply each declared diagnostic except when comparing the diagnostic's own output.
    source = values.name if isinstance(values, MeasureResult) else None
    for name, record in catalog.measures().items():
        if name != source and record.get('comparison_check'):
            check = rule(record['comparison_check']).check
            problems += check(design, compared, record.get('parameters') or {})
    if design.get('not_in_registry'):
        problems.append(gates.problem(
            'left out', 'values', f'{len(design["not_in_registry"])} rows name samples the registry does not have: '
            + ', '.join(design['not_in_registry'][:6]) + '.', 'they are not compared',
            'name the rows by registry sample names (hic samples <dataset>)', n=len(design['not_in_registry']),
            items=design['not_in_registry']))
    if isinstance(values, MeasureResult):
        inherited = values.problems
        if out.by_key:
            # The comparison recomputes these from the samples and conditions that are actually compared.
            inherited = [p for p in inherited if p['kind'] != 'design' or p['object'] not in COMPARE_UNIT_PROBLEMS]
        problems += gates.carried(inherited, f'input values ({values.name})', values.result_path, values.entry)
    if defaulted:
        full = column[:-len(EQUAL)] if column.endswith(EQUAL) else None
        choices.append({'param': 'value', 'value': column, 'how': 'default', 'default': None,
                        'text': f'value = {column!r} (the main reading of {values.name}' + (
                            f', on the maps drawn to equal depth, as the maps differ in depth; {full} at full depth is '
                            f'compared beside it' if full else '') + ')'})
    if args['units'] != 'registry':
        choices.append({'param': 'units', 'value': args['units'], 'how': 'changed', 'default': 'registry',
                        'text': f"units = {args['units']!r} (your change; default 'registry')"
                                + (f'; n counts {study_design.unit_bases(compared, args["units"])}' if compared else '')})
    if args['effect_kind'] != 'difference':
        choices.append({'param': 'effect_kind', 'value': args['effect_kind'], 'how': 'changed', 'default': 'difference',
                        'text': f"effect_kind = {args['effect_kind']!r} (your change; default 'difference')"})
    if strata == 'auto' and field_name and not args['within']:
        choices.append({'param': 'strata', 'value': field_name, 'how': 'resolved', 'default': 'auto',
                        'text': f'strata = auto -> {field_name!r} (the registry field that splits these samples)'})
    for k in ('within', 'level'):
        if args[k]:
            choices.append({'param': k, 'value': args[k], 'how': 'changed', 'default': None,
                            'text': f'{k} = {args[k]!r} (your choice)'})
    if where:
        choices.append({'param': 'where', 'value': where, 'how': 'changed', 'text': f'where = {where!r}'})
    out.problems = gates.merge(runlog.once_a_run(problems, out.result_path))
    out.choices = choices


def _compare_beside_plan(out, values, column, keyed=False, multiple=False):
    """Compare the other readings of the same question on the same design: every reading joined to the compared one by
    `differs_by` and `of` (its base, the base's other ways to read it, its own and theirs), each with the choices it
    differs by, and every `across` reading of the compared one at each value of its choice. The comparisons are kept
    (out.beside, out.across) for the Result rows; nothing is judged. A beside reading joined by no `differs_by`
    answers another question beside the main one: one line says what it answers (its declared `answers`) and where it
    is (out.not_compared), with the call that compares it when compare can read it (a column of values.tsv)."""
    spec, record = values.record['readings'], values.record
    summary = (record.get('summary') or {}).get('table')
    listed = _declared_readings(spec)
    plain = lambda r: not r.get('where') and r.get('table') in (None, summary)
    rows = values.values()
    applicable = lambda r: keyed or plain(r)
    current = next((r for r in listed if r['column'] == column and applicable(r)), None)
    # at equal depth: `column` is the twin of a declared reading (<reading>_equal_depth, itself undeclared), and its
    # other readings are read at equal depth too (the measure's Result reads them all on the drawn maps), with the
    # reading at full depth beside
    base = _depth_base(column)[-1]
    at_equal = current is None and base != column and any(r['column'] == base and applicable(r) for r in listed)
    if at_equal:
        current = next(r for r in listed if r['column'] == base and applicable(r))
        listed = [r for r in listed if not r['column'].endswith(EQUAL)]
    if current is None:
        return
    parent = {id(r): reading_base(spec, r) for r in listed if r is not spec['main']}

    def up(r):
        """r, its base, the base's base ... (a reading named by `of` in a loop ends the chain)."""
        chain = [r]
        while parent.get(id(chain[-1])) is not None and all(parent[id(chain[-1])] is not x for x in chain):
            chain.append(parent[id(chain[-1])])
        return chain

    def choices_to(r):
        """The differs_by of every reading on the way from the compared reading to r, through their common base."""
        mine, theirs = up(current), up(r)
        i = next(k for k, x in enumerate(mine) if any(x is y for y in theirs))
        j = next(k for k, y in enumerate(theirs) if y is mine[i])
        return '; '.join(dict.fromkeys(x['differs_by'] for x in mine[:i] + theirs[:j] if x.get('differs_by')))

    group = [r for r in listed if r is not current and up(r)[-1] is up(current)[-1]]
    branch = (values.equal_depth or [None])[0]
    draws = len(values.equal_depth)
    across = [a for a in spec.get('across') or [] if readings.across_of(spec, a) is current]
    if at_equal and draws > 1:
        across = [{**a, '_depth_draw': f'draw 1 of {draws}'} for a in across]
    across_source = branch if at_equal and branch is not None else values
    has = lambda col: bool(rows) and any(rv.is_number(x.get(col)) for x in rows)
    for r in spec.get('beside') or []:
        # A variant of a different main reading belongs with that reading (e.g. a band share by chromosome
        # part when comparing a distance quantile). Keep independent readings and their own variants.
        if r is not current and r not in group and up(r)[-1] is not spec['main']:
            name = reading_name(r)
            runnable = plain(r) and has(r['column'])
            said = gates.first_clause(r.get('answers'))
            out.not_compared[name] = ((f'beside {reading_name(spec["main"])}: {said}' if said else
                                       'measures something else (no differs_by, no answers)')
                                      + f'; its values are in {file_of(record, r.get("table"))}'
                                      + (f": compare(<this measure's result>, ds, value='{r['column']}')" if runnable
                                         else ''))
    reruns = []          # (name, reading, differs_by, values or None, value column, why not compared)
    for r in group:
        display = r
        if multiple:
            scope = current.get('where') or {}
            display = {**r, 'where': {c: v for c, v in (r.get('where') or {}).items() if scope.get(c) != v}}
        name = reading_name(display)
        if at_equal:
            name += ' at equal depth'
            projected = r['column'] + EQUAL
            if (plain(r) and has(projected) or
                    multiple and draws > 1 and r.get('table') in (None, summary) and any(projected in x for x in rows)):
                reruns.append((name, r, choices_to(r), values, r['column'] + EQUAL, ''))
            elif branch is not None:
                if draws > 1:
                    name += f' (draw 1 of {draws})'
                reruns.append((name, r, choices_to(r), branch, r['column'], ''))
            else:
                reruns.append((name, r, '', None, '', 'no equal-depth value in this call'))
        else:
            reruns.append((name, r, choices_to(r), values, r['column'], ''))
    # the compared reading at the other depth, unless a declared reading of the same question already reads it
    if at_equal:
        reruns.append((f'{base} at full depth', {**current, 'answers': 'the same reading on the full-depth maps'},
                       readings.EQUAL_DEPTH_CHOICE, values, base, ''))
    elif has(column + EQUAL) and not any(r['column'] == column + EQUAL for r in group):
        reruns.append((f'{column} at equal depth', {**current, 'answers': 'the same reading on maps drawn to equal depth'},
                       readings.EQUAL_DEPTH_CHOICE, values, column + EQUAL, ''))
    return reruns, across_source, current, across


def _compare_beside(run_job, out, values, ds, column, args, label, key=None, where=None, samples=None):
    plan = _compare_beside_plan(out, values, column, keyed=bool(key))
    if plan is None:
        return
    reruns, across_source, current, across = plan
    summary = (values.record.get('summary') or {}).get('table')
    plain = lambda r: not r.get('where') and r.get('table') in (None, summary)
    rows = values.values()
    for a in across:
        _compare_across(run_job, out, across_source, ds, current, args, label or column, a, key=key, where=where, samples=samples)
    for i, (name, r, differs, source, col, why) in enumerate(reruns):
        if source is None:
            out.not_compared[name] = why
            continue
        if key is not None or where:
            source, why = _key_values(source, r, col, key or (), where, samples)
            if not source:
                out.not_compared[name] = why
                continue
            side_label = f'{label or column}-beside{i}'
        elif plain(r) or col != r['column']:
            src_rows = rows if source is values else source.values()
            if not src_rows or not any(rv.is_number(x.get(col)) for x in src_rows):
                out.not_compared[name] = 'no value in this call'
                continue
            side_label = f'{label or column}-beside' + ('' if source is values else f'{i}')
        else:
            source, why = _reading_by_sample(source, r)
            if source is None:
                out.not_compared[name] = why + f'; its values are in {file_of(values.record, r.get("table"))}'
                continue
            side_label = f'{label or column}-beside{i}'
        side_args = _reading_design(source, ds, args) if key is not None or where else args
        if side_args is None:
            out.not_compared[name] = 'no value for both conditions at this row key'
            continue
        try:
            out.beside[name] = evaluate(run_job, source, ds, value=col, label=side_label, _side=True, **side_args)
        except _AllEmpty:
            out.not_compared[name] = 'no value in this call'
            continue
        out.differs_by[name] = differs
        if r.get('fork'):
            out.choose_by[name] = r['fork']


def _reading_design(by_sample, ds, args):
    """Keep the requested contrasts with a readable reference and compared condition for this reading."""
    selected = {s if isinstance(s, str) else s.name for s in args['samples']} if args['samples'] else None
    readable = {(s.stratum(args['level']) if args['level'] else s.condition) for s in ds.samples()
                if (selected is None or s.name in selected) and math.isfinite(by_sample.get(s.name, math.nan))}
    conditions = [c for c in args['conditions'] if c in readable]
    return {**args, 'conditions': conditions} if conditions and args['reference'] in readable else None


def _compare_across(run_job, out, values, ds, current, args, label, a, key=None, where=None, samples=None):
    """The same design at every value of an across reading's choice (readings.across: one row per sample per value):
    one compare per value, kept in out.across for the Result rows (each contrast's effect at each value, the value the
    main reading uses marked, and where an effect has the other sign than there, that fact)."""
    record = values.record
    # the values of its choice and the one the main reading uses, as the measure's page reads them (readings.across_reading)
    item = readings.across_reading(record, record['readings'], a, values.values(), list(values.jobs.values()), values.params,
                      values.per == 'group', bool(record['readings'].get('change')))
    name, file, choice, by, ref, groups = (item[k] for k in ('name', 'file', 'choice', 'by', 'ref', 'values'))
    if a.get('_depth_draw'):
        name += f' ({a["_depth_draw"]})'
    if values.per != 'sample' and not any(
            row.get('sample') for _, _, row in reading_rows(record, {**a, 'where': dict(a.get('where') or {})},
                                                               values.values(), list(values.jobs.values()))):
        out.not_compared[name] = f'one value per {values.per}, not per sample; its values are in {file}'
        return
    if not groups:
        out.not_compared[name] = 'no value in this call'
        return
    if len(groups) > readings.ACROSS_COMPARED:
        out.not_compared[name] = (f'{len(groups)} values, more than {readings.ACROSS_COMPARED} to compare one by one; each '
                                  f'value is in {file}')
        return
    if ref is None:
        out.not_compared[name] = f"no row at the main reading's value ({choice} {item['at']}) in {file}"
        return
    subs = {}
    for i, v in enumerate(groups):
        reading = {**a, 'where': {**(a.get('where') or {}), by: v}}
        if key is not None or where:
            source, why = _key_values(values, reading, a['column'], key or (), where, samples)
        else:
            source, why = _reading_by_sample(values, reading)
        if not source:
            out.not_compared[f'{name} at {v}'] = why
            continue
        side_args = _reading_design(source, ds, args) if key is not None or where else args
        if side_args is None:
            out.not_compared[f'{name} at {v}'] = 'no value for both conditions at this row key'
            continue
        try:
            subs[v] = evaluate(run_job, source, ds, value=a['column'], label=f'{label}-across{i}', _side=True, **side_args)
        except _AllEmpty:
            # printed (a value of the choice the page would otherwise drop without a word); the other values stay
            out.not_compared[f'{name} at {choice}={v}' + (' (main)' if v == ref else '')] = 'empty in every row'
    if subs:
        out.across[name] = {'choice': choice, 'ref': ref, 'file': file, 'subs': subs, 'values': groups,
                            'differs_by': item['differs_by']}


def _reading_by_sample(values, reading):
    """({sample: value}, '') of a reading in another table or in some rows of it, when each sample's job gives one row
    (or a group table carries a `sample` column with one row per sample); (None, why) otherwise."""
    by = {}
    for key, v, row in reading_rows(values.record, reading, values.values(), list(values.jobs.values())):
        sample = dict(key).get('job') if values.per == 'sample' else (row.get('sample') or '')
        if not sample:
            return None, f'one value per {values.per}, not per sample'
        if sample in by:
            return None, 'several rows per sample'
        by[sample] = float(v) if rv.is_number(v) else float('nan')
    return (by, '') if by else (None, 'no value in this call')
