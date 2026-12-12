"""Select rows from summary and job tables and pair only unambiguous row identities."""
import csv
import fnmatch
from pathlib import Path

from hicrun.definitions import _pattern
from hicrun.result_values import is_number, side


def file_of(record, table):
    summary = (record.get('summary') or {}).get('table')
    if not table or table == summary:
        return 'values.tsv'
    return ((record.get('outputs') or {}).get(table) or {}).get('file') or f'{table} table'


def matches(row, where):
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
                if col in r and matches(r, where):
                    # a `<column>_why_empty` says why a cell is empty: a reason, not a name of the row
                    why = {c for c in r if c.endswith('_why_empty')}
                    facts = {c for c in r if c not in ids} if ids is not None and table != summary else set()
                    out.append(((('job', job.label),) + _row_key(r, skip | why | facts), r.get(col), r))
    return out


def pair_key(k, keys):
    return tuple(x for x in k if x[0] not in keys)


def paired_rows(base_rows, rows, keys):
    """[(key, base value, value, base row, row)] of two readings on the rows both name once: paired on their keys
    without the two readings' columns and `where` columns (`keys`); keys that name more than one row pair nothing."""
    base = _unique_rows(base_rows, keys)
    other = _unique_rows(rows, keys)
    return [(key, base[k][1], value, base[k][2], row)
            for k, (key, value, row) in other.items() if k in base]


def _unique_rows(rows, keys):
    """Keep input order and drop all occurrences of a repeated pairing key."""
    unique = {}
    for key, value, *rest in rows:
        k = pair_key(key, keys)
        unique[k] = None if k in unique else (key, value, rest[0] if rest else None)
    return {k: row for k, row in unique.items() if row is not None}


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
