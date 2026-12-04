"""measure(), compare(), query(): the three calls. Composition is plain Python in the caller's script or in a verified
query; there is no plan and no compile step.

Inputs of a measure are bound explicitly by the caller:
  map        built from the dataset and `resolution` for each sample (the registry's file; its layer must exist);
  any other  a MeasureResult of a per-sample measure (each sample gets its own table), a MeasureResult of a group
             measure (its one table, for every sample), a path (for every sample), or {sample: path}.
Parameters: the measure's YAML default unless the caller sets one; an unknown name or a value outside `choices` is
refused with the list of what is allowed. Every value and whether it was a default goes into the ledger and the card."""
import csv
import hashlib
import io
import importlib.util
import json
import os
import re
import threading
from dataclasses import dataclass, field
from pathlib import Path

from hicrun import catalog, config, ledger, page, result as rs, runlog
from hicrun.describe import param_entry
from hicrun.data import Dataset, Sample, dataset as load_dataset
from hicrun.run import JobResult, PlanOnly, run_job, run_many

CARD_ROWS = 40


class MeasureError(ValueError):
    pass


def _check_choice(name, key, entry, value):
    """Refuse a value outside the parameter's choices (a list passes: it names chromosomes or several values), with
    the default and each value's when-to-use text as describe prints them."""
    choices = entry.get('choices') if isinstance(entry, dict) else None
    if not choices or value in choices or isinstance(value, list):
        return
    told = param_entry(key, entry)
    raise MeasureError(f'{name}: {key}={value!r} is not one of {choices}. '
                       + '; '.join([f'{entry.get("default")!r} (default): {told.get("source") or ""}'.rstrip(': ')]
                                   + [f'{v!r}: {t}' for v, t in told['alternatives'] if t]))


def _resolve_params(record, given):
    spec = record.get('parameters') or {}
    unknown = sorted(set(given) - set(spec))
    if unknown:
        raise MeasureError(f'{record["name"]}: unknown parameter(s) {unknown}; parameters are: '
                           + '; '.join(f'{k} (default {v.get("default")!r})' for k, v in spec.items()))
    resolved, changed = {}, {}
    for key, entry in spec.items():
        value = given.get(key, entry.get('default'))
        if key in given:
            _check_choice(record['name'], key, entry, value)
        if entry.get('type') == 'int' and value is not None and value not in ('finest', 'coarsest', 'nearest'):
            value = int(value)
        if entry.get('type') == 'float' and value is not None:
            value = float(value)
        if entry.get('type') == 'bool' and isinstance(value, str):
            value = value.strip().lower() in ('1', 'true', 'yes', 'on')
        resolved[key] = value
        if key in given and given[key] != entry.get('default'):
            changed[key] = {'default': entry.get('default'), 'value': value}
    return resolved, changed


@dataclass
class MeasureResult:
    name: str
    record: dict
    params: dict
    changed: dict
    jobs: dict                      # label -> JobResult
    folder: Path
    dataset: Dataset = None
    per: str = 'sample'
    notes: list = field(default_factory=list)
    errors: list = field(default_factory=list)
    call: dict = field(default_factory=dict)          # how it was called (to redo it on equal-depth maps)
    depth: dict = field(default_factory=dict)         # {sample: map_depth row} of the maps it read, directly or not
    equal_depth: list = field(default_factory=list)   # the equal-depth MeasureResults (one per draw), if drawn
    beside: list = field(default_factory=list)        # the registered reading beside the call (one MeasureResult), if any
    problems: list = field(default_factory=list)      # what needs action or a word in the answer (hicrun.result): the
                                                      # gates (hard kinds) and each 'depends on choice' as found
    choices: list = field(default_factory=list)       # the decisions of this call: changed, resolved, rules, decisions
    readings: list = field(default_factory=list)      # the measure's main and beside readings with this call's values
    forks: list = field(default_factory=list)         # records (hicrun.page): each 'depends on choice' as an open fork
                                                      # (F1..Fk under Result), each beside reading that agrees
    text: str = ''                                    # the call's result file (RESULT.md), as printed
    card_lines: list = field(default_factory=list)    # lines of the card for people (units, weights, depth, ...)
    entry: int = None                                 # its run log line number, when the agent made the call

    def tables(self, table=None):
        """{label: path} of one output table (the first declared output by default)."""
        table = table or next(iter(self.record.get('outputs') or {'out': None}))
        return {label: Path(job.tables[table]) for label, job in self.jobs.items() if table in job.tables}

    def table(self, table=None, label=None):
        paths = self.tables(table)
        if label is None:
            if not paths:
                raise MeasureError(f'{self.name} has no table {table or ""}: '
                                   + ('; '.join(e.splitlines()[0] for e in self.errors[:3]) if self.errors
                                      else 'no job wrote it (see the card)') + f'; card {self.folder}/CARD.md')
            if len(paths) != 1:
                raise MeasureError(f'{self.name} has one table per sample; give label= (one of {list(paths)})')
            return next(iter(paths.values()))
        return paths[label]

    @property
    def values_path(self):
        return self.folder / 'values.tsv'

    def values(self):
        if not self.values_path.exists():
            return []
        with self.values_path.open() as handle:
            return list(csv.DictReader(handle, delimiter='\t'))

    def card(self):
        return (self.folder / 'CARD.md').read_text()

    def evidence(self, row, column=None):
        """(apart, text) of one row of values() for a reading of this measure (the main reading, or the reading of
        `column`): whether this call's own spread sets its value apart from 0, the same evidence the result file
        reads (block evidence of a declared test first; an exact test is a description). A query reads its steps'
        rows with it, so its answer and the steps' results judge a count alike."""
        return rs.row_evidence(self.record, row, list(self.jobs.values()), column)

    @property
    def result_path(self):
        return self.folder / 'RESULT.md'

    @property
    def gates(self):
        """The problems of a hard kind (hicrun.page.HARD): the call's Problems section."""
        return [p for p in self.problems if p['kind'] in page.HARD]

    @property
    def status(self):
        return page.status(self.gates, self.forks, failed=bool(self.jobs) and len(self.errors) == len(self.jobs))

    def __repr__(self):
        return (f'MeasureResult({self.name}: {self.status}; {len(self.jobs)} job(s); result file {self.result_path}'
                + (f'; run log line {self.entry}' if self.entry else '') + ')')


def _named_inputs(record):
    """Inputs whose description starts with 'named files': a dict {name: file} given to every job as it is (not one
    file per sample)."""
    return {k for k, v in (record.get('inputs') or {}).items() if str(v).lower().startswith('named files')}


def _content_inputs(record):
    """Inputs whose description says 'by content': the file is bound as a copy named by its content (see `_by_content`),
    so a job's key follows what the file holds, not the folder of the call that wrote it. A mask made by one job over a
    call's maps (common_mask) is read by each map's own job this way: that job is reused while the mask is the same,
    whatever other maps made it."""
    return {k for k, v in (record.get('inputs') or {}).items() if 'by content' in str(v).lower()}


def _by_content(path):
    """The file at `path` copied once to <work>/content/<sha256[:16]><suffix> (written once, never rewritten, so its
    size and time stay as the job key read them); that path."""
    src = Path(str(path))
    digest = hashlib.sha256(src.read_bytes()).hexdigest()[:16]
    dest = config.work() / 'content' / f'{digest}{src.suffix}'
    if not dest.is_file():
        dest.parent.mkdir(parents=True, exist_ok=True)
        tmp = dest.with_name(f'{dest.name}.{os.getpid()}.{threading.get_ident()}.tmp')
        tmp.write_bytes(src.read_bytes())
        os.replace(tmp, dest)
    return str(dest)


def _input_tables(record, key, value):
    """{sample: path} of the table a per-sample result gives as input `key`: the table the measure names for that input
    (`input_tables: {input: output table}`, when it reads another output than the first), else the first declared
    output. Only that file is bound into the job, so a recipe cannot read a table beside it."""
    table = (record.get('input_tables') or {}).get(key)
    paths = value.tables(table)
    if table and not paths:
        raise MeasureError(f'input {key}: {record.get("name", "this measure")} reads the {table} table of the given '
                           f'{value.name} result, which has none (its tables: '
                           f'{", ".join(value.record.get("outputs") or {}) or "none"})')
    return paths


def _bind_named(name, value):
    if not isinstance(value, dict) or not value:
        raise MeasureError(f'input {name} takes named files: a dict {{name: path}}, got {type(value).__name__}')
    return ({str(k): (str(v.table()) if isinstance(v, MeasureResult) else str(v)) for k, v in value.items()},
            f'{len(value)} named files ({", ".join(map(str, list(value)[:6]))})')


UNIT_CHOICES = "units='registry' (default), 'pooled', 'samples' or a registry field name"


def _unit_of(s, units='registry'):
    """The unit a sample counts as. units: 'registry' (the registered unit field; a registered pair member, or a library
    with no unit registered, is its own unit), 'pooled' (the replicate libraries of a condition with no registered unit
    form one unit), 'samples' (every library its own unit, registered unit fields ignored), or a registry field (a
    sample without it is its own unit)."""
    if units == 'registry':
        return s.unit
    if units == 'pooled':
        return s.pooled_unit
    if units == 'samples':
        return s.name
    return s.stratum(units) or s.name


def _unit_basis(s, units='registry'):
    if units == 'registry':
        return s.unit_basis
    if units == 'pooled':
        return s.unit_basis if s.pooled_unit == s.unit else 'pooled libraries (units=pooled)'
    if units == 'samples':
        return 'library (units=samples)'
    return f'registry field {units}' if s.stratum(units) else 'library (no value in that field)'


def _unit_line(samples, units='registry'):
    """The line on what n counts (card, run log entry). With no unit registered, n counts libraries: said with the way to change it."""
    if units != 'registry':
        basis = sorted({_unit_basis(s, units) for s in samples})
        return f'Units: units={units!r}, so n counts: {"; ".join(basis)}.' if samples else ''
    unregistered = {}
    for s in samples:
        if not s.unit_registered:
            unregistered.setdefault(s.condition, []).append(s.name)
    if not unregistered:
        return ''
    return ('Units: no biological unit is registered for ' + '; '.join(f'{c} ({len(v)} libraries)' for c, v in unregistered.items())
            + ', so each library counts as one unit and n counts libraries. If they are technical repeats or libraries of '
            "one source, a test over them overstates n (its p is too small): units='pooled' averages a condition's "
            "replicate libraries into one unit, units=<registry field> takes the unit from a field.")


def _unregistered_units_text(line):
    """The text of compare's units problem, from the unit line: said plainly that no unit is registered and that the
    libraries are counted as units (a run read an earlier wording as the registry having checked the libraries)."""
    m = re.match(r'Units: no biological unit is registered for (.*), so each library counts as one unit', line)
    if not m:
        return line.replace('Units: ', '', 1).split('. If they')[0] + '.'
    return (f'No unit is registered for {m.group(1)}: libraries are counted as units, so n is the number of libraries; '
            'the registry does not say whether they are independent biological replicates.')


def _finest_shared(record, samples):
    """`resolution: finest`: the finest layer every chosen sample has, at or above the parameter's `finest.min` (loops,
    stripes and region counts are read at the finest shared layer)."""
    if not samples:
        raise MeasureError(f'{record["name"]}: resolution finest needs the samples; give samples= or resolution=')
    shared = set.intersection(*[set(s.resolutions()) for s in samples])
    floor = int(((record.get('parameters') or {}).get('resolution', {}).get('finest') or {}).get('min', 0))
    usable = sorted(r for r in shared if r >= floor)
    if not usable:
        raise MeasureError(f'{record["name"]}: no layer of at least {floor} bp is shared by every sample '
                           f'(shared: {sorted(shared)}); give resolution=')
    return usable[0]


def _bind(name, value, sample_label):
    if isinstance(value, MeasureResult):
        if value.per == 'sample':
            paths = value.tables()
            if sample_label not in paths:
                raise MeasureError(f'input {name}: {value.name} has no table for {sample_label} (has {list(paths)})')
            return str(paths[sample_label]), f'{value.name} of {sample_label}'
        return str(value.table()), f'{value.name} ({", ".join(value.params.get("_members", [])) or "group"})'
    if isinstance(value, dict):
        return str(value[sample_label]), f'given table of {sample_label}'
    return str(value), f'given file {value}'


def _summary_rows(result, samples_by_label, *, column=None):
    spec = result.record.get('summary') or {}
    table = spec.get('table')
    cols = [column] if column is not None else spec.get('columns') or []

    def fields(row):
        return {c: row.get(c, '') for c in cols if column is None or c in row}
    rows = []
    for label, job in result.jobs.items():
        if job.error or table not in job.tables:
            continue
        with open(job.tables[table]) as handle:
            reader = list(csv.DictReader(handle, delimiter='\t'))
        sample = samples_by_label.get(label)
        units = result.call.get('units', 'registry')
        base = {'sample': label}
        if sample is not None:
            base.update(condition=sample.condition, unit=_unit_of(sample, units))
            for key in ('cohort', 'batch', 'series', 'replicate', 'paired_control', 'study_sample'):
                if sample.record.get(key) not in (None, ''):
                    base[key] = sample.record[key]
        # a group measure over one map writes one row naming its sample: take that name, not the job label
        if table == 'agreement' or len(reader) > 1 or (result.per == 'group' and reader and reader[0].get('sample')):
            for row in reader:
                label2 = row.get('sample', label)
                s2 = samples_by_label.get(label2)
                extra = {'sample': label2}
                if s2 is not None:
                    extra.update(condition=s2.condition, unit=_unit_of(s2, units))
                    for key in ('cohort', 'batch', 'series', 'paired_control'):
                        if s2.record.get(key) not in (None, ''):
                            extra[key] = s2.record[key]
                rows.append({**extra, **fields(row)})
        elif reader:
            rows.append({**base, **fields(reader[0])})
    return rows


def _write_tsv(path, rows):
    tmp = path.with_name(f'.{path.name}.{os.getpid()}.{threading.get_ident()}')
    _write_tsv_to(tmp, rows)
    os.replace(tmp, path)


def _write_tsv_to(path, rows):
    if not rows:
        path.write_text('')
        return
    keys = []
    for row in rows:
        keys += [k for k in row if k not in keys]
    with path.open('w', newline='') as handle:
        writer = csv.DictWriter(handle, fieldnames=keys, delimiter='\t', extrasaction='ignore')
        writer.writeheader()
        writer.writerows(rows)


def _fmt(value):
    try:
        x = float(value)
    except (TypeError, ValueError):
        return str(value)
    if x != x:
        return 'NaN'
    return f'{x:.4g}'


P_COLUMN = re.compile(r'^(p|q)(_|$)|_(p|q)$|^p_|_p_')
DEPTH_COLUMNS = ('cis_contacts', 'cis_ratio_a_over_b')
EQUAL = '_equal_depth'


def _p_line(record, cols):
    """The line naming what each p or q column of the summary counts (the measure's `p_counts`, else the
    column's description in `outputs`)."""
    declared = record.get('p_counts') or {}
    described = {}
    for table in (record.get('outputs') or {}).values():
        for col, text in ((table or {}).get('columns') or {}).items():
            for one in str(col).split('/'):
                described.setdefault(one.strip(), str(text))
    names = [c for c in cols if P_COLUMN.search(c) and not c.endswith(('_floor', '_counts')) and not c.startswith('n_')]
    names += [c for c in declared if c not in names]
    if not names:
        return ''
    parts = []
    for c in names:
        text = declared.get(c) or described.get(c)
        parts.append(f'{c} = {text}' if text else f'{c} = not declared (read the definition)')
    return 'p and q count: ' + '; '.join(parts) + '. A p over bins, genes, regions or shifts is not a p over biological units.'


def _atomic_text(path, text):
    tmp = path.with_name(f'.{path.name}.{os.getpid()}.{threading.get_ident()}')
    tmp.write_text(text)
    os.replace(tmp, path)


def _method_flags(result):
    """{note: [(job label, text)]} from the jobs' facts `method_flags`: what a job found that changes how the note's
    reading is read in this call (for example an off-centre permutation null), in job order."""
    flags = {}
    for job in result.jobs.values():
        for note, items in ((getattr(job, 'facts', None) or {}).get('method_flags') or {}).items():
            for text in ([items] if isinstance(items, str) else items):
                flags.setdefault(note, []).append((job.label, text))
    return flags


def _write_card(result, rows):
    """The measure card: a record of one call for people (judges, the portal, auditing). The definition text (says,
    cautions, robust reading, sources, limits) is on the asset definition page, so the card names it in one line."""
    r = result.record
    lines = [f'# {r.get("title", result.name)} ({result.name}): {result.status}', '',
             f'Definition: `hic describe {result.name} --detail`; the result file for the agent: {result.result_path}', '']
    if result.problems:
        lines += ['## Problems', *rs.problem_lines(result.problems, pointers=False), '']
    if result.choices:
        lines += ['## Choices', *[f'- {c["text"]}' for c in result.choices], '']
    shown = {k: v for k, v in result.params.items() if not k.startswith('_')}
    lines.append('Parameters: ' + ', '.join(f'{k}={v!r}' + (' (changed from default '
                                                          f'{result.changed[k]["default"]!r})' if k in result.changed else '')
                                            for k, v in shown.items()))
    if result.params.get('_inputs'):
        lines.append('Inputs: ' + '; '.join(f'{k}: {v}' for k, v in result.params['_inputs'].items()))
    if result.params.get('_resolved'):
        lines.append('Defaults resolved: ' + '; '.join(result.params['_resolved']))
    lines += [x for x in result.card_lines if x]
    lines.append('')
    if result.errors:
        lines += ['## Failed jobs', *[f'- {e.splitlines()[0]}' for e in result.errors], '']    # the first line has the reason
    if rows:
        cols = list(rows[0].keys())
        for row in rows[1:]:
            cols += [k for k in row if k not in cols]
        lines += [f'## Values ({len(rows)} rows; all in {result.values_path})', '', '| ' + ' | '.join(cols) + ' |',
                  '|' + '---|' * len(cols)]
        for row in rows[:CARD_ROWS]:
            lines.append('| ' + ' | '.join(_fmt(row.get(c, '')) for c in cols) + ' |')
        if len(rows) > CARD_ROWS:
            lines.append(f'| ... {len(rows) - CARD_ROWS} more rows in values.tsv |')
        lines.append('')
    notes = []
    for job in result.jobs.values():
        for note in job.notes:
            notes.append(f'{job.label}: {note}')
    notes += result.notes
    if notes:
        lines += ['## Facts to read', *[f'- {n}' for n in notes[:60]], '']
    lines += ['## Files', f'- per job: {result.folder}/jobs.tsv (job folders with out/ tables, facts in result.json, log.txt)',
              *([f'- depth per sample: {result.folder}/depth.tsv (map_depth)'] if result.depth else []),
              f'- definition: {r["_path"]}; recipe: {catalog.recipe_path(r)}', '']
    _atomic_text(result.folder / 'CARD.md', '\n'.join(lines))


# ------------------------------------------------------------------------------------------------------------- depth

def _size(bp):
    try:
        n = int(float(bp))
    except (TypeError, ValueError):
        return str(bp)
    return f'{n / 1e6:g} Mb' if n % 1_000_000 == 0 else f'{n / 1e3:g} kb' if n % 1000 == 0 else f'{n} bp'


def _count(x):
    try:
        return f'{float(x):.3g}'
    except (TypeError, ValueError):
        return str(x)


def _depth_job(s, uri, resolution, layered, draw):
    """One map_depth job: an mcool is read at its coarsest registered layer (its layers hold the same contacts) and its
    map resolution searched down to the layer the measure reads; a converted .hic, a .cool or a drawn map at that layer."""
    _, record = catalog.get('map_depth')
    params, _ = _resolve_params(record, {})
    if layered and not draw and s.map_kind() == 'mcool' and s.resolutions():
        uri, layer = s.map_uri(max(s.resolutions())), max(s.resolutions())
    else:
        layer = resolution
    params.update(resolution=int(layer) if str(layer).isdigit() else layer,
                  search_to_bp=int(resolution) if str(resolution).isdigit() else 0)
    return dict(measure='map_depth', label=s.name, recipe_name=record['recipe'], inputs={'map': uri}, params=params,
                references={}, image_name=record.get('image', 'custardpy-3.6.1'),
                context={'dataset': s.dataset.name if s.dataset else None, 'for': 'depth line'})


def _depth_rows(job):
    if job.error or 'depth' not in job.tables:
        return None
    with open(job.tables['depth']) as handle:
        row = next(csv.DictReader(handle, delimiter='\t'), None)
    if row is None:
        return None
    row = dict(row)
    row['chroms_table'] = job.tables.get('chroms', '')
    return row


def _depth_line(depth, resolution, samples_order):
    """The card's depth line: each sample's contacts and map resolution, and the depth ratio of the compared maps."""
    names = [n for n in samples_order if n in depth] or list(depth)
    if not names:
        return ''
    parts = []
    for n in names[:12]:
        d = depth[n]
        res = d.get('map_resolution_bp', '')
        at_finest = _is_number(res) and str(res) == str(d.get('finest_examined_bp'))
        res_text = (f'map resolution {"<= " if at_finest else ""}{_size(res)}' if _is_number(res) and float(res) == float(res) else
                    f'no examined size passes ({_size(d.get("finest_examined_bp"))}: '
                    f'{float(d.get("fraction_enough_at_finest_examined") or "nan"):.0%} of bins)')
        share = float(d['cis_share']) if _is_number(d.get('cis_share')) else float('nan')
        parts.append(f'{n} total {_count(d["total_contacts"])}, cis {_count(d["cis_contacts"])} ({share:.0%}), {res_text}')
    more = f'; ... {len(names) - 12} more in depth.tsv' if len(names) > 12 else ''
    cis = {n: float(depth[n]['cis_contacts']) for n in names if _is_number(depth[n].get('cis_contacts'))}
    ratio = ''
    if len(cis) >= 2 and min(cis.values()) > 0:
        hi, lo = max(cis, key=cis.get), min(cis, key=cis.get)
        ratio = f' Cis contacts from {_count(cis[lo])} ({lo}) to {_count(cis[hi])} ({hi}): depth ratio {cis[hi] / cis[lo]:.3g}.'
    finer = []
    if _is_number(resolution):
        for n in names:
            res = depth[n].get('map_resolution_bp')
            if not (_is_number(res) and float(res) == float(res) and float(res) <= float(resolution)):
                finer.append(n)
    finer_text = (f' The read layer {_size(resolution)} is finer than the map resolution of {", ".join(finer[:12])}.'
                  if finer else '')
    return ('Depth (raw contacts; map resolution = smallest stored bin size with >= 80 % of bins holding >= 1,000 '
            'contacts, Rao et al. 2014, searched down to the read layer; <= when the finest examined size passes): ' + '; '.join(parts) + more + '.' + ratio
            + finer_text)


