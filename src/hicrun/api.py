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
import math
import os
import threading
import time
from dataclasses import dataclass, field
from itertools import combinations
from pathlib import Path

from hicrun import catalog, config, design as study_design, fetch, ledger, maps, page, result as rs, run, runlog
from hicrun.data import Dataset, Sample, dataset as load_dataset
from hicrun.design import P_COLUMN
from hicrun.maps import DEPTH_COLUMNS, EQUAL
from hicrun.result import MeasureError
from hicrun.run import PlanOnly, clause_matches, run_job, run_many
from hicrun import schedule

CARD_ROWS = 40


@dataclass
class MeasureResult:
    """The .jobs field is a dict mapping each job label to its JobResult."""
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
    problems: list = field(default_factory=list)      # the call's gates (hicrun.result.problem: every kind is hard)
    choices: list = field(default_factory=list)       # the decisions of this call: changed, resolved, rules, decisions
    readings: list = field(default_factory=list)      # the measure's readings with this call's values (rs.readings)
    records: list = field(default_factory=list)       # the readings as the page gives them (hicrun.page records)
    forks: list = field(default_factory=list)         # the forks on the page (page.shown)
    text: str = ''                                    # the call's result file (RESULT.md), as printed
    card_lines: list = field(default_factory=list)    # lines of the card for people (units, weights, depth, ...)
    weights_line: str = ''                            # the card's line on the weights its maps were read with
    depth_line: str = ''                              # the card's line on the depth of the maps it read
    equal_gaps: str = ''                              # what its <column>_equal_depth columns lack (maps.equal_gaps)
    entry: int = None                                 # its run log line number, when the agent made the call
    depth_range: str = ''                             # full-depth support on a pileup page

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

    @property
    def result_path(self):
        return self.folder / 'RESULT.md'

    @property
    def gates(self):
        """The call's Problems section: its problems (every problem kind is hard, hicrun.result.KINDS)."""
        return self.problems

    @property
    def status(self):
        return page.status(self.gates, self.forks, failed=bool(self.jobs) and len(self.errors) == len(self.jobs))

    def __repr__(self):
        return (f'MeasureResult({self.name}: {self.status}; {len(self.jobs)} job(s); result file {self.result_path}'
                + (f'; run log line {self.entry}' if self.entry else '') + ')')


def _inputs_saying(record, words):
    """The inputs whose description says `words`:
      'named files' (at its start): a dict {name: file} given to every job as it is (not one file per sample);
      'by content': the file is bound as a copy named by its content (`_by_content`), so a job's key follows what the
        file holds, not the folder of the call that wrote it. A mask made by one job over a call's maps (common_mask)
        is read by each map's own job this way: that job is reused while the mask is the same, whatever other maps
        made it;
      'optional': the input may be left out."""
    said = lambda v: v.startswith(words) if words == 'named files' else words in v
    return {k for k, v in (record.get('inputs') or {}).items() if said(str(v).lower())}


def _dict_taken(record, key):
    """Whether input `key` takes a dict {name: table}: its description starts with 'named files' or gives a {name: ...}
    form (the binder and the definition page read this one rule)."""
    return '{' in str((record.get('inputs') or {}).get(key, '')) or key in _inputs_saying(record, 'named files')


ENTRY_FORMS = 'each entry a path, a group result, or a one-sample result'


def input_form(record, key):
    """The Python forms input `key` of a measure takes, as _measure binds them (_bind, _bind_named, _one_table and the
    group branch): the definition page prints it under the input and an argument error names it."""
    said = str((record.get('inputs') or {}).get(key, ''))
    per_sample = record.get('per', 'sample') == 'sample'
    if key in ('map', 'maps'):
        return 'no keyword: hicrun binds the maps of samples= (each sample\'s registered map at resolution=)'
    if key == 'hic' and per_sample:
        return 'no keyword: hicrun binds each sample\'s .hic from the registry'
    if key in _inputs_saying(record, 'named files'):
        form = '{name: table} (' + ENTRY_FORMS + ('), the same dict for every sample\'s job' if per_sample else ')')
    elif per_sample:
        form = ('a path (one file for every sample), {sample: path} (each sample\'s own file), or a result (a '
                'per-sample result: each sample\'s own table; a group result: its one table)')
    else:
        form = ('a path, or a result (a per-sample result: every sample\'s table; a group result: its one table)'
                + (', or a list of paths' if 'a list' in said else '')
                + (f', or {{name: table}} ({ENTRY_FORMS})' if _dict_taken(record, key) else ''))
    table = (record.get('input_tables') or {}).get(key)
    if isinstance(table, str):
        form += f'; a result is read through its {table} table'
    if key in (record.get('registered_inputs') or {}):
        form += '; a registered name for this assembly (the sole match is bound automatically)'
    if key in _inputs_saying(record, 'by content'):
        form += '; a path is bound by its content (a copy named by what it holds)'
    made = (record.get('made_by') or {}).get(key)
    if made:
        form += f'; left out, made by {made["measure"]} with this call\'s parameters'
    return form


def _arg_text(value, *, complete=False):
    """An argument as an example call writes it: a result by its measure, a long dict by its first entries."""
    if isinstance(value, (MeasureResult, CompareResult, QueryResult)):
        return f'<{getattr(value, "name", None) or "the"} result>'
    if isinstance(value, dict):
        entries = list(value.items()) if complete else list(value.items())[:2]
        items = [f'{k!r}: {_arg_text(v, complete=complete)}' for k, v in entries]
        return '{' + ', '.join(items + (['...'] if len(entries) < len(value) else [])) + '}'
    if isinstance(value, Path):
        return repr(str(value))
    return repr(value)


def example_call(func, first, given, *, dataset=None, complete=False, include_none=()):
    """'hic.<func>(<first>, ds, k=v, ...)': the call as given, with the arguments `given` holds (a fixed one in its
    place), for an argument error to show one valid call."""
    args = [repr(first) if isinstance(first, str) else _arg_text(first), 'ds' if dataset is None else repr(dataset)]
    args += [f'{k}={_arg_text(v, complete=complete)}' for k, v in given.items() if v is not None or k in include_none]
    return f'hic.{func}(' + ', '.join(args) + ')'


def _registered_inputs(record, ds, inputs, given):
    """Bind assembly-matched registered names to paths. Explain a choice in the affected Problem, if it holds."""
    explanations = {}
    for key, spec in record['registered_inputs'].items():
        candidates = ds.external_sets(spec['type'], spec['role']) if ds is not None else {}
        value = inputs.get(key)
        chosen = value if isinstance(value, str) and value in candidates else None
        if value is None and len(candidates) == 1:
            chosen = next(iter(candidates))
        if chosen:
            inputs[key] = candidates[chosen]
            explanations[key] = ('', f'Used the registered annotation {chosen}.')
        elif value is None and candidates:
            names = sorted(candidates)
            call = example_call('measure', record['name'], {**given, key: names[0]},
                                dataset=str(ds.path.resolve()), complete=True)
            explanations[key] = (f'Choose a registered annotation for {key}= ({", ".join(names)}). '
                                 f'For {names[0]}, run `{call}`.', '')
        elif value is None and spec.get('missing'):
            explanations[key] = (spec['missing'], '')
    problems = []
    for problem in record.get('problems') or []:
        action, note = explanations.get(problem.get('registered_input'), ('', ''))
        problems.append({**problem, 'means': f'{problem["means"]} {note}'.strip(),
                         'action': f'{problem["action"]} {action}'.strip()})
    return {**record, 'problems': problems}


def _by_content(path, data=None):
    """The file at `path` (or `data`, bytes, with its suffix) copied once to <work>/content/<sha256[:16]><suffix>
    (written once, never rewritten, so its size and time stay as the job key read them); that path."""
    src = Path(str(path))
    data = src.read_bytes() if data is None else data
    digest = hashlib.sha256(data).hexdigest()[:16]
    dest = config.work() / 'content' / f'{digest}{run.path_name(src.suffix)}'
    if not dest.is_file():
        dest.parent.mkdir(parents=True, exist_ok=True)
        tmp = dest.with_name(f'{dest.name}.{os.getpid()}.{threading.get_ident()}.tmp')
        try:
            tmp.write_bytes(data)
            os.link(tmp, dest)
        except FileExistsError:
            pass
        finally:
            tmp.unlink(missing_ok=True)
    return str(dest)


def _label_column(value, table=None):
    """The column a per-sample result's table (the first output by default) declares for the sample's label
    (`label_column` on the output), or None."""
    outputs = value.record.get('outputs') or {}
    spec = outputs.get(table or next(iter(outputs), None))
    return spec.get('label_column') if isinstance(spec, dict) else None


def _labelled(value, table, label, path):
    """The table of one sample of a per-sample result as another job reads it. When the output declares a label column
    (loop_calls: selected_on, the map the loops were called on) and the table has none, a copy with that column holding
    the sample's label, named by its content (_by_content): the cached table is the map's whatever its label, the copy
    is this sample's, so a job reading it is keyed by the label too. Else the table itself (a table that writes the
    column, as a pooled map's calls naming its members, keeps it)."""
    column = _label_column(value, table)
    lines = Path(path).read_text().splitlines() if column else []
    if not lines or column in lines[0].split('\t'):
        return path
    head = lines[0].split('\t')
    rows = [line.split('\t') for line in lines[1:] if line.strip()]
    ragged = [k for k, r in enumerate(rows, 2) if len(r) != len(head)]
    if ragged:
        raise MeasureError(f'{path}: row {ragged[0]} has {len(rows[ragged[0] - 2])} fields and the header {len(head)} '
                           f'({len(ragged)} such rows); the table cannot be handed on with the {column} column')
    head.append(column)
    rows = [r + [label] for r in rows]
    return _by_content(path, ''.join('\t'.join(r) + '\n' for r in [head] + rows).encode())


def _input_tables(record, key, value):
    """{sample: path} of the table a per-sample result gives as input `key`: the table the measure names for that input
    (`input_tables: {input: output table}`, when it reads another output than the first; or `{input: {producing
    measure: output table}}` when the input takes results of several measures and only some give it in another table),
    else the first declared output, each sample's labelled where the output declares a label column (_labelled). Only
    that file is bound into the job, so a recipe cannot read a table beside it."""
    table = (record.get('input_tables') or {}).get(key)
    if isinstance(table, dict):
        table = table.get(value.name)
    paths = value.tables(table)
    if table and not paths:
        raise MeasureError(f'input {key}: {record.get("name", "this measure")} reads the {table} table of the given '
                           f'{value.name} result, which has none (its tables: '
                           f'{", ".join(value.record.get("outputs") or {}) or "none"})')
    return {label: _labelled(value, table, label, path) for label, path in paths.items()}


def _source(value, sample_label=None):
    """{measure, label} of an input bound from a library result: the measure that wrote the table and the job whose
    table it is (the sample's own for a per-sample result read by a per-sample job; none when the job reads every
    sample's); None for a given file. The recipe reads them in job.json `sources`, so it names where an input came
    from without reading its path. A table given by its path out of a library job's folder (result.tables()[label])
    names the same: that job's measure and label (job.json)."""
    if isinstance(value, (str, Path)):
        return _job_table_source(Path(value))
    if not isinstance(value, MeasureResult):
        return None
    if value.per == 'sample':
        return {'measure': value.name, **({'label': sample_label} if sample_label else {})}
    return {'measure': value.name, 'label': next(iter(value.jobs), '')}


def _job_table_source(path):
    """{measure, label} of a table inside a job folder of this work folder (jobs/<measure>/<label>-<key>/out/...), from
    the folder's job.json; None for any other file."""
    try:
        parts = path.resolve().relative_to((config.work() / 'jobs').resolve()).parts
    except (ValueError, OSError):
        return None
    if len(parts) < 4 or parts[2] != 'out':
        return None
    try:
        label = json.loads((config.work() / 'jobs' / parts[0] / parts[1] / 'job.json').read_text()).get('label')
    except (OSError, ValueError):
        return None
    return {'measure': parts[0], 'label': label} if label else None


def _job_chroms(job):
    """The chromosomes a job read (its facts chroms; chromosomes in track_peaks' facts), or None when it records no
    list of names."""
    facts = job.facts or {}
    read = facts.get('chroms') if facts.get('chroms') is not None else facts.get('chromosomes')
    return read if isinstance(read, list) and read and all(isinstance(c, str) for c in read) else None


def _read_chroms(value, label=None):
    """{entry: {chroms, read}} of a library result: its call's chroms and the chromosomes a job read, for the sample's
    job when `label` is one of them or the result has one job (entry ''), else for each job (entry: its label), so a
    recipe reading several jobs' tables knows each one's; {} for a given file. A job that records none is left out
    (read as covering every chromosome)."""
    if not isinstance(value, MeasureResult) or not value.jobs:
        return {}
    jobs = ({'': value.jobs[label]} if label in value.jobs else
            {'': next(iter(value.jobs.values()))} if len(value.jobs) == 1 else dict(value.jobs))
    return {str(e): {'chroms': value.params.get('chroms'), 'read': read} for e, job in jobs.items()
            if (read := _job_chroms(job))}


def _joined_chroms(record, inputs_given, label=None):
    """{input: {entry: {chroms, read}}} of the inputs a measure joins (`joined_inputs:` on its definition), for each
    one a library result made (_read_chroms; a dict input: per name, '<name> <job>' for a result of several jobs), so
    the recipe reads the objects on the chromosomes every input covers (_hic.joined_chroms) and says which one left
    the others out."""
    out = {}
    for key in record.get('joined_inputs') or []:
        value = inputs_given.get(key)
        if isinstance(value, dict) and not isinstance(value, MeasureResult):
            found = {' '.join(x for x in (str(k), e) if x): scope for k, v in value.items()
                     for e, scope in _read_chroms(v, label).items()}
        else:
            found = _read_chroms(value, label)
        if found:
            out[key] = found
    return out


def _one_table(record, key, name, value, label=None):
    """The file of one entry of a dict input: a given path, a group result's table, or the one sample's table of a
    per-sample result (labelled as _input_tables labels it); with label, that job's table (an input made per layer and
    read by the job of the same sample or condition)."""
    if not isinstance(value, MeasureResult):
        return str(value)
    if value.per != 'sample':
        return str(value.table())
    paths = _input_tables(record, key, value)
    if label in paths:
        return str(paths[label])
    if len(paths) != 1:
        raise MeasureError(f'input {key}: {name}= is a {value.name} result of {len(paths)} samples ('
                           f'{", ".join(list(paths)[:6])}); an entry of the dict is one table: give one sample\'s result '
                           f'there ({value.name} with samples=[one]), or the result itself as {key}= (every sample\'s)')
    return str(next(iter(paths.values())))


def _bind_named(record, name, value, label=None):
    if not isinstance(value, dict) or not value:
        raise MeasureError(f'input {name} takes named files: a dict {{name: path}} ({ENTRY_FORMS}), got '
                           f'{type(value).__name__}; for example {name}={{\'<name>\': {_arg_text(value)}}}')
    return ({str(k): _one_table(record, name, k, v, label) for k, v in value.items()},
            f'{len(value)} named files ({", ".join(map(str, list(value)[:6]))})')


def _references(ds, record, resolution):
    """({name: file}, notes) of the reference tables the measure declares, for this dataset's assembly. A missing arms
    table reads whole chromosomes and a missing GC table GC from the genome FASTA, each said in a note; any other
    missing reference is an error."""
    references, notes = {}, []
    if ds is None:
        return references, notes
    declared = list(record.get('references') or [])
    if declared and str(ds.assembly) == 'unknown':
        from hicrun.register import assembly_fix
        notes.append(assembly_fix(ds))
    if 'gc' in declared and (fasta := ds.fasta(registered_only=True)):
        gc = config.reference_path(ds.assembly, f'gc.{int(resolution)}.parquet')
        if fetch.managed_reference(gc.parent) or not gc.is_file():
            references['fasta'] = fasta
            declared.remove('gc')
            notes.append(f'GC is computed from the genome FASTA registered for {ds.name}.')
    notes += fetch.prepare_references(ds.assembly, declared, resolution)
    for ref in declared:
        try:
            references[ref] = ds.reference_file(ref, resolution)
        except FileNotFoundError:
            if ref == 'arms':
                notes.append(f'assembly {ds.assembly} has no arms table in the references root, so regions are '
                             'whole chromosomes (view chrom)')
            elif ref == 'gc':
                notes.append(f'assembly {ds.assembly} has no GC table at {resolution} bp in the references root; the '
                             'recipe computes GC from the genome FASTA when one is registered (its facts say which '
                             'source each chromosome used)')
            else:
                raise
    if 'gc' in declared and 'gc' not in references and 'fasta' not in references:
        fasta = ds.fasta()      # GC from the sequence where the bin size has no GC table (keys with a table stay)
        if fasta is not None:
            references['fasta'] = fasta
    return references, notes


def _content_and_given(name, record, job_inputs, input_names, content, optional):
    """A job's bound inputs: each 'by content' file bound as the copy named by its content (_by_content); every input
    that is not optional given, else refused naming the measure's inputs."""
    for key in content & set(job_inputs):
        if isinstance(job_inputs[key], str):
            try:
                job_inputs[key] = _by_content(job_inputs[key])
            except OSError as exc:
                raise MeasureError(f'{name}: cannot read input {key}={job_inputs[key]!r}: {exc}') from exc
    missing = sorted(input_names - set(job_inputs) - optional)
    if missing:
        raise MeasureError(f'{name}: inputs {missing} are not given; {record.get("inputs")}')


CALL_FORM = 'or an earlier call of this work folder (its folder, run log number or call id), read as its result'


def _called(name, record, key, value):
    """Input `key` as its job reads it, settled before any job starts: a file given by a relative path made absolute
    (the job runs in a folder of its own); an earlier call named by its folder, its run log number or its call id
    bound as that call's result (_folder_result), whose table the binding then picks as for a result given in Python;
    a result or anything else that is not a path as given. Any other text is refused, saying what was given and what
    the input takes."""
    if value is None:
        raise MeasureError(f'{name}: input {key} needs a file or a result, got None')
    if isinstance(value, bool) or not isinstance(value, (str, Path, int)):
        return value
    from hicrun import calls
    text = str(value)
    file, sep, inner = text.partition('::')          # a map URI: file.mcool::/resolutions/<bp>
    path = Path(file).expanduser()
    if path.is_file():
        return str(path.resolve()) + sep + inner
    try:
        rec = None if path.is_dir() else calls.call_of(text)
    except ValueError as exc:
        raise MeasureError(f'{name}: {key}={text!r}: {exc}') from None
    folder = path if path.is_dir() else Path(str(rec['result'])).parent if rec and rec.get('result') else None
    if folder is not None:
        return _folder_result(name, key, text, folder.resolve())
    raise MeasureError(f'{name}: {key}={text!r} is no file, no call folder and no run log number or call id of this '
                       f'work folder ({config.work()}); {key}= takes {input_form(record, key)}, {CALL_FORM}')


