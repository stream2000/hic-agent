"""Bind registered files, earlier results and supplied tables to recipe inputs."""
import csv
import hashlib
import json
import os
import threading
from pathlib import Path

from hicrun import catalog, config, design as study_design, fetch, ledger, run, runlog
from hicrun.call_result import MeasureResult, arg_text, example_call
from hicrun.definitions import ENTRY_FORMS, MeasureError, input_form


def registered_inputs(record, ds, inputs, given):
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


def label_column(value, table=None):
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
    column = label_column(value, table)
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


def input_tables(record, key, value):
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


def source(value, sample_label=None):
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


def joined_chroms(record, inputs_given, label=None):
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


def one_table(record, key, name, value, label=None):
    """The file of one entry of a dict input: a given path, a group result's table, or the one sample's table of a
    per-sample result (labelled as input_tables labels it); with label, that job's table (an input made per layer and
    read by the job of the same sample or condition)."""
    if not isinstance(value, MeasureResult):
        return str(value)
    if value.per != 'sample':
        return str(value.table())
    paths = input_tables(record, key, value)
    if label in paths:
        return str(paths[label])
    if len(paths) != 1:
        raise MeasureError(f'input {key}: {name}= is a {value.name} result of {len(paths)} samples ('
                           f'{", ".join(list(paths)[:6])}); an entry of the dict is one table: give one sample\'s result '
                           f'there ({value.name} with samples=[one]), or the result itself as {key}= (every sample\'s)')
    return str(next(iter(paths.values())))


def bind_named(record, name, value, label=None):
    if not isinstance(value, dict) or not value:
        raise MeasureError(f'input {name} takes named files: a dict {{name: path}} ({ENTRY_FORMS}), got '
                           f'{type(value).__name__}; for example {name}={{\'<name>\': {arg_text(value)}}}')
    return ({str(k): one_table(record, name, k, v, label) for k, v in value.items()},
            f'{len(value)} named files ({", ".join(map(str, list(value)[:6]))})')


def references(ds, record, resolution):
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


def content_and_given(name, record, job_inputs, input_names, rules):
    """A job's bound inputs: each 'by content' file bound as the copy named by its content (_by_content); every input
    that is not optional given, else refused naming the measure's inputs."""
    for key in rules.by_content & set(job_inputs):
        if isinstance(job_inputs[key], str):
            try:
                job_inputs[key] = _by_content(job_inputs[key])
            except OSError as exc:
                raise MeasureError(f'{name}: cannot read input {key}={job_inputs[key]!r}: {exc}') from exc
    missing = sorted(input_names - set(job_inputs) - rules.optional)
    if missing:
        raise MeasureError(f'{name}: inputs {missing} are not given; {record.get("inputs")}')


CALL_FORM = 'or an earlier call of this work folder (its folder, run log number or call id), read as its result'


def called(name, record, key, value):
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


def bind(name, value, sample_label, record=None):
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


def provenance(record, inputs_given, label=None):
    """The job's source labels and chromosome sets for inputs joined across tables."""
    sources = {k: src for k, v in inputs_given.items() if (src := source(v, label))}
    joined = joined_chroms(record, inputs_given, label)
    return {**({'sources': sources} if sources else {}), **({'input_chroms': joined} if joined else {})}


def group(record, params, ds, sample_objs, uris, units, inputs_given, input_names, rules, call):
    """Bind one group job, recording its members and the conditions of named samples."""
    name = record['name']
    bound_desc = {}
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
            if key not in rules.dicts:
                one = next((v for v in value.values() if isinstance(v, (str, Path, MeasureResult))), '<path>')
                raise MeasureError(
                    f'input {key} of {name} takes {said}; a dict is taken only by an input whose description gives '
                    f'a {{name: ...}} form. {key}= takes {input_form(record, key)}. One call a table, for example: '
                    + example_call('measure', name, {'samples': call['samples'], **call['given'], key: one}))
            job_inputs[key] = {k: one_table(record, key, k, v) for k, v in value.items()}
            bound_desc[key] = ', '.join(f'{k}: {v.name if isinstance(v, MeasureResult) else v}' for k, v in value.items())
            # a name that is a registered sample keeps its condition, as a result of that sample gives it
            registered = {s.name: s.condition for s in (ds.samples() if ds is not None else [])}
            if any(k in registered for k in value):
                groups[key] = {k: registered[k] for k in value if k in registered}
        elif isinstance(value, MeasureResult) and value.per == 'sample' and 'maps' in input_names \
                and label_column(value, (record.get('input_tables') or {}).get(key)):
            # a set selected per sample read on every map: one sample's set, or one set made from them
            paths = input_tables(record, key, value)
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
            paths = input_tables(record, key, value)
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
            job_inputs[key], bound_desc[key] = bind(key, value, None, record)
    for dest, companion in (record.get('companion_tables') or {}).items():
        if dest in job_inputs or dest not in input_names:
            continue
        src = inputs_given.get(companion['from'])
        if isinstance(src, MeasureResult) and src.per != 'sample':
            paths = src.tables(companion['table'])
            if paths:
                job_inputs[dest] = str(next(iter(paths.values())))
                bound_desc[dest] = f'{src.name} ({companion["table"]})'
    content_and_given(name, record, job_inputs, input_names, rules)
    return job_inputs, bound_desc, groups