def _bare_chrom(name):
    """A chromosome name without 'chr' (any case), with M and MT as MT: '1' and 'chr1' are one chromosome."""
    name = str(name)
    name = name[3:] if name.lower().startswith('chr') else name
    return 'MT' if name.lower() in ('m', 'mt') else name


def _targets(depth, names):
    """{chrom: lowest cis contacts among `names`} over the chromosomes every map has (map_depth chroms tables). A
    chromosome is matched with or without 'chr' (an archived map named '1' beside reprocessed ones named 'chr1'), and
    its target is given under every map's own spelling, so each map's draw finds its own names."""
    per = {}
    for n in names:
        path = depth[n].get('chroms_table')
        if not path:
            raise MeasureError(f'equal depth: no per-chromosome contacts for {n} (map_depth failed)')
        with open(path) as handle:
            per[n] = {_bare_chrom(r['chrom']): (r['chrom'], float(r['cis_contacts']))
                      for r in csv.DictReader(handle, delimiter='\t')}
    common = set.intersection(*[set(v) for v in per.values()])
    out = {}
    for c in common:
        low = int(min(per[n][c][1] for n in names))
        out.update({per[n][c][0]: low for n in names})
    return dict(sorted(out.items()))


def _redo_inputs(value, draw):
    """An input redone on the drawn maps when it was computed from maps; anything else as given."""
    if isinstance(value, MeasureResult) and value.depth and value.call:
        memo = draw.setdefault('_memo', {})
        if id(value) not in memo:
            call = value.call
            memo[id(value)] = measure(value.name, value.dataset, samples=call.get('samples'),
                                      cores_per_job=call.get('cores_per_job'),
                                      label=f'{call.get("label") or "x"}-equal-depth-s{draw["seed"]}',
                                      units=call.get('units', 'registry'), depth_draws=0, _draw=draw,
                                      **{k: _redo_inputs(v, draw) for k, v in call.get('given', {}).items()})
        return memo[id(value)]
    if isinstance(value, dict) and any(isinstance(v, MeasureResult) for v in value.values()):
        return {k: _redo_inputs(v, draw) for k, v in value.items()}
    return value