def _folder_result(name, key, text, folder):
    """The MeasureResult of the measure call whose result folder is `folder`, from its jobs.tsv (each job's tables and
    facts), the ledger (its parameters) and the run log (its number and problems), as if its call had been made here;
    a query's folder or any other folder is refused, naming the steps' folders for a query."""
    steps = folder / 'steps.tsv'
    if steps.is_file():
        with steps.open() as handle:
            rows = list(csv.DictReader(handle, delimiter='\t'))
        listed = '; '.join(f'{r["step"]} ({r["measure"]}): {Path(r["result"]).parent}' for r in rows[:12]
                           if r.get('result', '').endswith('RESULT.md'))
        raise MeasureError(f'{name}: {key}={text!r} is a composite analysis ({folder.name}), whose steps give several '
                           f'tables; give the folder of the step whose table {key}= reads: {listed}')
    measure = folder.parent.name
    try:
        kind, record = catalog.get(measure) if (folder / 'jobs.tsv').is_file() else (None, None)
    except KeyError:
        kind = None
    if kind != 'measure':
        raise MeasureError(f'{name}: {key}={text!r} is the folder {folder}, which holds no call of a measure (a call\'s '
                           f'folder has a RESULT.md and a jobs.tsv); {key}= takes a file, {CALL_FORM}')
    jobs, errors = {}, []
    with (folder / 'jobs.tsv').open() as handle:
        for r in csv.DictReader(handle, delimiter='\t'):
            try:
                facts = json.loads((Path(r['folder']) / 'result.json').read_text()).get('facts') or {}
            except (OSError, ValueError):
                facts = {}
            tables = {c[len('table:'):]: v for c, v in r.items() if c.startswith('table:') and v}
            jobs[r['label']] = run.JobResult(r['label'], Path(r['folder']), tables, {}, facts, [], 0.0, True,
                                             error=r.get('error') or '')
            errors += [r['error']] if r.get('error') else []
    if not jobs or len(errors) == len(jobs):
        raise MeasureError(f'{name}: {key}={text!r} is the call {folder}, whose jobs all failed: it has no table to '
                           'read (its RESULT.md says why)')
    row = next((r for r in reversed(ledger.read('measure')) if str(r.get('folder')) == str(folder)), {})
    ended = next((c for c in reversed(runlog.calls_of()) if Path(str(c.get('result'))).parent == folder), {})
    return MeasureResult(name=measure, record=record, params=row.get('params') or {}, changed=row.get('changed') or {},
                         jobs=jobs, folder=folder, per=record.get('per', 'sample'), errors=errors,
                         problems=ended.get('problems') or [], entry=ended.get('call'),
                         call={'given_as': text})


def _bind(name, value, sample_label, record=None):
    if isinstance(value, MeasureResult):
        if value.per == 'sample':
            paths = value.tables()
            if sample_label not in paths:
                raise MeasureError(f'input {name}: {value.name} has no table for {sample_label} (has {list(paths)})')
            return str(_labelled(value, None, sample_label, paths[sample_label])), f'{value.name} of {sample_label}'
        table = ((record or {}).get('input_tables') or {}).get(name)
        if isinstance(table, dict):
            table = table.get(value.name)
        if table:
            paths = value.tables(table)
            if not paths:
                raise MeasureError(f'input {name}: {record.get("name", "this measure")} reads the {table} table of '
                                   f'the given {value.name} result, which has none')
            return str(next(iter(paths.values()))), f'{value.name} ({table})'
        return str(value.table()), f'{value.name} ({", ".join(value.params.get("_members", [])) or "group"})'
    if isinstance(value, dict):
        if sample_label not in value:
            raise MeasureError(f'input {name}: a dict here is {{sample: path}}, each sample\'s own file, and it has no '
                               f'entry for {sample_label} (its keys: {", ".join(map(str, list(value)[:6]))}); give '
                               'one entry a sample, one path for every sample, or a result')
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
        base = _registry_fields(label, sample, units)
        # a group measure over one map writes one row naming its sample: take that name, not the job label
        if table == 'agreement' or len(reader) > 1 or (result.per == 'group' and reader and reader[0].get('sample')):
            for row in reader:
                label2 = row.get('sample', label)
                rows.append({**_registry_fields(label2, samples_by_label.get(label2), units), **fields(row)})
        elif reader:
            rows.append({**base, **fields(reader[0])})
    return rows


REGISTRY_FIELDS = ('cohort', 'batch', 'series', 'replicate', 'paired_control', 'study_sample')


def _registry_fields(label, sample, units):
    """The columns a values.tsv row carries from the registry: the sample, and when it is a registered sample its
    condition, unit and each of REGISTRY_FIELDS it has."""
    out = {'sample': label}
    if sample is not None:
        out.update(condition=sample.condition, unit=sample.unit_for(units))
        out.update({k: sample.record[k] for k in REGISTRY_FIELDS if sample.record.get(k) not in (None, '')})
    return out


def _write_tsv(path, rows):
    """`rows` as one TSV written whole: the columns in the order they first appear, a value a row lacks empty, lines
    ending in a newline; an empty file for no rows."""
    text = ''
    if rows:
        buf = io.StringIO()
        writer = csv.DictWriter(buf, fieldnames=list(dict.fromkeys(k for r in rows for k in r)), delimiter='\t',
                                lineterminator='\n', restval='')
        writer.writeheader()
        writer.writerows(rows)
        text = buf.getvalue()
    _atomic_text(path, text)


