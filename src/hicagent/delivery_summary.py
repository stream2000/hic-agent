"""Readable, bounded cards generated from the files actually delivered."""
import csv
from collections import Counter
import json
import math
from pathlib import Path
import re

from .delivery import directory as delivery_directory
from .result_rows import job_method_sentence

CARD_LIMIT = 4500
ANSWER_LIMIT = 14000
# Longer tables (curves, per-chromosome rows) are not readable inline; the card gives their shape.
TABLE_ROWS = 20
# The first layer of the run README (sample depth, declared headline columns of the main rows) is kept whole up to
# this size.
LEAD_LIMIT = 4000
# A card's row-count line is built from row_count; the main-result clause ends at the first FIRST_END and the card's
# column list follows COLUMNS_MARK.
FIRST_END = '. '
COLUMNS_MARK = '; columns: '


def row_count(n):
    """'1 row', '12 rows': how a card and a README count rows."""
    return f'{n} row' if n == 1 else f'{n} rows'


NO_METHOD = 'the registration gives no method description'


def first_sentence(text):
    """The first sentence of a registered text, Chinese or English (a period followed by a space and a capital)."""
    return re.split(r'(?<=[。！？])|(?<=[.!?])\s+(?=[A-Z])|\n', str(text), maxsplit=1)[0]


def _literal(value):
    return json.dumps(value, ensure_ascii=False, separators=(',', ':'), default=str)


MAIN_ROWS = 60  # main rows grouped by condition are listed up to this many; longer tables give shape only
SOURCES = {'caller': 'request', 'confirmed_groups': 'request', 'query': 'template_default',
           'dataset': 'dataset', 'data': 'dataset', 'unavailable_reference': 'dataset', 'condition_order': 'request'}
CALL_SOURCES = {'caller': 'caller', 'query': 'template default', 'dataset': 'dataset default',
                'data': 'derived from the dataset', 'condition_order': 'the conditions of condition_order', 'confirmed_groups': 'derived from the confirmed groups',
                'unavailable_reference': 'reference not registered, component off'}
def sample_contacts(receipt, store):
    """{sample: contact count} of the registered matrices the completed jobs read (cooler's
    info['sum'] at the analysed resolution, or the summed count column for files written without it);
    engine-made matrices (merged, downsampled) are not samples."""
    if 'sample_contacts' not in receipt:
        import cooler
        found = {}
        for job in receipt['steps']:
            if job['status'] != 'completed':
                continue
            for ids in job['inputs'].values():
                for oid in ids:
                    identity = store.get(oid)
                    if identity['type'] != 'matrix' or identity['provenance'].get('kind') != 'dataset':
                        continue
                    if 'matrix_format' in identity['facts']:
                        continue    # a Juicer map (dense text or .hic) has no cooler to read contacts from
                    external = identity['content']['external']
                    sample = identity['facts']['sample']['value']
                    if sample not in found:
                        uri = external['path'] + ('::' + external['internal'] if external['internal'] else '')
                        clr = cooler.Cooler(uri)
                        if 'sum' in clr.info:
                            found[sample] = int(clr.info['sum'])
                        else:
                            with clr.open('r') as h5:
                                counts = h5['pixels/count']
                                found[sample] = sum(int(counts[i:i + 50_000_000].sum())
                                                    for i in range(0, len(counts), 50_000_000))
        receipt['sample_contacts'] = dict(sorted(found.items()))
    return receipt['sample_contacts']


def depth_lines(receipt, store):
    """Input depths, completed draw jobs, and the receipt's choice of main readings."""
    contacts = sample_contacts(receipt, store)
    lines = []
    if len(contacts) >= 2:
        high, low = max(contacts, key=contacts.get), min(contacts, key=contacts.get)
        ratio = contacts[high] / contacts[low] if contacts[low] else math.inf
        lines.append('Sample contacts (sum of count in the input matrix): '
                     + '; '.join(f'{name} {count:,}' for name, count in contacts.items())
                     + f'; max/min = {ratio:.3g}x ({high} / {low})')
    plan = receipt.get('depth_plan') or {}
    reads = receipt.get('depth_reads') or {}
    matched = [name for name, read in reads.items() if read['branch'] == 'depth']
    if plan or matched:
        seeds = sorted({job['params']['seed'] for job in receipt.get('steps') or []
                        if job.get('operator') == 'downsample_matrix' and job['status'] == 'completed'
                        and job.get('params', {}).get('seed') is not None})
        if seeds:
            lines.append(f'Same-depth draw jobs completed for seeds {seeds}.')
        elif matched or any(entry['seeds'] for entry in plan.values()):
            lines.append('No planned same-depth draw jobs completed.')
        if matched:
            lines.append('The plan selected matched-depth readings for ' + ', '.join(matched) + '.')
        if not reads:
            for param, entry in plan.items():
                lines.append(f"Same-depth plan ({param}): {entry['why']}.")
    return lines


def declaration(receipt, operator, columns):
    """What an operator's outputs declare to show first (`headline:` on an output): `columns`, the
    headline columns this table has, and `rows`, {column: value, or `first` for the first value of
    the parameter list}, with a `note` on what the other rows are. A multi-output step delivers one
    result tree, so a table is not tied to one output: the rows apply to every table of the
    operator that has their columns, the columns to a table that has all of them. `spread`
    ({column, value, values}) belongs with the columns: on that table only, the rows whose `column` is
    one of `values` are shown one line per the other headline columns, with the values as columns
    (a long sample x metric table read as one row per sample)."""
    found = dict(columns=[], rows={}, note=None, spread=None)
    for step in receipt['expanded']:
        if step.get('operator') != operator:
            continue
        for spec in step['spec'].get('outputs', {}).values():
            head = spec.get('headline') or {}
            if set(head.get('columns', [])) <= set(columns) and not found['columns']:
                found['columns'] = head.get('columns', [])
                found['spread'] = head.get('spread')
            found['rows'].update(head.get('rows', {}))
            found['note'] = found['note'] or head.get('note')
        break
    return found if found['columns'] or found['rows'] else None


# An operator given an empty input delivers an empty table with its columns; the page says so
# in these words instead of an empty row list.
EMPTY = '0 features, not judged (the input was empty; the table has its columns only)'


def headline_lines(receipt, destination, products):
    """For each delivered table with declared headline columns: its delivery path, main-row filter and
    main rows of those columns;
    rows whose numeric headline cells are all empty (e.g. a branch that did not measure them)
    are left out. A table that also has branch=depth rows (a depth branch was run) gets a second line,
    the same main rows on that branch with its depth seeds side by side, unless the declared rows are
    already that branch (the first line is then the depth line)."""
    lines = []
    for name in sorted(products):
        path = destination / name
        if path.suffix != '.tsv':
            continue
        columns = header(path)
        declared = declaration(receipt, products[name].get('operator'), columns)
        if not declared or not declared['columns']:
            continue
        depth = set()

        def branch(row):
            if row.get('branch') == 'depth':
                depth.add(True)
        lines.append(headline_line(name, columns, lambda: stream(path), declared, branch))
        if declared['rows'].get('branch') not in (None, 'depth') and depth:
            lines.append(headline_line(name, columns, lambda: stream(path),
                                       dict(declared, rows=dict(declared['rows'], branch='depth'), note=None)))
    return lines


class _Again:
    """An iterable that reads its rows afresh each time it is walked (a file read again rather than held)."""

    def __init__(self, make):
        self.make = make

    def __iter__(self):
        return iter(self.make())