def _on_grid(value, size):
    """value as the nearest whole multiple of size, half a step rounded up (at least one step)."""
    size = int(size)
    return max(1, (2 * int(value) + size) // (2 * size)) * size


def _inputs_at(record, params, inputs_given, given):
    """A measure owns the settings of its inputs it declares in `inputs_at:` ({input: {input_param: own_param}}, or
    {input_param: {param: own_param, grid: <input_param that sets the step>}} to round to the input's bin grid): a
    given result made at another setting is made again at the measure's own, as the same job of the same measure (so
    reused when it was run before and shared with other callers). Updates inputs_given and given (so the equal-depth
    branch redoes the remade input); returns the card lines. An entry with `beside: <own_param>` also makes the input
    at that parameter's value (on the grid), handed to the recipe as `<input>_beside` and read beside the main one;
    the parameter at 0, or at the main value, makes none; an `<input>_beside` given (by the caller, or redone on the
    drawn maps of an equal-depth branch) is kept."""
    lines = []
    for key, spec in (record.get('inputs_at') or {}).items():
        value = inputs_given.get(key)
        if not isinstance(value, MeasureResult) or not value.call:
            continue          # tables given as paths: the recipe checks them
        lines += _remade(key, spec, value, params, inputs_given, given)
        lines += _beside_at(key, spec, params, inputs_given, given)
    return lines


def _remade(key, spec, value, params, inputs_given, given):
    """The input made again at the measure's own settings (see _inputs_at)."""
    lines = []
    want, said = {}, []
    for theirs, own in spec.items():
        own_name, grid = (own, None) if isinstance(own, str) else (own['param'], own.get('grid'))
        target = params[own_name]
        if grid and value.params.get(grid) not in (None, ''):
            target = _on_grid(target, value.params[grid])
        if str(value.params.get(theirs)) != str(target):
            want[theirs] = target
            grid_text = (f', {own_name}={params[own_name]} on the {_size(value.params[grid])} grid'
                         if grid and int(target) != int(params[own_name]) else '')
            said.append((theirs, own_name, target, value.params.get(theirs), grid_text))
    if not want:
        return lines
    c = value.call
    remade = measure(value.name, value.dataset, samples=c.get('samples'), cores_per_job=c.get('cores_per_job'),
                     label=c.get('label'), units=c.get('units', 'registry'), depth_draws=0,
                     **{**c.get('given', {}), **want})
    inputs_given[key] = given[key] = remade
    for theirs, own_name, target, old, grid_text in said:
        unit = _size if 'window' in theirs or theirs.endswith('_bp') else str
        lines.append(f'{key} ({value.name}) made again at {theirs}={unit(target)}{grid_text} (given: {unit(old)}); '
                     f'pass {own_name}={old!r} to compare at the given {theirs}'
                     + (f'; {len(remade.errors)} of its jobs failed' if remade.errors else ''))
    return lines


def _beside_at(key, spec, params, inputs_given, given):
    """The input made at a second setting (`beside:` in an inputs_at entry), as `<key>_beside` (see _inputs_at)."""
    lines, side_key = [], f'{key}_beside'
    value = inputs_given.get(key)
    if side_key in inputs_given or not isinstance(value, MeasureResult) or not value.call:
        return lines
    for theirs, own in spec.items():
        if not isinstance(own, dict) or not own.get('beside'):
            continue
        alt = params.get(own['beside'])
        if alt in (None, '', 0, '0'):
            continue
        grid = own.get('grid')
        if grid and value.params.get(grid) not in (None, ''):
            alt = _on_grid(alt, value.params[grid])
        main_value = value.params.get(theirs)
        if str(alt) == str(main_value):
            continue
        c = value.call
        side = measure(value.name, value.dataset, samples=c.get('samples'), cores_per_job=c.get('cores_per_job'),
                       label=c.get('label'), units=c.get('units', 'registry'), depth_draws=0,
                       **{**c.get('given', {}), theirs: alt})
        inputs_given[side_key] = given[side_key] = side
        unit = _size if 'window' in theirs or theirs.endswith('_bp') else str
        lines.append(f'{side_key} ({value.name}) made at {theirs}={unit(alt)} beside the {unit(main_value)} input and '
                     f'read beside it; pass {own["beside"]}=0 to skip it'
                     + (f'; {len(side.errors)} of its jobs failed' if side.errors else ''))
        break
    return lines


SETTING_COLUMNS = ('window_bp', 'bin_size', 'resolution', 'window', 'tolerance_bins')


def _merged_columns(rows, cols):
    """Summary columns that get an _equal_depth twin: numeric ones that are not settings (window, bin size)."""
    return [c for c in cols if c not in SETTING_COLUMNS and any(_is_number(r.get(c)) for r in rows)]


def _row_key(row, merged, names=()):
    # a group measure's row is labelled by its job (sample = 'group' or the call's label), not by a sample: not a key.
    # An empty value counts as absent: a registry field set on some samples only (replicate) is a key of those rows,
    # and a row read back from values.tsv carries it empty on the others. Sorted: a row built in memory and one read
    # back from values.tsv list their columns in different orders (paired_control set on one condition only)
    return tuple(sorted((k, str(v)) for k, v in row.items() if k not in merged and k not in DEPTH_COLUMNS
                        and EQUAL not in k and k != 'unit' and not (k == 'sample' and str(v) not in names)
                        and v is not None and str(v) != ''))


def _merge_equal(rows, branches, cols, names=()):
    """Add <column>_equal_depth beside each numeric summary column (the mean over draws; with several draws also
    _min/_max). `branches`: one list of value rows per draw; rows are matched on their other columns."""
    merged = _merged_columns(rows, cols)
    if not branches:
        return merged
    index = [{_row_key(r, merged, names): r for r in b} for b in branches]
    for row in rows:
        key = _row_key(row, merged, names)
        for c in merged:
            vals = [float(ix[key][c]) for ix in index if key in ix and _is_number(ix[key].get(c))]
            row[c + EQUAL] = sum(vals) / len(vals) if vals else ''
            if len(branches) > 1:
                row[c + EQUAL + '_min'], row[c + EQUAL + '_max'] = (min(vals), max(vals)) if vals else ('', '')
    return merged


def _add_depth_columns(rows, depth):
    for row in rows:
        s = row.get('sample')
        if s in depth and _is_number(depth[s].get('cis_contacts')):
            row['cis_contacts'] = depth[s]['cis_contacts']
        a, b = row.get('sample_a'), row.get('sample_b')
        if a in depth and b in depth and _is_number(depth[a].get('cis_contacts')) and float(depth[b]['cis_contacts']):
            row['cis_ratio_a_over_b'] = float(depth[a]['cis_contacts']) / float(depth[b]['cis_contacts'])
    return rows


def measure(name, ds=None, samples=None, cores_per_job=None, label=None, units='registry', depth_draws=None, _draw=None,
            _beside=None, **given):
    with runlog.call() as top:
        try:
            result = _measure(name, ds, samples, cores_per_job, label, units, depth_draws, _draw, _beside, **given)
        except PlanOnly as stop:
            if top:
                runlog.planned('measure', name, stop, label=label, call={
                    'dataset': getattr(ds, 'name', ds),
                    'samples': [getattr(s, 'name', s) for s in samples] if samples is not None else None,
                    'units': units, 'depth_draws': depth_draws, 'cores_per_job': cores_per_job, 'given': given})
            raise
        except Exception as exc:
            if top:
                runlog.failed('measure', name, exc, label=label)
            raise
        if top:
            result.entry = runlog.write('measure', name, result.status, result.result_path, label=label,
                                         problems=result.gates, choices=result.choices, forks=result.forks)
            runlog.show(result.text)
        return result


def _measure(name, ds=None, samples=None, cores_per_job=None, label=None, units='registry', depth_draws=None,
             _draw=None, _beside=None, **given):
    """Run a measure. Per-sample measures run one job per sample in parallel; group measures run one job.
    `samples`: names, Sample objects, or None (every sample of the dataset with a map). Inputs other than the map are
    keyword arguments named as in the measure's `inputs:` (see describe(name)).
    `units`: what one independent unit is for the measures that test or average over units ('registry' default: the
    registered unit field, else each library; 'pooled', 'samples' or a registry field, as in compare).
    `depth_draws`: equal-depth draws for a measure that reads maps (directly or through its inputs): every compared map
    is drawn per chromosome (cis) to the lowest cis contacts among them, rebalanced, and the measure redone; the
    results come beside the full-depth ones (<column>_equal_depth). Default: the measure's `depth_sensitive.draws`
    (0 when it has none).
    Registered feature files (registered_<role> inputs) are the full-depth reading when no equal-depth branch runs. When
    one runs, the branch computes its own reading on the drawn maps, so the full-depth reading is computed the same way
    (one method per comparison) and the registered files become a reading of their own beside it (result.beside; each
    of its jobs gets the call's tables as `beside_of`)."""
    kind, record = catalog.get(name)
    if kind != 'measure':
        raise MeasureError(f'{name} is a verified query: use query({name!r}, ...)' if kind == 'query' else
                           f'{name} is a method note: hic describe {name}')
    if isinstance(ds, str):
        ds = load_dataset(ds)
    call = {'samples': [s.name if isinstance(s, Sample) else s for s in samples] if samples is not None else None,
            'given': dict(given), 'label': label, 'units': units, 'cores_per_job': cores_per_job}
    input_names = set((record.get('inputs') or {}).keys())
    inputs_given = {k: given.pop(k) for k in list(given) if k in input_names and k != 'map'}
    if record.get('maps_with') and record['maps_with'] not in inputs_given:
        # an optional maps input read only beside another input (object_change reads maps with objects=)
        input_names -= {'maps'}
    if 'map' in given and input_names & {'map', 'maps'}:
        # the map is no keyword: hicrun binds each sample's registered map (converted, drawn) to its job
        raise MeasureError(
            f'{name}: map is not given by keyword: each job reads the contact map of a sample, so give the maps as '
            'samples=[...] (each sample\'s registered mcool, cool or .hic at resolution=; hicrun converts a .hic and '
            'draws equal-depth maps itself). A map file that is not registered is read as the map of a sample whose '
            "files name it: dataclasses.replace(s, record={**s.record, 'files': {'cool': {'path': <file>}}}) with "
            'resolution= its bin size')
    params, changed = _resolve_params(record, given)
    said = rs.refused(record, params)
    if said:
        raise MeasureError(f'{name}: {said}')
    remade = _inputs_at(record, params, inputs_given, call['given'])
    cores = cores_per_job or int((record.get('cost') or {}).get('cores', 1))
    recipe = record['recipe']
    image = record.get('image', 'custardpy-3.6.1')
    per = record.get('per', 'sample')
    sample_objs = []
    if samples is None and ds is not None and (per == 'sample' or input_names & {'map', 'maps'}):
        # no samples given: every registered sample with a map (said on the card's Inputs line)
        sample_objs = [s for s in ds.samples() if _has_map(s)]
    elif samples is not None:
        sample_objs = [s if isinstance(s, Sample) else ds.sample(s) for s in samples]
    references = {}
    notes = []
    problems, run_choices, card, why = [], [], {}, {}    # structure of this call (hicrun.result), rendered twice
    picked = _prefer_normalization(name, record, params, sample_objs, input_names)
    if picked:
        notes.append(picked)
    if params.get('resolution') in ('finest', 'coarsest', 'nearest'):
        which = params['resolution']
        params['resolution'] = (_finest_shared(record, sample_objs) if which == 'finest' else
                                _coarsest_shared(record, sample_objs) if which == 'coarsest' else
                                _nearest_shared(record, sample_objs))
        if which == 'nearest':
            which = f'nearest to {_nearest_target(record)} bp'
        layers = sorted(set.intersection(*[set(x.resolutions()) for x in sample_objs]))
        params['_resolved'] = params.get('_resolved', []) + [
            f'resolution {which} -> {params["resolution"]} bp (shared layers {layers}); give resolution= to read '
            'another layer']
    if ds is not None:
        for ref in record.get('references') or []:
            try:
                references[ref] = ds.reference_file(ref, params.get('resolution'))
            except FileNotFoundError:
                if ref == 'arms':
                    notes.append(f'assembly {ds.assembly} has no arms table in the references root, so regions are '
                                 'whole chromosomes (view chrom)')
                elif ref == 'gc':
                    notes.append(f'assembly {ds.assembly} has no GC table at {params.get("resolution")} bp in the '
                                 'references root; the recipe computes GC from the genome FASTA when one is registered '
                                 '(its facts say which source each chromosome used)')
                else:
                    raise
        if 'gc' in (record.get('references') or []) and 'gc' not in references and 'fasta' not in references:
            fasta = ds.fasta()      # GC from the sequence where the bin size has no GC table (keys with a table stay)
            if fasta is not None:
                references['fasta'] = fasta
    # the dataset's nuclear chromosomes reach each job only when it declares them (no other job or key moves)
    nuclear = ds.nuclear_chromosomes() if ds is not None else None
    job_extra = {'nuclear_chromosomes': nuclear} if nuclear else {}
    # how each sample's stored values are normalized (sample record, else the registration's defaults), when set
    map_norm = {s.name: s.map_normalization() for s in sample_objs if s.map_normalization()}
    jobs, labels = [], []
    bound_desc = {}
    uris = {}
    reads_maps = bool(input_names & {'map', 'maps'})
    if reads_maps and params.get('resolution') is None and 'resolution' in (record.get('parameters') or {}):
        raise MeasureError(f'{name}: give resolution= (the map layer it reads)')
    if reads_maps:
        uris, conv_notes, conv_problems = _map_uris(ds, sample_objs, params['resolution'], draw=_draw,
                                                    carried=_carried_weight(name, record, params))
        notes += conv_notes
        if not _reads_trans(record):
            # cis-only weights change no reading of a measure that reads cis contacts only: a Choices line (C11)
            for p in [p for p in conv_problems if p['object'] == 'genome-wide balancing']:
                conv_problems.remove(p)
                run_choices.append({'param': 'weights', 'value': 'cis-only', 'how': 'hicrun', 'default': None,
                                    'text': f'weights: cis-only ICE for {", ".join(p["items"])} (genome-wide ICE did '
                                            'not converge); cis readings unaffected'})
        problems += conv_problems
        sample_objs = [s for s in sample_objs if s.name in uris]
        if _draw is None:
            uris, winfo = _map_weights(ds, name, record, params, call['given'], sample_objs, uris, map_norm, job_extra)
            card['weights'] = winfo['line']
            problems += winfo['problems']
            run_choices += winfo['choices']
            if winfo['forced']:
                # hicrun, not the default, chose it: the card and the ledger say so like any changed parameter
                changed['balance_scope'] = {'default': record['parameters']['balance_scope'].get('default'),
                                            'value': 'cis-only'}
                why['balance_scope'] = winfo.get('why_forced')
    unit_of = lambda s: _unit_of(s, units)
    registered, reg_notes = _registered_features(name, record, input_names, sample_objs, _draw)
    notes += reg_notes
    spec = record.get('depth_sensitive') or {}
    draws = int(depth_draws) if depth_draws is not None else int(spec.get('draws', 0) or 0)
    beside, branch_ahead = {}, False
    own_hic = 'hic' in _optional_inputs(record) and any((s.record.get('files') or {}).get('hic') for s in sample_objs)
    if ((registered or own_hic) and _draw is None and _beside is None and draws and len(sample_objs) >= 2
            and reads_maps and record.get('depth_line', True) is not False):
        # will an equal-depth branch run? It reads drawn maps only, so the full-depth reading must read the same maps
        # the same way: no registered result, no .hic beside the cooler (the depth jobs are reused below)
        early = run_many([_depth_job(s, uris[s.name], params.get('resolution'), True, None) for s in sample_objs],
                         cores_per_job=cores)
        branch_ahead = _depths_differ({s.name: _depth_rows(j) for s, j in zip(sample_objs, early)})
    if branch_ahead and registered:
        beside, registered = registered, {}
        roles = sorted({k[len('registered_'):] for v in beside.values() for k in v})
        notes.append(f'{name}: the equal-depth branch computes its own {", ".join(roles)} reading on the drawn maps, '
                     'so the full-depth reading is computed the same way (one method at both depths: the equal-depth '
                     'reading uses the same caller as the full-depth reading); the '
                     f'registered {", ".join(roles)} files are read beside it as a reading of their own')
    if branch_ahead and own_hic:
        notes.append(f'{name}: the equal-depth branch reads the drawn maps, so the full-depth reading reads the maps they '
                     "are drawn from, not the samples' own .hic (one route at both depths); depth_draws=0 reads the .hic")
    if per == 'sample':
        for s in sample_objs:
            job_inputs = {}
            if 'map' in input_names:
                job_inputs['map'] = uris[s.name]
                if _draw is None:
                    notes += s.weight_notes(params['resolution'], params.get('weight', 'weight'))
            if 'hic' in input_names:
                # the sample's own .hic, also when a cooler is registered beside it (it is the map record or not);
                # an equal-depth branch reads the drawn map instead (the .hic is the full-depth file)
                rec = (s.record.get('files') or {}).get('hic')
                if rec and _draw is None and not branch_ahead:
                    job_inputs['hic'] = rec['path']
                elif 'hic' not in _optional_inputs(record):
                    raise MeasureError(f'{name}: sample {s.name} has no .hic in the registry'
                                       + (' (an equal-depth branch reads drawn maps)' if _draw is not None else ''))
            job_inputs.update(registered.get(s.name, {}))
            if _beside is not None:
                job_inputs['beside_of'] = _beside.get(s.name, {})
            for key, value in inputs_given.items():
                if key in _named_inputs(record):
                    job_inputs[key], bound_desc[key] = _bind_named(key, value)
                else:
                    job_inputs[key], bound_desc[key] = _bind(key, value, s.name)
                if key in _content_inputs(record):
                    job_inputs[key] = _by_content(job_inputs[key])
            missing = sorted(input_names - set(job_inputs) - _optional_inputs(record))
            if missing:
                raise MeasureError(f'{name}: inputs {missing} are not given; {record.get("inputs")}')
            jobs.append(dict(measure=name, label=s.name, recipe_name=recipe, inputs=job_inputs,
                             params={k: v for k, v in params.items() if not k.startswith('_')},
                             references=references, image_name=image, **job_extra,
                             **({'map_normalization': map_norm[s.name]} if s.name in map_norm else {}),
                             context={'dataset': ds.name if ds else None, 'condition': s.condition}))
            labels.append(s.name)
    else:
        job_inputs = {}
        if 'maps' in input_names:
            if not sample_objs:
                raise MeasureError(f'{name}: give samples= (the maps it reads)')
            strata_of = _strata_of(record, params, ds, sample_objs)
            job_inputs['maps'] = [{'label': s.name, 'path': uris[s.name], 'group': s.condition,
                                   'unit': unit_of(s), 'unit_basis': _unit_basis(s, units), 'pair_with': s.pair_with or '',
                                   **strata_of(s)}
                                  for s in sample_objs]
            if _draw is None:
                for s in sample_objs:
                    notes += s.weight_notes(params['resolution'], params.get('weight', 'weight'))
            bound_desc['maps'] = f'{len(sample_objs)} maps at {params["resolution"]} bp'
            params['_members'] = [s.name for s in sample_objs]
        for key, value in inputs_given.items():
            if isinstance(value, dict) and not isinstance(value, MeasureResult):
                job_inputs[key] = {k: (str(v.table()) if isinstance(v, MeasureResult) else str(v)) for k, v in value.items()}
                bound_desc[key] = ', '.join(f'{k}: {v.name if isinstance(v, MeasureResult) else v}' for k, v in value.items())
            elif isinstance(value, MeasureResult) and value.per == 'sample':
                paths = _input_tables(record, key, value)
                chosen = sample_objs or [ds.sample(l) for l in paths]
                strata_of = _strata_of(record, params, ds, [s for s in chosen if s.name in paths])
                job_inputs[key] = [{'label': s.name, 'path': str(paths[s.name]), 'group': s.condition, 'unit': unit_of(s),
                                    'unit_basis': _unit_basis(s, units), 'pair_with': s.pair_with or '', **strata_of(s)}
                                   for s in chosen if s.name in paths]
                bound_desc[key] = f'{value.name} of {len(job_inputs[key])} samples'
                params['_members'] = [x['label'] for x in job_inputs[key]]
            elif isinstance(value, list):
                job_inputs[key] = value
                bound_desc[key] = f'{len(value)} given tables'
            else:
                job_inputs[key], bound_desc[key] = _bind(key, value, None)
            if key in _content_inputs(record) and isinstance(job_inputs[key], str):
                job_inputs[key] = _by_content(job_inputs[key])
        missing = sorted(input_names - set(job_inputs) - _optional_inputs(record))
        if missing:
            raise MeasureError(f'{name}: inputs {missing} are not given; {record.get("inputs")}')
        tag = label or 'group'
        jobs.append(dict(measure=name, label=tag, recipe_name=recipe, inputs=job_inputs,
                         params={k: v for k, v in params.items() if not k.startswith('_')}, references=references,
                         image_name=image, context={'dataset': ds.name if ds else None}, **job_extra,
                         # a group job carries it only when every sample it reads says the same
                         **({'map_normalization': next(iter(set(map_norm.values())))}
                            if sample_objs and len(map_norm) == len(sample_objs) and len(set(map_norm.values())) == 1
                            else {})))
        labels.append(tag)
    params['_inputs'] = bound_desc
    if remade:
        params['_resolved'] = params.get('_resolved', []) + remade
    unit_samples = []
    if ds is not None and 'unit' not in str(record.get('per', '')):
        unit_samples = sample_objs or [ds.sample(n) for n in params.get('_members', []) if n in {x.name for x in ds.samples()}]
        card['units'] = _unit_line(unit_samples, units)
    # depth of every map this measure reads, run beside its own jobs (map_depth; reused within the work folder)
    depth_jobs = []
    if reads_maps and record.get('depth_line', True) is not False:
        depth_jobs = [_depth_job(s, uris[s.name], params.get('resolution'), True, _draw) for s in sample_objs]
    results_all = run_many(jobs + depth_jobs, cores_per_job=cores)
    results, depth_results = results_all[:len(jobs)], results_all[len(jobs):]
    results, balance_note = _one_balance(record, per, jobs, results, params, call['given'], cores)
    if balance_note:
        notes.append(balance_note)
        # hicrun, not the default, chose it: the card and the ledger say so like any changed parameter
        changed['balance_scope'] = {'default': record['parameters']['balance_scope'].get('default'), 'value': 'cis-only'}
        why['balance_scope'] = balance_note.split(':', 1)[0] + ' had only per-chromosome ICE weights; one balancing for every map'
    for job in results:
        if not job.error and isinstance((job.facts or {}).get('weight_recovery'), dict):
            rec = job.facts['weight_recovery']
            attempts = rec.get('attempts') or []
            if attempts and not any(a.get('converged') and a.get('usable') for a in attempts):
                problems.append(rs.problem(
                    'balance', 'balancing', f'{job.label}: ICE did not converge after recovery ({rec.get("reason")}; '
                    f'{len(attempts)} attempts)' + _chroms_named(rec) + '.', 'balanced values of this map may be off',
                    'leave the chromosomes out with chroms=, or read another resolution=', items=[job.label]))
    depth = {}
    for s, job in zip(sample_objs if depth_jobs else [], depth_results):
        row = _depth_rows(job)
        if row is not None:
            depth[s.name] = row
        elif job.error:
            notes.append(f'{s.name}: contacts not counted (map_depth failed: {job.error.splitlines()[0]})')
    read_resolution = params.get('resolution')
    for value in list(inputs_given.values()) + [v for x in inputs_given.values() if isinstance(x, dict) for v in x.values()]:
        if isinstance(value, MeasureResult) and value.depth:
            for k, v in value.depth.items():
                depth.setdefault(k, v)
            read_resolution = read_resolution or value.params.get('resolution')
    # the result folder is named by everything that changes the numbers: inputs, parameters and references
    key = hashlib.sha256(json.dumps([j['inputs'] for j in jobs] + [params, {k: str(v) for k, v in references.items()},
                                                                   units, depth_draws] + ([nuclear] if nuclear else [])
                                                                   + ([map_norm] if map_norm else []),
                                    sort_keys=True, default=str).encode()).hexdigest()[:10]
    folder = config.work() / name / f'{label + "-" if label else ""}{key}'
    folder.mkdir(parents=True, exist_ok=True)
    result = MeasureResult(name, record, params, changed, dict(zip(labels, results)), folder, ds, per,
                           notes=sorted(set(notes)), errors=[r.error for r in results if r.error], call=call, depth=depth)
    order = [s.name for s in sample_objs] or params.get('_members', [])
    if card.get('weights'):
        params['_weights_line'] = card['weights']     # transitional: query code reads it for its report (people)
    if depth:
        card['depth'] = params['_depth_line'] = _depth_line(depth, read_resolution, order)   # the same, transitional
        _write_tsv(folder / 'depth.tsv', [{'sample': n, **{k: v for k, v in d.items() if k != 'chroms_table'}}
                                          for n, d in depth.items()])
    by_label = {s.name: s for s in (ds.samples() if ds else [])}
    rows = _summary_rows(result, by_label)
    _add_depth_columns(rows, depth)
    # equal-depth branch
    if _beside is not None:
        card['equal'] = ('Registered reading beside a call: the registered files are full-depth results of '
                                 'another run, read as they are (the call beside it carries the equal-depth branch).')
    elif _draw is None and depth and len(depth) >= 2:
        compared = [n for n in order if n in depth] or list(depth)
        differ = _depths_differ(depth, compared)
        if draws and differ:
            targets = _targets(depth, compared)
            for seed in range(draws):
                draw = {'targets': targets, 'seed': seed}
                branch = measure(name, ds, samples=call['samples'], cores_per_job=cores_per_job,
                                 label=f'{label or "x"}-equal-depth-s{seed}', units=units, depth_draws=0, _draw=draw,
                                 **{k: _redo_inputs(v, draw) for k, v in call['given'].items()})
                result.equal_depth.append(branch)
            cols = _merge_equal(rows, [b.values() for b in result.equal_depth],
                                (record.get('summary') or {}).get('columns') or [], set(by_label))
            errors = [e for b in result.equal_depth for e in b.errors]
            card['equal_columns'] = cols
            card['equal'] = (
                f'Equal depth (depth_draws={draws}; ' + (spec.get('source') or 'asked by the caller') + '): every map drawn '
                f'per chromosome (cis) to the lowest cis contacts among the {len(compared)} compared maps '
                f'({_count(sum(targets.values()))} cis contacts on {len(targets)} chromosomes; trans dropped), rebalanced '
                'cis, and the measure redone; ' + ', '.join(f'{c}{EQUAL}' for c in cols[:6]) + ' beside the full-depth '
                'columns' + (' (mean over draws, with _min/_max)' if draws > 1 else '') + '. Card: '
                + '; '.join(str(b.folder / 'CARD.md') for b in result.equal_depth)
                + (f'. {len(errors)} equal-depth job(s) failed (see that card)' if errors else '') + '.')
        elif spec and not differ:
            card['equal'] = 'Equal depth: not drawn, the compared maps hold the same cis contacts.'
        elif spec:
            card['equal'] = ('Equal depth: not drawn (depth_draws=0' + (f'; {spec["why_off"]}' if spec.get('why_off') else '')
                                     + '). depth_draws=1 draws every compared map to the lowest cis contacts and redoes '
                                     'the measure beside the full-depth one.')
    elif _draw is not None:
        card['equal'] = (f'Equal-depth reading: maps drawn per chromosome (cis) to the lowest cis contacts among '
                                 f'the compared maps (seed {_draw["seed"]}), rebalanced cis; trans dropped.')
    if beside:
        side = measure(name, ds, samples=call['samples'], cores_per_job=cores_per_job, label=f'{label or "x"}-registered',
                       units=units, depth_draws=0, _beside={r.label: r.tables for r in results if not r.error},
                       **call['given'])
        result.beside.append(side)
        lines = [f'{j.label}: {j.facts["beside"]}' for j in side.jobs.values() if not j.error and j.facts.get('beside')]
        card['beside_items'] = lines
        card['beside'] = ('Registered reading beside (not the main columns): ' + ('; '.join(lines) or
                                  'the registered files were read') + f'. Card: {side.folder / "CARD.md"}'
                                  + (f'; {len(side.errors)} job(s) failed' if side.errors else '') + '.')
    card['p'] = _p_line(record, (record.get('summary') or {}).get('columns') or [])
    result.card_lines = [card.get(k, '') for k in ('units', 'weights', 'depth', 'equal', 'beside', 'p')]
    _write_tsv(result.values_path, rows)
    stored = any(r.extra.get('heavy_store') for r in results)
    _write_tsv(folder / 'jobs.tsv', [{'label': r.label, 'folder': str(r.folder), 'seconds': r.seconds,
                                      'reused': r.reused, 'error': r.error.splitlines()[0] if r.error else '',
                                      **({'heavy_store': r.extra.get('heavy_store', '')} if stored else {}),
                                      **{f'table:{k}': v for k, v in r.tables.items()}} for r in results])
    _findings(result, rows, problems, run_choices, why, card, inputs_given, unit_samples or sample_objs,
              read_resolution, order, spec, draws, units, drawn=_draw is not None)
    _write_card(result, rows)
    result.text = _measure_text(result, rows, read_resolution, label, card.get('beside_items') or [])
    _atomic_text(result.result_path, result.text)
    ledger.append(kind='measure', measure=name, folder=str(folder), params=params, changed=changed,
                  jobs=[r.ledger_id for r in results], errors=len(result.errors),
                  dataset=ds.name if ds else None, equal_depth=[str(b.folder) for b in result.equal_depth],
                  problems=[{k: p[k] for k in ('kind', 'object', 'n', 'of')} for p in result.problems],
                  **({'beside': [str(b.folder) for b in result.beside]} if result.beside else {}))
    return result


measure.__doc__ = _measure.__doc__ + '''
    Every call writes its result file, RESULT.md in its folder (result.text; result.problems, .choices, .readings).
    The agent's own call (not one inside a query or inside another call) prints it whole on stdout when it ends and
    adds one line to the run log (<work>/RUNLOG.md), the index of the calls.'''


def _depth_status(depth, resolution, names):
    """(maps whose map resolution is coarser than the read layer, {value, low, high} of the cis depth ratio or None)."""
    names = [n for n in names if n in depth] or list(depth)
    finer = []
    if _is_number(resolution):
        for n in names:
            res = depth[n].get('map_resolution_bp')
            if not (_is_number(res) and float(res) == float(res) and float(res) <= float(resolution)):
                finer.append(n)
    cis = {n: float(depth[n]['cis_contacts']) for n in names if _is_number(depth[n].get('cis_contacts'))}
    ratio = None
    if len(cis) >= 2 and min(cis.values()) > 0 and max(cis.values()) != min(cis.values()):
        hi, lo = max(cis, key=cis.get), min(cis, key=cis.get)
        ratio = {'value': cis[hi] / cis[lo], 'low': f'{_count(cis[lo])} {lo}', 'high': f'{_count(cis[hi])} {hi}'}
    return finer, ratio


RULE_SHARE = 0.8          # Rao et al. 2014: >= 80 % of bins holding >= 1,000 contacts


def _below_rule(row, resolution):
    """(size examined, share of its bins with enough contacts) of a map whose map resolution is not known because no
    stored size it was examined at passes the rule (map_depth: map_resolution_bp empty, the share at the coarsest size
    examined under 80 %), when the read layer is at most that size: the layer is then finer than the map resolution
    too (four human maps said 'not known' while each held 70-79 % at 40 kb). None otherwise."""
    size, share = row.get('finest_examined_bp'), row.get('fraction_enough_at_finest_examined')
    if not (_is_number(size) and _is_number(share) and _is_number(resolution)):
        return None
    size, share = float(size), float(share)
    if share == share and share < RULE_SHARE and float(resolution) <= size:
        return size, share
    return None


def _resolution_problem(depth, finer, resolution, ds_name, equal=None, pooled=None):
    """The resolution problem of a call whose read layer is finer than some maps' map resolution (`_depth_status`):
    how many maps, their map resolutions from finest to coarsest; a map with no stored size that passes the rule,
    examined at a size at least the read layer, is finer too, said with the share of its bins at that size
    (`_below_rule`); a map whose resolution is otherwise not known said so apart, not counted as finer. The maps are
    the problem's objects; each map's numbers are in depth.tsv. The action names the coarsest resolution that reads
    every map within it. `equal`: (depth, finer) of the maps drawn to equal depth, when the call
    was redone on them: one problem says both, full depth and equal depth apart (drawn maps are sparser, so more of
    them are finer), not one problem a branch with other counts; the head counts the maps the text names finer.
    `pooled`: (summary column, its values) of a measure that averages many windows a row (`pools:` in its
    definition: a pile-up over loops or sites): each value pools the contacts of that many windows, so the rule, which
    is about one bin's contacts, says how sparse each window is, not how noisy the averaged value is."""
    rule = 'the smallest bin size with >= 80 % of bins holding >= 1,000 contacts, Rao et al. 2014'

    def part(depth, finer):
        res = {n: depth[n].get('map_resolution_bp') for n in finer}
        known = {n: float(v) for n, v in res.items() if _is_number(v) and float(v) == float(v)}
        below = {n: b for n in finer if n not in known for b in [_below_rule(depth[n], resolution)] if b}
        unknown = [n for n in finer if n not in known and n not in below]
        listed = sorted(known, key=lambda n: -known[n])
        shown = []
        if known:
            sizes = sorted(set(known.values()))
            shown.append(f'map resolution {_size(int(sizes[0]))}'
                         + (f' to {_size(int(sizes[-1]))}' if len(sizes) > 1 else ''))
        if below:
            sizes = ', '.join(_size(int(x)) for x in sorted({b[0] for b in below.values()}))
            shown.append(f'{len(below)} with no stored size passing the rule, coarser than {sizes}: '
                         f'{rs.span(100 * b[1] for b in below.values())} % of their {sizes} bins hold >= 1,000 contacts')
        hit = len(known) + len(below)
        text = (f'finer than the map resolution of {hit} of {len(depth)} maps ({"; ".join(shown)}; each map: '
                'depth.tsv)' if hit else '')
        if unknown:
            text += (('; ' if text else '') + f'set against no map resolution for {", ".join(unknown)} (not known, '
                     'so not counted as finer or coarser)')
        return (text or f'not finer than the map resolution of any of the {len(depth)} maps', known, below,
                (listed + sorted(below)) if hit else unknown, hit)
    full_text, known, below, items, n = part(depth, finer)
    if equal:
        eq_text, eq_known, eq_below, eq_items, eq_n = part(*equal)
        text = (f'The read layer {_size(resolution)} at full depth is {full_text}; at equal depth (the maps drawn to '
                f'the lowest cis contacts, sparser) it is {eq_text} ({rule})')
        known = {k: max(v, eq_known.get(k, 0)) for k, v in {**eq_known, **known}.items()}
        below = {**eq_below, **below}
        items = list(dict.fromkeys(items + eq_items))
        n = max(n, eq_n)
    elif known or below:
        text = f'The read layer {_size(resolution)} is {full_text} ({rule})'
    else:
        text = (f'The read layer {_size(resolution)} is set against the map resolution of these maps ({rule})'
                + (f'; {full_text}' if finer else ''))
    if not n:            # no map counted finer: the maps named are those whose resolution is not known
        n = len(items)
    coarsest = max(known.values()) if known else None
    means = ('bins at this layer hold fewer contacts than the rule asks; values there carry more sampling noise, most '
             'in the sparsest maps' if known or below else 'whether bins at this layer hold the contacts the rule asks '
             'is not known for these maps')
    action = ((f'a coarser resolution= at or above {_size(int(coarsest))} reads every map within it; ' if known else '')
              + (f'no stored size of {len(below)} of these maps passes the rule; ' if below else '')
              + f'hic samples {ds_name} --depth gives each map\'s resolution')
    if pooled:
        column, values = pooled
        counts = sorted(float(v) for v in values if _is_number(v))
        whole = lambda x: f'{int(round(x)):,}'
        many = whole(counts[0]) if counts[0] == counts[-1] else f'{whole(counts[0])} to {whole(counts[-1])}'
        text += (f'. This measure averages {many} windows a row ({column}): each value pools the contacts '
                 'of that many windows, so the rule says how sparse one window is, not how noisy the averaged value is')
        means = ('each window holds few contacts at this layer; the average over the windows carries less sampling '
                 'noise than one bin, and the range over replicate maps shows how much it moves')
        action = ('compare over the replicate maps gives the range of the averaged value; ' + action.replace(
            'reads every map within it', 'reads every map within the rule, at bins coarser than the features read at '
            f'{_size(resolution)}'))
    return rs.problem('resolution', 'map resolution', text + '.', means, action, n=n, of=len(depth), unit='maps',
                      items=items)


def _findings(result, rows, problems, run_choices, why, card, inputs_given, unit_samples, resolution, order, spec,
              draws, units, drawn=False):
    """Sets result.problems, result.choices and result.readings: what this call found, kept as structure where it is
    found (hicrun.result). Nothing here enters a job, a job key or the result folder's name. An equal-depth branch
    (`drawn`) reads maps already drawn to equal depth: it reports no depth problem of its own."""
    record, name, params = result.record, result.name, result.params
    problems = list(problems)
    jobs = list(result.jobs.values())
    if result.errors:
        firsts = list(dict.fromkeys(e.splitlines()[0] for e in result.errors))
        bad = [j.label for j in jobs if j.error]
        problems.append(rs.problem(
            'failed jobs', f'jobs of {name}', '; '.join(firsts) + '.',     # every failed job with its reason
            'these have no values in this call', "each job's log.txt (jobs.tsv) says why; the same call reuses "
            'the jobs that ended', n=len(bad), of=len(jobs), unit='jobs', items=bad, measure=name))
    finer, ratio = _depth_status(result.depth, resolution, order) if result.depth else ([], None)
    # the equal-depth branch's resolution: said in the same problem as full depth's, not carried as its own copy
    equal = next(((b.depth, _depth_status(b.depth, resolution, list(b.depth))[0]) for b in result.equal_depth
                  if not drawn and b.depth), None)
    equal = equal if equal and equal[1] else None
    if finer or equal:
        pools = record.get('pools')
        pooled = (pools, [r.get(pools) for r in rows]) if pools and any(_is_number(r.get(pools)) for r in rows) else None
        problems.append(_resolution_problem(result.depth, finer, resolution,
                                            result.dataset.name if result.dataset else '<dataset>', equal=equal,
                                            pooled=pooled))
    ratio_text = (f'depth ratio {rs.g(ratio["value"])}, cis contacts {ratio["low"]} to {ratio["high"]}' if ratio else '')
    beside_call = result.call and str(card.get('equal', '')).startswith('Registered reading')
    if drawn:
        pass
    elif result.equal_depth:
        run_choices.append({'param': 'depth_draws', 'value': draws, 'how': 'hicrun', 'default': None,
                            'text': f'equal depth: redone on maps drawn to the lowest cis contacts ({ratio_text}; '
                                    f'depth_draws={draws}); columns <name>_equal_depth in values.tsv'})
    elif ratio and result.call and not beside_call and spec and not draws and spec.get('why_off') \
            and not spec.get('draws'):
        # the measure says why depth leaves its expected value alone: the library decided, a choice and not a problem
        run_choices.append({'param': 'depth_draws', 'value': 0, 'how': 'default', 'default': 0,
                            'text': f'depth_draws = 0 (default): not redone at equal depth although the maps differ in '
                                    f'depth ({ratio_text}), because {spec["why_off"]}; depth_draws=1 redoes it',
                            'decision': rs.first_sentence(f'not redone at equal depth because {spec["why_off"]}')})
    elif ratio and result.call and not beside_call and spec:
        problems.append(rs.problem(
            'depth', name, f'The compared maps differ in depth ({ratio_text}) and the measure was not redone at equal '
            f'depth (depth_draws=0{"; " + spec["why_off"] if spec.get("why_off") else ""}).',
            'this measure follows depth, so part of a difference between the maps can come from depth',
            'depth_draws=1 redoes it on maps drawn to equal depth (the full-depth jobs are reused)',
            n=None, measure=name))
    flags = _method_flags(result)
    for note, found in flags.items():
        texts = rs.same_text_merged([t for _, t in found])
        hit = list(dict.fromkeys(label for label, _ in found))
        problems.append(rs.problem(
            'validity', note, '; '.join(texts[:2]) + (f'; +{len(texts) - 2} other findings on the card' if len(texts) > 2
                                                      else '') + '.',
            _flag_means(note), _flag_action(note, rows),
            n=len(hit), of=len(jobs), unit='samples' if result.per == 'sample' else 'jobs', items=hit, measure=name))
    problems += _design_problems(record, name, unit_samples, units)
    per_condition = {}
    for x in unit_samples or []:      # units per condition of this call, for a declared problem's `when`
        per_condition.setdefault(x.condition, set()).add(_unit_of(x, units))
    problems += rs.declared_problems(record, rows, params, ({c: len(u) for c, u in per_condition.items()},
                                                            {x.name: x.condition for x in unit_samples or []}))
    rule_choices = rs.rule_choices(record, params, result.call.get('given', {}), jobs)
    branch = result.equal_depth[0] if result.equal_depth and not drawn else None
    result.readings = rs.readings(record, rows, jobs, equal=(branch.values(), list(branch.jobs.values()))
                                  if branch is not None else None, params=params,
                                  batch_of=rs.batches_of(unit_samples))
    for item in result.readings:
        if item.get('depth') == 'equal':          # where the equal-depth reading is written
            plain = not item['where'] and item['file'] == 'values.tsv'
            item['file'] = (f'values.tsv, {item["column"]}{EQUAL}' if plain else
                            f'{item["file"]} of the equal-depth result {branch.result_path}')
    problems += rs.flipped_problems(record, result.readings, series=rs.series_of(unit_samples))
    problems += rs.across_problems(record, result.readings)
    problems += rs.sex_problems(record, result.readings)
    units_choice, units_problems = rs.unit_kind(record, result.readings, name)
    run_choices += units_choice
    problems += units_problems
    for branch, source in [(b, 'the equal-depth branch') for b in result.equal_depth] + \
                          [(b, 'the registered reading beside') for b in result.beside]:
        problems += rs.carried([p for p in branch.problems if not (p['kind'] == 'resolution' and source ==
                                                                    'the equal-depth branch')], source)
    for key, value in inputs_given.items():
        ups = [value] if isinstance(value, MeasureResult) else \
              [v for v in value.values() if isinstance(v, MeasureResult)] if isinstance(value, dict) else []
        for up in ups:
            problems += rs.carried(up.problems, f'input {key} ({up.name})', up.result_path, up.entry)
    result.problems = rs.merge(_once_a_run(problems, result.result_path))
    result.choices = (rs.param_choices(record, params, result.changed, result.call.get('given', {}),
                                       params.get('_resolved'), shown={c['param'] for c in rule_choices}, why=why,
                                       jobs=jobs)
                      + rule_choices + run_choices + ([] if drawn else _input_sources(inputs_given)))
    result.forks = forks_of(result.problems, result.readings)


def forks_of(problems, readings=()):
    """The forks of a measure or a comparison (hicrun.page): each 'depends on choice' problem an open fork (one carried
    from an input keeps where it is written in full), then each beside reading that agrees with its base."""
    out = []
    for p in problems:
        if p['kind'] != 'depends on choice':
            continue
        f = page.fork_of_problem([(p, '; '.join(x for x in p.get('from') or [] if x))])
        if rs.pointer(p):
            where = '; '.join(f'run log line {v["entry"]}, {v["result"]}' if v.get('entry') else v['result']
                              for v in p['via'][:2])
            f['facts'] = [f'the same fork as in its input, written in full there ({where})']
        out.append(f)
    return page.number(out + page.agree_forks(readings))


SOURCE_PARAMS = 4          # changed parameters named for an input made by an earlier call


def _call_text(number, name, label, changed):
    shown = [f'{k}={v["value"]!r}' if isinstance(v, dict) else f'{k}={v!r}' for k, v in (changed or {}).items()]
    return (f'call {number} ({name}' + (f', label {label}' if label else '')
            + ('; ' + ', '.join(shown[:SOURCE_PARAMS]) + (f', +{len(shown) - SOURCE_PARAMS} more' if len(shown) > SOURCE_PARAMS
                                                          else '') if shown else '') + ')')


def _input_sources(inputs_given):
    """Choices 'domains from call 12 (arrowhead_domains, label wt; resolution=25000)': each input (domains, classes, a
    set of objects) that an earlier call of this run made, given as its result or as a table of its jobs, so the agent
    reads whose domains or classes this call used. An input made inside this call or a query has no line of its own."""
    out, calls = [], None
    for key, value in inputs_given.items():
        found = []
        for v in (value.values() if isinstance(value, dict) else [value]):
            if isinstance(v, MeasureResult):
                text = (_call_text(v.entry, v.name, v.call.get('label'), v.changed) if v.entry else None)
            elif isinstance(v, (str, Path)) and _under_work(v):
                calls = _calls_by_job_folder() if calls is None else calls
                text = _call_of_path(v, calls)
            else:
                text = None
            if text and text not in found:
                found.append(text)
        if found:
            out.append({'param': key, 'value': None, 'how': 'note', 'default': None,
                        'text': f'{key} from ' + '; '.join(found[:2]) + (f'; +{len(found) - 2} more' if len(found) > 2 else '')})
    return out


# problems whose text does not change from call to call in a run (no biological unit registered for these
# libraries): written in full by the first call that raises one, then carried from that call's result file
ONCE_A_RUN = {('design', 'units')}


def _once_a_run(problems, here):
    """`problems` with each ONCE_A_RUN problem that an earlier call of this run (not one whose result is `here`, the
    file this call writes) wrote in full, word for word, carried from that call (rs.carried: one line pointing to its
    result file, as a problem of an input)."""
    if not any((p['kind'], p['object']) in ONCE_A_RUN for p in problems):
        return problems
    said = lambda p: (p['kind'], p['object'], p.get('measure') or '', p.get('text'), p.get('means'), p.get('action'))
    earlier = {}
    for c in runlog.calls_of():
        if c['result'] != str(here):
            for q in c.get('problems') or []:
                if not q.get('carried'):
                    earlier.setdefault(said(q), c)
    out = []
    for p in problems:
        c = earlier.get(said(p)) if (p['kind'], p['object']) in ONCE_A_RUN and not p.get('from') else None
        out += rs.carried([p], 'an earlier call', c['result'], c['call']) if c else [p]
    return out


def _calls_by_job_folder():
    """[(folder, call text)] of the measures in the run log, latest first: each job folder and result folder of the
    call, with its number, name, label and the parameters it changed (ledger)."""
    entries = [e for e in runlog.entries() if e['kind'] == 'measure' and e.get('result', '').endswith('RESULT.md')]
    if not entries:
        return []
    changed = {str(r.get('folder')): r.get('changed') or {} for r in ledger.read('measure')}
    out = []
    for e in reversed(entries):
        folder = Path(e['result']).parent
        text = _call_text(e['number'], e['name'], e.get('label'), changed.get(str(folder)))
        out.append((folder.resolve(), text))
        try:
            with (folder / 'jobs.tsv').open() as handle:
                out += [(Path(r['folder']).resolve(), text) for r in csv.DictReader(handle, delimiter='\t')
                        if r.get('folder')]
        except OSError:
            continue
    return out


def _under_work(value):
    try:
        Path(value).resolve().relative_to(config.work().resolve())
        return True
    except (ValueError, OSError, RuntimeError):
        return False


def _call_of_path(value, calls):
    """The call text of the earlier call whose job (or result) folder holds this file, or None."""
    p = Path(value).resolve()
    for folder, text in calls:
        if p == folder or folder in p.parents:
            return text
    return None


def _chroms_named(facts):
    """' on chr1, chr2 ... +N more' of the chromosomes a balancing's facts name as not converged, or ''."""
    chroms = next((facts.get(k) for k in ('chromosomes', 'nonconverged_chromosomes', 'ice_nonconverged_chromosomes',
                                          'chroms') if isinstance(facts.get(k), (list, tuple)) and facts.get(k)), None)
    if not chroms:
        return ''
    return ' on ' + ', '.join(map(str, chroms[:6])) + (f' +{len(chroms) - 6} more' if len(chroms) > 6 else '')


def _flag_means(note):
    """What a method note's flag means: the note's `flag_report.says` (what the number is and what it changes in the
    reading), else the note's title."""
    method = catalog.methods().get(note) or {}
    says = ' '.join(str((method.get('flag_report') or {}).get('says', '')).split())
    return says or method.get('title', '')


def _flag_action(note, rows):
    """What to do about a method note's flag: give the columns of this call that hold the number (the note's
    `flag_report.columns`) with the rows, when values.tsv has them, and the note's page; no order of reporting."""
    spec = (catalog.methods().get(note) or {}).get('flag_report') or {}
    cols = [c for c in spec.get('columns') or [] if any(_is_number(r.get(c)) for r in rows)]
    if not cols:
        return f'hic describe {note} says how to read it'
    return f'give {", ".join(cols)} of these rows together (values.tsv); hic describe {note}'


def _design_problems(record, name, samples, units):
    """A measure whose summary holds a p over bins, genes or regions, called with two or fewer units on a side: that p
    is the only one, and it does not count units (compare gives no p at that n). A p the measure declares as a reading
    is left out: its `answers` say on the Result line what it compares, which is the reading (not a problem to raise
    on every call)."""
    spec = record.get('readings') or {}
    declared = {r.get('column') for r in [spec.get('main') or {}, *(spec.get('also') or []), *(spec.get('beside') or [])]}
    cols = [c for c in (record.get('summary') or {}).get('columns') or [] if P_COLUMN.search(c)
            and not c.endswith(('_floor', '_counts')) and not c.startswith('n_') and c not in declared]
    counts = record.get('p_counts') or {}
    cols = [c for c in cols if 'unit' not in str(counts.get(c, ''))]
    if not cols or not samples:
        return []
    per = {}
    for s in samples:
        per.setdefault(s.condition, set()).add(_unit_of(s, units))
    if len(per) < 2 or max(len(v) for v in per.values()) > 2:
        return []
    said = '; '.join(f'{c} counts {counts[c]}' for c in cols if counts.get(c)) or f'{", ".join(cols)} count bins, genes or regions'
    return [rs.problem(
        'design', 'units', f'{said}, not biological units, and this call has '
        + '; '.join(f'{c} {len(u)}' for c, u in per.items()) + ' units per condition.',
        'with two or fewer units on a side no test over units is possible: this p says that the objects differ between '
        'the pooled samples of this call, not that the conditions differ',
        f'give the effect with each sample\'s value; this p ({", ".join(cols)}) describes how the objects differ '
        'between these samples, not the conditions. For the condition, read the within-map evidence where this call or '
        'the measure gives it (a block interval over chromosomes, a split half; replicates_are_the_unit) and say what it '
        'shows (the difference runs through the genome of these maps) and what it does not (another sample of the '
        'condition); a test over units needs three or more units a side (hic.compare on a per-sample reading)',
        n=max(len(v) for v in per.values()), of=None, measure=name)]


def _on_these_data(result):
    """'On these data: ...' lines under the main reading: a criterion the job computed on its own data (facts
    on_these_data, a sentence or a list), such as which of two readings fits this data or whether they agree. One line
    per distinct sentence; sentences that differ only in their numbers (one per map, each with its own share) are one,
    each number as its range over the jobs (rs.same_text_merged); a sentence the jobs do not all write is prefixed
    with the labels of those that do."""
    said = {}
    for job in result.jobs.values():
        if job.error:
            continue
        got = (job.facts or {}).get('on_these_data') or []
        for text in [got] if isinstance(got, str) else got:
            text = ' '.join(str(text).split())
            if text:
                said.setdefault(rs.NUMBER.sub('#', text), []).append((job.label, text))
    n = sum(1 for j in result.jobs.values() if not j.error)
    out = []
    for members in said.values():
        labels = list(dict.fromkeys(label for label, _ in members))
        text = rs.same_text_merged([t for _, t in members])[0]
        out.append(f'On these data: {text}' if len(labels) == n else f'On these data ({", ".join(labels)}): {text}')
    return out


def _measure_text(result, rows, resolution, label, beside_items=()):
    """The call's result file (RESULT.md): heading with the status, problems, choices, result, files."""
    record = result.record
    n = len(result.jobs)
    members = result.params.get('_members') or []
    what = (f'{n} samples' if result.per == 'sample' else f'one job over {len(members)} samples' if members else 'one job')
    line2 = what + (f' at {_size(resolution)}' if _is_number(resolution) else '') + f'. Folder: {result.folder}'
    heading = (f'# measure {result.name}' + (f' (label {label})' if label else '') + f': {result.status}')
    lines = []
    if result.readings:
        for item in result.readings:
            if item['role'] == 'across':
                if item['values']:          # no row of its table in this call: nothing to read along (as beside)
                    lines.append('Across: ' + rs.across_line(item))
                continue
            if item.get('depth') == 'equal' and item.get('equal') or \
                    ((item['role'] == 'beside' or item.get('also')) and not item.get('why_empty') and
                     not any(rs.num(v) is not None for _, v in item['rows'])):
                continue          # no value in this call: nothing to read beside the main reading (equal depth: below)
            lines.append(('Main: ' if item['role'] == 'main' else 'Beside: ')
                         + rs.reading_line(item, failed=bool(result.errors)))
            if item['role'] == 'main' and not item.get('also'):     # once, under the main reading (not an also line)
                lines += _on_these_data(result)
    elif rows:
        cols = [c for c in (record.get('summary') or {}).get('columns') or []
                if any(_is_number(r.get(c)) for r in rows)]
        if cols:
            lines.append(f'values.tsv, {len(rows)} rows: ' + '; '.join(f'{c} {rs.span(r.get(c) for r in rows)}'
                                                                       for c in cols[:8])
                         + ('; ...' if len(cols) > 8 else '') + ' (no main reading declared: hic describe '
                         f'{result.name} --detail says which column answers what)')
    if result.equal_depth:
        cols = [c for c in (record.get('summary') or {}).get('columns') or [] if any(f'{c}_equal_depth' in r for r in rows)]
        if cols:
            lines.append('At equal depth: ' + ', '.join(f'{c}_equal_depth' for c in cols[:6]) + ' in values.tsv')
    if result.beside:
        lines.append('Registered reading beside (not the main columns): '
                     + ('; '.join(beside_items) + '. ' if beside_items else '') + f'Its result: {result.beside[0].result_path}')
    # each file once, with where it is; the columns of each table are on the definition page (hic describe --detail)
    files = []
    if rows:
        files.append(('values.tsv', f'one row per {"sample" if result.per == "sample" else "row of the job"}'))
    for tname, spec in (record.get('outputs') or {}).items():
        if rows and tname == (record.get('summary') or {}).get('table'):
            continue          # merged into values.tsv
        fname = (spec or {}).get('file', tname)
        if result.per == 'sample' or len(result.jobs) > 1:
            files.append((fname, f"one per sample (jobs.tsv; result.tables('{tname}'))"))
        else:
            path = next((j.tables.get(tname) for j in result.jobs.values() if j.tables.get(tname)), None)
            files.append((fname, str(path or 'not written')))
    if result.depth:
        files.append(('depth.tsv', 'contacts and map resolution per map (map_depth)'))
    files.append(('CARD.md', 'every fact of this call, for people'))
    return page.flat(heading, line2, result.gates, result.choices, lines, result.forks, files)


def _one_balance(record, per, jobs, results, params, given, cores):
    """(results, note): when some maps of a per-sample call could only be balanced per chromosome (facts weight_scope
    'cis-only') and the others are balanced genome-wide, run every map again with balance_scope='cis-only', so the
    compared maps share one balancing. Only for measures with a balance_scope parameter the caller did not set."""
    if (per != 'sample' or 'balance_scope' not in (record.get('parameters') or {}) or 'balance_scope' in given
            or params.get('balance_scope') == 'cis-only'):
        return results, ''
    scopes = {r.label: (r.facts or {}).get('weight_scope') for r in results if not r.error}
    cis = sorted(label for label, scope in scopes.items() if scope == 'cis-only')
    if not cis or len(cis) == len(scopes):
        return results, ''
    params['balance_scope'] = 'cis-only'
    for job in jobs:
        job['params']['balance_scope'] = 'cis-only'
    again = run_many(jobs, cores_per_job=cores)
    return again, (f'{", ".join(cis)}: only per-chromosome (cis-only) ICE gave usable converged weights (see '
                   f'weight_recovery in the job facts), so every one of the {len(jobs)} maps is read with cis-only ICE '
                   "weights (balance_scope='cis-only') and the maps share one balancing; give balance_scope='stored' to "
                   'read each map with its own weights.')


def _prefer_normalization(name, record, params, samples, input_names):
    """Resolve normalization 'auto' once for the whole call when the parameter has a `prefer:` list (for example SCALE, then KR):
    the first preferred vector that every selected sample's .hic stores
    (registry files.hic.normalizations; the map record when the measure takes no `hic` input). Returns the note, or ''.
    A measure without `prefer` is untouched (the recipe decides per job, as before). When a sample's record does not
    list its vectors, 'auto' is left to each job and the note names those samples."""
    spec = (record.get('parameters') or {}).get('normalization') or {}
    if params.get('normalization') != 'auto' or not spec.get('prefer') or not samples:
        return ''
    prefer = list(spec['prefer'])

    def stored(s):
        rec = (s.record.get('files') or {}).get('hic') if 'hic' in input_names else s.map_record()[1]
        return None if not rec or 'normalizations' not in rec else set(rec.get('normalizations') or [])

    held = {s.name: stored(s) for s in samples}
    unknown = sorted(n for n, h in held.items() if h is None)
    if unknown:
        return (f'normalization auto: the registry does not list the stored vectors of {", ".join(unknown)}, so each '
                f'job picks the first of {prefer} its file holds; give normalization= to fix one for every sample')
    common = set.intersection(*held.values())
    pick = next((n for n in prefer if n in common), None)
    if pick is None:
        raise MeasureError(f'{name}: no normalization of {prefer} is stored in every selected sample ('
                           + '; '.join(f'{n}: {sorted(h) or "none"}' for n, h in held.items())
                           + '); give normalization= one they all hold, or leave out the samples without it')
    params['normalization'] = pick
    params['_resolved'] = params.get('_resolved', []) + [f'normalization auto -> {pick}']
    return (f'normalization auto: {pick}, the first of {prefer} that every selected sample stores (one vector for the '
            'whole call)')


def _depths_differ(depth, names=None):
    """True when the compared maps (map_depth rows) hold different cis contacts."""
    names = names or list(depth)
    cis = [float(depth[n]['cis_contacts']) for n in names if depth.get(n) and _is_number(depth[n].get('cis_contacts'))]
    return len(cis) >= 2 and max(cis) != min(cis)


def _registered_features(name, record, input_names, samples, draw):
    """({sample: {input: feature record}}, notes) for inputs named `registered_<role>`: each sample's registered
    feature file of that role (registry files.features.<role>: path, and algorithm and resolution when registered):
    registered calls are read before calling any. Bound only when every selected sample has one (one source for the
    whole comparison), and never in an equal-depth branch
    (registered calls are full-depth calls); when a branch runs, measure() reads them beside the call instead."""
    out, notes = {}, []
    for key in sorted(k for k in input_names if k.startswith('registered_')):
        role = key[len('registered_'):]
        have = {s.name: ((s.record.get('files') or {}).get('features') or {}).get(role) for s in samples}
        found = [n for n, rec in have.items() if rec and rec.get('path')]
        if not found:
            continue
        if draw is not None:
            notes.append(f'{name}: the registered {role} files are full-depth results, so the equal-depth branch does '
                         'not read them')
            continue
        if len(found) < len(samples):
            notes.append(f'{name}: {len(found)} of {len(samples)} samples register {role} files '
                         f'({", ".join(found)}); a comparison reads one source, so none is read (give samples= of '
                         'those that have them to read them)')
            continue
        for n, rec in have.items():
            out.setdefault(n, {})[key] = {k: rec[k] for k in ('path', 'algorithm', 'resolution', 'normalization')
                                          if rec.get(k) is not None}
    return out, notes


def _strata_of(record, params, ds, samples):
    """For a measure with a stratum_field parameter: resolve 'auto' to the registry field that splits these samples
    (cohort, batch or series; none when no field does) and give each sample's item its stratum. Other measures get
    nothing, so no other job key moves."""
    if 'stratum_field' not in (record.get('parameters') or {}):
        return lambda s: {}
    field_name = params.get('stratum_field')
    if field_name == 'auto':
        field_name = ds.stratum_field(samples) if ds is not None else None
    elif field_name in (None, '', 'none'):
        field_name = None
    params['stratum_field'] = field_name or 'none'
    if not field_name:
        return lambda s: {}
    return lambda s: {'stratum': s.stratum(field_name) or ''}


def _optional_inputs(record):
    """Inputs whose description starts with or says 'optional'."""
    return {k for k, v in (record.get('inputs') or {}).items() if 'optional' in str(v).lower()}


def _nearest_target(record):
    entry = (record.get('parameters') or {}).get('resolution', {})
    target = (entry.get('nearest') or {}).get('target')
    if target is None:
        raise MeasureError(f'{record["name"]}: resolution nearest needs nearest.target in the definition')
    return int(target)


def _nearest_shared(record, samples):
    """`resolution: nearest`: the layer every chosen sample has that is nearest to the parameter's `nearest.target`
    (the stored resolution nearest the target); on a tie the finer one."""
    if not samples:
        raise MeasureError(f'{record["name"]}: resolution nearest needs the samples; give samples= or resolution=')
    target = _nearest_target(record)
    shared = set.intersection(*[set(s.resolutions()) for s in samples])
    if not shared:
        raise MeasureError(f'{record["name"]}: no layer is shared by every sample; give resolution=')
    return min(shared, key=lambda r: (abs(r - target), r))


def _coarsest_shared(record, samples):
    if not samples:
        raise MeasureError(f'{record["name"]}: resolution coarsest needs the samples; give samples= or resolution=')
    shared = set.intersection(*[set(s.resolutions()) for s in samples])
    if not shared:
        raise MeasureError(f'{record["name"]}: no layer is shared by every sample; give resolution=')
    return max(shared)


def _carried_weight(name, record, params):
    """True when the measure reads its maps with a Juicer vector carried by hic_to_cool (weight juicer_*_mult), so a
    .hic map needs no ICE for it."""
    return (name not in WEIGHT_STEPS and 'weight' in (record.get('parameters') or {})
            and str(params.get('weight') or '').startswith('juicer_'))


def _ice_conversion_done(ds, sample, resolution):
    """True when the ICE conversion of this .hic at this resolution is already in the work folder or the shared heavy-job
    store (it carries the Juicer columns too), so a reading of a carried vector reuses it instead of converting again."""
    from hicrun import run as run_mod
    _, record = catalog.get('hic_to_cool')
    params, _ = _resolve_params(record, {'resolution': int(resolution), 'normalization': 'ICE'})
    rec = (sample.record.get('files') or {}).get('hic') or sample.map_record()[1]
    nuclear = ds.nuclear_chromosomes() if ds is not None else None
    key, _ = run_mod.job_key(config.assets() / 'recipes' / record['recipe'], record.get('image', 'custardpy-3.6.1'),
                             {'hic': rec['path']}, params, {}, nuclear_chromosomes=nuclear,
                             map_normalization=sample.map_normalization() or None)
    recipe = config.assets() / 'recipes' / record['recipe']
    return ((config.work() / 'jobs' / 'hic_to_cool' / f'{sample.name}-{key}' / 'result.json').is_file()
            or run_mod._from_store('hic_to_cool', recipe, key) is not None)


def _map_uris(ds, samples, resolution, draw=None, carried=False):
    """({sample: cooler URI}, notes, problems). Samples registered as .hic are converted first (hic_to_cool, reused when
    done); a sample whose conversion fails is left out (a problem of kind 'left out'). With `carried` (the measure reads
    a Juicer vector the conversion carries), the conversion skips ICE (normalization juicer) unless the ICE conversion
    is already done. With `draw` ({targets, seed}), every map is then drawn to the targets (map_draw, reused when done)
    and the drawn maps are returned. Balancing that did not converge (the conversion's or the draw's facts) is a
    problem of kind 'balance'."""
    uris, notes, problems = {}, [], []
    left, unconverged, cis_only, why = [], {}, [], {}
    hic = []
    for s in samples:
        if s.map_kind() == 'hic':
            hic.append(s)
        else:
            uris[s.name] = s.map_uri(resolution)
    if hic:
        mode = 'ICE'
        if carried and draw is None:
            try:
                ice_done = all(_ice_conversion_done(ds, s, resolution) for s in hic)
            except (KeyError, TypeError):
                ice_done = False
            mode = 'ICE' if ice_done else 'juicer'
        conv = measure('hic_to_cool', ds, samples=hic, resolution=int(resolution), normalization=mode)
        done = []
        for s in hic:
            job = conv.jobs.get(s.name)
            if job is None or job.error or 'cool' not in job.files:
                why[s.name] = job.error.splitlines()[0] if job and job.error else 'no output'   # with its reason
                notes.append(f'{s.name}: the .hic could not be converted at {resolution} bp, so it is left out: '
                             + why[s.name])
                left.append(s.name)
                continue
            uris[s.name] = job.files['cool']
            done.append(s.name)
            facts = job.facts or {}
            if facts.get('ice_nonconverged_chromosomes'):
                unconverged[s.name] = list(facts['ice_nonconverged_chromosomes'])
            if str(facts.get('genome_wide_balance', '')).endswith('replaced by cis-only'):
                cis_only.append(s.name)
            # the conversion's own facts (cis-only fallback, retries, unconverged chromosomes) reach every card that reads it
            notes += [f'{s.name} (conversion): {n}' for n in job.notes]
        if done:
            stored = [s.name for s in hic if s.name in done and conv.jobs[s.name].extra.get('heavy_store')]
            notes.append(f'{len(done)} samples read from their .hic converted at {resolution} bp (hictk convert, '
                         + ('ICE balanced into weight; ' if mode == 'ICE' else
                            'no ICE: this measure reads a carried Juicer vector; ')
                         + f'Juicer vectors as juicer_*_mult columns): card {conv.folder}/CARD.md'
                         + (f'; {len(stored)} of them reused from the shared heavy-job store {config.heavy_store()} '
                            '(the same .hic file, parameters, image and conversion version; nothing recomputed)'
                            if stored else ''))
    if draw is not None and uris:
        _, record = catalog.get('map_draw')
        params, _ = _resolve_params(record, {'targets': draw['targets'], 'seed': draw['seed'],
                                             'resolution': int(resolution)})
        jobs = [dict(measure='map_draw', label=n, recipe_name=record['recipe'], inputs={'map': u}, params=params,
                     references={}, image_name=record.get('image', 'custardpy-3.6.1'),
                     context={'dataset': ds.name if ds else None, 'for': 'equal depth'}) for n, u in uris.items()]
        drawn, failed_draws, loose = {}, {}, []
        for n, job in zip(list(uris), run_many(jobs, cores_per_job=1)):
            if job.error or 'cool' not in job.files:
                failed_draws[n] = job.error.splitlines()[0] if job.error else 'no output'
                notes.append(f'{n}: the equal-depth draw failed, so it is left out of the equal-depth reading: '
                             + failed_draws[n])
                continue
            drawn[n] = job.files['cool']
            notes += [f'{n} (equal-depth draw): {x}' for x in job.notes]
            conv = (job.facts or {}).get('converged') or []
            if False in conv:
                loose.append((n, conv.count(False), len(conv)))
        if failed_draws:
            problems.append(rs.problem(
                'left out', 'equal-depth draws', f'The equal-depth draw of {", ".join(failed_draws)} failed: '
                + '; '.join(dict.fromkeys(failed_draws.values())) + '.',
                'the equal-depth reading leaves these maps out', 'read the map_draw job log (hic ledger)',
                n=len(failed_draws), of=len(uris), unit='maps', items=list(failed_draws)))
        if loose:
            # map_draw's facts give one flag a chromosome, not their names: the count each map, said so
            problems.append(rs.problem(
                'balance', 'equal-depth balancing', 'The cis rebalancing of the drawn map did not converge on '
                + '; '.join(f'{k} of {t} chromosomes of {n}' for n, k, t in loose) + ' (the final weights were kept; the '
                'draw\'s facts do not name the chromosomes).', 'the equal-depth values of those chromosomes may be off',
                'compare the full-depth and equal-depth columns chromosome by chromosome, or leave chromosomes out with '
                'chroms=', n=len(loose), of=len(uris), unit='maps', items=[n for n, *_ in loose]))
        notes.append(f'{len(drawn)} maps drawn to equal depth (map_draw seed {draw["seed"]}; only the weight column '
                     'exists on a drawn map)')
        uris = drawn
    if left:
        problems.append(rs.problem(
            'left out', 'maps', f'The .hic of {", ".join(left)} could not be converted at {_size(resolution)}: '
            + '; '.join(dict.fromkeys(why.values())) + '.', 'these samples have no values in this call',
            'read the conversion job log (hic ledger); another resolution= may convert', n=len(left),
            of=len(samples), unit='maps', items=left))
    if unconverged:
        problems.append(rs.problem(
            'balance', 'balancing', 'ICE of the converted map did not converge on '
            + '; '.join(f'{n}: {", ".join(c[:6])}' + (f' +{len(c) - 6} more' if len(c) > 6 else '') for n, c in unconverged.items())
            + f' at {_size(resolution)} (the final weights were kept).',
            'balanced values on those chromosomes may be off', 'leave them out with chroms=, or read another resolution=',
            n=len(unconverged), of=len(samples), unit='maps', items=list(unconverged)))
    if cis_only:
        problems.append(rs.problem(
            'balance', 'genome-wide balancing', f'Genome-wide ICE did not converge for {", ".join(cis_only)} at '
            f'{_size(resolution)}; their weights come from per-chromosome (cis) ICE.',
            'cis readings are balanced; balanced trans readings of these maps are not available',
            'a trans reading of these maps needs genome-wide weights: another resolution= may converge',
            n=len(cis_only), of=len(samples), unit='maps', items=cis_only))
    return uris, notes, problems


WEIGHT_STEPS = ('hic_to_cool', 'map_draw', 'map_weights', 'map_depth')
TRANS_WORD = re.compile(r'\btrans(?:_\w+)?\b', re.I)


def _reads_trans(record):
    """Whether a measure reads trans contacts, as far as its record says: its readings, tables, summary or parameters
    name trans (cis_trans_probability, chromosome_pair_enrichment, open_chromatin_index, ...). A record that names
    trans for another reason keeps the problem (the safe side)."""
    return bool(TRANS_WORD.search(json.dumps({k: record.get(k) for k in ('readings', 'tables', 'summary', 'parameters')},
                                             default=str)))


def _ice_weight(name, record, params):
    """The ICE weight column a measure reads its maps with, or None (no weight parameter, raw values, a Juicer vector)."""
    if name in WEIGHT_STEPS or 'weight' not in (record.get('parameters') or {}):
        return None
    weight = str(params.get('weight') or '')
    if not weight or weight.upper() == 'NONE' or weight.startswith('juicer_') or weight in ('KR', 'VC', 'SQRT_VC', 'VC_SQRT'):
        return None
    return weight


def _map_weights(ds, name, record, params, given, samples, uris, map_norm, extra=None):
    """(uris, {line, forced, problems, choices}): every map the measure reads with an ICE weight is checked once by map_weights
    (reused when done): a map whose weights are unusable or unconverged in the chosen chromosomes is recovered once
    (prepare_weights retries) and every job reads the recovered copy. When the maps then differ in scope (one has only
    cis-only weights) and the measure has a balance_scope parameter the caller did not set, every map is asked for
    cis-only weights, so the compared maps share one balancing (forced True; params balance_scope becomes cis-only)."""
    weight = _ice_weight(name, record, params)
    none = {'line': '', 'forced': False, 'problems': [], 'choices': []}
    if weight is None or not samples:
        return uris, none
    try:
        _, step = catalog.get('map_weights')
    except KeyError:
        return uris, none      # an asset set without the step: each recipe reads the weights it is given
    chroms = params.get('chroms', 'autosomes')

    def run(names, scope):
        jobs = [dict(measure='map_weights', label=n, recipe_name=step['recipe'], inputs={'map': uris[n]},
                     params={'resolution': int(params['resolution']), 'weight': weight, 'chroms': chroms, 'scope': scope},
                     references={}, image_name=step.get('image', 'custardpy-3.6.1'),
                     **(extra or {}), **({'map_normalization': map_norm[n]} if n in map_norm else {}),
                     context={'dataset': ds.name if ds else None, 'for': name}) for n in names]
        return dict(zip(names, run_many(jobs, cores_per_job=int((step.get('cost') or {}).get('cores', 1)))))

    names = [s.name for s in samples]
    checked = run(names, 'stored')
    scopes = {n: (j.facts or {}).get('weight_scope') for n, j in checked.items() if not j.error}
    cis = sorted(n for n, sc in scopes.items() if sc == 'cis-only')
    forced = False
    has_scope = 'balance_scope' in (record.get('parameters') or {})
    if cis and len(cis) < len(scopes) and has_scope and 'balance_scope' not in given \
            and params.get('balance_scope') != 'cis-only':
        params['balance_scope'] = 'cis-only'
        forced = True
        checked.update(run([n for n in names if n not in cis], 'cis-only'))
    elif has_scope and params.get('balance_scope') == 'cis-only':
        checked.update(run([n for n in names if scopes.get(n) != 'cis-only'], 'cis-only'))
    out, parts = dict(uris), []
    failed, loose, recovered = {}, {}, {}
    for n in names:
        job = checked[n]
        if job.error:
            failed[n] = job.error.splitlines()[0]
            parts.append(f'{n}: the weight check failed ({failed[n]}); read with its stored weights')
            continue
        facts = job.facts or {}
        if 'cool' in job.files:
            out[n] = job.files['cool']
            rec = facts.get('recovery') or {}
            masked = rec.get('masked_chromosomes')
            converged = all(a.get('converged') for a in (rec.get('attempts') or [])[-1:])
            how = f"{rec.get('scope')} ICE" + (f" with {', '.join(masked)} masked" if masked else '')
            parts.append(f'{n}: {how}' + ('' if converged else ', not converged') + f' ({rec.get("reason")})')
            (recovered if converged else loose)[n] = f'{how} ({rec.get("reason")})'
    line = ''
    if parts:
        line = (f'Weights recovered once per map (map_weights, {weight!r} at {params["resolution"]} bp; every job reads '
                'the recovered copy): ' + '; '.join(parts) + '.')
    info = {'forced': forced, 'problems': [], 'choices': []}
    if recovered:
        info['choices'].append({'param': 'weights', 'value': None, 'how': 'hicrun', 'default': None,
                                'text': f'weights recovered once (map_weights, {weight!r} at {_size(params["resolution"])}; '
                                        'every job reads the recovered copy): '
                                        + '; '.join(f'{n} {v}' for n, v in recovered.items())})
    if loose:
        info['problems'].append(rs.problem(
            'balance', 'balancing', f'ICE did not converge for {", ".join(loose)} after recovery: '
            + '; '.join(f'{n} {v}' for n, v in loose.items()) + '.', 'balanced values of these maps may be off',
            'leave the chromosomes out with chroms=, or read another resolution=', n=len(loose), of=len(names),
            unit='maps', items=list(loose)))
    if failed:
        info['problems'].append(rs.problem(
            'balance', 'weight check', f'The weight check failed for {", ".join(failed)} ('
            + '; '.join(dict.fromkeys(failed.values())) + '); they are read with their stored weights.',
            'their weights were not checked', 'read the map_weights job log (hic ledger)', n=len(failed), of=len(names),
            unit='maps', items=list(failed)))
    if forced:
        line += (f' {", ".join(cis)}: only per-chromosome (cis-only) ICE gave usable converged weights, so every one of '
                 f'the {len(names)} maps is read with cis-only ICE weights (balance_scope=\'cis-only\'); give '
                 "balance_scope='stored' to read each map with its own weights.")
        info['why_forced'] = f'{", ".join(cis)} has only cis-only weights; one balancing for every compared map'
    elif cis and len(cis) < len(scopes):
        line += (f' {", ".join(cis)} carry only cis-only weights and the other maps genome-wide weights (this measure '
                 'has no balance_scope).')
        info['problems'].append(rs.problem(
            'balance', 'balancing scope', f'{", ".join(cis)} carry only per-chromosome (cis-only) weights and the other '
            'maps genome-wide weights.', 'the compared maps are balanced differently (this measure has no balance_scope)',
            'compare readings of maps balanced the same way, or say so', n=len(cis), of=len(scopes), unit='maps',
            items=cis))
    info['line'] = line.strip()
    return out, info


def _has_map(sample):
    try:
        sample.map_record()
        return True
    except ValueError:
        return False


# ------------------------------------------------------------------------------------------------------------- compare

@dataclass
class CompareResult:
    folder: Path
    rows: list
    design: dict
    entry: int = None              # its run log line number, when the agent made the call
    problems: list = field(default_factory=list)     # hicrun.result problems (the input's ones carried)
    choices: list = field(default_factory=list)
    forks: list = field(default_factory=list)        # records (hicrun.page): each 'depends on choice' an open fork
    beside: dict = field(default_factory=dict)       # {fork: its CompareResult}: the other readings of the same question
    differs_by: dict = field(default_factory=dict)   # {fork: what it differs by}
    not_compared: dict = field(default_factory=dict)  # {fork: why it could not be compared}
    by_units: dict = field(default_factory=dict)     # {fork: {contrast: (side, side, fork)}}: no spread, unit places
    across: dict = field(default_factory=dict)       # {'<column> across <choice>': the design at each value (_compare_across)}
    least: tuple = None                              # (least difference, its name) the compared reading declares
    yardstick: dict = field(default_factory=dict)    # {contrast: the strata at the reference and the change in each}
    paired: dict = field(default_factory=dict)       # {contrast: the change paired by key (pair_by), its summary}
    text: str = ''                                   # the call's result file (RESULT.md)

    @property
    def path(self):
        return self.folder / 'comparison.tsv'

    @property
    def result_path(self):
        return self.folder / 'RESULT.md'

    @property
    def gates(self):
        """The problems of a hard kind (hicrun.page.HARD): the call's Problems section."""
        return [p for p in self.problems if p['kind'] in page.HARD]

    @property
    def status(self):
        return page.status(self.gates, self.forks)

    def card(self):
        return (self.folder / 'CARD.md').read_text()

    def __repr__(self):
        return (f'CompareResult({self.design.get("value")}: {self.status}; result file {self.result_path}'
                + (f'; run log line {self.entry}' if self.entry else '') + ')')


def _pair_columns(pair_by):
    """The key columns of pair_by: ('chrom',) or ('chrom1', 'chrom2') for a table with one row per chromosome pair."""
    cols = tuple(pair_by) if isinstance(pair_by, (list, tuple)) else (pair_by,)
    if not 1 <= len(cols) <= 2 or not all(isinstance(c, str) and c for c in cols):
        raise MeasureError(f'compare: pair_by={pair_by!r}: one column (chrom) or two (chrom1, chrom2)')
    return cols


def _pair_name(pair_by):
    return '_'.join(_pair_columns(pair_by))


def _values_from(values, column, pair_by=None, weight=None):
    """({sample: value}, column) of the compared table; with `pair_by` (a column such as chrom, or two such as chrom1,
    chrom2), ({sample: the mean of its rows, each key with equal weight or weighted by the column `weight`}, column,
    {sample: {key: value}}, {sample: {key: weight}}); a key of two columns is the tuple of both."""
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
        need = ['sample', *cols, *([weight] if weight else [])]
        if any(c not in rows[0] for c in need):
            raise MeasureError(f'compare: pair_by={pair_by!r}' + (f', weight={weight!r}' if weight else '')
                               + f' needs the columns {", ".join(need)}; the table has {list(rows[0])}')
        if column is None:
            skip = {'sample', *cols, weight, 'condition', 'unit', 'replicate', 'cohort', 'batch', 'series'}
            numeric = [k for k in rows[0] if k not in skip and _is_number(rows[0][k])]
            if len(numeric) != 1:
                raise MeasureError(f'compare: name the value column (value=...); numeric columns: {numeric}')
            column = numeric[0]
        if column not in rows[0]:
            raise MeasureError(f'compare: no value column {column!r}; the table has {list(rows[0])}')
        keyed, weighed = {}, {}
        chrom_columns = {'chrom', 'chrom1', 'chrom2'}.intersection(cols)
        aliases = {r[c] for r in rows for c in chrom_columns}
        # Prefer a prefixed spelling when both spellings are present. Use the table's spelling otherwise.
        spellings = {}
        for name in sorted(aliases, key=lambda name: (not name.lower().startswith('chr'), name)):
            spellings.setdefault(_bare_chrom(name), name)
        seen_chroms = {}
        for r in rows:
            key_parts = []
            for c in cols:
                name = r[c]
                if c not in chrom_columns:
                    key_parts.append(name)
                    continue
                bare = _bare_chrom(name)
                previous = seen_chroms.setdefault((r['sample'], bare), name)
                if name != previous:
                    raise MeasureError(f'compare: sample {r["sample"]} uses both chromosome names {previous!r} and '
                                       f'{name!r}; give one spelling per chromosome within each sample')
                key_parts.append(spellings[bare])
            key = key_parts[0] if len(cols) == 1 else tuple(key_parts)
            v = float(r[column]) if _is_number(r[column]) else float('nan')
            if key in keyed.setdefault(r['sample'], {}):
                raise MeasureError(f'compare: two rows of sample {r["sample"]} at {" ".join(cols)} {key}: give one row '
                                   f'per sample and {" and ".join(cols)} (filter the table to the band or class '
                                   'compared first)')
            keyed[r['sample']][key] = v
            w = float(r[weight]) if weight and _is_number(r[weight]) else (float('nan') if weight else 1.0)
            weighed.setdefault(r['sample'], {})[key] = w
        means = {s: _weighted_mean(k, weighed[s]) for s, k in keyed.items()}
        return means, column, keyed, weighed
    if isinstance(values, MeasureResult):
        rows = values.values()
        if column is not None and not any(column in r for r in rows):
            # The per-sample column can be in the job summary outside the values.tsv projection.
            summary = _summary_rows(values, {}, column=column)
            if any(column in r for r in summary):
                rows = summary
    elif isinstance(values, dict):
        rows = [{'sample': k, column or 'value': v} for k, v in values.items()]
    else:
        with open(values) as handle:
            rows = list(csv.DictReader(handle, delimiter='\t'))
    if not rows:
        raise MeasureError('compare: no values (an empty table)')
    if column is None:
        skip = {'sample', 'condition', 'unit', 'replicate', 'cohort', 'batch', 'series', 'study_sample', 'paired_control',
                *DEPTH_COLUMNS}
        numeric = [k for k in rows[0] if k not in skip and EQUAL not in k and _is_number(rows[0][k])]
        if len(numeric) != 1:
            raise MeasureError(f'compare: name the value column (value=...); numeric columns: {numeric}')
        column = numeric[0]
    if 'sample' not in rows[0]:
        raise MeasureError('compare: the table needs a sample column (registry sample names)')
    if not any(column in r for r in rows):
        raise MeasureError(f'compare: no value column {column!r}; the table has {list(rows[0])}')
    if len({r['sample'] for r in rows}) != len(rows):
        raise MeasureError('compare: several rows per sample; give a table filtered to one row per sample')
    return {r['sample']: float(r[column]) if _is_number(r.get(column)) else float('nan') for r in rows}, column


def _weighted_mean(values, weights, leave=None):
    """The mean of {key: value} weighted by {key: weight} over the keys with a value and a positive weight; with
    `leave` (a chromosome), over the keys that do not hold it. nan when none."""
    num = den = 0.0
    for k, v in values.items():
        w = weights.get(k, 1.0)
        if v != v or w != w or w <= 0 or (leave is not None and leave in (k if isinstance(k, tuple) else (k,))):
            continue
        num += w * v
        den += w
    return num / den if den else float('nan')


def _is_number(x):
    try:
        float(x)
        return True
    except (TypeError, ValueError):
        return False


def compare(values, ds, value=None, reference=None, conditions=None, strata='auto', effect_kind='difference',
            samples=None, label=None, units='registry', within=None, level=None, pair_by=None, weight=None):
    with runlog.call() as top:
        try:
            result = _compare(values, ds, value, reference, conditions, strata, effect_kind, samples, label, units,
                              within, level, pair_by=pair_by, weight=weight)
        except PlanOnly as stop:
            if top:
                runlog.planned('compare', value or 'value', stop, label=label, call={
                    'values': str(getattr(values, 'name', None) or values)[:300], 'dataset': getattr(ds, 'name', ds),
                    'value': value, 'reference': reference, 'conditions': conditions, 'strata': strata,
                    'effect_kind': effect_kind, 'units': units, 'within': within, 'level': level, 'pair_by': pair_by,
                    'weight': weight})
            raise
        except Exception as exc:
            if top:
                runlog.failed('compare', value or 'value', exc, label=label)
            raise
        if top:
            result.entry = runlog.write('compare', result.design.get('value') or value or 'value', result.status,
                                        result.result_path, label=label, problems=result.gates,
                                        choices=result.choices, forks=result.forks)
            runlog.show(result.text)
        return result


def _main_reading(values):
    """The main reading column of a MeasureResult when its measure declares one in its summary (values.tsv), else None."""
    spec = ((values.record.get('readings') or {}).get('main') or {}) if isinstance(values, MeasureResult) else {}
    summary = (values.record.get('summary') or {}).get('table') if isinstance(values, MeasureResult) else None
    if spec.get('column') and not spec.get('where') and spec.get('table') in (None, summary):
        return spec['column']
    return None


def _depth_base(column):
    """(column,) or (column, the full-depth column) of an equal-depth twin <column>_equal_depth."""
    return (column, column[:-len(EQUAL)]) if str(column).endswith(EQUAL) else (column,)


def _main_at_equal_depth(values):
    """`<main>_equal_depth` when the measure reads its main reading at equal depth (it names the depth note) and this
    call has that column (the compared maps differ in depth): the column the measure's Result gives as its main
    reading, so compare's default reads the same; else None."""
    main = _main_reading(values)
    if main is None or rs.DEPTH_NOTE not in (values.record.get('methods') or []):
        return None
    twin = main + EQUAL
    return twin if any(_is_number(r.get(twin)) for r in values.values()) else None


def _compare(values, ds, value=None, reference=None, conditions=None, strata='auto', effect_kind='difference',
             samples=None, label=None, units='registry', within=None, level=None, _side=False, pair_by=None,
             weight=None):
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
    `weight`: a column weighing the rows in a sample's mean (pixels, contacts); each row with equal weight by default.
    Where each stratum holds one unit a side, each contrast also gives the difference between strata at the reference
    beside the change in each stratum (the batch difference as a yardstick); a contrast whose change is larger than it
    in no stratum is a problem (validity). The yardstick and the paired summary are columns of comparison.tsv."""
    if isinstance(ds, str):
        ds = load_dataset(ds)
    default = (_main_at_equal_depth(values) or _main_reading(values)) if value is None else None
    defaulted = default is not None
    keyed = weighed = None
    if pair_by is not None:
        by_sample, column, keyed, weighed = _values_from(values, value or default, pair_by, weight)
    else:
        if weight is not None:
            raise MeasureError('compare: weight= weighs the rows of a table read with pair_by=; give pair_by too')
        by_sample, column = _values_from(values, value or default)
    chosen = [ds.sample(s) for s in by_sample if s in {x.name for x in ds.samples()}]
    if samples:
        keep = {s if isinstance(s, str) else s.name for s in samples}
        chosen = [s for s in chosen if s.name in keep]
    unknown = sorted(set(by_sample) - {s.name for s in ds.samples()})
    series = ds.record.get('series') or {}
    if within == 'series':
        within = series.get('by') or 'series'
    if level == 'series':
        level = series.get('time')
    if level:
        missing = [s.name for s in chosen if s.record.get(level) in (None, '')]
        if len(missing) == len(chosen):
            raise MeasureError(f'compare: level={level!r} is empty for every sample with a value')
        names = {s.condition: _level_of(s, level) for s in chosen}
        if reference in names:
            reference = names[reference]
        if conditions:
            conditions = [names.get(c, c) for c in ([conditions] if isinstance(conditions, str) else conditions)]
            conditions = list(dict.fromkeys(str(c) for c in conditions))
        reference = None if reference is None else str(reference)
        chosen = [s for s in chosen if s.name not in missing]
    cond_of = (lambda s: _level_of(s, level)) if level else (lambda s: s.condition)
    present = []
    for s in chosen:
        if cond_of(s) not in present:
            present.append(cond_of(s))
    if reference is None:
        raise MeasureError(f'compare: give reference= (one of the conditions with values: {present})')
    if reference not in present:
        raise MeasureError(f'compare: reference {reference!r} has no values; conditions with values: {present}')
    conditions = conditions or [c for c in present if c != reference]
    if isinstance(conditions, str):
        conditions = [conditions]
    compared = [s for s in chosen if cond_of(s) in set(conditions) | {reference}]
    field_name = within or (ds.stratum_field(compared) if strata == 'auto' else strata)
    if within and not any(s.stratum(within) for s in compared):
        raise MeasureError(f'compare: within={within!r} is empty for every compared sample')
    own_unit = []
    if units not in ('registry', 'samples', 'pooled'):
        own_unit = [s.name for s in compared if not s.stratum(units)]
        if len(own_unit) == len(compared):
            fields = sorted({k for s in compared for k, v in s.record.items() if isinstance(v, (str, int)) and k != 'files'})
            raise MeasureError(f'compare: units={units!r} is empty for every compared sample; registry fields: {fields}')

    rows = [{'sample': s.name, 'value': by_sample[s.name], 'condition': cond_of(s), 'unit': _unit_of(s, units),
             'unit_basis': _unit_basis(s, units), 'stratum': s.stratum(field_name) if field_name else '',
             'pair_with': s.pair_with} for s in compared]
    params = {'reference': reference, 'conditions': list(conditions), 'effect_kind': effect_kind,
              'value_name': column, 'seed': 0}
    if field_name:
        params['strata_field'] = field_name
    if within:
        params['within'] = True
    key = hashlib.sha256(json.dumps([rows, params] + ([_pair_name(pair_by), weight, sorted(
        (s, str(k), v, weighed[s][k]) for s, d in keyed.items() for k, v in d.items())] if keyed is not None else []),
        sort_keys=True, default=str).encode()).hexdigest()[:10]
    job = run_job('compare', label or column, 'compare.py', {'rows': rows}, params, {}, cores=1,
                  context={'dataset': ds.name, 'strata': field_name})
    if job.error:
        raise MeasureError(job.error)
    folder = config.work() / 'compare' / f'{label + "-" if label else ""}{column}-{key}'
    folder.mkdir(parents=True, exist_ok=True)
    with open(job.tables['comparison']) as handle:
        table = list(csv.DictReader(handle, delimiter='\t'))
    # whole files only: two calls of the same comparison (a hand-started one beside a query's) share this folder
    _atomic_text(folder / 'comparison.tsv', Path(job.tables['comparison']).read_text())
    _atomic_text(folder / 'units.tsv', Path(job.tables['units']).read_text())
    design = {'value': column, 'reference': reference, 'conditions': list(conditions), 'strata_field': field_name,
              'within': within, 'level': level,
              'series': series if series.get('by') and not within else None,
              'units': {c: sorted({_unit_of(s, units) for s in compared if cond_of(s) == c}) for c in [reference, *conditions]},
              'unit_source': units, 'unit_line': _unit_line(compared, units),
              'pairs': [(s.name, s.pair_with) for s in compared if s.pair_with and cond_of(s) in conditions],
              'not_in_registry': unknown, 'own_unit': own_unit,
              'pair_by': None if pair_by is None else _pair_name(pair_by), 'weight': weight}
    out = CompareResult(folder, table, design)
    out.yardstick = _yardsticks(rows, reference, conditions, effect_kind, field_name)
    if keyed is not None:
        cols = _pair_columns(pair_by)
        out.paired = (_paired_keys(rows, keyed, reference, conditions, effect_kind, field_name, cols[0])
                      if len(cols) == 1 else
                      _paired_pairs(rows, keyed, weighed, reference, conditions, effect_kind, field_name, cols))
        _write_paired(folder / f'paired_{_pair_name(pair_by)}.tsv', out.paired, cols)
    if out.yardstick or out.paired:
        out.rows = _with_columns(table, out.yardstick, out.paired)
        _write_rows(folder / 'comparison.tsv', out.rows)
    args = dict(reference=reference, conditions=list(conditions), strata=strata, effect_kind=effect_kind,
                samples=samples, units=units, within=within, level=level)
    _compare_findings(out, values, ds, column, args, strata, field_name, defaulted, label, _side)
    _compare_card(folder, column, design, table, out)
    out.text = _compare_text(out, column, label)
    _atomic_text(out.result_path, out.text)
    ledger.append(kind='compare', value=column, folder=str(folder), design=design, job=job.ledger_id,
                  problems=[{k: p[k] for k in ('kind', 'object', 'n', 'of')} for p in out.problems])
    return out


def _compare_findings(out, values, ds, column, args, strata, field_name, defaulted, label, side):
    """problems, choices and beside comparisons of one compare call (hicrun.result)."""
    design, problems, choices = out.design, [], []
    has_p = any(rs.num(r.get('p')) is not None for r in out.rows)
    if design.get('unit_line') and args['units'] == 'registry' and has_p:
        problems.append(rs.problem(
            'design', 'units', _unregistered_units_text(design['unit_line']),
            'if they are technical repeats or libraries of one source, n is larger than the number of independent units '
            'and the p is too small',
            "units='pooled' averages a condition's replicate libraries into one unit; units=<registry field> takes the "
            'unit from a field', measure='compare'))
    if design.get('own_unit'):
        problems.append(rs.problem(
            'design', 'units field', f'Without the field {design["unit_source"]}, each is its own unit: '
            + ', '.join(design['own_unit']) + '.', 'these samples count as separate units', "give units= another "
            "field, or units='pooled'; say which unit each p counts", n=len(design['own_unit']), items=design['own_unit'], measure='compare'))
    within_yardstick = [c for c, y in out.yardstick.items() if not y['larger']]
    if within_yardstick:
        field = next(iter(out.yardstick.values()))['field']
        problems.append(rs.problem(
            'validity', f'difference between {field}',
            f'In {", ".join(within_yardstick)}, the change is larger than the difference between {field} at '
            f'{design["reference"]} in no {field}: '
            + '; '.join(f'{c}: {", ".join(f"{s} {rs.g(v)}" for s, v in out.yardstick[c]["effects"].items())} '
                        f'against {rs.g(out.yardstick[c]["spread"])}' for c in within_yardstick) + '.',
            f'on these maps the change is no larger than the {field} difference: a change of this size is seen '
            f'between {field} at the reference alone',
            f'say that the change is within the {field} difference (comparison.tsv strata_larger); more maps per '
            f'{field} would give a test', n=len(within_yardstick), of=len(out.yardstick), unit='contrasts',
            items=within_yardstick, measure='compare'))
    if design.get('not_in_registry'):
        problems.append(rs.problem(
            'left out', 'values', f'{len(design["not_in_registry"])} rows name samples the registry does not have: '
            + ', '.join(design['not_in_registry'][:6]) + '.', 'they are not compared',
            'name the rows by registry sample names (hic samples <dataset>)', n=len(design['not_in_registry']),
            items=design['not_in_registry']))
    if isinstance(values, MeasureResult):
        problems += rs.carried(values.problems, f'input values ({values.name})', values.result_path, values.entry)
    given = {k: v for k, v in args.items() if v not in (None, 'registry', 'difference', 'auto')}
    if defaulted:
        full = column[:-len(EQUAL)] if column.endswith(EQUAL) else None
        choices.append({'param': 'value', 'value': column, 'how': 'default', 'default': None,
                        'text': f'value = {column!r} (the main reading of {values.name}' + (
                            f', on the maps drawn to equal depth, as the maps differ in depth; {full} at full depth is '
                            f'compared beside it' if full else '') + ')'})
    if args['units'] != 'registry':
        counts = (design.get('unit_line') or '').split('so n counts: ', 1)
        choices.append({'param': 'units', 'value': args['units'], 'how': 'changed', 'default': 'registry',
                        'text': f"units = {args['units']!r} (your change; default 'registry')"
                                + (f'; n counts {counts[1].rstrip(".")}' if len(counts) == 2 else '')})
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
    if isinstance(values, MeasureResult) and values.record.get('readings') and args['effect_kind'] == 'difference':
        # the compared reading's least difference: an effect under it has no direction (said on its row)
        spec, summary = values.record['readings'], (values.record.get('summary') or {}).get('table')
        current = next((r for r in [spec['main'], *(spec.get('beside') or [])] if r['column'] in _depth_base(column)
                        and not r.get('where') and r.get('table') in (None, summary)), None)
        if current is not None and current.get('least_difference') is not None:
            least = rs.least_of(current, None, values.values())
            out.least = least if least[0] is not None else None
    if not side and isinstance(values, MeasureResult) and values.record.get('readings'):
        problems += _compare_forks(out, values, ds, column, args, label)
    if out.across:
        # an across reading compare ran at every value reads the effect there with its interval: the measure's order of
        # conditions with no spread along the same choice is that reading without its evidence, and is left behind
        problems = [p for p in problems if not (p['kind'] == 'depends on choice' and p['object'] in out.across
                                                and _order_without_spread(p))]
    out.problems = rs.merge(_once_a_run(problems, out.result_path))
    out.choices = choices
    out.forks = forks_of(out.problems)


def _compare_forks(out, values, ds, column, args, label):
    """Compare the other readings of the same question on the same design: every reading joined to the compared one by
    forks (`differs_by`, `of`): its base, the base's other forks, its own forks and theirs, each said with the choices
    it differs by. A contrast where the two effects differ in sign is a problem, 'depends on choice', judged on each
    row's own spread (rs.separated: its interval, or the values per unit of the two sides): both apart from 0 (or with
    no spread in this call, said so), or one apart and the other not (a change under one choice, none under the other);
    where neither is apart from 0 there is no direction to set against the other. Beside readings joined by no fork
    measure something else and are not compared."""
    spec, record = values.record['readings'], values.record
    summary = (record.get('summary') or {}).get('table')
    listed = [spec['main'], *(spec.get('beside') or [])]
    plain = lambda r: not r.get('where') and r.get('table') in (None, summary)
    rows = values.values()
    current = next((r for r in listed if r['column'] == column and plain(r)), None)
    # at equal depth: `column` is the twin of a declared reading (<reading>_equal_depth, itself undeclared), and its
    # forks are read at equal depth too (the measure's Result reads them all on the drawn maps), with the reading at
    # full depth beside
    base = _depth_base(column)[-1]
    at_equal = current is None and base != column and any(r['column'] == base and plain(r) for r in listed)
    if at_equal:
        current = next(r for r in listed if r['column'] == base and plain(r))
        listed = [r for r in listed if not r['column'].endswith(EQUAL)]
    if current is None:
        return []
    parent = {id(r): rs.fork_base(spec, r) for r in listed if r is not spec['main']}

    def up(r):
        """r, its base, the base's base ... (a reading named by `of` in a loop ends the chain)."""
        chain = [r]
        while parent.get(id(chain[-1])) is not None and all(parent[id(chain[-1])] is not x for x in chain):
            chain.append(parent[id(chain[-1])])
        return chain

    def choices_to(r):
        """The differs_by of every fork on the way from the compared reading to r, through their common base."""
        mine, theirs = up(current), up(r)
        i = next(k for k, x in enumerate(mine) if any(x is y for y in theirs))
        j = next(k for k, y in enumerate(theirs) if y is mine[i])
        return '; '.join(dict.fromkeys(x['differs_by'] for x in mine[:i] + theirs[:j] if x.get('differs_by')))

    # the readings of the same question: every reading joined to the compared one by forks (its base, the base's
    # other forks, its own forks and theirs)
    group = [r for r in listed if r is not current and up(r)[-1] is up(current)[-1]]
    mains = {r.get('contrast'): r for r in rs.primary_rows(out.rows)}
    problems = []
    branch = (values.equal_depth or [None])[0]
    for a in spec.get('across') or []:
        if rs.across_of(spec, a) is current:
            problems += _compare_across(out, branch if at_equal and branch is not None else values, ds, current, args,
                                        label or column, a)
    has = lambda col: bool(rows) and any(_is_number(x.get(col)) for x in rows)
    forks = []          # (name, reading, differs_by, values or None, value column, why not compared)
    for r in group:
        name = r['column'] + (f' rows {rs._where_text(r["where"])}' if r.get('where') else '')
        if at_equal:
            name += ' at equal depth'
            if plain(r) and has(r['column'] + EQUAL):
                forks.append((name, r, choices_to(r), values, r['column'] + EQUAL, ''))
            elif branch is not None:
                forks.append((name, r, choices_to(r), branch, r['column'], ''))
            else:
                forks.append((name, r, '', None, '', 'no equal-depth value in this call'))
        else:
            forks.append((name, r, choices_to(r), values, r['column'], ''))
    # the compared reading at the other depth (the measure's Result sets the same two against each other), unless a
    # declared reading of the same question already reads it: a beside line in the Result, whose sign is the fact
    # (a fork's flip is a line of fact, not a problem; the measure's own depth fork is carried)
    if at_equal:
        forks.append((f'{base} at full depth', {**current, 'answers': 'the same reading on the full-depth maps'},
                      rs.EQUAL_DEPTH_CHOICE, values, base, ''))
    elif has(column + EQUAL) and not any(r['column'] == column + EQUAL for r in group):
        forks.append((f'{column} at equal depth', {**current, 'answers': 'the same reading on maps drawn to equal depth'},
                      rs.EQUAL_DEPTH_CHOICE, values, column + EQUAL, ''))
    for i, (name, r, differs, source, col, why) in enumerate(forks):
        if source is None:
            out.not_compared[name] = why
            continue
        if plain(r) or col != r['column']:
            src_rows = rows if source is values else source.values()
            if not src_rows or not any(_is_number(x.get(col)) for x in src_rows):
                out.not_compared[name] = 'no value in this call'
                continue
            side_label = f'{label or column}-beside' + ('' if source is values else f'{i}')
        else:
            source, why = _reading_by_sample(source, r)
            if source is None:
                out.not_compared[name] = why
                continue
            side_label = f'{label or column}-beside{i}'
        sub = _compare(source, ds, value=col, label=side_label, _side=True, **args)
        out.beside[name] = sub
        out.differs_by[name] = differs
        if differs == rs.EQUAL_DEPTH_CHOICE:
            continue
        flips, one_sided, unknown = [], [], []
        kinds = {'opposite signs': 0, 'units on opposite sides': 0, 'signs differ, no spread': 0}
        # a fork whose sign reads the other way (`sense: opposite`) is read with its sign turned; a difference under
        # a reading's `least_difference` has no direction
        opposite = r.get('sense') == 'opposite'
        least = (lambda x: {'least_difference': x.get('least_difference')} if args['effect_kind'] == 'difference'
                 else None)
        for row in rs.primary_rows(sub.rows):
            m = mains.get(row.get('contrast'))
            kind, sa, sc, units = _effect_turn(m, row, least(current), least(r), rows, opposite)
            if units is not None:
                out.by_units.setdefault(name, {})[row.get('contrast')] = units
            if kind is None:
                continue
            if kind == 'apart under one only':
                one_sided.append((row.get('contrast'), m, row, sa is True))
                continue
            flips.append((row.get('contrast'), m, row, kind))
            kinds[kind] += 1
            unknown += [x for x, s in ((column, sa), (name, sc)) if s is None and x not in unknown]
        if flips or one_sided:
            texts, means = [], []

            def both(m, row):
                units = out.by_units.get(name, {}).get(row.get('contrast'))
                if units:                    # set against each other by the units' places against the reference range
                    return (f'{rs.g(m.get("effect"))} (units {units[0]} the reference range) against '
                            f'{rs.g(row.get("effect"))} (units {units[1]} it)')
                ta, tc = rs.spread_text(m, 'effect', least(current), rows), rs.spread_text(row, 'effect', least(r), rows)
                return (f'{rs.g(m.get("effect"))}' + (f' ({ta})' if ta else '') + f' against {rs.g(row.get("effect"))}'
                        + (f' ({tc})' if tc else ''))
            choice = differs or 'the choice between the two readings'
            head = rs.fork_head(f'The effect on {column}', current.get('answers'), f'on {name}', r.get('answers'),
                                choice)
            turned = (f' (the sign of {name} reads the other way, so the same sign is the other direction)'
                      if opposite else '')
            said = {'opposite signs': f'opposite signs{turned}, both apart from 0,',
                    'units on opposite sides': f'units outside the reference range on opposite sides{turned}',
                    'signs differ, no spread': f'opposite signs{turned} where this call gives no spread for '
                                               f'{" and ".join(unknown) or "one of them"} (no interval, no values per '
                                               'unit), so it cannot tell whether either sign is beyond noise,'}
            for kind in ('opposite signs', 'units on opposite sides', 'signs differ, no spread'):
                hit_kind = [(c, m, row) for c, m, row, k in flips if k == kind]
                if hit_kind:
                    texts.append(f'{said[kind]} in {len(hit_kind)} of {len(mains)} contrasts ('
                                 + '; '.join(f'{c}: {both(m, row)}' for c, m, row in hit_kind[:3]) + ')')
            if kinds['opposite signs'] or kinds['units on opposite sides']:
                means.append(f'the direction depends on {choice}')
            if one_sided:
                def pair(m, row, apart):     # the side not apart says so once (its spread text may say holds 0)
                    ta, tc = rs.spread_text(m, 'effect', least(current), rows), rs.spread_text(row, 'effect', least(r), rows)
                    off = lambda t: '' if re.search(r'holds 0|not under|overlap|within the least', t or '') else \
                        ('; ' if t else '') + 'holds 0'
                    x, y = (', apart from 0', off(tc)) if apart else (off(ta), ', apart from 0')
                    return (f'{rs.g(m.get("effect"))} ({ta}{x}) against {rs.g(row.get("effect"))} ({tc}{y})'
                            .replace('(; ', '(').replace('()', ''))
                texts.append(f'a change apart from 0 under one of them only in {len(one_sided)} of {len(mains)} '
                             'contrasts (' + '; '.join(f'{c}: {pair(m, row, apart)}' for c, m, row, apart in one_sided[:3])
                             + ')')
                means.append(f'a claim of a change there holds under one of the two choices only ({choice}); not apart is '
                             'not evidence of no change')
            if kinds['signs differ, no spread']:
                means.append(f'whether the direction depends on {choice} is not known from this call'
                             + (' where no spread is given' if len(means) else ''))
            texts = [t[0].upper() + t[1:] for t in texts]
            text = f'{head}: {texts[0][0].lower()}{texts[0][1:]}.' + ''.join(f' {t}.' for t in texts[1:])
            hit = [c for c, *_ in flips] + [c for c, *_ in one_sided]
            evidence = kinds['opposite signs'] or kinds['units on opposite sides'] or one_sided
            with_spread = [x for x in (column, name) if x not in unknown]
            problems.append(rs.problem(
                'depends on choice', name, text, '; '.join(means),
                rs.fork_action(sub.path, 'contrasts') if evidence else rs.no_spread_action(sub.path, with_spread,
                                                                                            'contrasts'),
                n=len(hit), of=len(mains), unit='contrasts', items=hit, measure=values.name,
                fork={'base': column, 'reading': name,
                      'kinds': [('opposite signs', kinds['opposite signs'], len(mains), 'contrasts'),
                                ('units on opposite sides', kinds['units on opposite sides'], len(mains), 'contrasts'),
                                ('apart under one only', len(one_sided), len(mains), 'contrasts'),
                                ('signs differ, no spread', kinds['signs differ, no spread'], len(mains), 'contrasts')]}))
    return problems