def _fmt(value):
    try:
        x = float(value)
    except (TypeError, ValueError):
        return str(value)
    if x != x:
        return 'NaN'
    return f'{x:.4g}'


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
        lines += ['## Problems', *page.gate_lines(result.problems, [], full=True), '']
    if result.choices:
        lines += ['## Choices', *[f'- {c["text"]}' for c in result.choices], '']
    shown = {k: v for k, v in result.params.items() if not k.startswith('_')}
    lines.append('Parameters: ' + ', '.join(f'{k}={v!r}' + (
        '' if k not in result.changed else f' (laboratory default; definition default {result.changed[k]["default"]!r})'
        if result.changed[k].get('lab_default') else f' (changed from default {result.changed[k]["default"]!r})')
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


def _redone(value):
    """Whether an input is redone on the drawn maps of an equal-depth branch: a result computed from maps, unless its
    measure says it is used as it is (`equal_depth_branch: as_given`: a fixed set, made once and read at the depth it
    was made at); a dict, when one of its values is."""
    if isinstance(value, dict) and not isinstance(value, MeasureResult):
        return any(_redone(v) for v in value.values())
    return (isinstance(value, MeasureResult) and bool(value.depth) and bool(value.call)
            and value.record.get('equal_depth_branch') != 'as_given')


def _given_lists(record, inputs_given, ds):
    """{input: (samples, the library call that makes the same calls at equal depth or None, whether this measure reads
    that call's result at both depths)} of the inputs given as files named after registered samples ({sample: file}:
    a caller's lists, each made on that sample's own map, read as they are), when the measure's readings follow depth
    (it names the depth note): the lists whose maps' depth the call reads and sets beside each other."""
    if ds is None or rs.DEPTH_NOTE not in (record.get('methods') or []):
        return {}
    from hicrun.register import feature_kind
    samples = {s.name: s for s in ds.samples()}
    both = bool((record.get('depth_sensitive') or {}).get('draws'))
    out = {}
    for key, value in inputs_given.items():
        if not isinstance(value, dict) or isinstance(value, MeasureResult):
            continue
        names = [k for k, v in value.items() if k in samples and isinstance(v, (str, Path))]
        if len(names) < 2:
            continue
        # a registered list says which caller made it (its role); another list, what makes this input when not given
        roles = {next((r for r, rec in ds.features(samples[n]).items()
                       if os.path.realpath(rec['path']) == os.path.realpath(str(value[n]))), None) for n in names}
        agains = {feature_kind(r)[1] for r in roles if r is not None}
        again = agains.pop() if None not in roles and len(agains) == 1 else \
            ((record.get('made_by') or {}).get(key) or {}).get('measure')
        out[key] = (names, again, both and again is not None)
    return out


def _again(name, ds, call, **kw):
    """`name` run on the samples, cores and units of `call` (a result's call record) at full depth, keywords over the
    call's label: an input made again (_redo_inputs, _remade, _beside_at) or made (_made)."""
    return measure(name, ds, **{'samples': call.get('samples'), 'cores_per_job': call.get('cores_per_job'),
                                'label': call.get('label'), 'units': call.get('units', 'registry'), 'depth_draws': 0,
                                **kw})


def _beside_input(record, ds, samples, call, params, inputs):
    """Read a per-sample summary on a second input at full depth. Queries compose their own steps.

    The definition pairs two input measures. A series can supply the group input from all the selected maps,
    without choosing a time point as the reference. A supplied group input can be read beside individual ones.
    """
    spec = record['beside_input']
    if not runlog.top_level() or not ds or len(samples) < 2:
        return
    key = spec['input']
    source = inputs.get(key)
    if not isinstance(source, MeasureResult) or not clause_matches(spec.get('when') or {}, params):
        return
    rule = spec['sources'].get(source.name)
    if not rule or not clause_matches(rule.get('when') or {}, source.params):
        return
    if rule.get('series'):
        time = (ds.record.get('series') or {}).get('time')
        if not time or len({s.record[time] for s in samples if s.record.get(time) is not None}) < 2:
            return
    elif len({s.condition for s in samples}) < 2:
        return
    # Keep the input's analysis settings, and read the same maps and layer as the outer call.
    making = {k: source.params[k] for k in spec['inherit'] if k in source.params}
    making.update({k: params[k] for k in spec['params']})
    inherited = source.call.get('given', {})
    if spec.get('inputs') and 'given_as' in source.call:
        # A folder or run number has no Python arguments. Recover shared files such as the orientation track.
        job = next(j for j in source.jobs.values() if not j.error)
        try:
            inherited = json.loads((job.folder / 'job.json').read_text())['inputs']
        except (OSError, ValueError, KeyError) as exc:
            raise MeasureError(f'cannot recover inputs of {source.name} from {job.folder}') from exc
    for k in spec.get('inputs') or []:
        if k in inherited:
            making[k] = inherited[k]
    selected = {**call, 'samples': samples}
    other = _again(rule['measure'], ds, selected, label=None, **making)
    if other.errors:
        raise MeasureError(f'{key} beside the supplied input: {other.errors[0]} ({other.folder})')
    branch = _again(record['name'], ds, selected, **{**call['given'], key: other})
    if branch.errors:
        raise MeasureError(f'{record["name"]} on {other.name}: {branch.errors[0]} ({branch.folder})')
    return rule, branch, other


def _redo_inputs(value, draw):
    """An input redone on the drawn maps when it was computed from maps (_redone); anything else as given."""
    if _redone(value) and isinstance(value, MeasureResult):
        memo = draw.setdefault('_memo', {})
        if id(value) not in memo:
            call = value.call
            memo[id(value)] = _again(value.name, value.dataset, call, _draw=draw,
                                     label=f'{call.get("label") or "x"}-equal-depth-s{draw["seed"]}',
                                     **{k: _redo_inputs(v, draw) for k, v in call.get('given', {}).items()})
        return memo[id(value)]
    if isinstance(value, dict) and any(isinstance(v, MeasureResult) for v in value.values()):
        return {k: _redo_inputs(v, draw) for k, v in value.items()}
    return value


def _inputs_at(record, params, inputs_given, given):
    """A measure owns the settings of its inputs it declares in `inputs_at:` ({input: {input_param: own_param}}, or
    {input_param: {param: own_param}}): a given result made at another setting is made again at the measure's own, as
    the same job of the same measure (so reused when it was run before and shared with other callers). The values are
    compared as given: an input recipe that reads a value on its own grid (a window on the bin grid) does so itself.
    Updates inputs_given and given (so the equal-depth branch redoes the remade input); returns the card lines. An
    entry with `beside: <own_param>` also makes the input at that parameter's value, handed to the recipe as
    `<input>_beside` and read beside the main one;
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
        own_name = own if isinstance(own, str) else own['param']
        target = params[own_name]
        if str(value.params.get(theirs)) != str(target):
            want[theirs] = target
            said.append((theirs, own_name, target, value.params.get(theirs)))
    if not want:
        return lines
    remade = _again(value.name, value.dataset, value.call, **{**value.call.get('given', {}), **want})
    inputs_given[key] = given[key] = remade
    for theirs, own_name, target, old in said:
        unit = rs.size if 'window' in theirs or theirs.endswith('_bp') else str
        lines.append(f'{key} ({value.name}) made again at {theirs}={unit(target)} (given: {unit(old)}); '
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
        main_value = value.params.get(theirs)
        if str(alt) == str(main_value):
            continue
        side = _again(value.name, value.dataset, value.call, **{**value.call.get('given', {}), theirs: alt})
        inputs_given[side_key] = given[side_key] = side
        unit = rs.size if 'window' in theirs or theirs.endswith('_bp') else str
        lines.append(f'{side_key} ({value.name}) made at {theirs}={unit(alt)} beside the {unit(main_value)} input and '
                     f'read beside it; pass {own["beside"]}=0 to skip it'
                     + (f'; {len(side.errors)} of its jobs failed' if side.errors else ''))
        break
    return lines


def _layer_samples(ds, call):
    return ([ds.sample(n) for n in call['samples']] if call['samples'] else
            [s for s in ds.samples() if maps.has_map(s)])


def _stored_layers(record, ds, call, params, key, spec_record=None):
    """A list of layers (`key`: loop_calls' dots_resolutions) left at its default keeps the layers every map of the call
    stores, or — when the parameter declares `layers: {min, max}` (dots: cooltools' 4-28 kb automated-kernel range) —
    replaces any missing default layer with the nearest shared layer in that range in log-scale (ties finer), deduplicated
    and sorted. Returns the line that says so ('' when every map stores them all); a list the caller gave is read as
    given. When `layers:` is declared and no shared layer falls in range, raises MeasureError before any job runs."""
    entry = dict((record.get('parameters') or {}).get(key) or {})
    if not entry.get('layers') and spec_record is not None:
        entry = {**((spec_record.get('parameters') or {}).get(key) or {}), **entry}
    default = entry.get('default')
    if ds is None or key in call['given'] or params.get(key) != default or not isinstance(default, list):
        return ''
    chosen = _layer_samples(ds, call)
    stored = [set(s.resolutions()) for s in chosen if s.resolutions()]
    if not stored:
        return ''
    shared = set.intersection(*stored)
    if all(int(v) in shared for v in default):
        return ''
    bounds = entry.get('layers')
    if bounds:
        lo, hi = int(bounds['min']), int(bounds['max'])
        eligible = sorted(r for r in shared if lo <= r <= hi)
        if not eligible:
            have = '; '.join(f'{s.name}: {sorted(s.resolutions())}' for s in chosen if s.resolutions())
            raise MeasureError(
                f'{record["name"]}: no shared layer in {rs.size(lo)}-{rs.size(hi)} for default {key} {default} '
                f'(shared layers {sorted(shared)}; {have}); give {key}= on maps with an eligible layer, or see '
                f'hic describe {record["name"]} --detail for alternatives')
        kept = sorted({min(eligible, key=lambda r, t=int(v): (abs(math.log(r / t)), r)) for v in default})
    else:
        kept = [v for v in default if int(v) in shared]
        if not kept:
            return ''
    if kept == default:
        return ''
    params[key] = kept
    missing = ', '.join(str(v) for v in default if int(v) not in shared)
    if not bounds or (len(kept) == 1 and kept[0] in default):
        how = (f'so this is made at {", ".join(map(str, kept))} bp alone, without what the other layer adds '
               f'({key} on hic describe {record["name"]} --detail); give {key}= to choose')
    else:
        how = (f'so this is made at {", ".join(map(str, kept))} bp (nearest shared layer(s) in '
               f'{rs.size(int(bounds["min"]))}-{rs.size(int(bounds["max"]))} to {default}; '
               f'{key} on hic describe {record["name"]} --detail); give {key}= to choose')
    if bounds:
        usual = ' + '.join(rs.size(v) for v in default)
        how += f'. These are not the {usual} calls'
    return f'{key} {default} -> {kept}: {missing} bp is not a layer every map stores (shared layers {sorted(shared)}), {how}'


def _calling_layer(record, ds, call, params, target, layers):
    """With just one layer there is no child job. The parent must read that layer itself."""
    chosen = params[layers][0]
    try:
        layer = int(chosen)
    except (ValueError, TypeError):
        raise MeasureError(f'{record["name"]}: give {layers} as a list of bin sizes in bp') from None
    asked = params[target]
    if target in call['given']:
        actual = asked
        if asked in ('finest', 'coarsest', 'nearest'):
            actual, _, _ = maps.shared_layer(record, _layer_samples(ds, call), asked)
        if actual != layer:
            raise MeasureError(f'{record["name"]}: {target}={asked!r} conflicts with {layers}={params[layers]}. '
                               f'The single calling layer is {layer} bp. Omit {target} or set {target}={layer}.')
    params[target] = layer
    change = f'{asked} ->' if asked != layer else '='
    return f'{target} {change} {layer} bp (single calling layer of {layers})'


def _made(name, record, ds, call, params, changed, inputs_given, draw=None):
    """(card lines, notes) of the inputs a measure makes itself when they are not given (`made_by: {input: {measure,
    params}}`: that measure on the call's samples with these parameters (`all`: every one the call was given), at full
    depth or on this call's drawn maps, so its jobs are reused by every call that makes the same input; reference_loops:
    each condition's pooled loop_calls). `when`: only under these parameters. `each: {param: list param}`: one call per
    value of the list, the input a dict {value: result} read by the job of the same label (loop_calls: dots at each of
    dots_resolutions), none with one value. Given, the input is read as it is: those parameters are not read, and
    changing one is refused."""
    lines, notes = [], []
    for key, spec in (record.get('made_by') or {}).items():
        names = list(call['given']) if spec.get('params') == 'all' else spec.get('params') or []
        (target, over), = (spec.get('each') or {None: None}).items()
        if ds is not None and key not in inputs_given and clause_matches(spec.get('when') or {}, params):
            # a list of layers at its default, one made input a layer (here, or in the measure that makes the input):
            # the layers every map stores (or nearest in `layers: {min, max}` when a default layer is absent)
            inner_record = None if over else catalog.get(spec['measure'])[1]
            inner = [] if over else [m for m in (inner_record.get('made_by') or {}).values()
                                     if clause_matches(m.get('when') or {}, params)]
            pairs = ([(target, over)] if over else
                     [(t, o) for m in inner for t, o in (m.get('each') or {}).items() if o in names])
            for tgt, layers in pairs:
                said = _stored_layers(record, ds, call, params, layers, spec_record=inner_record)
                if said:
                    lines.append(said)
                if not tgt or tgt not in params or not isinstance(params.get(layers), (list, tuple)) or not params[layers]:
                    continue
                if len(params[layers]) == 1:
                    lines.append(_calling_layer(record, ds, call, params, tgt, layers))
                elif said and tgt not in call['given'] and params[tgt] in ('finest', 'coarsest', 'nearest'):
                    aligned = min(int(v) for v in params[layers])
                    asked = params[tgt]
                    params[tgt] = aligned
                    lines.append(f'{tgt} {asked} -> {aligned} bp (finest layer of {layers} {params[layers]}); '
                                 f'give {tgt}= to read another layer')
        if not clause_matches(spec.get('when') or {}, params) or (over and len(params[over]) < 2):
            continue
        if key in inputs_given:
            if spec.get('params') == 'all':
                continue
            stray = [n for n in names if n in changed and n in call['given']]   # not a laboratory default
            if stray:
                raise MeasureError(f'{name}: {", ".join(stray)} make {key} ({spec["measure"]}), and {key}= is given, so '
                                   f'they are not read: leave them out to read the given {key}, or leave {key}= out to '
                                   f'make it with them')
            params['_not_read'] = params.get('_not_read', []) + names     # no Choices line for them
            continue
        kw = {n: call['given'][n] if spec.get('params') == 'all' else params[n] for n in names}
        try:
            # each (another layer of the same map) is made on the parent's maps, drawn ones included; any other made
            # input (reference_loops' set) is made once at full depth and read on the drawn maps: one set at both depths
            made = ({str(v): _again(spec['measure'], ds, call, label=None, _draw=draw, **{**kw, target: v, over: [v]})
                     for v in params[over]} if over else
                    {None: _again(spec['measure'], ds, call, label=None, **kw)})
        except (MeasureError, ValueError) as e:
            raise MeasureError(f'{name}: {key} made by {spec["measure"]} failed: {e}'
                               + (f'; give {over}= values every map has' if over else '')) from e
        for at, m in made.items():
            setting = ', '.join(([] if spec.get('params') == 'all' else
                                 [f'{n}={m.params.get(n, params[n])}' for n in names]) + ([f'{target}={at}'] if over else []))
            if m.errors:
                raise MeasureError(f'{name}: {key} made by {spec["measure"]} ({setting}) failed: '
                                   f'{m.errors[0].splitlines()[0]} (result {m.folder})')
            lines.append(f'{key} made by {spec["measure"]} ({setting}; {len(m.jobs)} jobs: {", ".join(m.jobs)}); '
                         f'result {m.folder}')
            notes += [f'{spec["measure"]} {j.label}: {n}' for j in m.jobs.values() for n in j.notes]
        inputs_given[key] = made if over else made[None]
    return lines, notes


def _pooled_jobs(name, record, params, sample_objs, uris, cores, inputs_given, input_names, content, optional,
                 references, image, job_extra, ds, bound_desc, sample_job):
    """(jobs, labels) of a measure that pools its samples per condition (`pooled_by: <param>`; loop_calls pool full_depth
    or equal_depth): one job per condition, labelled by it, reading its samples' maps as `maps`. With equal_depth the
    conditions deeper than the shallowest carry draw_cis, the shallowest's cis contacts (map_depth, every chromosome
    of the map), so the shallowest's job is its full_depth job and each key holds the depth drawn to. A condition of
    one map not drawn is that sample's own job (`sample_job`, its parameter none: the cache of a per-sample call, the
    sample's own .hic where read), labelled by the sample."""
    # only an input made by condition (made_by each: named files, one per label) is bound per condition
    stray = [k for k in inputs_given if not ((record.get('made_by') or {}).get(k) or {}).get('each')]
    if stray:
        raise MeasureError(f'{name}: {record["pooled_by"]}={params[record["pooled_by"]]} reads each condition\'s maps only; '
                           f'{", ".join(stray)} is read per sample: give {record["pooled_by"]}=\'none\' with it')
    conditions = {}
    for s in sample_objs:
        conditions.setdefault(str(s.condition), []).append(s)
    cis = {}
    if params[record['pooled_by']] == 'equal_depth' and len(conditions) > 1:
        depth, _ = maps.depths(sample_objs, run_many(
            [maps.depth_job(s, uris[s.name], params.get('resolution'), True, None) for s in sample_objs],
            cores_per_job=cores))
        missing = [s.name for s in sample_objs if s.name not in depth]
        if missing:
            raise MeasureError(f'{name}: pool equal_depth: no cis contacts for {", ".join(missing)} (map_depth failed)')
        cis = {c: sum(float(depth[s.name]['cis_contacts']) for s in members) for c, members in conditions.items()}
    target = int(min(cis.values())) if cis else None
    own = {k: v for k, v in params.items() if not k.startswith('_') and k != record['pooled_by']}
    jobs, labels = [], []
    for c, members in conditions.items():
        if len(members) == 1 and not (cis and cis[c] > target):
            jobs.append(sample_job(members[0], {**params, record['pooled_by']: 'none'}))
            labels.append(members[0].name)
            continue
        job_inputs = {'maps': [{'label': s.name, 'path': uris[s.name], 'group': c} for s in members],
                      **{k: _bind_named(record, k, v, c)[0] for k, v in inputs_given.items()}}    # made per layer
        _content_and_given(name, record, job_inputs, input_names - {'map'}, content, optional)
        jobs.append(dict(measure=name, label=c, recipe_name=record['recipe'], inputs=job_inputs,
                         params={**own, **({'draw_cis': target} if cis and cis[c] > target else {})},
                         references=references, image_name=image, **job_extra,
                         context={'dataset': ds.name if ds else None, 'condition': c}))
        labels.append(c)
    bound_desc['maps'] = (f'{len(sample_objs)} maps pooled per condition ({params[record["pooled_by"]]}): '
                          + '; '.join(f'{c}: {", ".join(s.name for s in m)}' + (' (its own job)' if len(m) == 1 and
                                      not (cis and cis[c] > target) else '') for c, m in conditions.items()))
    return jobs, labels


def measure(name, ds=None, samples=None, cores_per_job=None, label=None, units='registry', depth_draws=None, _draw=None,
            cores=None, **given):
    """Run a measure (_measure says how its arguments bind). `cores`: the cores its jobs may use together (as
    `cores=<n>` on the command line; config.call_cores)."""
    with config.call_cores(cores), schedule.use():
        return _logged('measure', name, label,
                       lambda: _measure(name, ds, samples, cores_per_job, label, units, depth_draws, _draw, **given),
                       lambda stop: {'dataset': getattr(ds, 'name', ds),
                                     'samples': [getattr(s, 'name', s) for s in samples] if samples is not None else None,
                                     'units': units, 'depth_draws': depth_draws, 'cores_per_job': cores_per_job,
                                     'given': given})


def _logged(kind, name, label, run, plan_call, logged_name=None):
    """Run one call (`run`). The agent's own call (not one inside a query or inside another call) adds its line to the
    run log and prints its result file when it ends (`logged_name(result)` names it there, else `name`), writes its
    plan record (`plan_call(stop)`: how it was called) when it stops at the plan, and its failure when it fails."""
    with runlog.call(kind, name, label) as top:
        try:
            out = run()
        except PlanOnly as stop:
            if top:
                runlog.planned(kind, name, stop, label=label, call=plan_call(stop))
            raise
        except Exception as exc:
            if top:
                runlog.failed(kind, name, exc, label=label)
            raise
        if top and isinstance(out, (MeasureResult, CompareResult, QueryResult)):
            more = {'forks': out.forks, 'readings': out.records if isinstance(out, MeasureResult) else out.readings}
            if isinstance(out, CompareResult):
                more['strata'] = _strata_lines(out)
            out.entry = runlog.write(kind, logged_name(out) if logged_name else name, out.status, out.result_path,
                                     label=label, problems=out.gates, choices=out.choices, **more)
            from hicrun import figures
            figures.add_to_call(out, out.entry)         # the library's figures of the call, named on its page
            if sid := runlog.session_id():             # and its figures and tables in the session's folder
                try:
                    from hicrun import session_folder
                    session_folder.collect(config.work().expanduser().resolve(), sid,
                                           {'number': out.entry, 'path': Path(out.result_path)})
                except OSError:                     # never costs the call its result
                    pass
            runlog.show(out.text)
        return out


def _minutes(x):
    return f'{x:.2g}' if x < 10 else f'{x:.0f}'


def _job_times(name, record, resolution):
    """(median, low, high, what they are, measured in this work folder) of the minutes a job of `name` at `resolution` takes: from the jobs of it at
    this resolution already run in this work folder, else from its cost (minutes_per_sample_100kb: the median minutes
    of a job at 100 kb in earlier runs, minutes_range_100kb: their 10th to 90th percentile; a job at another
    resolution scales by sqrt(100 kb / resolution), which put 83 % of 13,559 recorded jobs within 2x). None: no
    measured time."""
    import math
    import statistics
    res = resolution if isinstance(resolution, int) and not isinstance(resolution, bool) and resolution > 0 else None
    layer = f' at {res // 1000} kb' if res and res % 1000 == 0 else (f' at {res} bp' if res else '')
    here = [r['seconds'] / 60 for r in ledger.read('job') if r.get('measure') == name and not r.get('reused')
            and r.get('seconds') and (r.get('params') or {}).get('resolution') == resolution]
    if here:
        return (statistics.median(here), min(here), max(here),
                f'its {len(here)} job(s){layer} in this work folder took {{}} each', True)
    cost = (record or {}).get('cost') or {}
    if cost.get('minutes_range_100kb') and cost.get('minutes_per_sample_100kb') is not None:
        scale = math.sqrt(1e5 / res) if res else 1.0
        lo, hi = (float(x) * scale for x in cost['minutes_range_100kb'])
        return (float(cost['minutes_per_sample_100kb']) * scale, lo, hi,
                f'earlier jobs of it{layer} took {{}} each (10th to 90th percentile of earlier runs)', False)
    return None


def _start_text(name, record, params, jobs, cores, draws=0, n_maps=0):
    """What the starting line says about a measure's jobs: how many run, on how many cores at a time, in how many
    rounds, and how long a job takes (_job_times). An expected end is given only from the jobs of this measure at this
    resolution already run in this work folder, when they lie within 2x of their median (the range spans at most 4x)
    and nothing else follows the jobs: set against the calls of 12-06 and 12-05 such a number was within 2x of the
    call's time for 84 % of 494 calls, one from the cost alone for 57 % of 92 (a job's time differs with its
    parameters), so from the cost the line gives the measured range only. With `draws` equal-depth draws to follow
    (each draws the `n_maps` maps and redoes the measure on them; they made most of the long calls of 12-06) no end
    either: the times of the jobs and of a map draw. None when every job is reused (a call run again: its draws are
    reused too)."""
    import math
    todo = run.would_run(jobs)
    if not todo:
        return None
    total = config.cores()
    per = max(1, min(int(cores or 1), total))
    at_once = min(max(1, total // per), len(todo))
    rounds = math.ceil(len(todo) / at_once)
    head = (f'{len(todo)} of {len(jobs)} job(s) to run ({len(jobs) - len(todo)} already computed), {per} core(s) a job, '
            f'{at_once} at a time on {config.cores_text(total, runlog.once("cores"))} ({rounds} round(s)); ')
    tail = '. Its run log line comes when the call ends.'
    own = _job_times(name, record, params.get('resolution'))
    spread = own[3].format(f'{_minutes(own[1])} to {_minutes(own[2])} min') if own else 'no measured time for its jobs'
    if draws:
        drawn = _job_times('map_draw', catalog.get('map_draw')[1], params.get('resolution'))
        return (head + f'no expected end for the whole call: {spread}; then, where the maps differ in depth, {draws} '
                f'equal-depth draw(s), each drawing the {n_maps} maps (map_draw, reused when done: ' +
                (drawn[3].format(f'{_minutes(drawn[1])} to {_minutes(drawn[2])} min') if drawn else 'no measured time')
                + ') and redoing the measure and its inputs on them' + tail)
    if not own or not own[4] or own[2] > 4 * max(own[1], 1e-9):
        return head + f'no expected end: {spread}' + tail
    minutes = rounds * own[0]
    end = time.strftime('%H:%M', time.gmtime(time.time() + 60 * minutes))
    return head + (f'about {_minutes(minutes)} min, ending about {end} UTC (about {_minutes(own[0])} min a job; '
                   f'{spread})') + tail


def _measure(name, ds=None, samples=None, cores_per_job=None, label=None, units='registry', depth_draws=None,
             _draw=None, **given):
    """Run a measure. Per-sample measures run one job per sample in parallel; group measures run one job.
    `samples`: names, Sample objects, or None (every sample of the dataset with a map). Inputs other than the map are
    keyword arguments named as in the measure's `inputs:` (see describe(name)).
    `units`: what one independent unit is for the measures that test or average over units ('registry' default: the
    registered unit field, else each library; 'pooled', 'samples' or a registry field, as in compare).
    `depth_draws`: equal-depth draws for a measure that reads maps (directly or through its inputs): every compared map
    is drawn per chromosome (cis) to the lowest cis contacts among them, rebalanced, and the measure redone; the
    results come beside the full-depth ones (<column>_equal_depth; a row or column left empty is named on the card).
    Default: the measure's `depth_sensitive.draws` (0 when it has none)."""
    kind, record = catalog.get(name)
    if kind != 'measure':
        raise MeasureError(f'{name} is a verified query: use query({name!r}, ...)' if kind == 'query' else
                           f'{name} is a method note: hic describe {name}')
    if isinstance(ds, str):
        ds = load_dataset(ds)
    call = {'samples': [s.name if isinstance(s, Sample) else s for s in samples] if samples is not None else None,
            'given': dict(given), 'label': label, 'units': units, 'cores_per_job': cores_per_job}
    input_names = set((record.get('inputs') or {}).keys())
    optional = _inputs_saying(record, 'optional')
    for key in optional.intersection(given):
        if given[key] is None:
            del given[key], call['given'][key]
    inputs_given = {k: given.pop(k) for k in list(given) if k in input_names and k != 'map'}
    if record.get('registered_inputs'):
        record = _registered_inputs(record, ds, inputs_given, call['given'])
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
    params, changed = catalog.resolve_params(record, given)
    said = rs.refused(record, params)
    if said:
        raise MeasureError(f'{name}: {said}')
    for key, when in (record.get('inputs_when') or {}).items():
        # an input read only under some parameters (loop_calls: the .hic with caller hiccups): else neither bound
        # nor in the job key
        if not clause_matches(when, params):
            if key in inputs_given:
                raise MeasureError(f'{name}: {key}= is read only with {when}; leave it out or set ' +
                                   ', '.join(f'{k}={v!r}' for k, v in when.items()))
            input_names.discard(key)
    for key, value in inputs_given.items():
        inputs_given[key] = ({k: _called(name, record, key, v) for k, v in value.items()} if isinstance(value, dict) else
                             [_called(name, record, key, v) for v in value] if isinstance(value, list) else
                             _called(name, record, key, value))
    remade = _inputs_at(record, params, inputs_given, call['given'])
    made_lines, made_notes = _made(name, record, ds, call, params, changed, inputs_given, _draw)
    remade += made_lines
    cores = cores_per_job or int((record.get('cost') or {}).get('cores', 1))
    recipe = record['recipe']
    image = record.get('image', run.DEFAULT_IMAGE)
    per = record.get('per', 'sample')
    sample_objs = []
    if samples is None and ds is not None and (per == 'sample' or input_names & {'map', 'maps'}):
        # no samples given: every registered sample with a map (said on the card's Inputs line)
        sample_objs = [s for s in ds.samples() if maps.has_map(s)]
    elif samples is not None:
        sample_objs = [s if isinstance(s, Sample) else ds.sample(s) for s in samples]
    notes = list(made_notes)
    problems, run_choices, card, why = [], [], {}, {}    # structure of this call (hicrun.result), rendered twice
    picked = maps.prefer_normalization(name, record, params, sample_objs, input_names)
    if picked:
        notes.append(picked)
    reads_maps = bool(input_names & {'map', 'maps'})
    if reads_maps and params.get('resolution') in ('finest', 'coarsest', 'nearest'):
        params['resolution'], which, layers = maps.shared_layer(record, sample_objs, params['resolution'])
        params['_resolved'] = params.get('_resolved', []) + [
            f'resolution {which} -> {params["resolution"]} bp (shared layers {sorted(layers)}); give resolution= to '
            'read another layer']
    references, ref_notes = _references(ds, record, params.get('resolution'))
    notes += ref_notes
    nuclear = ds.nuclear_chromosomes() if ds is not None else None
    job_extra = {'nuclear_chromosomes': nuclear} if nuclear else {}
    contig_base = ds.contig_base() if ds is not None else None
    if contig_base:
        job_extra['contig_base'] = contig_base
    # how each sample's stored values are normalized (sample record, else the registration's defaults), when set
    map_norm = {s.name: s.map_normalization() for s in sample_objs if s.map_normalization()}
    jobs, labels = [], []
    bound_desc = {}
    uris = {}
    weight_scopes = {}
    if reads_maps and params.get('resolution') is None and 'resolution' in (record.get('parameters') or {}):
        raise MeasureError(f'{name}: give resolution= (the map layer it reads)')
    if reads_maps:
        maps.resolve_balancing(name, record, params, call['given'], sample_objs, _draw)
        convert = lambda hic, res, mode: measure('hic_to_cool', ds, samples=hic, resolution=int(res), normalization=mode)
        ready = maps.prepare(ds, name, record, params, call['given'], sample_objs, map_norm, job_extra, _draw, convert)
        uris, sample_objs = ready['uris'], ready['samples']
        weight_scopes = ready.get('weight_scopes', {})
        notes += ready['notes']
        problems += ready['problems']
        run_choices += ready['choices']
        if _draw is None:
            card['weights'] = ready['weights']
        if ready['forced']:
            # hicrun, not the default, chose it: the card and the ledger say so like any changed parameter
            key = ready['forced_param']
            changed[key] = {'default': record['parameters'][key].get('default'), 'value': ready['forced_value']}
            why[key] = ready['why_forced']
    # a measure that pools its samples per condition (`pooled_by: <param>` not none; loop_calls) runs one job per
    # condition and draws no equal-depth branch (pool equal_depth draws the conditions before pooling)
    pooled = per == 'sample' and params.get(record.get('pooled_by')) not in (None, 'none')
    spec = {} if pooled else record.get('depth_sensitive') or {}
    draws = 0 if pooled else int(depth_draws) if depth_draws is not None else int(spec.get('draws', 0) or 0)
    branch_ahead = False
    own_hic = ('hic' in input_names and 'hic' in _inputs_saying(record, 'optional')
               and any((s.record.get('files') or {}).get('hic') for s in sample_objs))
    if (own_hic and _draw is None and draws and len(sample_objs) >= 2
            and reads_maps and record.get('depth_line', True) is not False):
        # will an equal-depth branch run? It reads drawn maps only, so the full-depth reading must read the same maps
        # the same way: no .hic beside the cooler (the depth jobs are reused below)
        early = run_many([maps.depth_job(s, uris[s.name], params.get('resolution'), True, None) for s in sample_objs],
                         cores_per_job=cores)
        branch_ahead = maps.depths_differ(maps.depths(sample_objs, early)[0])
    if branch_ahead:
        notes.append(f'{name}: the equal-depth branch reads the drawn maps, so the full-depth reading reads the maps they '
                     "are drawn from, not the samples' own .hic (one route at both depths); depth_draws=0 reads the .hic")
    named, content = (_inputs_saying(record, w) for w in ('named files', 'by content'))
    if _draw is None and ('map' if per == 'sample' else 'maps') in input_names:
        for s in sample_objs:
            notes += s.weight_notes(params['resolution'], params.get('weight', 'weight'))

    def sample_job(s, job_params):
        """One sample's job: its map (and its own .hic where read), the inputs given bound to it."""
        job_inputs = {}
        if 'map' in input_names:
            job_inputs['map'] = uris[s.name]
        if 'hic' in input_names:
            # the sample's own .hic, also when a cooler is registered beside it (it is the map record or not);
            # an equal-depth branch reads the drawn map instead (the .hic is the full-depth file)
            rec = (s.record.get('files') or {}).get('hic')
            if rec and _draw is None and not branch_ahead:
                job_inputs['hic'] = rec['path']
            elif 'hic' not in optional:
                raise MeasureError(f'{name}: sample {s.name} has no .hic in the registry'
                                   + (' (an equal-depth branch reads drawn maps)' if _draw is not None else ''))
        for key, value in inputs_given.items():
            job_inputs[key], bound_desc[key] = (_bind_named(record, key, value, s.name) if key in named else
                                                _bind(key, value, s.name, record))
        _content_and_given(name, record, job_inputs, input_names, content, optional)
        sources = {k: _source(v, s.name) for k, v in inputs_given.items() if _source(v, s.name)}
        joined = _joined_chroms(record, inputs_given, s.name)
        return dict(measure=name, label=s.name, recipe_name=recipe, inputs=job_inputs,
                    params={k: v for k, v in job_params.items() if not k.startswith('_')},
                    references=references, image_name=image, **job_extra,
                    **({'sources': sources} if sources else {}),
                    **({'input_chroms': joined} if joined else {}),
                    **({'map_normalization': map_norm[s.name]} if s.name in map_norm else {}),
                    context={'dataset': ds.name if ds else None, 'condition': s.condition})

    if pooled:
        jobs, labels = _pooled_jobs(name, record, params, sample_objs, uris, cores, inputs_given, input_names, content,
                                    optional, references, image, job_extra, ds, bound_desc, sample_job)
    elif per == 'sample':
        for s in sample_objs:
            jobs.append(sample_job(s, params))
            labels.append(s.name)
    else:
        job_inputs = {}
        if 'maps' in input_names:
            if not sample_objs:
                raise MeasureError(f'{name}: give samples= (the maps it reads)')
            strata_of = study_design.strata_of(record, params, ds, sample_objs)
            job_inputs['maps'] = [study_design.group_item(s, uris[s.name], units, strata_of,
                                                          study_design.alignment_stats_of(record))
                                  for s in sample_objs]
            bound_desc['maps'] = f'{len(sample_objs)} maps at {params["resolution"]} bp'
            params['_members'] = [s.name for s in sample_objs]
        groups = {}     # {input: {name: condition}}: the dict entries named after registered samples
        for key, value in inputs_given.items():
            if isinstance(value, dict) and not isinstance(value, MeasureResult):
                said = str((record.get('inputs') or {}).get(key, ''))
                if not _dict_taken(record, key):
                    one = next((v for v in value.values() if isinstance(v, (str, Path, MeasureResult))), '<path>')
                    raise MeasureError(
                        f'input {key} of {name} takes {said}; a dict is taken only by an input whose description gives '
                        f'a {{name: ...}} form. {key}= takes {input_form(record, key)}. One call a table, for example: '
                        + example_call('measure', name, {'samples': call['samples'], **call['given'], key: one}))
                job_inputs[key] = {k: _one_table(record, key, k, v) for k, v in value.items()}
                bound_desc[key] = ', '.join(f'{k}: {v.name if isinstance(v, MeasureResult) else v}' for k, v in value.items())
                # a name that is a registered sample keeps its condition, as a result of that sample gives it
                registered = {s.name: s.condition for s in (ds.samples() if ds is not None else [])}
                if any(k in registered for k in value):
                    groups[key] = {k: registered[k] for k in value if k in registered}
            elif isinstance(value, MeasureResult) and value.per == 'sample' and 'maps' in input_names \
                    and _label_column(value, (record.get('input_tables') or {}).get(key)):
                # a set selected per sample read on every map: one sample's set, or one set made from them
                paths = _input_tables(record, key, value)
                if len(paths) != 1:
                    raise MeasureError(
                        f'input {key}: {value.name} gives one table per sample ({len(paths)}: '
                        f'{", ".join(list(paths)[:6])}) and {name} reads one {key} table on every map. Give one '
                        f'sample\'s ({value.name} with samples=[one]), or one set made from all of them ('
                        + (value.record['outputs'][next(iter(value.record['outputs']))].get('united_by') or 'a set')
                        + ')')
                job_inputs[key] = str(next(iter(paths.values())))
                bound_desc[key] = f'{value.name} of {next(iter(paths))}'
            elif isinstance(value, MeasureResult) and value.per == 'sample':
                paths = _input_tables(record, key, value)
                registered = {s.name: s for s in (ds.samples() if ds is not None else [])}
                chosen = [s for s in sample_objs or [registered[l] for l in paths if l in registered] if s.name in paths]
                strata_of = study_design.strata_of(record, params, ds, chosen)
                # a job that is no sample (loop_calls pool: one condition's pooled map) is its own group
                job_inputs[key] = ([study_design.group_item(s, str(paths[s.name]), units, strata_of) for s in chosen] +
                                   [{'label': l, 'path': str(p), 'group': l} for l, p in paths.items()
                                    if l not in registered and l not in {s.name for s in chosen}])
                bound_desc[key] = f'{value.name} of {len(job_inputs[key])} samples'
                params['_members'] = [x['label'] for x in job_inputs[key]]
            elif isinstance(value, list):
                job_inputs[key] = value
                bound_desc[key] = f'{len(value)} given tables'
            else:
                job_inputs[key], bound_desc[key] = _bind(key, value, None, record)
        for dest, spec in (record.get('companion_tables') or {}).items():
            if dest in job_inputs or dest not in input_names:
                continue
            src = inputs_given.get(spec['from'])
            if isinstance(src, MeasureResult) and src.per != 'sample':
                paths = src.tables(spec['table'])
                if paths:
                    job_inputs[dest] = str(next(iter(paths.values())))
                    bound_desc[dest] = f'{src.name} ({spec["table"]})'
        _content_and_given(name, record, job_inputs, input_names, content, optional)
        tag = label or 'group'
        sources = {k: _source(v) for k, v in inputs_given.items() if _source(v)}
        joined = _joined_chroms(record, inputs_given)
        jobs.append(dict(measure=name, label=tag, recipe_name=recipe, inputs=job_inputs,
                         params={k: v for k, v in params.items() if not k.startswith('_')}, references=references,
                         image_name=image, context={'dataset': ds.name if ds else None}, **job_extra,
                         **({'sources': sources} if sources else {}),
                         **({'input_chroms': joined} if joined else {}),
                         **({'input_groups': groups} if groups else {}),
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
        card['units'] = study_design.unit_line(unit_samples, units)
    # depth of every map this measure reads, run beside its own jobs (map_depth; reused within the work folder)
    depth_jobs = []
    if reads_maps and record.get('depth_line', True) is not False:
        depth_jobs = [maps.depth_job(s, uris[s.name], params.get('resolution'), True, _draw) for s in sample_objs]
    # equal-depth draws follow when this is no draw itself, two maps or more are compared and it reads maps or an
    # input it can redo (the branch below; it runs only where the maps differ in depth)
    redo = reads_maps or any(_redone(v) for v in call['given'].values())
    will_draw = draws if _draw is None and redo and len(sample_objs or []) >= 2 else 0
    per_job = cores
    cost = record.get('cost') or {}
    limit = cost.get('max_cores')
    # Cis-only ICE groups pixels by nproc. Only checked genome-wide pools keep the same reduction at other widths.
    if sample_objs and all(weight_scopes.get(s.name) == 'genome-wide' for s in sample_objs):
        limit = limit or cost.get('max_cores_genome_wide')
    if cores_per_job is None and limit and jobs and schedule.independently():
        # Share spare capacity across the measure's own recipes. An explicit per-job request takes priority.
        per_job = max(cores, min(int(limit), config.cores() // len(jobs)))
        for job in jobs:
            job['allocated_cores'] = per_job
    runlog.starting('measure', name, lambda: _start_text(name, record, params, jobs, per_job, will_draw,
                                                         len(sample_objs or [])), label=label)
    results_all = run_many(jobs + depth_jobs, cores_per_job=cores)
    results, depth_results = results_all[:len(jobs)], results_all[len(jobs):]
    depth, depth_notes = maps.depths(sample_objs if depth_jobs else [], depth_results)
    notes += depth_notes
    upstream = [v for value in inputs_given.values()
                for v in (value.values() if isinstance(value, dict) else value if isinstance(value, list) else [value])
                if isinstance(v, MeasureResult)]
    read_resolution = params.get('resolution')
    for value in upstream:
        if value.depth:
            for k, v in value.depth.items():
                depth.setdefault(k, v)
            read_resolution = read_resolution or value.params.get('resolution')
    # calls given as they are, one list a registered sample, to a measure that reads no map: each list was called on
    # its own sample's map, so the depth of those maps is read (map_depth, as hic samples --depth) for the depth problem
    given = _given_lists(record, inputs_given, ds) if _draw is None and not reads_maps else {}
    named = list(dict.fromkeys(n for names, _, _ in given.values() for n in names))
    if len(named) >= 2 and not all(n in depth for n in named):
        try:
            got = measure('map_depth', ds, samples=named)
        except MeasureError as exc:
            notes.append(f'the depth of the maps the given lists were called on was not read (map_depth: '
                         f'{str(exc).splitlines()[0]})')
        else:
            for n, job in got.jobs.items():
                row = maps.depth_rows(job)
                if row is not None:
                    depth.setdefault(n, row)
    beside = None
    if record.get('beside_input') and not any(r.error for r in results):
        started = time.monotonic()
        try:
            beside = _beside_input(record, ds, sample_objs, call, params, inputs_given)
        except MeasureError as exc:
            params.setdefault('_resolved', []).append(f'additional reading unavailable: {str(exc).splitlines()[0]}')
    if beside:
        rule, branch, other = beside
        if any(not job.reused for part in (other, branch) for job in part.jobs.values()):
            minutes = (time.monotonic() - started) / 60
            card['companion'] = (f'{rule["column"]} took {_minutes(minutes)} min this run '
                                 f'({other.name} and the second {name} together).')
        params.setdefault('_resolved', []).append(
            f'{rule["column"]} on {other.name} ({other.folder}), full depth: {branch.folder}')
        problems += rs.carried(other.problems, f'{other.name} made by this call')
        problems += rs.carried(branch.problems, f'{name} on {other.name}', branch.result_path)
        read = record['readings']
        companion = {'column': rule['column'], 'answers': rule['answers']}
        record = {**record, 'readings': {**read, 'main': {**read['main'], 'answers': rule['given_answers']},
                                        'also': [companion, *read.get('also', [])]}}
    # the result folder is named by everything that changes the numbers: inputs, parameters and references
    key = hashlib.sha256(json.dumps([j['inputs'] for j in jobs] + [params, {k: str(v) for k, v in references.items()},
                                                                   units, depth_draws] + ([nuclear] if nuclear else [])
                                                                   + ([map_norm] if map_norm else [])
                                                                   + ([{'contig_base': contig_base}] if contig_base else []),
                                    sort_keys=True, default=str).encode()).hexdigest()[:10]
    folder = config.work() / run.path_name(name) / f'{run.path_name(label) + "-" if label else ""}{key}'
    folder.mkdir(parents=True, exist_ok=True)
    result = MeasureResult(name, record, params, changed, dict(zip(labels, results)), folder, ds, per,
                           notes=sorted(set(notes)), errors=[r.error for r in results if r.error], call=call, depth=depth)
    order = [s.name for s in sample_objs] or params.get('_members', [])
    result.weights_line = card.get('weights') or ''
    scope = record.get('resolution_scope')
    if scope is None:
        if reads_maps:
            scope = 'per_bin'
        elif upstream and all(u.record.get('resolution_scope') == 'aggregate' for u in upstream if u.depth):
            scope = 'aggregate'
        else:
            scope = 'per_bin'
    if depth:
        card['depth'] = result.depth_line = maps.depth_line(depth, read_resolution, order, scope=scope)
        _write_tsv(folder / 'depth.tsv', [{'sample': n, **{k: v for k, v in d.items() if k != 'chroms_table'}}
                                          for n, d in depth.items()])
    by_label = {s.name: s for s in (ds.samples() if ds else [])}
    rows = _summary_rows(result, by_label)
    if beside:
        values = {r['sample']: r[read['main']['column']] for r in branch.values()}
        for row in rows:
            row[rule['column']] = values.get(row['sample'], '')
    maps.add_depth_columns(rows, depth)
    # equal-depth branch; a measure that reads no map and no input it could redo reads a fixed set: none
    redone_inputs = [k for k, v in call['given'].items() if _redone(v)]
    fixed = not reads_maps and not redone_inputs
    if _draw is None and depth and len(depth) >= 2:
        compared = [n for n in order if n in depth] or list(depth)
        differ = maps.depths_differ(depth, compared)
        if draws and differ and not fixed:
            targets, pairs = maps.draw_targets(depth, compared, by_label)
            if pairs:
                _write_tsv(folder / 'depth_targets.tsv', pairs)
                totals = [r['pair_target_cis'] for r in pairs]
                run_choices.append({'param': 'depth_target', 'value': 'group', 'how': 'hicrun', 'default': None,
                                    'text': f'one target across conditions for a common reference '
                                            f'({rs.g(pairs[0]["group_target_cis"])} cis contacts, per-chromosome minima). '
                                            f'Independent pairs would target {rs.g(min(totals))} to {rs.g(max(totals))} '
                                            'cis contacts. For a separate comparison, rerun with --samples from '
                                            'depth_targets.tsv for that pair'})
            for seed in range(draws):
                draw = {'targets': targets, 'seed': seed}
                branch = measure(name, ds, samples=call['samples'], cores_per_job=cores_per_job,
                                 label=f'{label or "x"}-equal-depth-s{seed}', units=units, depth_draws=0, _draw=draw,
                                 **{k: _redo_inputs(v, draw) for k, v in call['given'].items()})
                result.equal_depth.append(branch)
            summary = record.get('summary') or {}
            cols, unpaired = maps.merge_equal(rows, [b.values() for b in result.equal_depth],
                                              summary.get('columns') or [], set(by_label),
                                              id_columns=rs.id_columns(record, summary.get('table')))
            card['equal_columns'] = cols
            result.equal_gaps = maps.equal_gaps(rows, cols, unpaired)
            card['equal'] = maps.drawn_line(spec, draws, compared, targets, cols, result.equal_depth,
                                            result.equal_gaps)
            if redone_inputs:
                card['equal'] += (f' Recomputed on each draw: {", ".join(redone_inputs)}. Objects called again can '
                                  'differ in identity and count from the full-depth set. Use each draw’s own counts.')
        elif given and fixed:
            card['equal'] = ('Equal depth: not drawn: the given lists were called elsewhere, each on its own map at '
                             'that map\'s depth, and are read as they are.')
        elif spec and fixed:
            card['equal'] = ('Equal depth: not drawn: the given set was made once, so it is read at the depth the '
                             'given set was called at.')
        elif spec:
            card['equal'] = maps.undrawn_line(spec, differ)
    elif _draw is not None:
        card['equal'] = (f'Equal-depth reading: maps drawn per chromosome (cis) to the lowest cis contacts among '
                                 f'the compared maps (seed {_draw["seed"]}), rebalanced cis; trans dropped.')
    card['p'] = _p_line(record, (record.get('summary') or {}).get('columns') or [])
    ran = sorted({(r.extra['image'], r.extra['substitute_for']) for r in results if r.extra.get('substitute_for')})
    if ran:
        card['image'] = 'Image: ' + '; '.join(fetch.substitute_text(*pair) for pair in ran) + '.'
    result.card_lines = [card.get(k, '') for k in ('units', 'weights', 'depth', 'equal', 'p', 'image', 'companion')]
    _write_tsv(result.values_path, rows)
    stored = any(r.extra.get('heavy_store') for r in results)
    _write_tsv(folder / 'jobs.tsv', [{'label': r.label, 'folder': str(r.folder), 'seconds': r.seconds,
                                      'reused': r.reused, 'error': r.error.splitlines()[0] if r.error else '',
                                      **({'heavy_store': r.extra.get('heavy_store', '')} if stored else {}),
                                      **{f'table:{k}': v for k, v in r.tables.items()}} for r in results])
    _findings(result, rows, problems, run_choices, why, inputs_given, unit_samples or sample_objs,
              read_resolution, order, spec, draws, units, drawn=_draw is not None, fixed=fixed, given=given,
              reads_maps=reads_maps)
    _write_card(result, rows)
    result.text = _measure_text(result, rows, read_resolution, label)
    _atomic_text(result.result_path, result.text)
    ledger.append(kind='measure', measure=name, folder=str(folder), params=params, changed=changed,
                  jobs=[r.ledger_id for r in results], errors=len(result.errors),
                  dataset=ds.name if ds else None, assembly=ds.assembly if ds else None,
                  samples={s.name: s.condition for s in sample_objs}, equal_depth=[str(b.folder) for b in result.equal_depth],
                  problems=[{k: p[k] for k in ('kind', 'object', 'n', 'of')} for p in result.problems])
    return result


measure.__doc__ = _measure.__doc__ + '''
    Every call writes its result file, RESULT.md in its folder (result.text; result.problems, .choices, .readings).
    The agent's own call (not one inside a query or inside another call) prints it whole on stdout when it ends and
    adds one line to the run log (<work>/RUNLOG.md), the index of the calls.'''


def _findings(result, rows, problems, run_choices, why, inputs_given, unit_samples, resolution, order, spec,
              draws, units, drawn=False, fixed=False, given=None, reads_maps=None):
    """Sets result.problems, result.choices and result.readings: what this call found, kept as structure where it is
    found (hicrun.result). Nothing here enters a job, a job key or the result folder's name. An equal-depth branch
    (`drawn`) reads maps already drawn to equal depth: it reports no depth problem of its own."""
    record, name, params = result.record, result.name, result.params
    if reads_maps is None:
        reads_maps = bool({'map', 'maps'} & set(record.get('inputs') or {}))
    problems = list(problems)
    jobs = list(result.jobs.values())
    if result.errors:
        firsts = list(dict.fromkeys(e.splitlines()[0] for e in result.errors))
        bad = [j.label for j in jobs if j.error]
        problems.append(rs.problem(
            'failed jobs', f'jobs of {name}', '; '.join(firsts) + '.',     # every failed job with its reason
            'these have no values in this call', "each job's log.txt (jobs.tsv) says why; the same call reuses "
            'the jobs that ended', n=len(bad), of=len(jobs), unit='jobs', items=bad, measure=name))
    finer, ratio = maps.depth_status(result.depth, resolution, order) if result.depth else ([], None)
    # the equal-depth branch's resolution: said in the same problem as full depth's, not carried as its own copy
    equal = next(((b.depth, maps.depth_status(b.depth, resolution, list(b.depth))[0]) for b in result.equal_depth
                  if not drawn and b.depth), None)
    equal = equal if equal and equal[1] else None
    upstream = [v for value in inputs_given.values()
                for v in (value.values() if isinstance(value, dict) else value if isinstance(value, list) else [value])
                if isinstance(v, MeasureResult)]
    # Rao et al. 2014 map resolution is a per-bin criterion for local features; aggregate readings (P(s), eigenvectors,
    # saddles, class/chromosome sums, multi-window pile-ups) pool many bins and are not gated by this per-bin cutoff.
    # Non-map measures carry their upstream input's resolution problem rather than fabricating one from depth alone.
    resolution_applies = (record.get('resolution_scope', 'per_bin') != 'aggregate'
                          and (reads_maps or any(p['kind'] == 'resolution' for u in upstream for p in u.problems)))
    if resolution_applies and (finer or equal):
        problems.append(maps.resolution_problem(result.depth, finer, resolution,
                                                result.dataset.name if result.dataset else '<dataset>', equal=equal))
    ratio_text = maps.ratio_text(ratio)
    # lists given as they are, each called on its own sample's map (_given_lists): the ratio of those maps
    given_ratios = {k: (v, maps.depth_status(result.depth, None, v[0])[1]) for k, v in (given or {}).items()}
    for key, ((lists, again, both), r) in given_ratios.items():
        if r and not drawn:
            problems.append(maps.given_calls_problem(name, key, lists, r, again, both))
    if drawn:
        pass
    elif result.equal_depth:
        run_choices.append({'param': 'depth_draws', 'value': draws, 'how': 'hicrun', 'default': None,
                            'text': f'equal depth: redone on maps drawn to the lowest cis contacts ({ratio_text}; '
                                    f'depth_draws={draws}); columns <name>_equal_depth in values.tsv'})
    elif ratio and spec and fixed:
        # a fixed set (a given table, or a set made once): nothing to redo on drawn maps; said, not a problem, unless
        # it is lists called each on its own map, whose problem is above
        if not any(r for _, r in given_ratios.values()):
            run_choices.append({'param': 'depth_draws', 'value': 0, 'how': 'hicrun', 'default': None,
                                'text': f'equal depth: not redone, read at the depth the given set was called at '
                                        f'({ratio_text}): the set was made once and nothing in this call reads a map'})
    elif ratio and spec and not draws and spec.get('why_off') \
            and not spec.get('draws'):
        # the measure says why depth leaves its expected value alone: the library decided, a choice and not a problem
        run_choices.append({'param': 'depth_draws', 'value': 0, 'how': 'default', 'default': 0,
                            'text': f'depth_draws = 0 (default): not redone at equal depth although the maps differ in '
                                    f'depth ({ratio_text}), because {spec["why_off"]}; depth_draws=1 redoes it',
                            'fact': spec['why_off'] if spec.get('reading') else f'maps differ in depth: {ratio_text}',
                            'decision': rs.first_sentence(f'not redone at equal depth because {spec["why_off"]}')})
    elif ratio and spec.get('check') and not draws:
        # a step of a query leaves this to the query, which reads the ratio between its conditions and knows whether
        # it already reads at equal depth (its own depth parameter carries the check); otherwise:
        # the library measured from which depth ratio this reading moves with depth (depth_sensitive `check`): at or
        # over it the data decide and the Choices line says so; under it, or where no job's facts are those the check
        # names (`facts`: compartment_strength on own-E1 corners only), the full-depth reading stands as it is
        check = spec['check']
        wanted = (check.get('facts') or {}).items()     # one job has to hold every fact the check names
        named = any(all(str((getattr(j, 'facts', None) or {}).get(k)) == str(v) for k, v in wanted) for j in jobs)
        step = (runlog._FRAME.get() or {}).get('step')
        choice = rs.depth_check_choice(check, ratio['value'], 'depth_draws', 0, 0, 1, of=name) \
            if named and not step else None
        if choice:
            run_choices.append(choice)
    elif ratio and spec and not spec.get('reading'):
        problems.append(rs.problem(
            'depth', name, f'The compared maps differ in depth ({ratio_text}) and the measure was not redone at equal '
            f'depth (depth_draws=0{"; " + spec["why_off"] if spec.get("why_off") else ""}).',
            'this measure follows depth, so part of a difference between the maps can come from depth',
            'depth_draws=1 redoes it on maps drawn to equal depth (the full-depth jobs are reused)',
            n=None, measure=name))
    if spec.get('reading') and not drawn and not result.equal_depth and not fixed:
        result.depth_range = maps.pileup_depth(result.depth, order)
    flags = _method_flags(result)
    for note, found in flags.items():
        texts = rs.same_text_merged([t for _, t in found])
        hit = list(dict.fromkeys(label for label, _ in found))
        problems.append(rs.problem(
            'validity', note, '; '.join(texts[:2]) + (f'; +{len(texts) - 2} other findings on the card' if len(texts) > 2
                                                      else '') + '.',
            _flag_means(note), _flag_action(note, rows),
            n=len(hit), of=len(jobs), unit='samples' if result.per == 'sample' else 'jobs', items=hit, measure=name))
    problems += study_design.measure_problems(record, name, unit_samples, units)
    per_condition = study_design.units_per_condition(unit_samples or [], units)   # also for a declared problem's `when`
    problems += study_design.one_unit_problems(per_condition)
    problems += rs.declared_problems(record, rows, params, ({c: len(u) for c, u in per_condition.items()},
                                                            {x.name: x.condition for x in unit_samples or []}))
    rule_choices = rs.rule_choices(record, params, result.call.get('given', {}), jobs)
    branch = result.equal_depth[0] if result.equal_depth and not drawn else None
    result.readings = rs.readings(record, rows, jobs, equal=(branch.values(), list(branch.jobs.values()))
                                  if branch is not None else None, params=params, draws=len(result.equal_depth))
    for item in result.readings:
        if item.get('depth') == 'equal':          # where the equal-depth reading is written
            plain = not item['where'] and item['file'] == 'values.tsv'
            if item.get('projection') or (plain and not item.get('depth_draw')):
                item['file'] = f'values.tsv, {item["column"]}{EQUAL}'
            else:
                item['file'] = f'{item["file"]} of the equal-depth result {branch.result_path}'
    for branch in result.equal_depth:
        problems += rs.carried([p for p in branch.problems if p['kind'] != 'resolution'], 'the equal-depth branch')
    for key, value in inputs_given.items():
        if ((result.record.get('made_by') or {}).get(key) or {}).get('each'):
            continue        # the same measure on the same maps, layer by layer: this call reports its own problems
        ups = [value] if isinstance(value, MeasureResult) else \
              [v for v in value.values() if isinstance(v, MeasureResult)] if isinstance(value, dict) else []
        made = key in (result.record.get('made_by') or {}) and key not in (result.call.get('given') or {})
        for up in ups:
            # an input this call made itself (made_by): the agent has not seen its page, so its problems are said
            # here in full; a given input's point to the page it was read from
            problems += (rs.carried(up.problems, f'input {key} ({up.name}, made by this call)') if made else
                         rs.carried(up.problems, f'input {key} ({up.name})', up.result_path, up.entry))
    result.problems = rs.merge(_once_a_run(problems, result.result_path))
    result.choices = (rs.param_choices(record, params, result.changed, result.call.get('given', {}),
                                       params.get('_resolved'),
                                       shown={c['param'] for c in rule_choices} | set(params.get('_not_read', [])), why=why,
                                       jobs=jobs)
                      + rule_choices + run_choices + ([] if drawn else _input_sources(inputs_given)))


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
                text = (_call_text(v.entry, v.name, v.call.get('label'), v.changed) if v.entry else
                        f'{v.name} {v.folder}' if v.call.get('given_as') else None)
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
    cols = [c for c in spec.get('columns') or [] if any(rs.is_number(r.get(c)) for r in rows)]
    if not cols:
        return f'hic describe {note} says how to read it'
    return f'give {", ".join(cols)} of these rows together (values.tsv); hic describe {note}'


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


SIGN_DIFFERS = 'sign_differs.tsv'


def _write_sign_differs(folder, found):
    """sign_differs.tsv: every row of a reading whose sign differs from its base reading's on the same row
    ([(reading, base, [(key, base value, value)])])."""
    rows = [{'reading': name, 'against': base, 'row': label, 'value': v, 'against_value': b}
            for name, base, other in found for label, (_, b, v) in zip(rs._row_labels([k for k, *_ in other]), other)]
    if rows:
        _write_tsv(folder / SIGN_DIFFERS, rows)


def _side_by_side(item, sample_records):
    """Column headings and rows of a reading pivoted by a declared row key."""
    spec = item['side_by_side']
    key = spec['key']
    groups, headings = {}, {}
    for keys, (_, value), basis in zip(item['side_rows'], item['rows'], item['basis']):
        if key not in keys:
            return [], []
        col = str(keys[key])
        headings.setdefault(col, None)
        row = tuple((k, v) for k, v in keys.items() if k != key)
        cells = groups.setdefault(row, {})
        if col in cells:
            return [], []      # keep the ordinary display when the remaining row keys do not identify a row
        labels = sample_records.get(keys.get('sample'), {}).get(spec.get('sample_labels'))
        activity = labels.get(col) if isinstance(labels, dict) else None
        text = rs.g(value, 6) if rs.num(value) is not None else '—'
        cells[col] = ' · '.join(str(v) for v in (text, activity, basis) if v)
    return list(headings), [(dict(row), cells) for row, cells in groups.items()]


def _measure_records(result, rows, columns=None):
    """The readings of a measure's page as records (hicrun.page): each declared reading one row of the section
    'readings' (main first, then the readings beside it, the equal-depth one among them), each across reading a
    section of its own (one row per value of its choice), the facts the jobs computed on their own data ('on these
    data'). The third column: the row's interval and basis columns, and where two
    signed readings differ in sign on a row, that fact (rs.opposite_text). A beside reading declared a fork of its base
    (its `fork`) read otherwise on the rows both give (rs.fork_reads: a direction state on a row, by its interval where
    it has one; a missing row left out) has an open fork of the two rows of the page, and where the rows fall in
    another order one fork more sets the two orders side by side, as compare does for its contrasts; where every
    shared row agrees, the two are one row, one sentence giving each its numbers. An across reading declared with
    `direction` says in its base reading's row whether each row's direction holds at every value of its choice.
    Returns (records, forks, sign rows found)."""
    record, out, signs, forks = result.record, [], [], []
    sec = 'readings'
    at = {}         # reading name -> its record
    short = {}      # reading name -> its where (reading=vs_flanks), how one sentence of two readings names each
    merged = set()  # keys of the records that give two readings in one sentence

    def add(label, value, third='', section=sec, conclusion=''):
        out.append(page.reading(label, value, third, section=section, key=f'r{len(out)}', conclusion=conclusion))
        return out[-1]
    # A rank summary can show different maps for the two inputs. Pair the values by sample before any summaries.
    if columns is not None and rows and record.get('beside_input'):
        for rule in record['beside_input']['sources'].values():
            if rule['column'] not in rows[0]:
                continue
            main_col = record['readings']['main']['column']
            heading = f'{main_col} by sample (full depth)'
            columns[heading] = ('sample (condition)', rule['given_answers'], rule['answers'], '')
            for row in rows:
                label = f'{row["sample"]} ({row["condition"]})'
                item = add(label, rs.g(row[main_col]) or '—', section=heading)
                item['cells'] = {rule['answers']: (rs.g(row[rule['column']]) or '—', None)}
    if result.readings:
        sample_records = ({s.name: s.record for s in result.dataset.samples()}
                          if columns is not None and result.dataset and any(r.get('side_by_side') for r in result.readings)
                          else {})
        for item in result.readings:
            if item['role'] == 'across':
                if item['values']:          # no row of its table in this call: nothing to read along (as beside)
                    for label, value, third in rs.across_rows(item):
                        add(label, value, third, section=f'{item["name"]} ({item["file"]})')
                    signs += [(f'{item["column"]} at {item["by"]}={v}', f'{item["by"]}={item["ref"]}', other)
                              for v, (_, other) in item['opposite_at'].items() if other]
                base = at.get(item['base'])
                if item.get('direction') and base is not None:      # the state at every value, in its base's row
                    said = (f'{short[item["base"]]}: ' if base['key'] in merged else '') + item['direction']
                    base['basis'] = '; '.join(x for x in (base['basis'], said) if x)
                continue
            if (item['role'] == 'beside' or item.get('also')) and not item.get('why_empty') and \
                    not any(rs.num(v) is not None for _, v in item['rows']):
                continue          # no value in this call: nothing to read beside the main reading
            name = item['name'] + (f' ({item["file"]})' if item['file'] != 'values.tsv' else '')
            main = item['role'] == 'main' and not item.get('also')
            side_rows = []
            if columns is not None and item.get('side_by_side'):
                headings, side_rows = _side_by_side(item, sample_records)
            got, base = item.get('fork_reads'), at.get(item['base'] or '')
            short[item['name']] = rs._where_text(item['where']) or item['column']
            if side_rows:
                heading = name + _said(item, main)
                columns[heading] = ('row', *headings, '')
                for labels, cells in side_rows:
                    row = ' · '.join(f'{k}={v}' for k, v in labels.items()) or 'all'
                    at[item['name']] = add(row, cells.get(headings[0], '—'), section=heading)
                    out[-1]['cells'] = {h: (cells.get(h, '—'), None) for h in headings[1:]}
                got = None          # one row a sample label: no fork between whole readings here
            else:
                value, third = rs.reading_value(item, failed=bool(result.errors))
                if got and base is not None and got['agree'] and not got['reads'] and base['key'] not in merged:
                    # two readings declared ways to read one thing whose rows all agree: one sentence, each its numbers
                    base.update(label=f'{base["label"]} and {item["name"]}{_said(item)}',
                                value=f'{short[item["base"]]}: {base["value"]}; {short[item["name"]]}: {value}',
                                basis='; '.join(x for x in (f'same direction: {got["agree"]}', base['basis'], third) if x))
                    merged.add(base['key'])
                    at[item['name']] = base
                else:
                    at[item['name']] = add(name + _said(item, main), value, third)
                if main and columns is not None and (matrix := rs.pair_matrix_rows(item)) is not None:
                    # pairs of maps, map by map (clustered order) under the reading's own row
                    order, cells = matrix
                    heading = f'{item["name"]} map by map (clustered order)'
                    columns[heading] = ('map', *order, '')
                    for row_map, row in cells:
                        add(row_map, row[order[0]], section=heading)
                        out[-1]['cells'] = {h: (row[h], None) for h in order[1:]}
                elif main and (order_text := rs.pair_order_text(item)) is not None:
                    add(f'{item["column"]}, map by map', order_text)
            if got and base is not None and got['reads']:
                base['conclusion'], at[item['name']]['conclusion'] = got['reads']
                if got['agree']:        # the rows the two read alike, said where the fork lists the others
                    here = at[item['name']]
                    here['basis'] = '; '.join(x for x in (here['basis'], f'same direction as {short[item["base"]]}: '
                                                          f'{got["agree"]}') if x)
                forks.append(page.fork(f'{item["base"]} or {item["name"]}', [base['key'], at[item['name']]['key']],
                                       choose_by=item['fork']))
            if got and base is not None and got['order']:
                keys = [add(f'{x}, order of the rows', o, conclusion=o)['key']
                        for x, o in zip((item['base'], item['name']), got['order'])]
                forks.append(page.fork(f'{item["base"]} or {item["name"]}, order of the rows', keys,
                                       choose_by=item['fork']))
            if item['opposite']:
                signs.append((item['name'], item['base'], item['opposite']))
            if item['role'] == 'main' and not item.get('also'):     # once, under the main reading
                for line in _on_these_data(result):
                    head, text = line.split(': ', 1)
                    add(head.lower(), text)
    elif rows:
        cols = [c for c in (record.get('summary') or {}).get('columns') or []
                if any(rs.is_number(r.get(c)) for r in rows)]
        for c in cols[:8]:
            add(c, f'{rs.span(r.get(c) for r in rows)} over {len(rows)} rows',
                '' if c != cols[0] else f'no main reading declared: hic describe {result.name} --detail says which '
                'column answers what')
    if getattr(result, 'depth_range', ''):
        add('depth range', result.depth_range,
            record['depth_sensitive']['reading'] + '. depth_draws=1 redoes it at equal depth.')
    if record.get('resolution_scope') == 'aggregate' and record.get('pools'):
        column = record['pools']
        text = maps.pooled_windows(column, [r.get(column) for r in rows])
        if text:
            add('windows pooled', text)
    depths = result.depth or ({label: maps.depth_rows(job) for label, job in result.jobs.items()}
                              if result.name == 'map_depth' else {})
    for label, depth in depths.items():
        if not depth or not depth.get('homolog_contigs'):
            continue
        count = depth['homolog_contacts']
        text = f"{count} stored contacts between {depth['homolog_contigs']} at {depth['layer_bp']} bp."
        if rs.num(count) == 0 and result.dataset is not None:
            text += f' See the registration notes ({result.dataset.path}) for map construction.'
        add(label, text, section='Between homologs')
    return out, forks, signs


def _said(item, main=False):
    """What the author declared a reading row reads, after its name: `(differs by …)` for another way to read a
    reading, else the first clause of its `answers` (with `main: ` on the main reading)."""
    if item['role'] == 'beside' and item.get('differs_by'):
        return f' (differs by {item["differs_by"]})'
    said = rs.first_clause(item.get('answers'))
    return f' (main: {said})' if main and said else ' (main)' if main else f' ({said})' if said else ''


def _measure_text(result, rows, resolution, label):
    """The call's result file (RESULT.md, hicrun.page.page): status, Problems (the gates), Choices, Result (the readings
    as records) and More (each file once, with where it is; the columns of each table are on the definition page)."""
    record = result.record
    n = len(result.jobs)
    members = result.params.get('_members') or []
    what = (f'{n} samples' if result.per == 'sample' else f'one job over {len(members)} samples' if members else 'one job')
    line2 = what + (f' at {rs.size(resolution)}' if rs.is_number(resolution) else '') + f'. Folder: {result.folder}'
    columns = {}
    readings, forks, signs = _measure_records(result, rows, columns)
    page.check_keys(readings, forks)
    result.records, result.forks = readings, page.shown(readings, forks)
    more = []
    if rows:
        equal = [f'{c}_equal_depth' for c in (record.get('summary') or {}).get('columns') or []
                 if any(f'{c}_equal_depth' in r for r in rows)] if result.equal_depth else []
        more.append(('values.tsv', f'one row per {"sample" if result.per == "sample" else "row of the job"}'
                     + (f'; at equal depth {", ".join(equal[:6])}' if equal else '')
                     + (f' ({result.equal_gaps}; CARD.md, Equal depth)' if equal and result.equal_gaps else '')))
    if signs:
        _write_sign_differs(result.folder, signs)
        more.append((SIGN_DIFFERS, 'every row of the other sign'))
    for tname, spec in (record.get('outputs') or {}).items():
        if rows and tname == (record.get('summary') or {}).get('table'):
            continue          # merged into values.tsv
        if spec and spec.get('side_by_side') and not result.tables(tname):
            continue
        fname = (spec or {}).get('file', tname)
        if result.per == 'sample' or len(result.jobs) > 1:
            more.append((fname, f"one per sample: jobs.tsv, result.tables('{tname}')"))
        else:
            path = next((j.tables.get(tname) for j in result.jobs.values() if j.tables.get(tname)), None)
            more.append((fname, str(path or 'not written')))
    if result.depth:
        more.append(('depth.tsv', 'contacts and map resolution per map (map_depth)'))
    more.append(('CARD.md', 'every fact of this call, for people'))
    name = result.name + (f' (label {label})' if label else '')
    return page.page('measure', name, line2, result.gates, result.choices, '', readings, result.forks, more, columns=columns,
                     failed=bool(result.jobs) and len(result.errors) == len(result.jobs))


# ------------------------------------------------------------------------------------------------------------- compare

@dataclass
class CompareResult:
    folder: Path
    rows: list
    design: dict
    entry: int = None              # its run log line number, when the agent made the call
    problems: list = field(default_factory=list)     # hicrun.result problems (the input's ones carried)
    choices: list = field(default_factory=list)
    beside: dict = field(default_factory=dict)       # {reading: its CompareResult}: the other readings of the question
    differs_by: dict = field(default_factory=dict)   # {reading: what it differs by}
    choose_by: dict = field(default_factory=dict)    # {reading: its `fork`, what choosing it or the compared one turns on}
    not_compared: dict = field(default_factory=dict)  # {reading: why it was not compared, and where it is}
    across: dict = field(default_factory=dict)       # {'<column> across <choice>': the design at each value (_compare_across)}
    yardstick: dict = field(default_factory=dict)    # {contrast: the strata at the reference and the change in each}
    paired: dict = field(default_factory=dict)       # {contrast: the change paired by key (pair_by), its summary}
    by_key: dict = field(default_factory=dict)        # {tuple of (column, value): CompareResult} for a keyed call
    chromosome_ranges: dict = field(default_factory=dict)
    depth: dict = field(default_factory=dict)        # {sample: nuclear trans share}
    depth_rows: dict = field(default_factory=dict)   # full map_depth rows for the Depth section
    compare_notes: dict = field(default_factory=dict)  # measure-specific context for strata and row keys
    order: dict = None                               # conditions the registry orders: the trend and the steps
    readings: list = field(default_factory=list)     # the Result as records (hicrun.page)
    forks: list = field(default_factory=list)        # the open forks among them (_compare_records)
    text: str = ''                                   # the call's result file (RESULT.md)
    measured: object = None                          # the MeasureResult it compared (its figures are the call's)

    @property
    def path(self):
        return self.folder / 'comparison.tsv'

    @property
    def result_path(self):
        return self.folder / 'RESULT.md'

    @property
    def gates(self):
        """The call's Problems section: its problems (every problem kind is hard, hicrun.result.KINDS)."""
        return self.problems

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
            numeric = [k for k in rows[0] if k not in skip and rs.is_number(rows[0][k])]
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
            v = float(r[column]) if rs.is_number(r[column]) else float('nan')
            if key in keyed.setdefault(r['sample'], {}):
                _compare_where_error(values, column, rows, where, f'two rows of sample {r["sample"]} at '
                                     f'{" ".join(cols)} {key}', identity=('sample', *cols), args={'pair_by': pair_by, 'weight': weight, 'reference': reference})
            keyed[r['sample']][key] = v
            w = float(r[weight]) if weight and rs.is_number(r[weight]) else (float('nan') if weight else 1.0)
            pairs.append({'sample': r['sample'], 'key': list(key_parts), 'value': v, 'weight': w})
        if all(p['value'] != p['value'] for p in pairs):
            raise _all_empty(column)
        return dict.fromkeys(keyed), column, pairs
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
    rows = _compare_filter(rows, where)
    if column is None:
        skip = {'sample', 'condition', 'unit', 'replicate', 'cohort', 'batch', 'series', 'study_sample', 'paired_control',
                *DEPTH_COLUMNS}
        numeric = [k for k in rows[0] if k not in skip and EQUAL not in k and rs.is_number(rows[0][k])]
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
    out = {r['sample']: float(r[column]) if rs.is_number(r.get(column)) else float('nan') for r in rows}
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
    selected = [row for row in rows if rs._matches(row, where)]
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
    needed = [*(rs.id_columns(values.record, table) or []), *(reading.get('where') or {})]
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
    named = (facts and any(c in (where or {}) and not rs._pattern(where[c]) for c in ids)
             and len({row_key(row) for row in rows}) == 1)
    rows = [row for row in rows if rs._matches(row, keyed)]
    if not facts or named:
        return rows
    visible = {row_key(row) for row in rows
               if (eligible is None or row.get('sample') in eligible) and rs._matches(row, facts)}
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
    ids = [c for c in (rs.id_columns(record, table) or []) if c != 'sample']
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
        numeric = [c for c in rows[0] if c not in skip and EQUAL not in c and rs.is_number(rows[0][c])]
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
        by[sample] = float(r[column]) if rs.is_number(r.get(column)) else float('nan')
    return column, groups


def _key_values(values, reading, column, key, where=None, samples=None):
    """Intersect row identity, the caller's filter, and the reading's own scope."""
    rows = _reading_source(values, reading, column)
    given = where or {}
    # A filter on the main table may refer to a fact absent from a related table; the key still aligns them.
    shared = {c: v for c, v in given.items() if rows and c in rows[0]}
    table = reading.get('table') or (values.record.get('summary') or {}).get('table')
    ids = rs.id_columns(values.record, table)
    if ids is not None:
        key = tuple((c, v) for c, v in key if c in ids)
    rows = [r for r in rows if (samples is None or r.get('sample') in samples) and rs._matches(r, shared)]
    by = {}
    for row in _reading_scope(rows, reading, ids or (), given):
        if not all(row.get(c) == v for c, v in key):
            continue
        sample = row.get('sample')
        if sample in by:
            return {}, f'several rows per sample for {dict(key)!r}'
        by[sample] = float(row[column]) if rs.is_number(row.get(column)) else float('nan')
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
            if not rs._matches(r, main.get('where') or {}):
                continue
            if not all(r.get(c) for c in keys) or any(rs.num(r.get(c)) is None or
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
              if (value := rs.num(row.get('trans_share_nuclear'))) is not None and math.isfinite(value)}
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


def compare(values, ds, value=None, reference=None, conditions=None, strata='auto', effect_kind='difference',
            samples=None, label=None, units='registry', within=None, level=None, pair_by=None, weight=None, where=None):
    def run_():
        out = _compare(values, ds, value, reference, conditions, strata, effect_kind, samples, label, units, within,
                       level, pair_by=pair_by, weight=weight, where=where)
        out.measured = values if isinstance(values, MeasureResult) else None
        return out
    return _logged('compare', value or 'value', label, run_,
                   lambda stop: {'values': str(getattr(values, 'name', None) or values)[:300],
                                 'dataset': getattr(ds, 'name', ds), 'value': value, 'reference': reference,
                                 'conditions': conditions, 'strata': strata, 'effect_kind': effect_kind, 'units': units,
                                 'within': within, 'level': level, 'pair_by': pair_by, 'weight': weight,
                                 **({'where': where} if where else {})},
                   logged_name=lambda out: out.design.get('value') or value or 'value')


def _main_reading(values):
    """The main reading column of a MeasureResult when its measure declares one in its summary (values.tsv), else None."""
    spec = ((values.record.get('readings') or {}).get('main') or {}) if isinstance(values, MeasureResult) else {}
    summary = (values.record.get('summary') or {}).get('table') if isinstance(values, MeasureResult) else None
    if spec.get('column') and (not spec.get('where') and spec.get('table') in (None, summary)
                               or rs.id_columns(values.record, spec.get('table') or summary)):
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
    return twin if any(rs.is_number(r.get(twin)) for r in values.values()) else None


def _compare(values, ds, value=None, reference=None, conditions=None, strata='auto', effect_kind='difference',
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
                return _compare_keyed(values, ds, column, groups, where, reference, conditions, strata,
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
    _atomic_text(folder / 'comparison.tsv', Path(job.tables['comparison']).read_text())
    _atomic_text(folder / 'units.tsv', Path(job.tables['units']).read_text())
    for name in ('paired', 'order'):
        if name in job.tables:
            _atomic_text(folder / Path(job.tables[name]).name, Path(job.tables[name]).read_text())
    design = {'value': column, **design, 'pair_by': None if pair_by is None else _pair_name(pair_by), 'weight': weight,
              'batches': (job.facts or {}).get('batches') or {}, 'units_across': (job.facts or {}).get('units_across')}
    out = CompareResult(folder, table, design, yardstick=(job.facts or {}).get('yardstick') or {},
                        paired=(job.facts or {}).get('paired') or {}, order=(job.facts or {}).get('order'),
                        chromosome_ranges=(job.facts or {}).get('chromosome_ranges') or {},
                        **(_compare_depth(values, compared) if not _side else {}))
    args = dict(reference=reference, conditions=list(conditions), strata=strata, effect_kind=effect_kind,
                samples=samples, units=units, within=within, level=level)
    compared_names = {s.name for s in compared}
    _compare_findings(out, values, ds, column, args, strata, field_name, defaulted, label, _side, compared, where=where, row_key=side_key, compared_names=compared_names)
    _compare_card(folder, column, design, table, out)
    out.text = _compare_text(out, column, label)
    _atomic_text(out.result_path, out.text)
    ledger.append(kind='compare', value=column, folder=str(folder), dataset=ds.name, assembly=ds.assembly,
                  samples={s.name: s.condition for s in compared}, design=design, job=job.ledger_id,
                  problems=[{k: p[k] for k in ('kind', 'object', 'n', 'of')} for p in out.problems])
    return out


def _compare_keyed(values, ds, column, groups, where, reference, conditions, strata, effect_kind, samples, label,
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
            item = rs._across(spec, spec['readings'], a, across_source.values(),
                              list(across_source.jobs.values()), across_source.params, across_source.per == 'group',
                              bool(spec['readings'].get('change')))
            if a.get('_depth_draw'):
                item['name'] += f' ({a["_depth_draw"]})'
            if across_source.per != 'sample' or item['ref'] is None or len(item['values']) > rs.ACROSS_COMPARED:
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
        _atomic_text(folder / f'{name}.tsv', Path(job.tables[name]).read_text())
    grouped = {}
    for row in _read_tsv(out.path):
        grouped.setdefault(row['group'], []).append(row)
    out.design['family_size'] = job.facts['family_size']
    out.rows = [r for group, (_, _, _, main) in metadata.items() if main for r in grouped[group]]
    _compare_findings(out, values, ds, column, args, strata, field_name, defaulted, label, True, compared, where=where)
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
            _compare_findings(sub, None, ds, column, args, strata, field_name, False, label, True, selected)
            key_text = _key_text(json.loads(sub.rows[0]['row_key']).items())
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
    out.text = _compare_keyed_text(out, column, label)
    _compare_card(folder, column, out.design, out.rows, out)
    _atomic_text(out.result_path, out.text)
    ledger.append(kind='compare', value=column, folder=str(folder), dataset=ds.name, assembly=ds.assembly,
                  samples={s.name: s.condition for s in compared}, design=out.design, job=job.ledger_id,
                  problems=[{k: p[k] for k in ('kind', 'object', 'n', 'of')} for p in out.problems])
    return out


def _key_text(key):
    return ', '.join(f'{k}={v}' for k, v in key)


def _compare_keyed_text(out, column, label):
    recs, forks = [], []
    section = 'Row key × contrast'

    def add(name, value, basis='', group=section, **extras):
        rec = page.reading(name, value, basis, section=group, key=f'r{len(recs)}')
        rec.update(extras)
        recs.append(rec)
        return rec

    def side_rows(result):
        return {r['contrast']: r for r in rs.result_rows(result.rows)}

    columns = list(out.differs_by)
    for key, sub in out.by_key.items():
        key_text = _key_text(key)
        main = side_rows(sub)
        main_records = {}
        beside = {name: side_rows(side) for name, side in sub.beside.items()}
        for condition in out.design['conditions']:
            contrast = f'{condition} vs {out.design["reference"]}'
            row = main.get(contrast)
            row_label = f'{key_text} · {contrast}'
            if row:
                test = rs.test_row_text(row).split(': ', 1)[-1]
                others = [r for r in sub.rows if r['contrast'] == contrast and r.get('differs_by') and r is not row]
                basis = rs.reference_range_text(row, out.design['reference'], others)
                for other in others:
                    detail = f'{other["scope"]}: {_effect_text(other)} ({other["differs_by"]})'
                    basis = '; '.join(filter(None, (basis, detail)))
                if contrast in sub.yardstick:
                    basis = '; '.join(filter(None, (basis, _strata_text(sub, contrast))))
            else:
                test, basis = 'No value for the contrast', 'The reference or compared condition has no readable value.'
            cells = {}
            rec = main_records[contrast] = add(row_label, test, basis, cells=cells)
            for name in columns:
                match = beside.get(name, {}).get(contrast)
                if match is None:
                    cells[name] = (sub.not_compared.get(name) or 'No value for the contrast', None)
                    continue
                scoped = _compare_units(match) != _compare_units(row)
                effect = _effect_text(match, scoped, show_p=scoped)
                if agreement := _beside_agreement(row, match, column):
                    effect += f'; {agreement}'
                mine, theirs = (_fork_reads(row, sub, match, sub.beside[name]) if row and name in sub.choose_by
                                else ('', ''))
                cell = add(name, effect, hidden=True, conclusion=theirs)
                cells[name] = (effect, cell['key'])
                if mine:        # the two read this contrast differently on the numbers both have: a fork
                    rec['conclusion'] = mine
                    forks.append(page.fork(f'{column} or {name}, {row_label}', [rec['key'], cell['key']],
                                           choose_by=sub.choose_by[name]))
            if contrast in sub.chromosome_ranges:
                add(row_label, _chromosome_range_text(sub.chromosome_ranges[contrast]), group='Chromosome sensitivity')
        for name, series in sub.across.items():
            choice, ref, subs = series['choice'], series['ref'], series['subs']
            facts = _across_facts(series)
            for v, side in subs.items():
                for contrast, reading in side_rows(side).items():
                    effect = rs.num(reading.get('effect'))
                    if effect is None:
                        continue
                    row = main.get(contrast)
                    same_units = _compare_units(reading) == _compare_units(row)
                    fact = facts[contrast, v]
                    if (row and v == ref and series['column'] == column and same_units and
                            rs.same_value(effect, row.get('effect'))):
                        # This row already appears in the main table. Keep its across summary there too.
                        rec = main_records[contrast]
                        rec['basis'] = '; '.join(filter(None, (rec['basis'], fact)))
                        continue
                    add(f'{key_text} · {contrast} at {choice}={v}' + (' (main)' if v == ref else ''),
                        _effect_text(reading, not same_units), fact, group=f'{name} ({series["file"]})',
                        table=series['file'])
        trend, steps, largest = rs.order_texts(sub.order)
        if trend:
            add(f'{key_text}, trend over {sub.order["field"]}', trend, group='order')
            add(f'{key_text}, ordered steps', steps, largest, group='order')
    for name, why in out.not_compared.items():
        add(name, why, group='Other readings')
    for name, differs in out.differs_by.items():
        if differs:
            add(name, f'Differs by {differs}', group='Reading definitions')
    recs.extend(_compare_depth_records(out))
    design = out.design
    if note := out.compare_notes.get('row_keys'):
        add('Pairing', note, group='Row keys')
    size = design['family_size']
    design_line = rs.design_line(design) + (f' BH covers {size} primary two-sided tests across all row keys and '
                                           'contrasts of the main reading.')
    page.check_keys(recs, forks)
    out.readings, out.forks = recs, page.shown(recs, forks)
    line2 = f'Reference {design["reference"]}; compared: {", ".join(design["conditions"])}. Folder: {out.folder}'
    more = [('comparison.tsv', 'tests by row key, contrast and reading'), ('units.tsv', 'values per unit and row key'),
            ('CARD.md', 'the design and every main row, for people')]
    return page.page('compare', column + (f' (label {label})' if label else ''), line2, out.gates, out.choices,
                     design_line, recs, out.forks, more, columns={section: ('row key × contrast', column, *columns,
                                                                         'reference and design')})


def _chromosome_range_text(summary):
    return ('Range of the main effect when leaving out one chromosome: '
            f'{rs.g(summary["low"])} to {rs.g(summary["high"])} ({summary["n"]} chromosomes; within-map)')


def _compare_depth_records(out):
    rows = []
    for name, depth in out.depth_rows.items():
        parts = []
        for label, col in [('total', 'total_contacts'), ('cis', 'cis_contacts'), ('trans share', 'trans_share_nuclear')]:
            value = rs.num(depth.get(col))
            if value is not None and math.isfinite(value):
                parts.append(f'{label} ' + (rs.g(value) if col == 'trans_share_nuclear' else str(depth[col])))
        if parts:
            rows.append(f'{name} ' + ', '.join(parts))
    if not rows:
        return []
    return [page.reading('total and cis contacts on the whole map. Nuclear trans share T/(C+T) uses stored values '
                         'and includes cis under 20 kb', '; '.join(rows),
                         'Trans over cis of at least 20 kb is in cis_trans_probability and can move the other way.',
                         section='Depth', key='depth:trans_share')]


def _compare_findings(out, values, ds, column, args, strata, field_name, defaulted, label, side, compared,
                      where=None, row_key=None, compared_names=None):
    """problems, choices and beside comparisons of one compare call (hicrun.result)."""
    design, choices = out.design, []
    problems = study_design.unit_problems(design, compared, any(rs.num(r.get('p')) is not None for r in out.rows))
    problems += study_design.one_unit_problems(design['units'])
    if isinstance(values, MeasureResult):
        out.compare_notes = values.record.get('compare') or {}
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
    separated = {c: b for c, b in design.get('batches', {}).items() if b.get('rule') == 'separated'}
    if separated:
        field = next(iter(separated.values()))['field']
        mates = '; '.join(f'{b["compared"]} with {", ".join(b["same_batch"])}' for b in separated.values()
                          if b.get('same_batch'))
        mates = f' ({mates})' if mates else ''
        problems.append(rs.problem(
            'design', f'{field} and condition',
            f'The {field} separates the conditions in ' + '; '.join(
                f'{c} ({b["compared"]} in {field} {", ".join(b["condition"])}, {design["reference"]} in '
                f'{", ".join(b["reference"])})' for c, b in separated.items()) + f'. No test estimates the condition '
            f'apart from the {field}: the rows describe, none is primary and none enters the BH family.',
            f'the difference between the conditions is also a difference between {field} values',
            f'compare inside a {field} that holds both conditions{mates}, or say that the difference is the condition '
            f'and the {field} together', n=len(separated), of=len(design.get('conditions') or []) or None,
            unit='contrasts', items=list(separated), measure='compare'))
    if not (isinstance(values, MeasureResult) and values.name == 'library_batches'):
        problems += study_design.library_problems(design, compared)
    if design.get('not_in_registry'):
        problems.append(rs.problem(
            'left out', 'values', f'{len(design["not_in_registry"])} rows name samples the registry does not have: '
            + ', '.join(design['not_in_registry'][:6]) + '.', 'they are not compared',
            'name the rows by registry sample names (hic samples <dataset>)', n=len(design['not_in_registry']),
            items=design['not_in_registry']))
    if isinstance(values, MeasureResult):
        inherited = values.problems
        if out.by_key:
            # The comparison recomputes these from the samples and conditions that are actually compared.
            inherited = [p for p in inherited if p['kind'] != 'design' or p['object'] not in COMPARE_UNIT_PROBLEMS]
        problems += rs.carried(inherited, f'input values ({values.name})', values.result_path, values.entry)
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
    if not side and isinstance(values, MeasureResult) and values.record.get('readings'):
        _compare_beside(out, values, ds, column, args, label, key=row_key, where=where, samples=compared_names)
    out.problems = rs.merge(_once_a_run(problems, out.result_path))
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
    parent = {id(r): rs.reading_base(spec, r) for r in listed if r is not spec['main']}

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
    across = [a for a in spec.get('across') or [] if rs.across_of(spec, a) is current]
    if at_equal and draws > 1:
        across = [{**a, '_depth_draw': f'draw 1 of {draws}'} for a in across]
    across_source = branch if at_equal and branch is not None else values
    has = lambda col: bool(rows) and any(rs.is_number(x.get(col)) for x in rows)
    for r in spec.get('beside') or []:
        # A variant of a different main reading belongs with that reading (e.g. a band share by chromosome
        # part when comparing a distance quantile). Keep independent readings and their own variants.
        if r is not current and r not in group and up(r)[-1] is not spec['main']:
            name = rs.reading_name(r)
            runnable = plain(r) and has(r['column'])
            said = rs.first_clause(r.get('answers'))
            out.not_compared[name] = ((f'beside {rs.reading_name(spec["main"])}: {said}' if said else
                                       'measures something else (no differs_by, no answers)')
                                      + f'; its values are in {rs._file_of(record, r.get("table"))}'
                                      + (f": compare(<this measure's result>, ds, value='{r['column']}')" if runnable
                                         else ''))
    reruns = []          # (name, reading, differs_by, values or None, value column, why not compared)
    for r in group:
        display = r
        if multiple:
            scope = current.get('where') or {}
            display = {**r, 'where': {c: v for c, v in (r.get('where') or {}).items() if scope.get(c) != v}}
        name = rs.reading_name(display)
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
                       rs.EQUAL_DEPTH_CHOICE, values, base, ''))
    elif has(column + EQUAL) and not any(r['column'] == column + EQUAL for r in group):
        reruns.append((f'{column} at equal depth', {**current, 'answers': 'the same reading on maps drawn to equal depth'},
                       rs.EQUAL_DEPTH_CHOICE, values, column + EQUAL, ''))
    return reruns, across_source, current, across


def _compare_beside(out, values, ds, column, args, label, key=None, where=None, samples=None):
    plan = _compare_beside_plan(out, values, column, keyed=bool(key))
    if plan is None:
        return
    reruns, across_source, current, across = plan
    summary = (values.record.get('summary') or {}).get('table')
    plain = lambda r: not r.get('where') and r.get('table') in (None, summary)
    rows = values.values()
    for a in across:
        _compare_across(out, across_source, ds, current, args, label or column, a, key=key, where=where, samples=samples)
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
            if not src_rows or not any(rs.is_number(x.get(col)) for x in src_rows):
                out.not_compared[name] = 'no value in this call'
                continue
            side_label = f'{label or column}-beside' + ('' if source is values else f'{i}')
        else:
            source, why = _reading_by_sample(source, r)
            if source is None:
                out.not_compared[name] = why + f'; its values are in {rs._file_of(values.record, r.get("table"))}'
                continue
            side_label = f'{label or column}-beside{i}'
        side_args = _reading_design(source, ds, args) if key is not None or where else args
        if side_args is None:
            out.not_compared[name] = 'no value for both conditions at this row key'
            continue
        try:
            out.beside[name] = _compare(source, ds, value=col, label=side_label, _side=True, **side_args)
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


def _compare_across(out, values, ds, current, args, label, a, key=None, where=None, samples=None):
    """The same design at every value of an across reading's choice (readings.across: one row per sample per value):
    one compare per value, kept in out.across for the Result rows (each contrast's effect at each value, the value the
    main reading uses marked, and where an effect has the other sign than there, that fact)."""
    record = values.record
    # the values of its choice and the one the main reading uses, as the measure's page reads them (rs._across)
    item = rs._across(record, record['readings'], a, values.values(), list(values.jobs.values()), values.params,
                      values.per == 'group', bool(record['readings'].get('change')))
    name, file, choice, by, ref, groups = (item[k] for k in ('name', 'file', 'choice', 'by', 'ref', 'values'))
    if a.get('_depth_draw'):
        name += f' ({a["_depth_draw"]})'
    if values.per != 'sample' and not any(
            row.get('sample') for _, _, row in rs.reading_rows(record, {**a, 'where': dict(a.get('where') or {})},
                                                               values.values(), list(values.jobs.values()))):
        out.not_compared[name] = f'one value per {values.per}, not per sample; its values are in {file}'
        return
    if not groups:
        out.not_compared[name] = 'no value in this call'
        return
    if len(groups) > rs.ACROSS_COMPARED:
        out.not_compared[name] = (f'{len(groups)} values, more than {rs.ACROSS_COMPARED} to compare one by one; each '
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
            subs[v] = _compare(source, ds, value=a['column'], label=f'{label}-across{i}', _side=True, **side_args)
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
    for key, v, row in rs.reading_rows(values.record, reading, values.values(), list(values.jobs.values())):
        sample = dict(key).get('job') if values.per == 'sample' else (row.get('sample') or '')
        if not sample:
            return None, f'one value per {values.per}, not per sample'
        if sample in by:
            return None, 'several rows per sample'
        by[sample] = float(v) if rs.is_number(v) else float('nan')
    return (by, '') if by else (None, 'no value in this call')


def _compare_units(row):
    return tuple((row or {}).get(c) for c in ('scope', 'n_reference', 'n_condition'))


def _beside_agreement(main, beside, column):
    """Agreement within intervals requires each estimate to lie inside the other's interval."""
    signs = rs.sign((main or {}).get('effect')), rs.sign(beside.get('effect'))
    if None in signs:
        return ''
    if signs[0] != signs[1]:
        return f'opposite sign to {column}'
    if _agree_within_intervals(main, beside):
        return 'same sign, agree within intervals (each estimate lies in the other interval)'
    return 'same sign'


def _agree_within_intervals(main, beside):
    a, b = rs.intervals(main, 'effect'), rs.intervals(beside, 'effect')
    return bool(a and b and _compare_units(main) == _compare_units(beside)
                and a[0][0] <= rs.num(beside['effect']) <= a[0][1]
                and b[0][0] <= rs.num(main['effect']) <= b[0][1])


def _across_facts(series):
    """One direction rule for every row of a contrast. Keep the full list of choices, including
    those skipped before or during comparison, independent of how their reasons are worded."""
    choice, ref = series['choice'], series['ref']
    rows = {v: {r['contrast']: r for r in rs.result_rows(sub.rows)} for v, sub in series['subs'].items()}
    facts = {}
    for contrast in dict.fromkeys(c for group in rows.values() for c in group):
        by_value = {v: rows.get(v, {}).get(contrast) for v in series['values']}
        settled, missing, unresolved = {}, [], []
        for v, row in by_value.items():
            effect = rs.num((row or {}).get('effect'))
            iv = rs.intervals(row, 'effect') if effect is not None else []
            if effect is None:
                missing.append(v)
            elif iv and iv[0][0] <= 0 <= iv[0][1]:
                unresolved.append(v)
            else:
                settled[v] = rs.direction(effect)

        for v in by_value:
            if v in unresolved:
                fact = f'not resolved at {v} (interval includes 0)'
            elif v in missing:
                fact = f'not available at {v}'
            elif ref in unresolved or ref in missing:
                fact = f'not resolved at {ref}' if ref in unresolved else f'not available at {ref}'
            elif v == ref:
                fact = ''
            elif 0 in (settled[v], settled[ref]):
                fact = f'unchanged at {v if not settled[v] else ref}'
            else:
                fact = _beside_agreement(by_value[ref], by_value[v], f'{choice}={ref}')
            facts[contrast, v] = fact
        if len(by_value) < 2:
            continue
        summary = []
        if len(settled) > 1:
            scope = ', '.join(settled)
            if len(set(settled.values())) > 1:
                summary.append(f'direction depends on {choice} ({scope})')
            elif not any(settled.values()):
                summary.append(f'unchanged at {scope}')
            else:
                agreement = 'same sign'
                if all(_agree_within_intervals(by_value[u], by_value[v]) for u, v in combinations(settled, 2)):
                    agreement += ', agree within intervals'
                summary.append(f'{agreement} across {choice} ({scope})')
        elif settled:
            v = next(iter(settled))
            summary.append(f'direction resolved only at {v}' if settled[v] else f'unchanged at {v}')
        if unresolved:
            summary.append(f'not resolved at {", ".join(unresolved)} (interval includes 0)')
        if missing:
            summary.append(f'not available at {", ".join(missing)}')
        facts[contrast, ref] = '; '.join(summary)
    return facts


def _effect_text(r, scoped=False, show_p=True):
    """'effect 0.12, two-sided p 0.03' of one comparison row; `scoped`: led by the units it reads ('stratum B1, n 2/2
    units: effect ...'), for a row of a contrast the page also reads on other units (a row beside its primary test),
    so its effect and p are not taken for the other one's."""
    lead = f'{r.get("scope")}, n {r.get("n_reference")}/{r.get("n_condition")} units: ' if scoped and r.get('scope') else ''
    effect = lead + rs.compare_effect_text(r)
    return f'{effect}, {rs.compare_p_text(r)}' if show_p else effect


def _compare_records(out, column):
    """The Result of a comparison as records (hicrun.page): each contrast's test (section 'test'), with where its units
    lie against the reference range, its additional tests, its yardstick and its paired summary; the same design on
    every other reading of the question (section 'beside': each row's name says what it differs by, its third column
    whether its effect has the same sign as the compared reading's); the design at each value of an across reading's
    choice; and one line per reading not compared, saying where it is. A beside reading declared a fork of the compared
    one (its `fork`, out.choose_by) gives each contrast's change by stratum in its row; the two are set against each
    other on the numbers both have (_fork_reads): a contrast whose direction, over all units or in a stratum both read,
    differs (0 against a change counts, a missing value does not) has an open fork, and where the contrasts both read
    fall in another order, one fork sets the two orders side by side."""
    design = out.design
    recs = []
    forks = []

    def add(label, value, third='', section='test', conclusion=''):
        recs.append(page.reading(label, value, third, section=section, key=f'r{len(recs)}', conclusion=conclusion))
        return recs[-1]
    overall = {}
    for row in out.rows:
        if row.get('design') in {'unpaired', 'strata', 'pairs', 'pairs_blocks'} and rs.num(row.get('p')) is not None:
            overall.setdefault(row.get('contrast'), []).append(row)
    mains = rs.result_rows(out.rows)
    main_rec = {}
    for r in mains:
        c = r.get('contrast')
        text = rs.test_row_text(r)
        # where the units lie against the reference range differs on the row beside it (other reference units):
        # both positions in one sentence leading the primary row's cell, so its position is not read alone
        third = [rs.reference_range_text(r, design['reference'], [o for o in out.rows if o.get('contrast') == c
                                                                   and o.get('differs_by') and o is not r])]
        if c in out.yardstick:
            third.append(_strata_text(out, c))
        if c in out.paired:
            third.append(_paired_text(out.paired[c], out.yardstick.get(c), design['reference']))
        main_rec[c] = add(str(c), text.split(': ', 1)[-1], '; '.join(x for x in third if x))
        for other in overall.get(c, []):
            if other.get('design') != r.get('design'):
                add(f'{c}, {other.get("design")}', rs.test_row_text(other).split(': ', 1)[-1], 'additional test')
        # the same contrast read another way beside it (one shared stratum: all units, the stratum not controlled)
        for other in (x for x in out.rows if x.get('contrast') == c and x.get('differs_by') and x is not r):
            signs = rs.sign(other.get('effect')), rs.sign(r.get('effect'))
            add(f'{c}, {other.get("scope")}', rs.test_row_text(other).split(': ', 1)[-1],
                '; '.join(x for x in [f'differs by {other["differs_by"]}',
                                      '' if None in signs or signs[0] == signs[1] else f'opposite sign to {r.get("scope")}',
                                      rs.reference_range_text(other, design['reference'])] if x))
    trend, steps, largest = rs.order_texts(out.order)
    if trend:
        o = out.order
        add(f'trend over {o["field"]} ({" < ".join(o["levels"])})', trend, section='order')
        add(f'steps along {o["field"]}', steps, largest, section='order')
    by_contrast = {r.get('contrast'): r for r in mains}
    # contrasts the test section reads on two sets of units (the primary test and a row beside it): a beside or across
    # row of one of them says which units its effect and p read
    two_scopes = {x.get('contrast') for x in out.rows if x.get('differs_by')}
    for col, sub in out.beside.items():
        differs = out.differs_by.get(col)
        first = True
        for b in rs.result_rows(sub.rows):
            m = by_contrast.get(b.get('contrast'))
            sign = _beside_agreement(m, b, column)
            fork = col in out.choose_by and m is not None
            by = sub.yardstick.get(b.get('contrast')) if fork else None
            mine, theirs = _fork_reads(m, out, b, sub) if fork else ('', '')
            # what the reading differs by is said on its first row; its other contrasts follow it (in Q11 runs the
            # repeated description was about 8% of every compare page read)
            # Forks quote the label, so keep the explanation in the basis of a quoted row.
            detail = f'differs by {differs}' if differs and first else ''
            if mine and detail:
                sign = '; '.join(filter(None, (sign, detail)))
                detail = ''
            rec = add(col + (f' ({detail})' if detail else '') + f', {b.get("contrast")}',
                      _effect_text(b, b.get('contrast') in two_scopes)
                      + (f'; by {by["field"]}: ' + ', '.join(f'{s} {rs.g(v)}' for s, v in by['effects'].items())
                         if by else ''), sign, section='beside', conclusion=theirs)
            first = False
            if mine:
                here = main_rec[b.get('contrast')]
                here['conclusion'] = mine
                forks.append(page.fork(f'{column} or {col}, {b.get("contrast")}', [here['key'], rec['key']],
                                       choose_by=out.choose_by[col]))
        orders = _fork_orders(out, sub) if col in out.choose_by else None
        if orders:
            keys = [add(f'{x}, order of the contrasts', o, section='beside', conclusion=o)['key']
                    for x, o in zip((column, col), orders)]
            forks.append(page.fork(f'{column} or {col}, order of the contrasts', keys, choose_by=out.choose_by[col]))

    for name, x in out.across.items():
        facts = _across_facts(x)
        for v, sub in x['subs'].items():
            for q in rs.result_rows(sub.rows):
                c = q.get('contrast')
                add(f'{c} at {x["choice"]}={v}' + (' (main)' if v == x['ref'] else ''),
                    _effect_text(q, c in two_scopes), facts[c, v], section=f'{name} ({x["file"]})')
    for col, why in out.not_compared.items():
        if why != 'no value in this call':      # a reading with no value in this call is not printed
            add(col, f'not compared: {why}', section='not compared')
    for contrast, summary in out.chromosome_ranges.items():
        add(contrast, _chromosome_range_text(summary), section='Chromosome sensitivity')
    recs.extend(_compare_depth_records(out))
    return recs, forks


def _fork_reads(m, out, b, sub):
    """(what the compared row reads, what the beside row reads) where two readings of one thing read a contrast
    differently (rs.fork_differences on its direction state over all units, by the row's interval where it gives one,
    and in each stratum of the yardstick), else ('', ''): 'higher (batch S1 higher, S2 lower)'."""
    ya, yb = (o.yardstick.get(r.get('contrast')) or {} for o, r in ((out, m), (sub, b)))
    ea, eb = ya.get('effects') or {}, yb.get('effects') or {}
    va, vb = rs.with_interval(m, 'effect'), rs.with_interval(b, 'effect')
    differ, _ = rs.fork_differences({None: va, **ea}, {None: vb, **eb})
    if not differ:
        return '', ''
    both = [s for s in ea if s in eb and None not in (rs.direction(ea[s]), rs.direction(eb[s]))]

    def reads(v, effects, y):
        return (rs.direction_state(v)[1]
                + (f' ({y["field"]} ' + ', '.join(f'{s} {rs.direction_state(effects[s])[1]}' for s in both) + ')'
                   if both else ''))
    return reads(va, ea, ya), reads(vb, eb, yb)


def _fork_orders(out, sub):
    """The order of the contrasts by effect on the two readings ('B vs A > C vs A') where it differs
    (rs.fork_differences), else None."""
    _, order = rs.fork_differences(*({r.get('contrast'): r.get('effect') for r in rs.result_rows(o.rows)}
                                     for o in (out, sub)))
    return tuple(' > '.join(o) for o in order) if order else None


def _compare_text(out, column, label):
    design = out.design
    line2 = (f'Reference {design["reference"]}; compared: {", ".join(design["conditions"])}. Folder: {out.folder}')
    across = design.get('units_across')
    more = [('comparison.tsv', 'one row per test'),
            ('units.tsv', 'one value per unit' + (f'; {", ".join(across)}: libraries in several strata, the value over '
                                                  'all of them, not what a within-stratum row reads' if across else '')),
            *([(f'paired_{design["pair_by"]}.tsv', f'the change at each {design["pair_by"]} of each contrast')]
              if out.paired else []),
            *([('order.tsv', f'the trend over {out.order["field"]} and each step')] if out.order else []),
            *[(f'beside {col}', str(sub.path)) for col, sub in out.beside.items()],
            *[(f'across {x["choice"]}', '; '.join(f'{v} {sub.path}' for v, sub in x['subs'].items()))
              for x in out.across.values()],
            ('CARD.md', 'the design and every row, for people')]
    out.readings, forks = _compare_records(out, column)
    page.check_keys(out.readings, forks)
    out.forks = page.shown(out.readings, forks)
    return page.page('compare', column + (f' (label {label})' if label else ''), line2, out.gates, out.choices,
                     rs.design_line(design), out.readings, out.forks, more)


def _strata_lines(out):
    """Give the run summary every main contrast with a reference spread, including those with no gate."""
    lines = []
    for key, sub in (out.by_key or {(): out}).items():
        prefix = f'{_key_text(key)} · ' if key else ''
        for c, y in sub.yardstick.items():
            lines.append({'text': f'{prefix}{c}: {_strata_text(sub, c)}', 'larger': y['larger'], 'of': y['of']})
    return lines


def _strata_text(out, contrast):
    text = _yardstick_text(out.yardstick[contrast], out.design['reference'])
    note = out.compare_notes.get('reference_spread')
    return f'{text}. {note}' if note else text


def _yardstick_text(y, reference):
    """The change set against the difference between strata at the reference: the answer first (larger in k of K),
    then the numbers. The same words as the strata_* columns of comparison.tsv."""
    return (f'larger than the difference between {y["field"]} at {reference} ({rs.g(y["spread"])}): {_verdict(y)}'
            + f' (the change by {y["field"]}: '
            + ', '.join(f'{s} {rs.g(v)}' for s, v in y['effects'].items())
            + f'; {reference} by {y["field"]}: ' + ', '.join(f'{s} {rs.g(v)}' for s, v in y['reference'].items()) + ')')


def _verdict(y):
    """The size comparison, followed by the directions of all the stratum changes."""
    answer = 'yes in ' if y['larger'] == y['of'] else 'no in ' if not y['larger'] else ''
    return f'{answer}{y["larger"]} of {y["of"]} (all strata: {_directions(y)})'


def _directions(y):
    effects = y['effects'].values()
    counts = [(sum(v > 0 for v in effects), 'up'), (sum(v < 0 for v in effects), 'down'),
              (sum(v == 0 for v in effects), 'unchanged')]
    return ', '.join(f'{n} {label}' for n, label in counts if n)


def _against_yardstick(y, reference):
    """The yardstick's answer in the paired line, next to the paired interval, so the interval is not quoted without
    it: the paired interval is within one map and does not hold the difference between strata."""
    if not y:
        return ''
    return (f'; larger than the difference between {y["field"]} at {reference} ({rs.g(y["spread"])}): {_verdict(y)}'
            ' (this interval is within one map and does not hold that difference)')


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
    def row_text(row):
        key = row.get('row_key')
        return (f'{_key_text(json.loads(key).items())}: ' if key else '') + rs.test_row_text(row)

    lines = [f'# Comparison of {column}' + (f': {out.status}' if out is not None else ''), '',
             'Primary test (the test over the design):',
             *[f'- {row_text(r)}' for r in rs.result_rows(table)],
             *([f'- {c}: {_strata_text(out, c)}' for c in out.yardstick]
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
             *(['## Problems', *page.gate_lines(out.problems, [], full=True), ''] if out is not None and out.problems else []),
             *(['## Choices', *[f'- {c["text"]}' for c in out.choices], ''] if out is not None and out.choices else []),
             'Tests use rank-sum over independent units (van Elteren across strata when strata exist), sign-flip '
             'on registered pairs, and when pairs and unmatched units are both present a restricted permutation with '
             'the pairs as blocks. The primary row (primary = True, counted by q_bh) is the sign-flip when every unit '
             'is in exactly one registered pair, the restricted permutation when pairs and unmatched units mix, else '
             'the unpaired test (a shared control or a unit in two pairs keeps the unpaired row primary). '
             'With one stratum shared by both sides and units outside it, the test inside that stratum is primary and '
             'the test over all units is beside it (design all_units, the stratum not controlled); with no shared '
             'stratum while every unit has one, no row is primary (the rows describe). '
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
        lines.append('| ' + ' | '.join([row.get('scope', ''), row.get('design', ''), primary, row_text(row),
                                        row.get('note') or row.get('flags') or '']) + ' |')
        if row.get('pair_differences'):
            lines.append(f'| pair differences |  |  | {_clip(row["pair_differences"])} |  |')
    lines += ['', f'Table: {folder}/comparison.tsv; units: {folder}/units.tsv (one value per unit)', '']
    _atomic_text(folder / 'CARD.md', '\n'.join(lines))


# --------------------------------------------------------------------------------------------------------------- query

@dataclass
class QueryResult:
    """The .results dict maps step names to MeasureResult or CompareResult objects, with comparisons keyed
    as comparisons.<metric> and failed comparisons recorded under the same keys in .step_errors.
    A query's result, given as records (hicrun.page): gates (hard problems: hic.gate), readings (hic.reading) and
    the forks the query declares (hic.fork: readings that are ways to read one thing, open or settled), with the design
    line, a subject line, the columns of each section's table, extra files for More and its detail (the report's every
    listed value and table). The runtime renders RESULT.md (the decision page), REPORT.md (every record in full, the
    steps, the detail) and steps.tsv, and gives its steps' hard problems as gates. Scripts read the records: .gates,
    .readings and .forks (each a list of dicts; an open fork on the page has its number in 'id', F1..Fk, a settled
    one 'settled')."""
    name: str
    folder: Path
    results: dict = field(default_factory=dict)       # step name -> MeasureResult / CompareResult
    entry: int = None                                 # its run log line number, when the agent made the call
    choices: list = field(default_factory=list)       # the query parameters the caller changed, and its decisions
    text: str = ''                                    # the call's result file (RESULT.md)
    gates: list = field(default_factory=list)         # the query's gates (hic.gate); after the call, every gate of
                                                      # the call (its own and its steps', merged by kind and object,
                                                      # naming the steps)
    readings: list = field(default_factory=list)      # hic.reading
    forks: list = field(default_factory=list)         # hic.fork; after the call, the forks on the page
    design: str = ''                                  # the design line (units, pairing, test, smallest p)
    subject: str = ''                                 # what was compared, on which data ('TNF vs Unstim, ...')
    columns: dict = field(default_factory=dict)       # {section: (value column, third column)} of its table
    more: list = field(default_factory=list)          # [(file, what)] for More, after REPORT.md and values.tsv
    detail: str = ''                                  # Markdown after the records in REPORT.md
    replaces: list = field(default_factory=list)      # step gates the query's own design replaces, each
                                                      # {'kind', 'object', 'items'}: not carried to its page (see
                                                      # _replaced); the step's own page keeps them
    depth: dict = field(default_factory=dict)         # {'ratio': <deeper over shallower cis contacts of the maps
                                                      # the query compares>, 'what': which maps}: with a depth
                                                      # parameter that declares `check:`, the Choices line says when
                                                      # the data put its full-depth value in question

    step_errors: dict = field(default_factory=dict)

    def __post_init__(self):
        # Queries can collect comparisons by metric (sometimes a tuple) and record a failed test as text.
        steps = {}

        def add(key, value):
            if isinstance(value, dict):
                for metric, step in value.items():
                    add(f'{key}.{metric}', step)
            elif isinstance(value, str):
                self.step_errors[key] = value
            else:
                if key in steps:
                    raise MeasureError(f'{self.name}: duplicate query step {key}')
                steps[key] = value

        for key, value in (self.results or {}).items():
            add(str(key), value)
        self.results = steps

    def report(self):
        return (self.folder / 'REPORT.md').read_text()

    @property
    def result_path(self):
        return self.folder / 'RESULT.md'

    @property
    def problems(self):
        """The call's gates (as MeasureResult.problems and CompareResult.problems)."""
        return self.gates

    @property
    def status(self):
        return page.status(self.gates, self.forks)

    def __repr__(self):
        return (f'QueryResult({self.name}: {self.status}; result file {self.result_path}'
                + (f'; run log line {self.entry}' if self.entry else '') + f'; steps: {", ".join(self.results)})')


def query(name, ds, cores=None, **params):
    """Run a verified query: a sourced, tested composition of measures and comparisons for one question type. The
    agent's own call appends its entry to the run log when it ends and prints the query's page (RESULT.md: its gates,
    choices, readings and forks). The measures and comparisons inside it write no entry of their own. `cores`: the
    cores its jobs may use together (as `cores=<n>` on the command line; config.call_cores)."""
    with config.call_cores(cores), schedule.use():
        return _logged('query', name, None, lambda: _query(name, ds, **params),
                       lambda stop: {'dataset': getattr(ds, 'name', ds), 'given': params,
                                     'resolved': getattr(stop, 'resolved', None)})


def _query(name, ds, **params):
    kind, record = catalog.get(name)
    if kind != 'query':
        raise MeasureError(f'{name} is a measure: use measure({name!r}, ...)' if kind == 'measure' else
                           f'{name} is a method note: hic describe {name}')
    if isinstance(ds, str):
        ds = load_dataset(ds)
    spec = record.get('parameters') or {}
    catalog.check_params(name, spec, params, record.get('retired'))
    from hicrun import settings
    lab = settings.lab_defaults(record)     # a laboratory default of a query parameter the call does not give
    resolved = {k: params[k] if k in params else lab[k]['value'] if k in lab else v.get('default')
                for k, v in spec.items()}
    changed = {k: {'default': spec[k].get('default'), 'value': v} for k, v in params.items()
               if v != spec[k].get('default')}
    changed.update({k: {'default': spec[k].get('default'), 'value': lab[k]['value'],
                        'lab_default': {x: lab[k][x] for x in ('reason', 'by', 'at')}}
                    for k in lab if k not in params})
    path = catalog.query_code(record)
    module_spec = importlib.util.spec_from_file_location(f'hicrun_query_{name}', path)
    module = importlib.util.module_from_spec(module_spec)
    module_spec.loader.exec_module(module)
    import hicrun
    identity = [ds.name, getattr(ds, 'path', None), resolved]
    key = hashlib.sha256(json.dumps(identity, sort_keys=True, default=str).encode()).hexdigest()[:8]
    folder = config.work() / 'queries' / f'{run.path_name(name)}-{key}'
    folder.mkdir(parents=True, exist_ok=True)
    import fcntl
    query_id, outer = ledger.new_id(), ledger.caller()
    runlog.starting('query', name, lambda: 'each step that runs jobs prints a line here when it starts; the run log '
                                           'line comes when the query ends')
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
                          changed=changed, dataset=ds.name, assembly=ds.assembly, error=True, error_text=f'{type(exc).__name__}: {exc}'[-4000:])
            raise
        finally:
            fcntl.flock(lock, fcntl.LOCK_UN)
    if isinstance(out, QueryResult):
        _query_findings(out, spec, params, resolved, changed)
        _atomic_text(out.result_path, out.text)
    ledger.append(id=query_id, caller=outer, kind='query', query=name, folder=str(folder), params=resolved,
                  changed=changed, dataset=ds.name, assembly=ds.assembly, **({'problems': [{k: p[k] for k in ('kind', 'object', 'n', 'of')} for p in out.problems]}
                                     if isinstance(out, QueryResult) else {}))
    return out


def _query_findings(out, spec, given, resolved, changed=None):
    """The query's changed parameters, laboratory defaults and decisions, then its page (_page_findings)."""
    from hicrun.settings import lab_text
    steps = [(k, v) for k, v in (out.results or {}).items() if isinstance(v, (MeasureResult, CompareResult))]
    out.choices = [{'param': k, 'value': v, 'how': 'changed', 'default': spec[k].get('default'),
                    'text': f'{k} = {v!r} ({rs.given_text(spec[k].get("default"))})', **rs.decision_of(spec[k])}
                   for k, v in given.items() if v != spec[k].get('default')]
    out.choices += [{'param': k, 'value': c['value'], 'how': 'lab', 'default': c['default'], 'text': lab_text(k, c),
                     'decision': f'a laboratory default (hic settings history {out.name}.{k})'}
                    for k, c in (changed or {}).items() if c.get('lab_default')]
    given = {**given, **{k: c['value'] for k, c in (changed or {}).items() if c.get('lab_default')}}
    # a parameter marked decision: at its default is a key decision of this call too, as on a measure
    out.choices += [{'param': k, 'value': resolved.get(k), 'how': 'default', 'default': e.get('default'),
                     'text': f'{k} = {resolved.get(k)!r} (default; a decision: hic describe {out.name} --detail)',
                     **rs.decision_of(e)}
                    for k, e in spec.items() if isinstance(e, dict) and e.get('decision')
                    and (k not in given or given[k] == e.get('default'))]
    # a depth parameter whose definition checks from a depth ratio (`check: {ratio, rerun, source}`), left at a value that
    # reads full depth, while the maps the query compares differ by at least that ratio (out.depth): the data decide
    for k, e in spec.items():
        check = e.get('check') if isinstance(e, dict) else None
        if not check or resolved.get(k) == check.get('rerun'):
            continue
        choice = rs.depth_check_choice(check, (out.depth or {}).get('ratio'), k, resolved.get(k), e.get('default'),
                                       check.get('rerun'), (out.depth or {}).get('what', ''), of=out.name)
        if choice:
            out.choices = [c for c in out.choices if c['param'] != k] + [choice]
    _page_findings(out, steps)


def _replaced(problem, replaces):
    """Whether a step's problem is one the query's own design replaces (QueryResult.replaces): same kind and object,
    and every item it names among the declared items (no declared items: any). A query that runs a step on a part of
    its design (TADCompare on one map pair) declares the step's 'one unit a condition' for the conditions its own test
    reads over two units or more; the same gate of a step over a condition the query does not test that way stays."""
    for r in replaces or []:
        if (problem.get('kind'), problem.get('object')) == (r.get('kind'), r.get('object')) and \
                (not r.get('items') or set(problem.get('items') or []) <= set(r['items'])):
            return True
    return False


def _page_findings(out, steps):
    """The decision page of a query: its own gates and every hard problem of its steps (naming the step) as gates, its
    readings, and the forks it declares that are on the page (page.shown). Then RESULT.md (hicrun.page.page),
    REPORT.md (page.report) and steps.tsv."""
    gates = [{**p, 'from': [], 'items': list(p.get('items') or []), 'via': []} for p in out.gates or []]
    rows = []
    for key, step in steps:
        name = step.name if isinstance(step, MeasureResult) else 'compare'
        src = f'step {key} ({name})'
        gates += [{**p, 'from': [src], 'items': list(p.get('items') or []), 'via': []}
                  for p in step.problems if not _replaced(p, out.replaces)]
        rows.append({'step': key, 'measure': name, 'status': step.status, 'problems': len(step.problems),
                     'result': str(step.result_path)})
    forks = list(out.forks or [])
    readings = list(out.readings or [])
    page.check_keys(readings, forks)
    forks = page.shown(readings, forks)
    out.gates = rs.merge(gates)
    out.readings, out.forks = readings, forks
    _atomic_text(out.folder / 'steps.tsv', page.steps_tsv(rows))
    failed = any(p['kind'] == 'failed jobs' for p in out.gates)
    line2 = (f'{out.subject.rstrip(".")}. ' if out.subject else '') + f'{len(steps)} step' + ('s' if len(steps) != 1 else '') + ('' if failed else ' ok') \
        + f'. Folder: {out.folder}'
    title = f'query {out.name}' + (f': {out.subject.rstrip(".")}' if out.subject else '')
    _atomic_text(out.folder / 'REPORT.md', page.report(title, line2, out.gates, out.choices, out.design, readings,
                                                       forks, rows, out.detail, out.columns))
    more = [('REPORT.md', 'every line in full, the steps, every table')]
    if (out.folder / 'values.tsv').exists():
        more.append(('values.tsv', 'one row per sample'))
    more += [tuple(m) for m in out.more or []]
    more.append(('steps.tsv', f'{len(steps)} step' + ('s' if len(steps) != 1 else '') + ', each with its result file'))
    out.text = page.page('query', out.name, line2, out.gates, out.choices, out.design, readings, forks, more,
                         out.columns)