def headline_line(name, columns, source, declared, every=None):
    """One headline line: the table's main rows under `declared` and its headline columns. source() gives the
    table's dict rows (main_rows); every(row) sees each row."""
    seen = {}
    rows = _Again(lambda: main_rows(source, columns, dict(declared, columns=[]), seen, every))
    wanted = list(declared['columns'])
    # Depth-branch rows: the seeds side by side, one entry per seed.
    if declared['rows'].get('branch') == 'depth' and 'depth_seed' in columns and 'depth_seed' not in wanted:
        wanted.insert(0, 'depth_seed')
    # The note explaining other branches stays on the table card; the citation keeps only the filter.
    where = lambda: (seen['clause'].removeprefix('main rows ').replace(f" ({declared.get('note')})", '')
                     if seen['clause'] else '')
    if declared['spread']:
        line = spread_line(name, where, rows, wanted, declared['spread'])
        return name + ': ' + EMPTY if not seen['total'] else line
    # a row whose numbers are NaN is shown with them (NaN, not left out): it is a result that could not be estimated;
    # rows with the headline columns blank are rows the columns do not apply to. A row with a number in a headline
    # column makes that column a measured one, so these are the rows with a number in any measured column.
    kept, count, subsets = [], 0, set()
    for r in rows:
        if any(_number(r[c]) is not None for c in wanted):
            count += 1
            if count <= TABLE_ROWS:
                kept.append(r)
            if 'subset' in columns and len(subsets) < 2:
                subsets.add(r['subset'])
    if not seen['total']:
        return name + ': ' + EMPTY
    shown = (['subset'] if 'subset' in columns and len(subsets) > 1 else []) + list(wanted)
    # Delivery-relative path and the main-row filter, so the line is a ready citation and the same
    # rows/columns come back from detail(section="table", path=, where=, columns=).
    return (name + (f' ({where()})' if where() else '') + ': ' + ' | '.join(shown) + ': ' + '; '.join(
        ' | '.join(_cell(r[c]) for c in shown) for r in kept)
        + (f'; the other {count - TABLE_ROWS} rows are in this file' if count > TABLE_ROWS else ''))


def spread_line(name, where, rows, columns, spread):
    """One headline line of a long table read wide: `spread['values']` of `spread['column']` as columns
    (without `values`: every value of that column, in table order, e.g. the chromosomes of this run),
    one entry per combination of the other headline columns; the filter is written as detail's where
    (where(): known once the rows are read)."""
    column, value = spread['column'], spread['value']
    values = spread.get('values') or list(dict.fromkeys(row[column] for row in rows))
    index = [c for c in columns if c != value]
    cells = {}
    for row in rows:
        if row[column] in values:
            cells.setdefault(tuple(row[c] for c in index), {})[row[column]] = _cell(row[value])
    shown = [v for v in values if any(v in own for own in cells.values())]
    where = ', '.join(filter(None, [where(), f"{column}={_literal(shown)}" if spread.get('values') else '']))
    entries = list(cells.items())
    return (name + (f' ({where})' if where else '') + ': ' + ' | '.join(index + shown) + ': '
            + '; '.join(' | '.join(list(key) + [own.get(v, '') for v in shown]) for key, own in entries[:TABLE_ROWS])
            + (f'; the other {len(entries) - TABLE_ROWS} rows are in this file' if len(entries) > TABLE_ROWS else ''))


def main_subsets(values):
    """Main values of the old multi-meaning `subset` column, used until it is split into fixed
    columns: a subset extending another (a/depth_seed0 extends a) is a derived variant, and of
    subsets differing in one path component the first listed follows the first parameter value."""
    keep = []
    for k, value in enumerate(values):
        parts = value.split('/')
        if any(value.startswith(other + '/') for other in values):
            continue
        if any(len(o.split('/')) == len(parts) and sum(a != b for a, b in zip(o.split('/'), parts)) == 1
               for o in values[:k]):
            continue
        keep.append(value)
    return keep


def stream(path):
    """A delivered TSV's rows as dicts, read from disk one at a time. A whole-chromosome map at a fine resolution
    delivers tables of tens of millions of rows: read whole into a list of dicts, one of them took more than the run's
    48 GB (Q13 r1, chrX at 25 kb: 38.6 M rows), so the summaries keep only counts and the few rows they print."""
    with path.open(newline='') as handle:
        yield from csv.DictReader(handle, delimiter='\t')


def fields(path):
    """A delivered TSV's columns as csv reads them (the header row)."""
    with path.open(newline='') as handle:
        return csv.DictReader(handle, delimiter='\t').fieldnames


_UNSET = object()


def main_rows(source, columns, declared, seen, every=None):
    """main_filter's main rows, one at a time: source() gives the table's dict rows afresh (a file is read again
    rather than held; the subset rule reads it twice), columns its header. Once the rows are read, seen has `total`
    (every row) and `clause` (main_filter's clause). every(row), when given, sees every row, main or not.
    A `first` value is the first non-blank cell of the rows the earlier filters kept: the same row the list form finds,
    since a row before it has the column blank, and blank rows stay main rows either way."""
    filters = [[column, _UNSET if value == 'first' else str(value)]
               for column, value in (declared['rows'].items() if declared else []) if column in columns]
    subsets = None
    if declared and declared['rows'] and not filters and 'subset' in columns:
        subsets = main_subsets(list(dict.fromkeys(row['subset'] for row in source())))
    wanted = set(subsets or [])
    total = 0
    for row in source():
        total += 1
        if every is not None:
            every(row)
        main = True
        for rule in filters:
            cell = row[rule[0]]
            # 'first': the first value the column takes; rows where the column is blank (the dimension does
            # not apply to them, e.g. counts beside retention rows) stay main rows.
            if rule[1] is _UNSET and cell != '':
                rule[1] = cell
            if cell not in (rule[1], ''):
                main = False
                break
        if main and subsets is not None and row['subset'] not in wanted:
            main = False
        if main:
            yield row
    seen['total'] = total
    shown = [f"{column}={'' if value is _UNSET else value}" for column, value in filters]
    if subsets is not None:
        shown.append(f"subset={','.join(subsets)}")
    seen['clause'] = _clause(declared, shown) if declared and total else None


def _clause(declared, shown):
    parts = []
    if shown:
        parts.append('main rows ' + ', '.join(shown) + (f" ({declared['note']})" if declared.get('note') else ''))
    if declared['columns']:
        parts.append('main columns ' + ', '.join(declared['columns']))
    return '; '.join(parts) or None


def main_filter(rows, declared):
    """(main rows, clause) for dict rows under a `declaration`. The clause, e.g. "main rows branch=main,
    window_bp=500000 (note); main columns a, b", goes right after the row count, before the first FIRST_END,
    which is what the run reply's first layer shows. A table on disk: main_rows, without holding it."""
    if not declared or not rows:
        return rows, None
    seen = {}
    kept = list(main_rows(lambda: iter(rows), rows[0], declared, seen))
    return kept, seen['clause']


def count_line(total, kept, clause):
    """'N rows; main rows .... M main rows' — the main-result clause before the first FIRST_END (what
    mcp_server.deliverable_lines shows of a card). kept: the number of main rows."""
    line = row_count(total) + (f' ({EMPTY})' if not total else '')
    if clause:
        line += f'; {clause}{FIRST_END}' + (f'{kept} main rows' if kept < total else 'every row is a main row')
    return line


def _number(text):
    try:
        return float(text)
    except ValueError:
        return None


def _cell(text):
    """Four significant digits; integers and words as written."""
    value = _number(text)
    if value is None or not math.isfinite(value) or ('.' not in text and 'e' not in text.lower()):
        return text
    return format(value, '.4g')


def table_lines(path, declared):
    """Table, row count with the main-result clause, columns, and the main rows grouped by condition.
    A table without a condition column, or with too many main rows, gives its shape only."""
    columns, seen, kept, count = fields(path), {}, [], 0
    for row in main_rows(lambda: stream(path), columns, declared, seen):
        count += 1
        if count <= MAIN_ROWS:   # more than these give the shape only
            kept.append(row)
    lines = [f"### {path.name}: {count_line(seen['total'], count, seen['clause'])}", 'Columns: ' + ', '.join(columns)]
    if 'condition' not in columns or not count or count > MAIN_ROWS:
        return lines
    same = [c for c in columns if c != 'condition' and len({row[c] for row in kept}) == 1]
    if same and len(kept) > 1:
        lines.append('Same in every main row: ' + '; '.join(f'{c}={_cell(kept[0][c])}' for c in same if kept[0][c] != ''))
    shown = [c for c in columns if c != 'condition' and (c not in same or len(kept) == 1)]
    lines.append('Main rows by condition (4 significant digits): ' + ' | '.join(shown))
    for condition in dict.fromkeys(row['condition'] for row in kept):
        lines.append(f'condition={condition or "(empty)"}')
        lines += [' | '.join(_cell(row[c]) for c in shown) for row in kept if row['condition'] == condition]
    return lines