def _order_without_spread(p):
    """Whether a carried 'depends on choice' of an across reading says only orders that turn with no spread."""
    kinds = [k for k in ((p.get('fork') or {}).get('kinds') or []) if k[1]]
    return bool(kinds) and all(k[0] == 'order turns, no spread' for k in kinds)


def _compare_across(out, values, ds, current, args, label, a):
    """The same design at every value of an across reading's choice (readings.across: one row per sample per value):
    one compare per value, each contrast's effect set against its effect at the value the main reading uses, as a fork
    is (_effect_turn). Values that differ raise one 'depends on choice'; out.across keeps every value's comparison for
    the Result lines, and, with two or more contrasts, the contrast of largest |effect| at each value (a fact: compare
    has no test of one contrast against another, so it is no problem of its own)."""
    record = values.record
    choice, by = a.get('param') or a['by'], a['by']
    name = f'{a["column"]} across {choice}'
    file = rs._file_of(record, a['table'])
    if values.per != 'sample':
        out.not_compared[name] = f'one value per {values.per}, not per sample'
        return []
    rows = rs.reading_rows(record, {**a, 'where': dict(a.get('where') or {})}, values.values(),
                           list(values.jobs.values()), evidence=True)
    groups = rs.across_values(rows, by)
    if not groups:
        out.not_compared[name] = 'no value in this call'
        return []
    if len(groups) > rs.ACROSS_COMPARED:
        out.not_compared[name] = (f'{len(groups)} values, more than {rs.ACROSS_COMPARED} to compare one by one; each '
                                  f'value is in {file}')
        return []
    at = rs.across_at(a, record, values.params)
    ref = next((v for v in groups if rs.same_value(v, at)), None)
    if ref is None:
        out.not_compared[name] = f"no row at the main reading's value ({choice} {at}) in {file}"
        return []
    subs = {}
    for i, v in enumerate(groups):
        source, why = _reading_by_sample(values, {**a, 'where': {**(a.get('where') or {}), by: v}})
        if source is None:
            out.not_compared[f'{name} at {v}'] = why
            continue
        subs[v] = _compare(source, ds, value=a['column'], label=f'{label}-across{i}', _side=True, **args)
    if ref not in subs:
        return []
    mains = {r.get('contrast'): r for r in rs.primary_rows(subs[ref].rows)}
    turns = {}
    for v, sub in subs.items():
        for row in rs.primary_rows(sub.rows) if v != ref else []:
            m = mains.get(row.get('contrast'))
            kind, sa, _, _ = _effect_turn(m, row, None, None, values.values())
            if kind:
                turns.setdefault(v, []).append((row.get('contrast'), kind, sa))
    largest = {}
    if len(mains) > 1:
        for v, sub in subs.items():
            effects = [(abs(rs.num(r.get('effect'))), r.get('contrast')) for r in rs.primary_rows(sub.rows)
                       if rs.num(r.get('effect')) is not None]
            if effects:
                largest[v] = max(effects)[1]
    differs_by = a.get('differs_by') or f'{choice} (the values in {file}, column {by})'
    out.across[name] = {'choice': choice, 'ref': ref, 'file': file, 'subs': subs, 'turns': turns, 'largest': largest,
                        'differs_by': differs_by}
    if not turns:
        return []
    others = len(subs) - 1
    said = {'opposite signs': 'opposite signs, both apart from 0',
            'apart under one only': 'a change apart from 0 at one of the two values only',
            'units on opposite sides': 'units outside the reference range on opposite sides',
            'signs differ, no spread': 'signs that differ where this call gives no spread for one or both, so it '
                                       'cannot tell whether either is beyond noise'}
    texts, kinds = [], []
    for kind, words in said.items():
        hit = {v: [c for c, k, _ in t if k == kind] for v, t in turns.items()}
        hit = {v: cs for v, cs in hit.items() if cs}
        kinds.append((kind, len(hit), others, 'values'))
        if hit:
            texts.append(f'{words} against {choice} {ref} at {len(hit)} of {others} values ('
                         + '; '.join(f'{v}: {", ".join(map(str, cs))}' for v, cs in hit.items()) + ')')
    contrasts = list(dict.fromkeys(c for t in turns.values() for c, _, _ in t))
    by_contrast = {v: {r.get('contrast'): r for r in rs.primary_rows(sub.rows)} for v, sub in subs.items()}

    def at_value(v, c):
        r = by_contrast[v].get(c)
        if r is None:
            return f'{v} no row'
        said = ', '.join(x for x in (rs.short_spread(r, 'effect'),
                                     f'p {rs.g(r.get("p"))}' if rs.num(r.get('p')) is not None else '') if x)
        return f'at {v}{" (main)" if v == ref else ""} {rs.g(r.get("effect"))}' + (f' ({said})' if said else '')
    every = '; '.join(f'{c} ' + ', '.join(at_value(v, c) for v in subs) for c in contrasts)
    head = rs.fork_head(f'The effect on {a["column"]} at {choice} {ref}', current.get('answers'),
                        f'the effect at the other values of {choice} in {file}', a['answers'], differs_by)
    texts = [t[0].upper() + t[1:] for t in texts]
    text = (f'{head}: {texts[0][0].lower()}{texts[0][1:]}.' + ''.join(f' {t}.' for t in texts[1:])
            + f' Each contrast that differs, at every value: {every}.')
    if largest and len(set(largest.values())) > 1:
        text += (' The contrast of largest |effect|: ' + '; '.join(f'{c} at {", ".join(v for v in largest if largest[v] == c)}'
                                                                  for c in dict.fromkeys(largest.values()))
                 + ' (no test between contrasts).')
    means = []
    if any(k in ('opposite signs', 'units on opposite sides') for t in turns.values() for _, k, _ in t):
        means.append(f'the direction depends on {choice}')
    if any(k == 'apart under one only' for t in turns.values() for _, k, _ in t):
        means.append(f'a claim of a change there holds at some values of {choice} only; not apart is not evidence of '
                     'no change')
    if not means:
        means.append(f'whether the direction depends on {choice} is not known from this call')
    action = (f'give the value of {choice} the question asks for and say why, or the effect at each value where the '
              f'question does not settle it; say which value each claim uses (the comparison at each value: '
              + ', '.join(f'{v} {sub.path}' for v, sub in subs.items() if v in turns or v == ref) + ')')
    return [rs.problem('depends on choice', name, text, '; '.join(means), action, n=len(turns), of=others,
                       unit='values', items=[f'{choice}={v}' for v in turns], measure=values.name,
                       fork={'base': f'{current["column"]} at {choice} {ref}', 'reading': name, 'kinds': kinds})]


def _effect_turn(m, row, least_a, least_b, rows, opposite=False):
    """(kind, separated a, separated b, units) of one contrast's effect under two readings (or two values of a choice):
    kind by rs.admit('sign') where the signs differ ('opposite signs', 'apart under one only', 'signs differ, no
    spread'), 'units on opposite sides' where neither gives a spread and the units lie outside the reference range on
    opposite sides, or None. `units`: (side a, side b, opposite) when the units' places were read, else None."""
    a, c = (rs.sign(m.get('effect')) if m else None), rs.sign(row.get('effect'))
    if c is not None and opposite:
        c = not c
    if a is None or c is None or a == c:
        return None, None, None, None
    sa, sc = rs.separated(m, 'effect', least_a, rows), rs.separated(row, 'effect', least_b, rows)
    ua, uc = rs.unit_side(m), rs.unit_side(row)
    if sa is None and sc is None and ua and uc:
        # no spread on either side, yet each unit's place against the reference range is the units' own evidence
        # (9 of 14 forks had both libraries inside the WT range under both readings): a fork only where
        # units lie outside the range on opposite sides under the two readings
        uc_ = {'above': 'below', 'below': 'above'}.get(uc, uc) if opposite else uc
        apart = {ua, uc_} == {'above', 'below'}
        return ('units on opposite sides' if apart else None), sa, sc, (ua, uc, apart)
    kind = rs.admit('sign', values=[(1 if a else -1, sa), (1 if c else -1, sc)])
    return kind, sa, sc, None