def delivered_objects(receipt, products):
    tables = receipt.get('delivery_tables', {})
    made = {part['object_id'] for name in products for part in tables.get(name, {}).get('parts', [])}
    return made | {info['object_id'] for info in products.values()}


def directory_jobs(receipt, products):
    """Completed jobs whose outputs are delivered in this directory (a long table's parts included)."""
    made = delivered_objects(receipt, products)
    return [job for job in receipt['steps'] if job['status'] == 'completed' and made & set(job['outputs'])]


def upstream_jobs(receipt, jobs, delivered):
    """The jobs plus the completed jobs upstream of them whose outputs no directory delivers
    (e.g. boundary calls feeding a comparison): their parameters are visible nowhere else.
    Two steps with the same operator, inputs and parameters make one object; a consumer is credited with the
    producer its own step reads (its `in` names that step), not with the other one."""
    from .compiler import input_refs
    makers = {}
    for job in receipt['steps']:
        if job['status'] == 'completed':
            for oid in job['outputs']:
                makers.setdefault(oid, []).append(job)
    reads = {}
    for step in receipt['expanded']:
        incoming = step.get('in') or {}
        refs = {ref for binding in (incoming.values() if isinstance(incoming, dict) else incoming) for ref in input_refs(binding)}
        reads[step['id']] = refs | {ref.rpartition('.')[0] for ref in refs}
    result, todo = list(jobs), list(jobs)
    while todo:
        consumer = todo.pop()
        for ids in consumer['inputs'].values():
            for oid in ids:
                producers = makers.get(oid, [])
                if len(producers) > 1:
                    producers = [job for job in producers if job['id'] in reads.get(consumer['id'], ())]
                for job in producers:
                    if job not in result and not delivered & set(job['outputs']):
                        result.append(job)
                        todo.append(job)
    return result


def _source(step, name, value, called):
    """request / template_default / dataset for one actual parameter: follow the template's own
    reference to a query parameter (a sweep variable is traced to the list parameter holding the value)."""
    raw = step.get('param_refs', {}).get(name)
    if not (isinstance(raw, str) and raw.startswith('$')):
        return 'template_default'
    ref = raw[1:]
    if ref in called:
        return SOURCES.get(called[ref]['from'], called[ref]['from'])
    for row in called.values():
        if isinstance(row['value'], list) and value in row['value']:
            return SOURCES.get(row['from'], row['from'])
    return 'template_default'


def step_bin_size(job, store):
    """The resolution(s) a job read, falling back to its bin_size parameter and then input binning."""
    reported = job.get('read_bin_size')
    if isinstance(reported, dict) and reported:
        return dict(sorted(reported.items()))
    if reported:
        return reported
    if isinstance(job['params'].get('bin_size'), int):
        return job['params']['bin_size']
    # A position set the engine derived (e.g. fixed loops for a depth draw) records binning with value None.
    sizes = {(store.get(oid).get('facts', {}).get('binning', {}).get('value') or {}).get('bin_size')
             for ids in job['inputs'].values() for oid in ids} - {None}
    return sizes.pop() if len(sizes) == 1 else sorted(sizes) or None


def _bins_to_bp(value, size):
    """Scale a bin count while keeping the reported resolution labels."""
    if isinstance(size, dict):
        return {sample: _bins_to_bp(value, read) for sample, read in size.items()}
    if isinstance(size, list):
        return [value * read for read in size]
    return value * size


def position_sources(receipt, store):
    """Where this run's position sets come from, for the first screen (R4/R5 11-19: a cooltools call was said to be
    "registered loop calls", and a call reused from an earlier run read as a new one). One row per step that makes a
    position set (an output type *_set) from inputs that hold none (a caller: cooltools dots, boundaries on an
    insulation track, the dataset's registered calls): its operator, the words its registration names it by
    (named_in_text), the samples, and the runs it was reused from (empty: computed in this run). One row per
    registered or caller-declared set a completed step reads, by name and with the steps reading it. Sets made from
    other sets (deduplication, union, a filter) are not sources."""
    specs = {step['id']: step.get('spec') or {} for step in receipt.get('expanded') or []}
    is_set = lambda part: str((part or {}).get('type') or '').endswith('_set')
    made, read = {}, {}
    # an earlier run's object taken as an input (D77): by the name the call gave it (else its id), with its run
    earlier = {r['object']: r for r in receipt.get('earlier_objects') or []}
    for job in receipt.get('steps') or []:
        if job.get('status') != 'completed':
            continue
        spec = specs.get(job['id']) or {}
        for oid in dict.fromkeys(i for ids in (job.get('inputs') or {}).values() for i in ids):
            name = (store.get(oid).get('provenance') or {}).get('external_set')
            if oid in earlier:
                name = earlier[oid].get('name') or oid
            if name:
                row = read.setdefault(name, {'set': name, 'type': store.get(oid).get('type'), 'read_by': [],
                                             **({'earlier_run': earlier[oid]['run'], 'object': oid} if oid in earlier else {})})
                row['read_by'] = list(dict.fromkeys(row['read_by'] + [job['id']]))
        if not any(map(is_set, (spec.get('outputs') or {}).values())) or any(map(is_set, (spec.get('inputs') or {}).values())):
            continue
        row = made.setdefault(job['id'], {'step': job['id'], 'operator': job.get('operator'),
                                          'named': next(iter(spec.get('named_in_text') or []), job.get('operator')),
                                          'samples': [], 'reused_from': []})
        for oid in job.get('outputs') or []:
            sample = ((store.get(oid).get('facts') or {}).get('sample') or {}).get('value')
            if sample and sample not in row['samples']:
                row['samples'].append(sample)
        if job.get('reused_from') not in (None, receipt.get('run_id'), *row['reused_from']):
            row['reused_from'].append(job['reused_from'])
    return list(made.values()) + list(read.values())


def parameter_rows(receipt, jobs, store):
    """[(step, param, value, source)]: actual parameters with their source, values a step computed
    (stats settings, e.g. a threshold estimated per sample), and the balancing that a named weight
    column of an input matrix carries (its registered attributes and the chromosomes balanced together).
    A value equal in every job of a step is one row; values that differ get one row per job."""
    steps = {step['id']: step for step in receipt['expanded']}
    called = {p['name']: p for p in receipt['how']['params']}
    by_step = {}
    for job in jobs:
        by_step.setdefault(job['id'], []).append(job)
    rows = []
    for sid, group in by_step.items():
        def label(job):
            if len(group) == 1:
                return sid
            sample = store.get(job['outputs'][0]).get('facts', {}).get('sample', {}).get('value') if job['outputs'] else None
            return f"{sid}[{sample or group.index(job)}]"
        values = {}
        # Definitions fixed in the operator's code (registered settings with fixed: true): one row per step.
        for name, spec in steps[sid].get('spec', {}).get('settings', {}).items():
            if spec.get('fixed'):
                values[(name, 'fixed')] = [(sid, spec['value'])]
        declared = steps[sid].get('spec', {}).get('params', {})
        for job in group:
            size = step_bin_size(job, store)
            if size is not None:
                values.setdefault(('bin_size_bp', 'computed'), []).append((label(job), size))
            effective, unused = job.get('effective_params', {}), job.get('unused_params', {})
            for name, value in job['params'].items():
                if name in unused:
                    value, source = 'not used: ' + unused[name], 'not_used'
                elif name in effective and effective[name] != value:
                    value, source = effective[name], 'computed'
                else:
                    source = _source(steps[sid], name, value, called)
                values.setdefault((name, source), []).append((label(job), value))
                # A parameter counted in bins also in bp, at this step's resolution.
                if (declared.get(name, {}).get('unit') == 'bins' and isinstance(value, int)
                        and (isinstance(size, int) or job.get('read_bin_size'))):
                    values.setdefault((name + '_bp', 'computed'), []).append((label(job), _bins_to_bp(value, size)))
            for name, value in job.get('settings', {}).items():
                values.setdefault((name, 'computed'), []).append((label(job), value))
            weight = job['params'].get('weight')
            for ids in job['inputs'].values():
                for oid in ids:
                    facts = store.get(oid).get('facts', {})
                    attributes = facts.get('weights', {}).get('value', {}).get(weight) if isinstance(weight, str) else None
                    if attributes is None:
                        continue
                    chroms = [c[0] for c in facts.get('reference', {}).get('value', {}).get('chroms', [])]
                    scope = (('balanced per chromosome on cis contacts only' if attributes.get('cis_only')
                              else 'balanced on all chromosomes together (trans contacts included)')
                             + f", applied to all {len(chroms)} chromosomes of the matrix: {','.join(chroms)}")
                    # Labelled by the input matrix: a merge balances several inputs.
                    where = f"{sid}[{facts.get('sample', {}).get('value', oid)}]"
                    values.setdefault(('balance.scope', 'dataset'), []).append((where, scope))
                    for key, item in attributes.items():
                        values.setdefault((f'balance.{key}', 'dataset'), []).append((where, item))
        # by name, so the table does not depend on which job of the step was read first, or on the key order of a job
        # copied from the step store (step-store replay pair, 11-20: the same rows in another order)
        for (name, source), seen in sorted(values.items(), key=lambda item: (item[0][0], item[0][1])):
            shown = {_literal(value) if not isinstance(value, str) else value for _, value in seen}
            if len(shown) == 1:
                rows.append((sid, name, shown.pop(), source))
            else:
                rows += list(dict.fromkeys((where, name, _literal(value) if not isinstance(value, str) else value, source)
                                           for where, value in seen))
    return rows


def parameters_table(rows):
    clean = lambda text: str(text).replace('\t', ' ').replace('\n', ' ')
    return 'step\tparam\tvalue\tsource\n' + ''.join('\t'.join(map(clean, row)) + '\n' for row in rows)


def summary_line(store, object_id):
    """The sentence an empty summary carries (measure_summary's fact `summary_line`: "no summary: none of <tables> was delivered"),
    or None for an object without one."""
    try:
        facts = store.get(object_id).get('facts') or {}
    except (FileNotFoundError, TypeError):
        return None
    return (facts.get('summary_line') or {}).get('value')


def directory_readme(receipt, destination, products, rows):
    """README of one step directory: its tables and columns, main rows by condition, and the
    complete actual parameters of the steps that wrote it. Run-wide facts are in the run README."""
    jobs = directory_jobs(receipt, products)
    steps = {step['id']: step for step in receipt['expanded']}
    folder = receipt['delivery_folder']
    directory = delivery_directory(next(iter(products)))
    lines = [f'# {Path(directory).relative_to(folder) if directory != folder else Path(folder).name}',
             f'The tables, columns and actual parameters of this step directory. The call parameters, methods, samples and checks of this run are written once, in {folder}/README.md.', '',
             '## Questions it can answer (rendered from the template coverage declaration)', 'The template has not registered a coverage declaration.', '',
             '## Tables (after the row count: the main rows and main columns the operator declares)']
    for name in sorted(products):
        path = destination / name
        if name.endswith('.tsv'):
            lines += table_lines(path, declaration(receipt, products[name]['operator'], header(path)))
        else:
            lines.append(f'### {path.name}')
    lines += ['', '## Methods and complete actual parameters of this step',
              'Below are the steps that wrote the files of this directory. A parameter with the same value in every step of one operator is written once; different values name their steps. '
              'parameters.tsv in this directory (step, param, value, source; source is request, template_default, dataset, '
              'computed (including values the operator actually used instead, e.g. balancing parameters inherited when like is bound), fixed (a definition fixed in the code, registered in the operator settings), '
              'or not_used (a parameter with no effect this time, the reason in the value)) lists the same parameters one row per step, plus upstream steps not delivered on their own (e.g. the threshold rule of the boundary calls and the threshold each sample actually got). '
              'bin_size_bp is the resolution of the step (bp); a parameter counted in bins has another row <param>_bp, the value times the resolution of the step (source computed).']
    verbs = {}
    for job in jobs:
        step = steps[job['id']]
        verb = step.get('operator', step.get('script', 'script'))
        spec = step.get('spec', {}) if 'operator' in step else step.get('method', {})
        sentence = job_method_sentence(spec, job) or spec.get('method') or NO_METHOD
        verbs.setdefault(verb, []).append((sentence, job))
    for verb, entries in verbs.items():
        ids = list(dict.fromkeys(job['id'] for _, job in entries))
        sentences = {}
        for sentence, job in entries:
            sentences.setdefault(sentence, []).append(job)
        if len(sentences) == 1:
            lines.append(f"**{verb}**: {next(iter(sentences))}")
        else:
            lines.append(f"**{verb}**:")
            counts = Counter(job['id'] for _, job in entries)
            for sentence, jobs_for_sentence in sentences.items():
                labels = [f"{job['id']}[{job['job']}]" if counts[job['id']] > 1 else job['id'] for job in jobs_for_sentence]
                lines.append(f"- {', '.join(labels)}: {sentence}")
        mine = [row for row in rows if any(row[0] == sid or row[0].startswith(sid + '[') for sid in ids)]
        # Rules fixed in the code are long text: named here, written out in parameters.tsv. Parameters
        # that had no effect are grouped by reason.
        fixed = list(dict.fromkeys(name for _, name, _, source in mine if source == 'fixed'))
        if fixed:
            lines.append('- Definitions fixed in the code (full text in parameters.tsv of this directory, source=fixed): ' + ', '.join(fixed))
        unused = {}
        for _, name, value, source in mine:
            if source == 'not_used':
                unused.setdefault(value, []).append(name)
        lines += [f"- {value}: {', '.join(dict.fromkeys(names))}" for value, names in unused.items()]
        mine = [row for row in mine if row[3] not in ('fixed', 'not_used')]
        # A value every step of the verb shares is written once; otherwise each value names its steps.
        for param in dict.fromkeys(row[1] for row in mine):
            groups = {}
            for step, name, value, source in mine:
                if name == param:
                    groups.setdefault((value, source), []).append(step)
            steps = next(iter(groups.values()))
            if len(groups) == 1 and {s.partition('[')[0] for s in steps} == set(ids):
                (value, source), = groups
                lines.append(f'- {param}={value} ({source})')
            else:
                lines.append(f'- {param}: ' + '; '.join(f"{value} ({source}): {', '.join(steps)}"
                                                        for (value, source), steps in groups.items()))
    from .result_rows import library_settings
    lines += [f"- Library setting ({verb}): {value}: {reason}" for (verb, value, reason) in library_settings(receipt['expanded'], jobs)]
    return '\n'.join(lines) + '\n'


RECORDS = ('receipt.json', 'provenance.json', 'index.json', 'engine-notes.md', 'cards.md')
NO_ROWS = 'no rows: the data and these settings gave none (not an error)'


def _short(version):
    """The 8-character prefix of a sha256 version: the citable short form (the full value is in the records)."""
    return str(version or '').removeprefix('sha256:')[:8] or 'unknown'


HEADLINE_CHARS = 240     # one answer line per result; the whole card is in cards.md
LIMITS_SHOWN = 8         # limits on the page; all of them: cards.md and detail(section='limits')


# What a job found out about its own run that the run goes on without (receipt dataset_notes, from the job's stats
# data_notes) and that is a limit of the answer, not a note on the inputs: the loop caller's chromosomes and resolutions
# that got no normalization vector or no calls (hiccups_loops), and an Arrowhead call with no domains. They begin with the
# tool that gave up. The asset set's cards read them through hicagent.asset_api.run_stated_limits.
RUN_STATED_LIMITS = ('Juicer pre ', 'HiCCUPS ', 'Arrowhead ')


def run_stated_limits(receipt):
    """The run's own statements of what it could not do, in the order the jobs said them."""
    return [note for note in receipt.get('dataset_notes') or [] if str(note).startswith(RUN_STATED_LIMITS)]