def _reading_by_sample(values, reading):
    """({sample: value}, '') of a reading in another table or in some rows of it, when each sample's job gives one row;
    (None, why) otherwise."""
    if values.per != 'sample':
        return None, f'one value per {values.per}, not per sample'
    by = {}
    for key, v in rs.reading_rows(values.record, reading, values.values(), list(values.jobs.values())):
        sample = dict(key).get('job')
        if sample in by:
            return None, 'several rows per sample'
        by[sample] = float(v) if _is_number(v) else float('nan')
    return (by, '') if by else (None, 'no value in this call')


def _compare_text(out, column, label):
    design = out.design
    heading = f'# compare {column}' + (f' (label {label})' if label else '') + f': {out.status}'
    line2 = (f'Reference {design["reference"]}; compared: {", ".join(design["conditions"])}. Folder: {out.folder}')
    lines = [rs.design_line(design)]
    beside_rows = {col: {r.get('contrast'): r for r in rs.result_rows(sub.rows)} for col, sub in out.beside.items()}
    overall = {}
    for row in out.rows:
        if row.get('design') in {'unpaired', 'strata', 'pairs', 'pairs_blocks'} and rs.num(row.get('p')) is not None:
            overall.setdefault(row.get('contrast'), []).append(row)
    for r in rs.result_rows(out.rows):
        lines.append(f'- {rs.test_row_text(r)}')
        if out.least and rs.num(r.get('effect')) is not None and abs(rs.num(r['effect'])) <= out.least[0]:
            lines.append(f'  no direction: the effect is within the least difference {out.least[1]} of {column}')
        if range_text := rs.reference_range_text(r, design['reference']):
            lines.append(f'  {range_text}')
        for other in overall.get(r.get('contrast'), []):
            if other.get('design') != r.get('design'):
                lines.append(f'  Additional test · {rs.test_row_text(other)}')
        if r.get('contrast') in out.yardstick:
            lines.append(f'  {_yardstick_text(out.yardstick[r["contrast"]], design["reference"])}')
        if r.get('contrast') in out.paired:
            lines.append(f'  {_paired_text(out.paired[r["contrast"]], out.yardstick.get(r["contrast"]), design["reference"])}')
        for col, by in beside_rows.items():
            b = by.get(r.get('contrast'))
            if b:
                signs = rs.sign(b.get('effect')), rs.sign(r.get('effect'))
                same = signs[0] == signs[1]
                differs = out.differs_by.get(col)
                units = out.by_units.get(col, {}).get(r.get('contrast'))
                lines.append(f'  beside {col}' + (f' (differs by {differs})' if differs else '')
                             + f': effect {rs.g(b.get("effect"))}'
                             + f', {rs.compare_p_text(b)}'
                             # an effect missing (or 0) on one side has no sign to set against the other
                             + ('' if None in signs else '; same sign' if same else '; opposite sign')
                             + (_units_text(units, column, col) if units and not same else ''))
        for name, x in out.across.items():
            effects = [(v, {q.get('contrast'): q for q in rs.result_rows(sub.rows)}.get(r.get('contrast')))
                       for v, sub in x['subs'].items()]
            turned = [v for v, t in x['turns'].items() if any(c == r.get('contrast') for c, _, _ in t)]
            # a value whose effect has the other sign yet is no fork (neither effect set apart from 0 by this call's
            # spread, rs.admit 'sign') is said as such: "same sign" there would be false
            at_ref = rs.sign((dict(effects).get(x['ref']) or {}).get('effect'))
            other = [v for v, e in effects if v != x['ref'] and v not in turned and at_ref is not None
                     and rs.sign((e or {}).get('effect')) not in (None, at_ref)]
            lines.append(f'  across {x["choice"]} ({x["file"]}): '
                         + '; '.join(f'{v}{" (main)" if v == x["ref"] else ""} effect {rs.g((e or {}).get("effect"))}'
                                     for v, e in effects)
                         + ('; differs at ' + ', '.join(turned) + ' (a fork below)' if turned else '')
                         + (f'; the other sign at {", ".join(other)}, no fork: neither effect is set apart '
                            'from 0 by this call\'s spread' if other else '')
                         + (f'; same sign as at {x["ref"]} at every value'
                            if len(effects) > 1 and not turned and not other else ''))
    for name, x in out.across.items():
        if x['largest']:
            who = list(dict.fromkeys(x['largest'].values()))
            lines.append(f'- Across {x["choice"]}: the contrast of largest |effect| is ' + (
                f'{who[0]} at every value' if len(who) == 1 else
                '; '.join(f'{c} at {", ".join(v for v in x["largest"] if x["largest"][v] == c)}' for c in who))
                + ' (no test between contrasts).')
    for col, why in out.not_compared.items():
        if why != 'no value in this call':      # a reading with no value in this call is not printed
            lines.append(f'- Not compared: {col} ({why}).')
    files = [('comparison.tsv', 'one row per test'),
             ('units.tsv', 'one value per unit'),
             *([(f'paired_{design["pair_by"]}.tsv', f'the change at each {design["pair_by"]} of each contrast')]
               if out.paired else []),
             *[(f'beside {col}', f'{sub.path} (the same design on that reading)') for col, sub in out.beside.items()],
             *[(f'across {x["choice"]}', '; '.join(f'{v} {sub.path}' for v, sub in x['subs'].items())
                + ' (the same design at each value)') for x in out.across.values()],
             ('CARD.md', 'the design and every row, for people')]
    return page.flat(heading, line2, out.gates, out.choices, lines, out.forks, files)