def _headline(name, head, measures):
    """One answer line of a result from the cards' structured headline (assets' cards() `headlines`: verdict words,
    the index reading, main table, primary)."""
    title = (measures.get(name) or {}).get('title') or name
    verdict, reading = head.get('verdict') or '', head.get('reading') or ''
    if not head.get('judged', True):
        title, verdict = title + ' (description, no test of change)', ''
    text = '; '.join(x for x in (verdict, reading) if x)
    if len(text) > HEADLINE_CHARS:
        text = text[:HEADLINE_CHARS].rsplit(' ', 1)[0] + ' …'
    return f'- **{title}**: {text}' if text else f'- **{title}**'


def _rows(path):
    if path.suffix != '.tsv' or not path.is_file():
        return None
    with path.open() as handle:
        return max(sum(1 for _ in handle) - 1, 0)


def _papers(library_root, keys):
    folder = Path(library_root) / 'references' / 'papers'
    if not keys:
        return {}
    import yaml
    return {key: yaml.safe_load((folder / f'{key}.yaml').read_text()) for key in keys if (folder / f'{key}.yaml').is_file()}


def run_readme(receipt, destination, store, query, library_root, measures=None):
    """The delivery's page for the person who asked (result/<query>/README.md): their question, the answer, what
    was not answered and what to give, how far to trust it, a methods paragraph from registered sentences, what to
    cite with one citable version, the files, and how to redo or change it. Machine records stay beside it.
    query: the template as run; measures: the measure registry ({measure: entry})."""
    from .failure import failure_banner
    from .gap_script import run_gap_hint
    from .planner.coverage import MODE
    measures = measures or {}
    folder = receipt['delivery_folder']
    title = query.get('title') or receipt['query']['name']
    banner = failure_banner(receipt)
    out = ([f'**{banner}**', ''] if banner else []) + [f'# {title}', '']
    out += ['## Your question', receipt.get('question') or query.get('question') or 'Not recorded for this run.', '']
    params = receipt['how']['params']
    values = {p['name']: p['value'] for p in params}
    samples = {}
    for job in receipt['steps']:
        if job['status'] != 'completed':
            continue
        for ids in job['inputs'].values():
            for oid in ids:
                identity = store.get(oid)
                facts = identity.get('facts', {})
                sample = facts.get('sample', {}).get('value')
                if sample is not None and identity.get('provenance', {}).get('kind') == 'dataset':
                    samples[str(sample)] = facts.get('condition', {}).get('value')
    by_condition = {}
    for name, condition in sorted(samples.items()):
        by_condition.setdefault(_literal(condition), []).append(name)
    data = f"Data: {receipt['dataset']}" + (f" ({len(samples)} samples: " + '; '.join(
        f"{', '.join(names)} {condition}" for condition, names in by_condition.items()) + ')' if samples else '')
    if values.get('chroms'):
        data += f"; chromosomes {', '.join(map(str, values['chroms']))}"
    out += [data + '.', '']

    # Answer: the verdict cards of the delivered measures, else the tables' declared main rows
    out.append('## Answer')
    cards = ((receipt.get('card_details') or {}).get('headlines') or {})
    from .delivers import delivered_measures
    delivered = delivered_measures(receipt.get('delivers') or [])
    heads = [(m, cards[m]) for m in delivered if m in cards]
    if heads:
        heads.sort(key=lambda h: not h[1].get('primary'))    # the primary results first
        out += [_headline(m, head, measures) for m, head in heads]
        main = next((head['table'] for _, head in heads if head.get('table')), None)
        if main:
            out.append(f'Main table: {main}')
        out += ['', 'Every number behind these lines, the ruler each verdict uses and all limits: cards.md.', '']
    else:
        products = {n: i for n, i in (receipt.get('delivery_info') or {}).get('files', {}).items()
                    if i['source'] != 'engine_record'}
        first = headline_lines(receipt, destination, products)
        out += (bounded(first, LEAD_LIMIT, 'the tables')[0].split('\n') if first else
                ['The results are the tables listed under Files.']) + ['']

    # Not answered: declared results this run did not deliver, the true reason and what would produce them
    missing = [c for c in receipt.get('checks') or [] if c.get('check') == 'delivered_tables' and c.get('result') == 'missing'
               and c.get('in_selection', True)]
    give = {row['measure']: row for row in receipt.get('will_not_produce') or []}
    from .planner.coverage import readme_lines
    short = readme_lines(receipt.get('coverage'))
    if missing or short:
        out.append('## Not answered')
        out += short + ([''] if short else [])
        grouped = {}
        for row in missing:
            grouped.setdefault(row.get('measure') or row.get('quantity'), []).append(row)
        for measure, rows in grouped.items():
            name = (measures.get(measure) or {}).get('title') or measure
            plan = give.get(measure) or {}
            plan_reason = '; '.join(plan.get('why') or [])
            recorded = [r.get('why') for r in rows]
            switch_off = plan.get('kind') == 'switch off'
            reasons = list(dict.fromkeys(
                NO_ROWS if why == MODE else why or (
                    'not delivered' if switch_off or row.get('producer_ran') else plan_reason or 'not delivered')
                for row, why in zip(rows, recorded)))
            # a table made from tables that came out empty repeats their reason: keep theirs
            root = [r for r in reasons if 'computed from tables made without' not in r]
            reasons = root or reasons
            line = f"**{name}**: not delivered ({'; '.join(r['table'] for r in rows)}): {'; '.join(reasons)}."
            # A measure-wide plan can list switches for several sibling outputs. Use switch advice
            # only when this line's missing tables record a switch as their own cause.
            at_run = (any(row.get('producer_ran') for row in rows) or
                      any(str(w).startswith(('unavailable: ', 'failed: ')) or 'failed by an internal fault' in str(w)
                          for w in recorded if w))
            switch_reasons = [re.match(r'switch off \(([^)]*)\)', str(why)) for why in recorded]
            if reasons != [NO_ROWS] and not at_run:
                if all(switch_reasons):
                    switches = list(dict.fromkeys(s.strip() for match in switch_reasons
                                                  for s in match[1].split(',') if s.strip()))
                    if switches:
                        line += f" To get it, set {', '.join(switches)} and ask the agent to run again."
                elif not switch_off and plan.get('fix'):
                    line += f" To get it: {plan['fix']}."
                elif not switch_off and plan.get('give'):
                    line += (f" To get it, give {', '.join(plan['give'])} and ask the agent to run again"
                             + ('; the results above do not change.' if plan.get('unchanged') else '.'))
            out += [line, run_gap_hint(receipt), '']

    # How far to trust it
    out.append('## How far to trust it')
    counts = Counter(c['result'] for c in receipt['checks'] if c.get('check') != 'delivered_tables')
    if counts:
        out.append('Checks on the inputs and steps: ' + ', '.join(f'{n} {k}' for k, n in sorted(counts.items())) + '.')
        out += list(dict.fromkeys(f"- {c['check']}: {c['result']}; {c.get('line') or 'no reason recorded'}"
                                  for c in receipt['checks'] if (c['result'] != 'pass' or c.get('summary'))
                                  and c.get('check') != 'delivered_tables'))
    else:
        out.append('No checks were recorded for this run; nothing is taken as passed.')
    out += [f"- {c['component']}: not run; {c['reason']}" for c in receipt.get('unavailable_components', [])]
    out += ['- ' + line for line in depth_lines(receipt, store)]
    limits = receipt['query'].get('limits') or []
    if limits:
        # limits written "(when X ...)" hold only under other settings; the page shows the ones that always hold
        always = [x for x in limits if not str(x).startswith('(when ')]
        out += ['', 'Limits of this analysis:', *('- ' + x for x in always[:LIMITS_SHOWN])]
        rest = len(limits) - min(len(always), LIMITS_SHOWN)
        if rest:
            out.append(f"- {rest} more (some hold only under other settings): cards.md, or ask the agent for "
                       f"detail(run_id={receipt['run_id']!r}, section='limits').")
    stated = run_stated_limits(receipt)
    if stated:
        out += ['', 'Stated by this run (what it could not do on this data):', *('- ' + note for note in stated)]
    out.append('')

    # Methods: registered sentences, in the order the steps ran
    out.append('## Methods')
    done = {}
    for job in receipt['steps']:
        if job['status'] == 'completed':
            done.setdefault(job['id'], []).append(job)
    sentences = []
    for step in receipt['expanded']:
        spec = step.get('spec', {}) if 'operator' in step else step.get('method', {})
        for job in done.get(step['id'], ()):
            sentence = first_sentence(job_method_sentence(spec, job) or spec.get('method') or '').strip()
            if sentence and sentence not in sentences:
                sentences.append(sentence if sentence.endswith('.') else sentence + '.')
    says = [str((measures.get(m) or {}).get('says') or '').strip() for m in delivered]
    text = ' '.join(x for x in says if x)
    if sentences:
        text += (' ' if text else '') + 'The steps, in the order they ran: ' + ' '.join(sentences)
    given = [p for p in params if p.get('from') == 'caller' and not p.get('unused')]
    if given:
        text += ' Values set for this run: ' + '; '.join(f"{p['name']} = {_literal(p['value'])}" for p in given) + '.'
    from .result_rows import library_settings
    differ = list(dict.fromkeys(value for (_, value, _) in library_settings(receipt['expanded'], receipt['steps'])))
    if differ:
        text += (' Library settings that differ from their default (the reason is in the step\'s README.md): '
                 + '; '.join(differ) + '.')
    software = next((line for line in (receipt.get('cards') or '').split('\n') if line.startswith('Software versions')), None)
    if software:
        text += ' ' + software.rstrip('.') + '.'
    out += [text.strip() or 'The steps register no method sentences.', '']

    evidence = [f"- {row['name']}: " + ', '.join(f"{item['name']} ({item['origin']}, {item['revision']})"
                                                  for item in row['supporting_definitions'])
                for row in receipt['outputs'] if row.get('supporting_definitions')]
    if evidence:
        out += ['## Definitions behind each output', *evidence, '']

    # Cite
    out.append('## Cite')
    papers = _papers(library_root, receipt.get('papers') or [])
    out += [f"- {p['cite']}" + (f" doi:{p['doi']}" if p.get('doi') else '') for p in papers.values()] or [
        '- No literature is registered for the measures of this run.']
    release = ', '.join(f"{e['name']} {e['release']}" for e in receipt.get('asset_sets') or []) or None
    commit = receipt.get('engine_commit')
    version_line = (f"HiCAgent engine {receipt.get('engine_version') or 'unknown'}"
                    + (f" (commit {commit[:12]}{'+changes' if commit.endswith('+changes') else ''})" if commit and commit != 'unknown' else '')
                    + f"; analysis {receipt['query']['name']}, "
                    f"version {_short(receipt['query'].get('version'))}" + (f" (asset sets {release})" if release else ''))
    out += ['', f'This analysis, as one citable version: {version_line}.', '']

    # Files
    out.append('## Files')
    files = (receipt.get('delivery_info') or {}).get('files', {})
    quantities = {name: item['quantity'] for item in receipt.get('delivers') or []
                  for name in item.get('paths') or [item.get('path') or f"{folder}/{item['table']}"]}
    # the machine records this delivery wrote at its top (a set without cards has no cards.md, a product holding a
    # record's name keeps its file and the record is not written)
    info = receipt.get('delivery_info') or {}
    written = [*info.get('receipts', []), *info.get('provenance', []), *info.get('indexes', []),
               *info.get('cards_files', []), *(n for n, i in files.items() if i.get('source') == 'engine_record')]
    records = [r for r in RECORDS if f'{folder}/{r}' in written]
    # one line per step folder: what it holds and its main file; each folder's README.md lists every table
    folders = {}
    for name in sorted(n for n, info in files.items() if info['source'] != 'engine_record'):
        rel = Path(name).relative_to(folder)
        folders.setdefault(rel.parts[0] if len(rel.parts) > 1 else '', []).append(name)
    for sub, names in folders.items():
        main = next((n for n in names if n in quantities), names[0])
        rows = _rows(destination / main)
        what = quantities.get(main) or Path(main).stem.replace('_', ' ')
        size = f" ({row_count(rows)})" if rows is not None else ''
        if len(names) == 1 or not sub:
            out += [f"- {Path(n).relative_to(folder)}: {quantities.get(n) or Path(n).stem.replace('_', ' ')}"
                    for n in names] if not sub else [f"- {Path(main).relative_to(folder)}: {what}{size}"]
        else:
            out.append(f"- {sub}/: {what}; main file {Path(main).name}{size}, {len(names)} files in all")
    out += ['- README.md and parameters.tsv in each folder: that folder\'s tables (each one, its rows and columns) '
            'and every parameter with its source.',
            *([f"- Records for software and maintainers: {', '.join(records)}."] if records else []), '']

    # Redo or change
    out.append('## Redo or change')
    if given:
        out.append('Values you set: ' + '; '.join(f"{p['name']} = {_literal(p['value'])}" for p in given) + '.')
    others = [p for p in params if p.get('from') != 'caller' and not p.get('unused')]
    if others:
        out.append(f'{len(others)} other settings took their defaults or the dataset\'s values; each folder\'s '
                   'parameters.tsv lists every value with its source.')
    example = next((p['name'] for p in others if isinstance(p['value'], (int, float)) and not isinstance(p['value'], bool)), None)
    out.append('To change a value, ask the agent' + (f', e.g. "rerun with {example} <new value>"' if example else '')
               + '. A changed run is delivered to a new folder; this one is kept.')
    out.append('')
    out.append(f"Run {receipt['run_id']} (analysis version {receipt['query'].get('version')}): give this id to the "
               "agent or a maintainer to find this run.")
    return '\n'.join(out) + '\n'