def _change(c, r, kind):
    """condition minus reference, or log2(condition / reference) for a log2 ratio; None where it is not defined."""
    if c is None or r is None or c != c or r != r:
        return None
    if kind == 'log2_ratio':
        import math
        return math.log2(c / r) if c > 0 and r > 0 else None
    return c - r


def _mean(xs):
    xs = [x for x in xs if x is not None and x == x]
    return sum(xs) / len(xs) if xs else None


def _yardsticks(rows, reference, conditions, kind, field_name):
    """{contrast: the reference value in each stratum, the difference between strata there, the change in each
    stratum, and in how many the change is larger than that difference} where every stratum holds one unit a side
    (one map a condition in each batch): the batch difference as the yardstick of the change. {} otherwise."""
    if not field_name:
        return {}
    out = {}
    for cond in conditions:
        cells = {}
        for r in rows:
            if r['condition'] in (reference, cond) and r['stratum']:
                cell = cells.setdefault(r['stratum'], {reference: {}, cond: {}})
                cell[r['condition']].setdefault(r['unit'], []).append(r['value'])
        both = {s: c for s, c in cells.items() if c[reference] and c[cond]}
        if len(both) < 2 or any(len(c[reference]) != 1 or len(c[cond]) != 1 for c in both.values()):
            continue
        ref = {s: _mean(next(iter(c[reference].values()))) for s, c in sorted(both.items())}
        eff = {s: _change(_mean(next(iter(c[cond].values()))), ref[s], kind) for s, c in sorted(both.items())}
        vals = [v for v in ref.values() if v is not None]
        if len(vals) < 2 or None in eff.values():
            continue
        spread = _change(max(vals), min(vals), kind)
        if spread is None:
            continue
        out[f'{cond} vs {reference}'] = {'field': field_name, 'reference': ref, 'effects': eff, 'spread': spread,
                                         'larger': sum(abs(e) > spread for e in eff.values()), 'of': len(eff)}
    return out


def _yardstick_text(y, reference):
    """The change set against the difference between strata at the reference: the answer first (larger in k of K),
    then the numbers. The same words as the strata_* columns of comparison.tsv."""
    return (f'larger than the difference between {y["field"]} at {reference} ({rs.g(y["spread"])}): '
            + ('yes' if y['larger'] == y['of'] else 'no' if not y['larger'] else 'in part')
            + f' in {y["larger"]} of {y["of"]} (the change by {y["field"]}: '
            + ', '.join(f'{s} {rs.g(v)}' for s, v in y['effects'].items())
            + f'; {reference} by {y["field"]}: ' + ', '.join(f'{s} {rs.g(v)}' for s, v in y['reference'].items()) + ')')


def _with_columns(table, yardstick, paired):
    """The rows of comparison.tsv with the yardstick and the paired summary of their contrast as columns (the same on
    every row of a contrast; empty on a contrast without them), so a script that reads the table has them."""
    out = []
    for r in table:
        r = dict(r)
        y, x = yardstick.get(r.get('contrast')), paired.get(r.get('contrast'))
        if yardstick:
            r['strata_difference_at_reference'] = rs.g(y['spread']) if y else ''
            r['strata_larger'] = f'{y["larger"]} of {y["of"]}' if y else ''
        if paired:
            iv = (x or {}).get('interval')
            r.update({'paired_by': x['pair_by'] if x else '', 'paired_n': x['n'] if x else '',
                      'paired_change': rs.g(x['change']) if x else '',
                      'paired_median': rs.g(x['median']) if x else '',
                      'paired_low': rs.g(iv[0]) if iv else '', 'paired_high': rs.g(iv[1]) if iv else '',
                      'paired_interval': x['interval_kind'] if x else '',
                      'paired_higher': x['higher'] if x else '', 'paired_lower': x['lower'] if x else ''})
        out.append(r)
    return out


def _write_rows(path, rows):
    buf = io.StringIO()
    names = list(dict.fromkeys(k for r in rows for k in r))
    w = csv.DictWriter(buf, fieldnames=names, delimiter='\t', lineterminator='\n', restval='')
    w.writeheader()
    w.writerows(rows)
    _atomic_text(path, buf.getvalue())