def scalar(value):
    if isinstance(value, float):
        return format(value, '.6g')
    if value is None:
        return 'NA'
    return str(value)


def describe(value, prefix=''):
    """Keep structured values readable without putting JSON inside a cell."""
    if isinstance(value, dict):
        lines = []
        for key, item in value.items():
            lines.extend(describe(item, f'{prefix}.{key}' if prefix else key))
        return lines
    if isinstance(value, list):
        if all(not isinstance(v, (dict, list)) for v in value):
            return [f'{prefix}: ' + (', '.join(map(scalar, value)) or 'none')]
        return [line for i, item in enumerate(value) for line in describe(item, f'{prefix}[{i + 1}]')]
    return [f'{prefix}: {scalar(value)}']


def bounded(lines, limit, path):
    text = '\n'.join(lines)
    if len(text) <= limit:
        return text, False
    footer = f'\nThe rest is in {path} (summary limited to {limit} characters).'
    if len(footer) > limit:
        return '', True
    end = text.rfind('\n', 0, limit - len(footer))
    return text[:max(0, end)] + footer, True


def header(path):
    with path.open() as stream:
        return stream.readline().rstrip('\n').split('\t')


def grouping_proposal(data):
    """{condition: {members, excluded}}; other JSON under the same name is not a proposal."""
    return isinstance(data, dict) and all(isinstance(v, dict) and isinstance(v.get('members'), list)
                                          and isinstance(v.get('excluded'), list) for v in data.values())


def table(path):
    with path.open() as stream:
        reader = csv.DictReader(stream, delimiter='\t')
        return reader.fieldnames, list(reader)


def source_registry(value):
    """Recognize a registry of source objects by structure, never by filename."""
    if not isinstance(value, dict):
        return None
    if 'object_id' in value and set(value) <= {'object_id', 'facts', 'path', 'uri'}:
        return [value['object_id']]
    result = []
    for item in value.values():
        ids = source_registry(item)
        if ids is None:
            return None
        result.extend(ids)
    return result


def scc_lines(rows, proposal):
    groups = {s: c for c, record in proposal.items() for s in record['members'] + record['excluded']}
    grouped = {}
    for row in rows:
        a, b = row['sample_a'], row['sample_b']
        if a >= b:
            continue
        ca, cb = groups.get(a, a), groups.get(b, b)
        key = f'within {ca}' if ca == cb else 'between ' + ' / '.join(sorted((ca, cb)))
        grouped.setdefault(key, []).append(float(row['scc']))
    first = rows[0]
    lines = [f"{row_count(len(rows))} (self pairs and both orders included); {first['method']}, resolution={first['bin_size']} bp, "
             f"chroms={first['chroms']}, h={first['h']}, max_dist={first['max_dist']}, aggregation={first['aggregation']}{FIRST_END}"]
    lines += [f'{name}: {min(values):.6g}-{max(values):.6g} ({len(values)} pairs)' for name, values in sorted(grouped.items())]
    return lines


SCC_COLUMNS = {'sample_a', 'sample_b', 'scc', 'method', 'bin_size', 'chroms', 'h', 'max_dist', 'aggregation'}
RANGE_COLUMNS = {'reference_range_position', 'metric', 'condition', 'value', 'reference_min', 'reference_max'}


def reference_range_table(columns):
    return RANGE_COLUMNS <= set(columns)


def conclusion_map(data):
    """{id: {statement, conditions[, judgment]}}, recognized by structure, never by filename."""
    return isinstance(data, dict) and bool(data) and all(isinstance(v, dict) and {'statement', 'conditions'} <= v.keys()
                                                         for v in data.values())


# A metric x value table is listed inline up to this many main rows (any other table up to TABLE_ROWS).
INLINE_ROWS = 100


def _named_card(columns):
    """Whether a table's columns pick one of card()'s named layouts (SCC pairs, reference range, matrix QC)."""
    names = set(columns)
    quality = any(c.endswith('.valid_fraction') and c.split('.')[0].isdigit() and c.split('.')[0] + '.has_weight' in names
                  for c in columns)
    return ({'chrom', 'sample_a', 'sample_b', 'scc'} <= names or SCC_COLUMNS <= names or reference_range_table(columns)
            or ('sample' in names and quality))


def card(path, relative, proposal, declared=None):
    # Cards follow a table's columns or a JSON's structure; anything else gets the generic summary.
    limit = CARD_LIMIT
    if path.suffix in ('.tsv', '.parquet'):
        if path.suffix == '.tsv':
            # The tables the named cards read are short (pairs, metrics, samples) and are read whole; every other
            # table gets the generic card, which reads it from disk and keeps only what it prints.
            columns = fields(path)
            rows = table(path)[1] if _named_card(columns) else None
        else:
            from .result_rows import table_rows
            columns, values, total = table_rows(path)
            rows = [dict(zip(columns, map(scalar, row))) for row in values]
            if total > len(rows):
                return dict(file=relative, text=f'{row_count(total)}{COLUMNS_MARK}' + ', '.join(columns) + FIRST_END
                            + 'The full values are in this file.', truncated=True)
        quality = sorted({c.split('.')[0] for c in columns if c.endswith('.valid_fraction')
                          and c.split('.')[0].isdigit() and c.split('.')[0] + '.has_weight' in columns})
        if {'chrom', 'sample_a', 'sample_b', 'scc'} <= set(columns):
            lines = [f"{row_count(len(rows))} (per chromosome, self pairs and both orders included){COLUMNS_MARK}" + ', '.join(columns) + FIRST_END]
            for chrom in sorted({row['chrom'] for row in rows}):
                values = [float(row['scc']) for row in rows if row['chrom'] == chrom and row['sample_a'] < row['sample_b']]
                lines.append(f'{chrom}: SCC {min(values):.6g}-{max(values):.6g} ({len(values)} pairs)')
        elif SCC_COLUMNS <= set(columns) and rows:
            lines = scc_lines(rows, proposal)
        elif reference_range_table(columns):
            limit = ANSWER_LIMIT
            counts = Counter(row['reference_range_position'] for row in rows)
            lines = ['Reference range position: above, below, or within the range (end points included); it only describes the spread of the complete reference group and is not a significance test.',
                     'Each metric keeps its reference_range_basis; with fewer than 2 reference members or a missing value the position is empty, the reason in reference_range_reason.',
                     f"{row_count(len(rows))}; position counts: " + ', '.join(f'{key}={counts[key]}' for key in ('above', 'below', 'within'))
                     + f", unclassified={counts['']}{FIRST_END}The full metrics and reference members are in this file.",
                     'Outside the reference range (metric | condition | value | [min, max] | position):']
            outside = [row for row in rows if row['reference_range_position'] in ('above', 'below')]
            lines += [f"{r['metric']} | {r['condition']} | {_cell(r['value'])} | [{_cell(r['reference_min'])}, {_cell(r['reference_max'])}] | {r['reference_range_position']}"
                      for r in outside] or ['None.']
        elif 'sample' in columns and quality:
            resolutions = sorted(quality, key=int)
            lines = ['QC = the fraction of bins with a finite value in the existing weight column; checked at every available resolution and chromosome of each mcool; coverage is not sequencing depth.']
            headings = ['sample'] + [f'{int(res)//1000}kb finite weight' for res in resolutions]
            lines += [' | '.join(headings), ' | '.join(['---'] * len(headings))]
            for row in rows:
                values = []
                for res in resolutions:
                    coverage = f"{float(row[res+'.valid_fraction']):.2%}"
                    values.append(coverage if row[res+'.has_weight'] == 'True' else coverage + ' (no weight)')
                lines.append(' | '.join([row['sample'], *values]))
            for key in ('storage_mode', 'count_dtype'):
                seen = sorted({row[f'{res}.{key}'] for row in rows for res in resolutions if f'{res}.{key}' in row})
                if seen:
                    lines.append(f'{key} (all samples, all resolutions): ' + ', '.join(seen))
            lines.append(f'The full check columns (per-chromosome coverage, count sum (sum), nonzero pixels (nnz), usable_for and others) are kept in {path.name}.')
        else:
            # The verb's main-result declaration goes before the first FIRST_END of the row-count line,
            # the part the run reply's first layer shows; the rows listed are the main ones.
            seen, kept, n = {}, [], 0
            signal_bins = {'chrom', 'start', 'end', 'signal', 'value'} <= set(columns) and (
                'covered_bp' in columns or {'reference_pc1', 'pc1'} <= set(columns))
            covered = 0
            ranges = {'outside_reference_range', 'condition', 'metric'} <= set(columns)
            counts, conditions, metrics = Counter(), set(), set()
            source = (lambda: stream(path)) if rows is None else (lambda: iter(rows))
            for row in main_rows(source, columns, declared, seen):
                n += 1
                if signal_bins and row['value'] and row['value'].lower() not in ('na', 'nan', 'inf', '-inf'):
                    covered += 1
                if n <= INLINE_ROWS:
                    kept.append(row)
                if ranges:
                    counts[row['outside_reference_range']] += 1
                    conditions.add(row['condition'])
                    metrics.add(row['metric'])
            count = count_line(seen['total'], n, seen['clause'])
            if n > TABLE_ROWS and not ('metric' in columns and 'value' in columns and n <= INLINE_ROWS):
                lines = [count + ', not shown inline' + COLUMNS_MARK + ', '.join(columns) + FIRST_END + 'The full values are in this file.']
            else:
                separator = '\t' if 'metric' in columns and 'value' in columns else ' | '
                lines = [count + '; each column header is listed once; values keep the precision of the delivered file' + FIRST_END,
                         separator.join(columns), separator.join(['---'] * len(columns))]
                lines += [separator.join(row[c] for c in columns) for row in kept]
            if signal_bins and n:
                lines[0] = f"Signal coverage {covered / n:.1%} of rows ({covered:,}/{n:,}). " + lines[0]
            if ranges:
                lines.append(f"{len(conditions)} conditions, {len(metrics)} metrics; reference range classes: "
                             + ', '.join(f'{key}={counts[key]}' for key in ('above','below','within')) + '.')
    elif path.suffix == '.json':
        data = json.loads(path.read_text())
        sources = source_registry(data)
        if sources:
            lines = [f'{len(set(sources))} source objects; the full identities, paths and facts are kept in this file; the source index gives one record per ID and does not inline repeated sources.']
        elif conclusion_map(data):
            limit = ANSWER_LIMIT
            lines = []
            for cid, conclusion in data.items():
                lines.append(cid + ': ' + conclusion['statement'])
                if 'judgment' in conclusion:
                    lines.append('Judgment: ' + conclusion['judgment'])
                lines.extend(describe(conclusion['conditions'], 'values'))
            lines.append(f'The full text of each conclusion is in {path.name}; the actual parameters and sources are in provenance.json at the top of this run directory.')
        elif isinstance(data, list) and data and all(isinstance(row, dict) and 'check' in row for row in data):
            groups = {}
            for row in data:
                groups.setdefault(row['check'], []).append(row)
            lines = []
            for name, checks in groups.items():
                results = Counter(str(r.get('result', r.get('converged', r.get('passed', 'no pass state declared')))) for r in checks)
                lines.append(f'{name}: {len(checks)} items; ' + ', '.join(f'{k}={v}' for k,v in results.items()))
                for key in dict.fromkeys(k for r in checks for k in r):
                    if key in ('check', 'result', 'converged', 'passed', 'sample', 'seed'):
                        continue
                    values = [r[key] for r in checks if key in r and type(r[key]) in (int, float)]
                    if values:
                        lines.append(f'{key}: {min(values):.6g}-{max(values):.6g}')
                for row in checks:
                    if row.get('converged') is False or row.get('result') in ('mismatch', 'failed', 'unchecked'):
                        lines.extend(describe(row, 'to_review'))
            lines.append('The full check units, sampling seeds and support counts are in this file; a record without a state does not count as passed.')
        else:
            lines = describe(data) or ['Empty (no entries).']
    elif path.suffix in ('.bed', '.bedpe'):
        count = sum(1 for _ in path.open())
        lines = [f'{count} intervals, BED0 half-open, no header; the assembly is in the input identity scope of notes.md.']
    elif path.suffix in ('.md', '.txt', '.html'):
        lines = path.read_text().strip().splitlines()
    else:
        lines = [f'{path.stat().st_size} bytes; {path.suffix.lstrip(".")} file, open when needed.']
    text, truncated = bounded(lines, limit, relative)
    return dict(file=relative, text=text, truncated=truncated)