def _paired_keys(rows, keyed, reference, conditions, kind, field_name, pair_by):
    """{contrast: the change at each key of pair_by (chrom) between the condition and the reference: inside each
    stratum first (the samples of a side averaged), then averaged over the strata; its median, mean, signs and the
    interval of the mean over key draws (blocks.mean_interval); and per stratum}. Keys held by every compared sample."""
    from hicrun import blocks as bl
    out = {}
    for cond in conditions:
        part = [r for r in rows if r['condition'] in (reference, cond)]
        strata = sorted({r['stratum'] for r in part})
        per_stratum = {}
        for s in strata:
            ref_s = [r['sample'] for r in part if r['stratum'] == s and r['condition'] == reference]
            cond_s = [r['sample'] for r in part if r['stratum'] == s and r['condition'] == cond]
            if not ref_s or not cond_s:
                continue
            keys = set.intersection(*[set(keyed.get(x, {})) for x in ref_s + cond_s])
            per_stratum[s] = {k: _change(_mean([keyed[x][k] for x in cond_s]), _mean([keyed[x][k] for x in ref_s]), kind)
                              for k in keys}
        if not per_stratum:
            continue
        keys = sorted(set.intersection(*[set(k for k, v in d.items() if v is not None) for d in per_stratum.values()]),
                      key=_key_order)
        change = {k: _mean([d[k] for d in per_stratum.values()]) for k in keys}

        def summary(d):
            v = sorted(x for x in d.values() if x is not None)
            med = (v[len(v) // 2] if len(v) % 2 else (v[len(v) // 2 - 1] + v[len(v) // 2]) / 2) if v else None
            return {'n': len(v), 'median': med, 'mean': _mean(v), 'higher': sum(x > 0 for x in v),
                    'lower': sum(x < 0 for x in v)}
        out[f'{cond} vs {reference}'] = {
            **summary(change), 'change': _mean(list(change.values())), 'interval': bl.mean_interval(change),
            'interval_kind': f'{pair_by} draws', 'pair_by': pair_by, 'field': field_name,
            'keys': change, 'strata': {s: {**summary({k: d.get(k) for k in keys}), 'keys': d}
                                       for s, d in per_stratum.items()} if len(per_stratum) > 1 else {}}
    return out


def _paired_pairs(rows, keyed, weighed, reference, conditions, kind, field_name, cols):
    """{contrast: for a table with one row per chromosome pair (cols = chrom1, chrom2): the change of the sample values
    (the weighted mean over the pairs both sides hold; inside each stratum first, then averaged over the strata), the
    change at each pair, and the delete-one-chromosome jackknife of the change: each chromosome and every pair it is in
    left out of both maps in turn (a chromosome's pairs share it, so the pairs are not drawn one by one); its 95 %
    interval (blocks.jackknife_interval) and the range of the change with one chromosome left out}."""
    from hicrun import blocks as bl
    out = {}
    for cond in conditions:
        part = [r for r in rows if r['condition'] in (reference, cond)]
        sides = {}
        for s in sorted({r['stratum'] for r in part}):
            ref_s = [r['sample'] for r in part if r['stratum'] == s and r['condition'] == reference]
            cond_s = [r['sample'] for r in part if r['stratum'] == s and r['condition'] == cond]
            if ref_s and cond_s:
                sides[s] = (ref_s, cond_s)
        if not sides:
            continue
        samples = [x for a, b in sides.values() for x in a + b]
        pairs = sorted(set.intersection(*[{k for k, v in keyed.get(x, {}).items() if v == v} for x in samples]),
                       key=lambda k: (_key_order(k[0]), _key_order(k[1])))
        if not pairs:
            continue
        chroms = sorted({c for k in pairs for c in k}, key=_key_order)

        def effect(leave=None):
            per = []
            for ref_s, cond_s in sides.values():
                m = lambda xs: _mean([_weighted_mean({k: keyed[x][k] for k in pairs}, weighed[x], leave) for x in xs])
                per.append(_change(m(cond_s), m(ref_s), kind))
            return None if None in per else _mean(per)

        full = effect()
        left = {c: effect(c) for c in chroms}
        change = {k: _mean([_change(_mean([keyed[x][k] for x in b]), _mean([keyed[x][k] for x in a]), kind)
                            for a, b in sides.values()]) for k in pairs}
        v = sorted(x for x in change.values() if x is not None)
        med = (v[len(v) // 2] if len(v) % 2 else (v[len(v) // 2 - 1] + v[len(v) // 2]) / 2) if v else None
        kept = [x for x in left.values() if x is not None]
        out[f'{cond} vs {reference}'] = {
            'n': len(pairs), 'chromosomes': len(chroms), 'change': full, 'median': med, 'mean': _mean(v),
            'higher': sum(x > 0 for x in v), 'lower': sum(x < 0 for x in v),
            'interval': bl.jackknife_interval(full, left), 'interval_kind': 'delete-one-chromosome jackknife',
            'left_out': (min(kept), max(kept)) if kept else None, 'left': left,
            'pair_by': ', '.join(cols), 'field': field_name, 'keys': change,
            'strata': {} if len(sides) == 1 else {s: {} for s in sides}}
    return out


def _key_order(k):
    """chr2 before chr10: the number in a key, then the key."""
    m = re.search(r'(\d+)', str(k))
    return (int(m.group(1)) if m else float('inf'), str(k))


def _against_yardstick(y, reference):
    """The yardstick's answer in the paired line, next to the paired interval, so the interval is not quoted without
    it: the paired interval is within one map and does not hold the difference between strata."""
    if not y:
        return ''
    verdict = 'yes' if y['larger'] == y['of'] else 'no' if not y['larger'] else 'in part'
    return (f'; larger than the difference between {y["field"]} at {reference} ({rs.g(y["spread"])}): {verdict}, in '
            f'{y["larger"]} of {y["of"]} (this interval is within one map and does not hold that difference)')


def _paired_text(x, y=None, reference=None):
    """The paired summary of one contrast; with its yardstick `y`, the yardstick's answer right after the interval."""
    against = _against_yardstick(y, reference)
    if x.get('chromosomes') is not None:
        iv, lo = x['interval'], x['left_out']
        return (f'paired by chromosome pair ({x["n"]} pairs of {x["chromosomes"]} chromosomes'
                + (f', the change inside each {x["field"]} first, then averaged' if x['strata'] else '') + '): '
                f'change {rs.g(x["change"])} '
                + (f'(95% delete-one-chromosome jackknife {rs.g(iv[0])} to {rs.g(iv[1])}'
                   if iv else f'(no interval: fewer than {3} chromosomes')
                + (f'; with one chromosome left out {rs.g(lo[0])} to {rs.g(lo[1])})' if lo else ')') + against
                + f'; {x["higher"]} pairs higher, {x["lower"]} lower; within-map: the chromosomes of one map, '
                'not biological replicates')
    pb, iv = x['pair_by'], x['interval']
    head = (f'paired by {pb} ({x["n"]} {pb} values'
            + (f', the change inside each {x["field"]} first, then averaged' if x['strata'] else '') + '): '
            f'median change {rs.g(x["median"])}, mean {rs.g(x["mean"])} '
            + (f'(95% over {pb} draws {rs.g(iv[0])} to {rs.g(iv[1])})' if iv else f'(no interval: fewer than 3 {pb} values)')
            + against + f'; {x["higher"]} higher, {x["lower"]} lower')
    each = '; '.join(f'{s} median {rs.g(d["median"])} ({d["higher"]} higher, {d["lower"]} lower)'
                     for s, d in x['strata'].items())
    within = rs.WITHIN_MAP if pb == 'chrom' else f'within-map: the {pb} values of one map paired, not biological replicates'
    return head + (f'; in each {x["field"]}: {each}' if each else '') + f'; {within}'


def _write_paired(path, paired, cols):
    lines = ['\t'.join(['contrast', *cols, 'change', 'stratum_changes'])]
    for contrast, x in paired.items():
        for k, v in x['keys'].items():
            per = {s: d['keys'].get(k) for s, d in x['strata'].items() if 'keys' in d}
            lines.append('\t'.join([contrast, *(k if isinstance(k, tuple) else (str(k),)), rs.g(v),
                                    json.dumps(per) if per else '']))
    _atomic_text(path, '\n'.join(lines) + '\n')


def _units_text(units, column, col):
    """The places of the units against the reference range under the two readings, for a contrast with no spread:
    a fork when they lie outside it on opposite sides, else no fork by the units."""
    a, b, fork = units
    if fork:
        return f'; units {a} the reference range under {column}, {b} it under {col}: opposite directions'
    if a == b == 'inside':
        return '; within the reference range under both readings: no fork by the units'
    return f'; units {a} the reference range under {column}, {b} it under {col}: not on opposite sides, no fork by the units'


def _level_of(sample, level):
    value = sample.record.get(level)
    return '' if value is None else str(value)


def _clip(text, n=300):
    """text cut at a separator or space before n characters, never inside a word, with where the rest is."""
    text = str(text or '')
    if len(text) <= n:
        return text
    cut = max(text.rfind('; ', 0, n), text.rfind(', ', 0, n), text.rfind(' ', 0, n))
    return text[:cut if cut > 0 else n].rstrip(' ,;') + ' ... (whole in comparison.tsv)'


def _compare_card(folder, column, design, table, out=None):
    """The comparison card, a record for people: the primary test row of each contrast and the design, then the
    call's problems and choices (as in its result), then every row."""
    lines = [f'# Comparison of {column}' + (f': {out.status}' if out is not None else ''), '',
             'Primary test (the test over the design):',
             *[f'- {rs.test_row_text(r)}' for r in rs.result_rows(table)],
             *([f'- {c}: {_yardstick_text(y, design["reference"])}' for c, y in out.yardstick.items()]
               if out is not None else []),
             *([f'- {c}: {_paired_text(x, out.yardstick.get(c), design["reference"])}' for c, x in out.paired.items()]
               if out is not None else []), '',
             f'Reference: {design["reference"]}; compared: {", ".join(design["conditions"])}; strata: '
             f'{design["strata_field"] or "none"}; units per condition: '
             + '; '.join(f'{c} {len(u)}' for c, u in design['units'].items()),
             f'Registered pairs used: {len(design["pairs"])}' + (f' ({", ".join(f"{a}/{b}" for a, b in design["pairs"])})'
                                                                if design['pairs'] else ''),
             *([design['unit_line']] if design.get('unit_line') else []),
             *([f'Without the field {design["unit_source"]}, each its own unit: {", ".join(design["own_unit"])}']
               if design.get('own_unit') else []),
             *([f'Compared on the registry field {design["level"]} (reference and conditions are its values)']
               if design.get('level') else []),
             *([f'Within {design["within"]}: each {design["within"]} with both sides gives one effect (stratum_effect rows); '
                'the within_stratum row combines them and is primary when it has a sign-flip test over strata with '
                'distinct units'] if design.get('within') else []),
             *([f'The registry declares a series by {design["series"].get("by")} with time {design["series"].get("time")}: '
                f'level={design["series"].get("time")!r}, within={design["series"].get("by")!r} compares time points '
                f'inside each {design["series"].get("by")} (one effect per {design["series"].get("by")})']
               if design.get('series') and not design.get('level') else []),
             '',
             *(['## Problems', *rs.problem_lines(out.problems, pointers=False), ''] if out is not None and out.problems else []),
             *(['## Choices', *[f'- {c["text"]}' for c in out.choices], ''] if out is not None and out.choices else []),
             'Tests use rank-sum over independent units (van Elteren across strata when strata exist), sign-flip '
             'on registered pairs, and when pairs and unmatched units are both present a restricted permutation with '
             'the pairs as blocks. The primary row (primary = True, counted by q_bh) is the sign-flip when every unit '
             'is in exactly one registered pair, the restricted permutation when pairs and unmatched units mix, else '
             'the unpaired test (a shared control or a unit in two pairs keeps the unpaired row primary). '
             'Exact tests enumerate the assignments. Monte Carlo tests sample assignments and report the sampling floor. '
             'q_bh applies Benjamini-Hochberg to the primary two-sided tests in this call. p_counts names what n '
             'and the permutations count in that row (registered units, registered pairs, or libraries when no unit is '
             'registered).', '',
             '| scope | design | primary | comparison | note |',
             '|---|---|---|---|---|']
    for row in sorted(table, key=lambda r: str(r.get('primary', '')).lower() != 'true'):
        if row.get('design') == 'interaction' and row.get('cell_means'):
            row = {**row, 'note': f'cell means {row["cell_means"]}; units {row.get("cell_n", "")}'
                   + ('; ' + row['note'] if row.get('note') else '')}
        primary = 'yes' if str(row.get('primary', '')).lower() == 'true' else ''
        lines.append('| ' + ' | '.join([row.get('scope', ''), row.get('design', ''), primary, rs.test_row_text(row),
                                        row.get('note') or row.get('flags') or '']) + ' |')
        if row.get('pair_differences'):
            lines.append(f'| pair differences |  |  | {_clip(row["pair_differences"])} |  |')
    lines += ['', f'Table: {folder}/comparison.tsv; units: {folder}/units.tsv (one value per unit)', '']
    _atomic_text(folder / 'CARD.md', '\n'.join(lines))


# --------------------------------------------------------------------------------------------------------------- query

@dataclass
class QueryResult:
    """A query's result. A query gives it in one of two forms:
    - as records (hicrun.page): gates (hard problems: hic.gate), readings (hic.reading) and forks (hic.fork), with the
      design line, a subject line, the columns of each section's table, extra files for More and its detail (the
      report's every listed value and table). The runtime renders RESULT.md (the decision page), REPORT.md (every
      record in full, the steps, the detail) and steps.tsv, and reads its steps' problems into gates or forks;
    - as an answer block (`answer`, Markdown) with its own problems (hic.problem); the query writes REPORT.md itself.
    Scripts read the records: .gates, .readings and .forks (each a list of dicts; an open fork has its page number in
    'id', F1..Fk, an agree fork 'agree')."""
    name: str
    folder: Path
    results: dict = field(default_factory=dict)       # step name -> MeasureResult / CompareResult
    answer: str = ''                                  # the result answer block (Markdown), supplied by the query code
    entry: int = None                                 # its run log line number, when the agent made the call
    problems: list = field(default_factory=list)      # its own (from the query code: hic.problem) and the steps' problems,
                                                      # merged by (kind, object), naming the steps
    choices: list = field(default_factory=list)       # the query parameters the caller changed, and its decisions
    text: str = ''                                    # the call's result file (RESULT.md)
    gates: list = None                                # records: the query's gates (hic.gate); after the call, every
                                                      # gate of the call (its own and its steps', merged)
    readings: list = field(default_factory=list)      # records: hic.reading
    forks: list = field(default_factory=list)         # records: hic.fork (open and agree)
    design: str = ''                                  # records: the design line (units, pairing, test, smallest p)
    subject: str = ''                                 # records: what was compared, on which data ('TNF vs Unstim, ...')
    columns: dict = field(default_factory=dict)       # records: {section: (value column, test column)} of its table
    more: list = field(default_factory=list)          # records: [(file, what)] for More, after REPORT.md and values.tsv
    detail: str = ''                                  # records: Markdown after the records in REPORT.md
    compared: tuple = ()                              # records: the conditions the question compares (reference,
                                                      # condition): a step's order turned with no spread opens a fork
                                                      # only between them (_turn_forks)

    def report(self):
        return (self.folder / 'REPORT.md').read_text()

    @property
    def result_path(self):
        return self.folder / 'RESULT.md'

    @property
    def status(self):
        return page.status(self.problems, self.forks)

    def __repr__(self):
        return (f'QueryResult({self.name}: {self.status}; result file {self.result_path}'
                + (f'; run log line {self.entry}' if self.entry else '') + f'; steps: {", ".join(self.results)})')


def query(name, ds, **params):
    """Run a verified query: a sourced, tested composition of measures and comparisons for one question type. The
    agent's own call appends its entry to the run log when it ends: status over its steps, then the query's result
    answer block, then where its tables are. The measures and comparisons inside it write no entry of their own."""
    with runlog.call() as top:
        try:
            out = _query(name, ds, **params)
        except PlanOnly as stop:
            if top:
                runlog.planned('query', name, stop, call={'dataset': getattr(ds, 'name', ds), 'given': params,
                                                          'resolved': getattr(stop, 'resolved', None)})
            raise
        except Exception as exc:
            if top:
                runlog.failed('query', name, exc)
            raise
        if top and isinstance(out, QueryResult):
            out.entry = runlog.write('query', name, out.status, out.result_path, problems=out.problems,
                                     choices=out.choices, forks=out.forks)
            runlog.show(out.text)
        return out


def _query(name, ds, **params):
    kind, record = catalog.get(name)
    if kind != 'query':
        raise MeasureError(f'{name} is a measure: use measure({name!r}, ...)' if kind == 'measure' else
                           f'{name} is a method note: hic describe {name}')
    if isinstance(ds, str):
        ds = load_dataset(ds)
    spec = record.get('parameters') or {}
    unknown = sorted(set(params) - set(spec))
    if unknown:
        raise MeasureError(f'{name}: unknown parameter(s) {unknown}; parameters: '
                           + '; '.join(f'{k} (default {v.get("default")!r})' for k, v in spec.items()))
    for key, value in params.items():
        _check_choice(name, key, spec[key], value)
    resolved = {k: params.get(k, v.get('default')) for k, v in spec.items()}
    path = catalog.query_code(record)
    module_spec = importlib.util.spec_from_file_location(f'hicrun_query_{name}', path)
    module = importlib.util.module_from_spec(module_spec)
    module_spec.loader.exec_module(module)
    import hicrun
    folder = config.work() / 'queries' / f'{name}-{hashlib.sha256(json.dumps(resolved, sort_keys=True, default=str).encode()).hexdigest()[:8]}'
    folder.mkdir(parents=True, exist_ok=True)
    import fcntl
    query_id, outer = ledger.new_id(), ledger.caller()
    with open(folder / '.lock', 'w') as lock:      # a second identical call waits, then reuses the jobs
        fcntl.flock(lock, fcntl.LOCK_EX)
        try:
            with ledger.inside_query(name, query_id):
                out = module.run(hicrun, ds, resolved, folder)
        except PlanOnly as stop:
            stop.resolved = resolved                # the query's parameters, defaults included, for the plan record
            raise
        except Exception as exc:
            ledger.append(id=query_id, caller=outer, kind='query', query=name, folder=str(folder), params=resolved,
                          dataset=ds.name, error=True, error_text=f'{type(exc).__name__}: {exc}'[-4000:])
            raise
        finally:
            fcntl.flock(lock, fcntl.LOCK_UN)
    if isinstance(out, QueryResult):
        _query_findings(out, spec, params, resolved)
        _atomic_text(out.result_path, out.text)
    ledger.append(id=query_id, caller=outer, kind='query', query=name, folder=str(folder), params=resolved,
                  dataset=ds.name, **({'problems': [{k: p[k] for k in ('kind', 'object', 'n', 'of')} for p in out.problems]}
                                     if isinstance(out, QueryResult) else {}))
    return out


def _query_findings(out, spec, given, resolved):
    """The query's problems (its own, which the query code gives as QueryResult(problems=[hic.problem(...)]), and its
    steps' problems, merged by kind and object, naming the steps), its changed parameters, and its result file: the
    answer block in the Result section, or, for a query given as records (hicrun.page), the decision page."""
    steps = [(k, v) for k, v in (out.results or {}).items() if isinstance(v, (MeasureResult, CompareResult))]
    out.choices = [{'param': k, 'value': v, 'how': 'changed', 'default': spec[k].get('default'),
                    'text': f'{k} = {v!r} ({rs.given_text(spec[k].get("default"))})', **rs.decision_of(spec[k])}
                   for k, v in given.items() if v != spec[k].get('default')]
    # a parameter marked decision: at its default is a key decision of this call too, as on a measure
    out.choices += [{'param': k, 'value': resolved.get(k), 'how': 'default', 'default': e.get('default'),
                     'text': f'{k} = {resolved.get(k)!r} (default; a decision: hic describe {out.name} --detail)',
                     **rs.decision_of(e)}
                    for k, e in spec.items() if isinstance(e, dict) and e.get('decision')
                    and (k not in given or given[k] == e.get('default'))]
    if page.is_page(out):
        return _page_findings(out, steps)
    problems = [{**p, 'from': [], 'items': list(p.get('items') or []), 'via': []} for p in out.problems or []]
    loose = {}
    for p in problems:
        if p['kind'] == 'depends on choice':
            loose.setdefault(rs.page_key(p), []).append((p, ''))
    problems = [p for p in problems if p['kind'] != 'depends on choice']
    for key, step in steps:
        name = step.name if isinstance(step, MeasureResult) else 'compare'
        for p in step.problems:      # the query writes its steps' problems in full: the gates in Problems, each
            src = f'step {key} ({name})'    # 'depends on choice' an open fork under the answer
            if p['kind'] == 'depends on choice':
                loose.setdefault(rs.page_key(p), []).append((p, src))
            else:
                problems.append({**p, 'from': [src], 'items': list(p.get('items') or []), 'via': []})
    out.problems = rs.merge(problems)
    out.forks = page.number([page.fork_of_problem(hits) for hits in loose.values()])
    answer = (out.answer or '').strip()
    if answer.startswith('## '):  # the block's own heading (kept in REPORT.md); the Result heading stands for it here
        answer = answer.split('\n', 1)[1].lstrip('\n') if '\n' in answer else ''
    turns = rs.turn_lines([(key, step.name, getattr(step, 'readings', None)) for key, step in steps
                           if isinstance(step, MeasureResult)])
    if turns:
        answer = answer.rstrip('\n') + ('\n\n' if answer.strip() else '') + '\n'.join(turns)
    files = [('REPORT.md', 'the same answer block, then every table (for people)')]
    if (out.folder / 'values.tsv').exists():
        files.append(('values.tsv', 'one row per sample'))
    # each step's result file under the folder they share (the work folder), given once
    paths = [Path(step.result_path) for _, step in steps[:16]]
    try:
        root = Path(os.path.commonpath([str(p) for p in paths])) if len(paths) > 1 else None
    except ValueError:
        root = None
    if root is not None and root != Path(root.anchor):
        files.append(('steps under', f'{root}/'))
    else:
        root = None
    for (key, step), path in zip(steps[:16], paths):
        files.append((f'step {key}', str(path.relative_to(root)) if root is not None else str(path)))
    if len(steps) > 16:
        files.append(('steps', f'+{len(steps) - 16} more (QueryResult.results)'))
    out.text = page.flat(f'# query {out.name}: {out.status}', f'{len(steps)} steps. Folder: {out.folder}',
                         out.problems, out.choices, answer.splitlines(), out.forks, files)


# an order of two conditions that turns along a choice with no spread on either side is a tie, not a turn, when on
# either side the two values differ by less than this share of the larger: two saddle strengths of 2.95 and 2.96 are
# one value at the precision a map without replicates gives (a library convention; split halves of one map differ by
# several percent)
TIE_SHARE = 0.02


def _tie(a, b):
    a, b = rs.num(a), rs.num(b)
    return a is None or b is None or abs(a - b) < TIE_SHARE * max(abs(a), abs(b), 1e-12)


def _turn_kept(item, compared):
    """(item with only the turns a page reads as a fork, item with the others): an order turn between the compared
    conditions (every pair when `compared` is empty) that is no tie on either side (_tie), and a sign turn on a row that
    names a compared condition; the other turns (a tie, conditions the question does not compare) are facts."""
    want = set(compared or ())

    def pair_ok(e):
        (_, x, y) = e[0]
        return (not want or {str(x), str(y)} == want) and not _tie(*e[4]) and not _tie(*e[8])

    def row_ok(k):
        return not want or any(str(v) in want for _, v in (k if isinstance(k, tuple) else ()))
    kept, rest = dict(item, forks=[]), dict(item, forks=[])
    for f in item.get('forks') or []:
        rows = f.get('unsettled') or []
        pairs = f.get('rank_unsettled') or []
        kept['forks'].append({**f, 'unsettled': [x for x in rows if row_ok(x[0])],
                              'rank_unsettled': [e for e in pairs if pair_ok(e)]})
        rest['forks'].append({**f, 'unsettled': [x for x in rows if not row_ok(x[0])],
                              'rank_unsettled': [e for e in pairs if not pair_ok(e)]})
    return kept, rest


def _turn_forks(steps, compared=()):
    """(open forks, facts) of the page from the steps' readings along the values of a choice (`across`) whose sign or
    order turns where the call gives no spread on either side: a fork per (measure, reading) for the turns between the
    compared conditions that are no tie (_turn_kept), the first step's numbers, the other steps that turn too named in
    its facts; the other turns are lines of the report (no spread, so no evidence of a turn: a fact, not a fork)."""
    got, facts = {}, []
    for key, step in steps:
        if not isinstance(step, MeasureResult):
            continue
        for item in getattr(step, 'readings', None) or []:
            if item.get('role') != 'across' or any(rs._across_evident(f) for f in item.get('forks') or []):
                continue
            kept, rest = _turn_kept(item, compared)
            branches = rs.across_branches(kept)
            if branches:
                got.setdefault((step.name, item['name']), []).append((key, kept, branches))
            said = rs._across_no_spread(rest)
            if said:
                facts.append(f'- step {key} ({step.name}), {item["name"]}: {said} (a tie under {TIE_SHARE:.0%} of the '
                             'value, or conditions the question does not compare: no fork)')
    out = []
    for (name, reading), hits in got.items():
        key, item, (what, branches) = hits[0]
        more = [k for k, _, _ in hits[1:]]
        out.append(page.fork(f'{item["choice"]} ({name}, step {key})', f'{what} of {reading}', branches,
                             facts=[f'steps {", ".join(more)} turn too (each step\'s result file)'] if more else [],
                             key=f'across:{name}:{reading}', table=item['file']))
    return out, facts


def _page_findings(out, steps):
    """The decision page of a query given as records: each step problem read by a fork of the query goes to that fork,
    or to a gate of the query that makes it moot (its report gives it in full); a 'depends on choice' nothing reads
    becomes a fork of its own; every other step
    problem is a gate. Then RESULT.md (hicrun.page.page), REPORT.md (page.report) and steps.tsv."""
    forks = [{**f, 'read_problems': []} for f in out.forks or []]
    reads = {r: f for f in forks for r in f['reads']}
    gates, loose = [], {}
    own = list(out.gates or []) + list(out.problems or [])
    for p in own:
        if p['kind'] == 'depends on choice':
            loose.setdefault(rs.page_key(p), []).append((p, 'this call'))
        else:
            gates.append({**p, 'from': [], 'items': list(p.get('items') or []), 'via': [], 'read_problems': []})
            # a gate that makes a step's choice moot reads it (page.gate reads=); a fork that reads it comes first
            for r in p.get('reads') or []:
                reads.setdefault(tuple(r), gates[-1])
    rows = []
    for key, step in steps:
        name = step.name if isinstance(step, MeasureResult) else 'compare'
        src = f'step {key} ({name})'
        for p in step.problems:
            f = reads.get((p['kind'], p['object'], p.get('measure') or ''))
            if f is not None:
                f['read_problems'].append((p, src))
            elif p['kind'] == 'depends on choice':
                loose.setdefault(rs.page_key(p), []).append((p, src))
            else:
                gates.append({**p, 'from': [src], 'items': list(p.get('items') or []), 'via': []})
        rows.append({'step': key, 'measure': name, 'status': step.status, 'problems': len(step.problems),
                     'result': str(step.result_path)})
    turned, turn_facts = _turn_forks(steps, out.compared)
    forks += [page.fork_of_problem(hits) for hits in loose.values()] + turned
    if turn_facts:
        out.detail = ('## Turns along a choice with no spread (facts, not forks)\n\n' + '\n'.join(turn_facts) + '\n\n'
                      + (out.detail or ''))
    readings = list(out.readings or [])
    page.check_keys(readings, forks)
    out.problems = out.gates = rs.merge(gates)
    out.readings, out.forks = readings, forks
    _atomic_text(out.folder / 'steps.tsv', page.steps_tsv(rows))
    failed = any(p['kind'] == 'failed jobs' for p in out.problems)
    line2 = (f'{out.subject.rstrip(".")}. ' if out.subject else '') + f'{len(steps)} step' + ('s' if len(steps) != 1 else '') + ('' if failed else ' ok') \
        + f'. Folder: {out.folder}'
    title = f'query {out.name}' + (f': {out.subject.rstrip(".")}' if out.subject else '')
    _atomic_text(out.folder / 'REPORT.md', page.report(title, line2, out.problems, out.choices, out.design, readings,
                                                       forks, rows, out.detail, out.columns))
    more = [('REPORT.md', 'every line in full, the step problems each fork reads, the steps, every table')]
    if (out.folder / 'values.tsv').exists():
        more.append(('values.tsv', 'one row per sample'))
    more += [tuple(m) for m in out.more or []]
    more.append(('steps.tsv', f'{len(steps)} step' + ('s' if len(steps) != 1 else '') + ', each with its result file'))
    out.text = page.page('query', out.name, line2, out.problems, out.choices, out.design, readings, forks, more,
                         out.columns)