_CARDS = {}


def attach_delivery_summary(receipt, destination):
    files = receipt['delivery_info']['files']
    proposal_name = next((n for n in files if n.endswith('/grouping_proposal.json')), None)
    proposal = json.loads((destination / proposal_name).read_text()) if proposal_name else {}
    proposal = proposal if grouping_proposal(proposal) else {}
    cards = []
    groups = receipt['delivery_info'].get('output_groups', {})
    grouped_files = {name for group in groups.values() for name in group['files']}
    for name, group in groups.items():
        cards.append(dict(file=group['manifest'],
                          text=f"{name}: " + (f"{group['count']} per-sample outputs" if group.get('per_object', True) else 'one output object')
                          + f"; list in {group['manifest']}.", truncated=False))
    # Source records are addressed by ID, never inlined into the answer.
    names = [n for n in sorted(files) if not any(p.endswith('-records') for p in Path(n).parts)
             and files[n].get('source') != 'engine_record' and n not in grouped_files]
    answers = {n for n in names if n.endswith('.tsv') and reference_range_table(header(destination / n))}
    names.sort(key=lambda n: n not in answers)
    remaining = 18000
    for index, name in enumerate(names):
        path = destination / name
        if name in receipt.get('source_indexes', {}):
            record = receipt['source_indexes'][name]
            item = dict(file=name, text=f"Source index: {len(record['sources'])} shared IDs; methods in {record['methods_path']}; "
                        "read the file a sources entry points to by its ID.", truncated=False)
        else:
            # A card depends only on the file's bytes, its name, the proposal and the verb's main-result
            # declaration; a file delivered unchanged by an earlier run in this process is not parsed again.
            declared = declaration(receipt, files[name].get('operator'), header(path) if path.suffix == '.tsv' else [])
            key = (name, files[name]['sha256'], json.dumps(proposal, sort_keys=True), json.dumps(declared, sort_keys=True))
            if key not in _CARDS:
                _CARDS[key] = card(path, name, proposal, declared)
            item = dict(_CARDS[key])
        budget = min(ANSWER_LIMIT if name in answers else CARD_LIMIT, remaining)
        item['text'], cut = bounded(item['text'].splitlines(), budget, name)
        item['truncated'] |= cut
        remaining -= len(item['text'])
        cards.append(item)
    receipt['deliverables'] = cards
    # Completed jobs and their registered metadata are the authority, including reuse.
    from .result_rows import _used_methods, library_settings
    methods = _used_methods(receipt['expanded'], receipt['steps'], by_sentence=True)
    settings = library_settings(receipt['expanded'], receipt['steps'])
    lines = ['Execution checks in the receipt (each kept as pass/mismatch/unchecked; unchecked is never written as passed):']
    checks = Counter((c['check'], c['result'], c.get('line', '')) for c in receipt['checks'])
    lines += [f'{name}: {result}; {line} ({count} in the receipt)' for (name, result, line), count in checks.items()]
    validation = next((n for n in files if n.endswith('/validation.json')), None)
    if validation:
        lines.extend(describe(json.loads((destination / validation).read_text()), 'delivery_validation'))
    for record in receipt.get('source_indexes', {}).values():
        lines.extend(f'{mid}: {json.dumps(method, ensure_ascii=False, separators=(",", ":"))}' for mid, method in record['methods'].items())
    for (name, sentence), entry in methods.items():
        if name.startswith('deliver_') or name == 'assemble_overview':
            continue
        lines.append(f"{name}: {sentence}")
        lines.extend(describe(entry['params'], 'actual_params'))
        lines.extend(f'Library setting: {value}: {reason}' for (verb, value, reason) in settings if verb == name)
    from .conversion import methods_lines
    lines.extend(methods_lines(receipt.get('conversions') or []))
    for track in [*receipt.get('gc_tracks', []), *receipt.get('composition_tracks', [])]:
        kind = track.get('track', 'GC')
        lines.append(f"{kind} track for {track['assembly']} at {track['bin_size']} bp was {track['status']} using "
                     f"{track['method']}. FASTA sha256 {track['fasta_sha256']}, track sha256 {track['sha256']}.")
    lines.append(f"Trace: query={receipt['query']['name']}, run={receipt['run_id']}, environment lock sha256={receipt['environment']}; "
                 "the file, sha256 and object ID of each card are in basis; the full operator metadata is in the receipt's expanded.")
    # Full text: the run return is layered (methodology comes on request via detail), and a cap here dropped actual parameters.
    receipt['methodology'] = dict(title='Methods and checks done', text='\n'.join(lines), truncated=False)
    parameters = {p['name']: p['value'] for p in receipt['how']['params']}
    if proposal_name:
        receipt['judgment'] = {'text': ('Exclusions, keeps and review reasons can be judged by the agent and filled back: keep the parameters of this run, '
                                        'set params.proposal={condition: {members: [samples], excluded: [samples], reason: reason}} and run the same query again. '
                                        'Only the delivery is redone; QC, SCC and clustering are reused. The current grouping is a suggestion; '
                                        'after the user confirms, pass confirmed_groups in the next step.'), 'parameter': 'proposal'}
    elif 'proposal' in parameters:
        receipt['judgment'] = {'text': ('Keep the parameters of this run, set params.proposal={conclusion id: a one-sentence judgment or review note} '
                                        'and run the same query again; only the conclusion text and the delivery change, the measurements are reused. '
                                        'Confirm members with params.confirmed_groups and exclude samples with params.exclude_samples; '
                                        'changing members summarises the affected results again.'), 'parameter': 'proposal'}
    else:
        receipt['judgment'] = {'text': 'This query delivered the listed files as declared; the choices and sources are in the call parameters and basis.'}
    # The cards replace packed JSON-in-TSV previews for delivered products.
    for output in receipt['outputs']:
        output.pop('table', None)
