"""Figures: the library's pictures of a call or a session, drawn from the tables its jobs wrote.

  hic figure list                       the figures the asset set offers, with the measures each draws from
  hic figure render NAME CALL...        draw one figure from calls (run log numbers, call ids, result folders) or job
                                        folders, into --out (the session's figures/ in a session)

A figure is an asset: <assets>/figures/NAME.yaml says which measure's tables it reads (`measure`: one name, or a list
when any of them gives the tables, with `reads` then per measure), what to look for in it and its parameters (each with
a level and a source, like a measure's), and <assets>/figures/NAME.py draws it: draw(jobs, params, plt, read). A figure
that draws other measures' tables beside its own (`tracks:` {measure: {file, column, label}}, the tracks of a region
under its map) gets jobs from the same dataset and the same call (track_scope: call) or session (track_scope:
session). track_match lists the parameters that must agree where both jobs have them. The drawing receives
draw(..., tracks={measure: {file, column, label, jobs}}). `across: [param, ...]` names the parameters whose values may
differ among the jobs of one figure, each value a panel of it (region_tracks: one column a region). `registered:
[role prefix, ...]` hands it the registered feature files of the maps' samples (features={sample: {role: path}}: the
loop calls hic register found beside a map), `registry: [field, ...]` those registry fields (design={sample: {field:
value}}: paired_control). The drawing itself is hicrun.figure_draw, in this Python when it has matplotlib, else in the
analysis image.

When a call ends, the figures its jobs give are drawn into its folder (figures/NAME.png) and its RESULT.md names
them (draw_call); a query draws those of its steps, a comparison those of the measure it compared. In a session, they
are placed in the session's figures/ too (hicrun.session_folder.collect), the one folder its pages, hic_job and its zip
read.
"""
import argparse
import json
import shutil
import sys
from pathlib import Path

import yaml

from hicrun import config, figure_draw
from hicrun.figure_draw import Job, read as _read  # noqa: F401  (the job a figure reads; the reader it is handed)

PARAM_TYPES = {'int': int, 'float': float, 'bool': lambda v: v if isinstance(v, bool) else str(v).lower() in ('1', 'true', 'yes'),
               'str': str, 'dict': lambda v: yaml.safe_load(v) if isinstance(v, str) else v}


def catalog(assets=None):
    root = Path(assets or config.assets()) / 'figures'
    figures = {}
    for path in sorted(root.glob('*.yaml')):
        record = yaml.safe_load(path.read_text())
        record['_script'] = path.with_suffix('.py')
        figures[record['name']] = record
    return figures


def measures_of(figure):
    """The measures whose tables a figure draws (`measure`: a name or a list)."""
    m = figure['measure']
    return [m] if isinstance(m, str) else list(m)


def reads_of(figure, measure):
    """The tables a figure reads of `measure` (`reads`: a list, or {measure: list} for a figure of several measures);
    the first must be there in every job for the figure to be drawn."""
    reads = figure.get('reads') or []
    return list(reads.get(measure) or []) if isinstance(reads, dict) else list(reads)


def track_jobs(figure, jobs_of_measure):
    """{measure: {file, column, label, jobs}} of a figure's `tracks:` (None without tracks)."""
    if not figure.get('tracks'):
        return None
    return {m: {**spec, 'jobs': jobs_of_measure(m)} for m, spec in figure['tracks'].items()}


def layout(assets=None, name='default'):
    path = Path(assets or config.assets()) / 'reports' / f'{name}.yaml'
    return yaml.safe_load(path.read_text()) if path.is_file() else {'figures': {'max': 6, 'order': []}}


def parameters(figure, given=None):
    """The figure's parameters: defaults overlaid with what is given; an unknown name is refused."""
    spec = figure.get('parameters') or {}
    given = given or {}
    unknown = sorted(set(given) - set(spec))
    if unknown:
        raise ValueError(f'figure {figure["name"]} has no parameter {", ".join(unknown)}: it takes {", ".join(spec) or "none"}')
    return {key: (PARAM_TYPES.get(info.get('type'), lambda v: v)(given[key]) if key in given and given[key] is not None
                  else info.get('default')) for key, info in spec.items()}


def jobs_of(history, calls, work):
    """The jobs of a session's calls that left tables behind, by measure: {measure: [Job]} in call order."""
    from hicrun.ui.history import local
    found = {}
    readings = {j: call_label(row.get('folder')) for row in history.ledger if row.get('kind') == 'measure'
                for j in row.get('jobs') or []}
    for call in calls:
        record = call['record']
        ids = list(record.get('jobs') or [record.get('job')])
        ids += [row['id'] for row in history.ledger if row.get('kind') == 'job' and isinstance(row.get('caller'), dict)
                and row['caller'].get('id') == record.get('id')]
        for job_id in dict.fromkeys(i for i in ids if i):
            row = history.by_id.get(job_id)
            if not row:
                continue
            folder = local(work, row.get('folder'), moved=True)
            if folder and (folder / 'out').is_dir():
                found.setdefault(row.get('measure'), []).append(
                    Job(row.get('label') or job_id, folder / 'out', row.get('params'),
                        (row.get('context') or {}).get('condition'), call['number'], row.get('measure'), row.get('inputs'),
                        readings.get(job_id), (row.get('context') or {}).get('dataset'),
                        _query_params(history.by_id, row)))
    return found


def _query_params(by_id, row):
    """The parameters of the query a job ran in (its ledger row's caller), {} for a job of a measure called alone."""
    caller = row.get('caller')
    query = by_id.get(caller.get('id')) if isinstance(caller, dict) else None
    return dict((query or {}).get('params') or {}) if (query or {}).get('kind') == 'query' else {}


def call_label(folder):
    """The label of a measure call from its result folder (<work>/<measure>/<label>-<key>, api._measure), or None."""
    name = Path(str(folder or '')).name
    label, _, key = name.rpartition('-')
    return label or None if len(key) == 10 and all(c in '0123456789abcdef' for c in key) else None


def job_of_folder(folder):
    """A Job from a job folder alone (hic figure render): its label and parameters from job.json, its condition from
    the ledger of the work folder it sits in (<work>/jobs/<measure>/<folder>), as a session's report has them."""
    folder = Path(folder).expanduser().resolve()
    try:
        record = json.loads((folder / 'job.json').read_text())
    except (OSError, ValueError):
        record = {}
    condition = None
    ledger = folder.parents[2] / 'ledger.jsonl' if len(folder.parents) > 2 else None
    if ledger and ledger.is_file():
        for line in ledger.read_text().splitlines():
            try:
                row = json.loads(line)
            except ValueError:
                continue
            if row.get('kind') == 'job' and row.get('folder') and Path(row['folder']).name == folder.name:
                condition = (row.get('context') or {}).get('condition') or condition
    return Job(record.get('label') or folder.name, folder / 'out', record.get('params'), condition,
               measure=record.get('measure'), inputs=record.get('inputs'),
               dataset=(record.get('context') or {}).get('dataset'))


def _groups(jobs, across=(), *, per_call=False):
    """The jobs a figure draws together: the same parameters (else their curves are not on one footing), the same
    reading (a query computes one measure several ways: each is a figure of its own, named by it), and one job a
    label (a second job of the same map or group, from another call, starts another figure), in the order they came.
    The parameters `across` names may differ within a figure (its panels: region_tracks draws one region a column):
    there, one job a label and value of them, and the readings side by side."""
    groups = {}
    for job in jobs:
        params = {k: v for k, v in (job.params or {}).items() if k not in across}
        key = (json.dumps(params, sort_keys=True, default=str), None if across else job.reading,
               job.call if per_call else None)
        sets = groups.setdefault(key, [])
        ident = _ident(job, across)
        free = next((g for g in sets if all(_ident(other, across) != ident for other in g)), None)
        if free is None:
            sets.append([job])
        else:
            free.append(job)
    return [g for sets in groups.values() for g in sets]


def _ident(job, across):
    if not across:
        return job.label
    return job.label, job.reading, tuple(json.dumps((job.params or {}).get(k), default=str) for k in across)


def _figure_groups(figure, jobs):
    # Only figures with explicit panels can keep two calls' tracks apart within one picture.
    across = figure.get('across') or ()
    return _groups(jobs, across, per_call=bool(figure.get('tracks') and not across))


def _tracks_for(figure, group, by_measure):
    """Match each panel's dataset, track scope and shared layer parameters. The figure reads sample
    membership from its tables (a group job can draw several samples)."""
    session = figure.get('track_scope') == 'session'

    def matches(track):
        return any((session or job.call == track.call) and job.dataset == track.dataset
                   and all(job.params[k] == track.params[k] for k in figure.get('track_match', ())
                           if k in job.params and k in track.params) for job in group)

    return track_jobs(figure, lambda m: _unique([j for j in by_measure.get(m, []) if matches(j)], per_call=not session))


def plan(history, calls, work, assets=None, by_measure=None):
    """[(figure, jobs, tracks)] in report order, from the given calls or a finished result's own jobs."""
    figures = catalog(assets)
    order = (layout(assets).get('figures') or {}).get('order') or []
    session = jobs_of(history, calls, work) if history is not None or by_measure is None else {}
    own = session if by_measure is None else by_measure
    out = []
    for name in sorted(figures, key=lambda n: (order.index(n) if n in order else len(order), n)):
        figure = figures[name]
        for measure in measures_of(figure):
            # a job that left no table (a failed or stopped call) draws nothing, and does not hold a place in a group
            # a job reused by a second call is one map once (the second call's ledger row names the same folder)
            done = _unique([job for job in own.get(measure, [])
                            if all((job.out / file).is_file() for file in reads_of(figure, measure)[:1])])
            for group in _figure_groups(figure, done):
                source = own
                if figure.get('track_scope') == 'session' and own is not session:
                    source = {m: [*own.get(m, []), *session.get(m, [])] for m in figure['tracks']}
                out.append((figure, group, _tracks_for(figure, group, source)))
    return out


def _unique(jobs, *, per_call=False):
    """A shared job is drawn once. Keep a track available to every panel whose call used it."""
    seen, out = set(), []
    for job in jobs:
        key = str(job.out.resolve()) if job.out.exists() else str(job.out)
        if per_call:
            key = (job.call, key)
        if key not in seen:
            seen.add(key)
            out.append(job)
    return out


def load(figure):
    """The figure's module (figure_draw.load), for a test that calls its draw() itself."""
    return figure_draw.load(figure['_script'], figure['name'])


def render(figure, jobs, path, given=None, tracks=None):
    """Draw `figure` from `jobs` (and the jobs of its `tracks:` measures) into the PNG `path`; returns what the page
    needs to place it (`jobs`: the folders of the tables it drew, by which a report finds a figure a call drew)."""
    params = parameters(figure, given)
    spec = {'name': figure['name'], 'script': str(figure['_script']), 'params': params, 'path': str(path),
            'jobs': [job.fields() for job in jobs],
            'tracks': {m: {**s, 'jobs': [job.fields() for job in s['jobs']]} for m, s in (tracks or {}).items()}
            if figure.get('tracks') else None,
            'features': registered(figure, jobs) if figure.get('registered') else None,
            'design': design(figure, jobs) if figure.get('registry') else None}
    # A drawing can identify the calls it actually plotted after selecting series and capping panels.
    # The same JSON-compatible result travels through figure_draw in the image.
    result = _draw(spec)
    if isinstance(result, dict):
        left_out, calls = result['left_out'], result['calls']
    else:
        left_out = result
        drawn = [*jobs, *(job for spec in (tracks or {}).values() for job in spec['jobs'])]
        calls = sorted({job.call for job in drawn if job.call is not None})
    readings = {job.reading for job in jobs}
    reading = next(iter(readings)) if len(readings) == 1 else None
    return {'name': figure['name'], 'title': figure['title'] + (f' ({reading})' if reading else ''),
            'file': path.name, 'reading': reading, 'look_for': ' '.join(figure['look_for'].split()),
            'calls': calls, 'samples': [job.label for job in jobs],
            'left_out': left_out, 'parameters': params,
            'job_params': jobs[0].params if jobs else {}, 'jobs': _key(jobs)}


def _draw(spec):
    """Draw in this Python when its matplotlib loads, else in the analysis image; a drawing that fails here (an older
    matplotlib than the figure's, a broken install: 12-11 replays, `width_ratios` on matplotlib 3.5) is drawn in the
    image instead, and only when that fails too is the first error raised."""
    if not figure_draw.available():
        return _draw_in_image(spec)
    try:
        return figure_draw.draw(spec)
    except Exception as here:
        try:
            return _draw_in_image(spec)
        except Exception:
            raise here from None


def _said(error):
    """A figure's error in one line, as the page and the report give it: the exception's last non-empty line (a
    library's ImportError runs to twenty lines of advice)."""
    lines = [line.strip() for line in str(error).splitlines() if line.strip()]
    return f'{type(error).__name__}: {lines[-1] if lines else ""}'[:300]


def _draw_in_image(spec):
    """Draw a figure in the analysis image (as its recipes run) when hicrun's own Python has no matplotlib: the
    install's Python holds PyYAML only. Returns what it left out."""
    import shutil
    import subprocess
    import tempfile
    from hicrun import engine, fetch, run
    name = fetch.substitute(None, run.DEFAULT_IMAGE)[0]
    image, record = run.image_of(name)
    path = Path(spec['path']).resolve()            # bound at the same path inside: absolute
    path.parent.mkdir(parents=True, exist_ok=True)
    scratch = Path(tempfile.mkdtemp(prefix='.figure-', dir=path.parent))
    try:
        spec = {**spec, 'path': str(path), 'result': str(scratch / 'result.json')}
        (scratch / 'spec.json').write_text(json.dumps(spec, default=str))
        script = Path(spec['script'])
        tables = {j['out'] for j in spec['jobs']} | {j['out'] for t in (spec['tracks'] or {}).values() for j in t['jobs']}
        files = {p for roles in (spec['features'] or {}).values() for p in roles.values()}
        read = sorted({str(Path(figure_draw.__file__).parent), str(script.parent), str(script.parents[1] / 'recipes'),
                       *(t for t in tables if Path(t).is_dir()), *(f for f in files if Path(f).is_file())})
        argv = engine.run_argv(image, [record['python'], Path(figure_draw.__file__), scratch / 'spec.json'],
                               read=read, write=[path.parent], env={'MPLCONFIGDIR': scratch / 'mpl',
                                                                    'PYTHONDONTWRITEBYTECODE': 1}, workdir=scratch)
        done = subprocess.run(argv, capture_output=True, text=True)
        if done.returncode or not (scratch / 'result.json').is_file():
            tail = (done.stderr or done.stdout or '').strip().splitlines()[-1:] or ['no output']
            raise RuntimeError(f'drawing in {name} failed (exit {done.returncode}): {tail[0]}')
        return json.loads((scratch / 'result.json').read_text())['left_out']
    finally:
        shutil.rmtree(scratch, ignore_errors=True)


def _registry_samples(jobs):
    """(dataset, sample) of each registered sample whose map the jobs read (a group job's maps, or its label), from
    the jobs' datasets."""
    from hicrun import data
    loaded = {}
    for job in jobs:
        if not job.dataset:
            continue
        if job.dataset not in loaded:
            try:
                loaded[job.dataset] = data.dataset(job.dataset)
            except Exception:          # a dataset no longer registered: nothing to read from it
                loaded[job.dataset] = None
        ds = loaded[job.dataset]
        wanted = set(job.conditions) | {job.label}
        for sample in ds.samples() if ds else []:
            if sample.name in wanted:
                yield ds, sample


def registered(figure, jobs):
    """{sample: {role: path}} of the registered feature files a figure reads (`registered:` the role prefixes, such as
    hiccups and mustache: the loop calls hic register records beside a CustardPy sample's map) of the samples of the
    jobs' maps, from their datasets' registry entries."""
    prefixes = tuple(figure.get('registered') or ())
    found = {}
    for ds, sample in _registry_samples(jobs):
        roles = {role: record['path'] for role, record in ds.features(sample).items() if role.startswith(prefixes)}
        if roles:
            found[sample.name] = roles
    return found


def design(figure, jobs):
    """{sample: {field: value}} of the registry fields a figure reads (`registry:`, such as paired_control) of the
    samples of the jobs' maps."""
    return {sample.name: {f: sample.record.get(f) for f in figure.get('registry') or () if sample.record.get(f) not in (None, '')}
            for _, sample in _registry_samples(jobs)}


def _key(jobs):
    return sorted(str(job.out) for job in jobs)


def read_entries(folder):
    path = Path(folder) / 'figures.json'
    try:
        return json.loads(path.read_text()) if path.is_file() else []
    except ValueError:
        return []


# ---- when a call ends --------------------------------------------------------------------------------------

def result_jobs(out, number):
    """{measure: [Job]} of a finished call's result object: a measure's jobs, a query's steps' (each named by its step,
    as the report names them), the jobs of the measure a comparison compared; `number` its run log line."""
    from hicrun import ledger
    every = {r.get('id'): r for r in ledger.read() if r.get('id')}
    rows = {i: r for i, r in every.items() if r.get('kind') == 'job'}
    found = {}

    def add(result):
        if result is None:
            return
        if hasattr(result, 'results'):                     # a query: its steps
            for step in result.results.values():
                add(step)
            return
        if not hasattr(result, 'jobs'):                    # a comparison: the measure it compared
            add(getattr(result, 'measured', None))
            return
        reading = call_label(result.folder)
        for job in result.jobs.values():
            if job.error or not job.tables:
                continue
            row = rows.get(job.ledger_id, {})
            found.setdefault(result.name, []).append(
                Job(row.get('label') or job.label, Path(next(iter(job.tables.values()))).parent,
                    row.get('params', result.params),
                    (row.get('context') or {}).get('condition'), number, result.name, row.get('inputs'), reading,
                    (row.get('context') or {}).get('dataset'), _query_params(every, row)))
    add(out)
    return {m: _unique(jobs) for m, jobs in found.items()}


def draw_call(out, number, work=None, assets=None):
    """Draw the figures of a call that just ended into <call folder>/figures/ (NAME.png, NAME-2.png
    for a second of the same figure; figures.json beside them) and return the entries. A figure that cannot be
    drawn is an entry with its error; the call stands. A comparison's figure of the measure it compared, from the same
    jobs, is that measure's file (a hard link), not drawn again."""
    own = result_jobs(out, number)
    if not own:
        return []
    applicable = [f for f in catalog(assets).values() if set(measures_of(f)) & own.keys()]
    if not applicable:
        return []
    history, calls = None, []
    if any(f.get('track_scope') == 'session' for f in applicable):
        from hicrun import runlog
        from hicrun.ui.history import History
        work = Path(work or config.work()).expanduser().resolve()
        history = History(work)
        # The finishing call may not yet have its run log entry.
        sid = runlog.session_id(work)
        session = next((s for s in history.sessions if s['id'] == sid), None)
        if not session:
            session = next((s for s in history.sessions if any(c['number'] == number for c in s['items'])), None)
        if session:
            calls = [c for c in session['items'] if c['number'] != number]
    folder = Path(out.folder) / 'figures'
    measured = getattr(out, 'measured', None)          # a comparison: the figures its measure's call drew
    before = {(e['name'], tuple(e.get('jobs') or ())): Path(measured.folder) / 'figures' / e['file']
              for e in read_entries(Path(measured.folder) / 'figures') if not e.get('error')} \
        if measured is not None and getattr(measured, 'folder', None) and Path(measured.folder) != Path(out.folder) else {}
    entries, counts = [], {}
    for figure, jobs, tracks in plan(history, calls, work, assets, own):
        counts[figure['name']] = counts.get(figure['name'], 0) + 1
        path = folder / (figure['name'] + (f'-{counts[figure["name"]]}' if counts[figure['name']] > 1 else '') + '.png')
        same = before.get((figure['name'], tuple(_key(jobs))))
        try:
            if same and same.is_file():
                import os
                folder.mkdir(parents=True, exist_ok=True)
                path.unlink(missing_ok=True)
                try:
                    os.link(same, path)
                except OSError:
                    shutil.copyfile(same, path)
                entries.append(next(e for e in read_entries(same.parent) if e.get('file') == same.name) | {'file': path.name})
                continue
            entries.append(render(figure, jobs, path, tracks=tracks))
        except Exception as error:     # a figure is an extra; the call stands without it
            entries.append({'name': figure['name'], 'title': figure['title'], 'error': _said(error)})
    if entries:
        folder.mkdir(parents=True, exist_ok=True)
        (folder / 'figures.json').write_text(json.dumps(entries, indent=1))
    return entries


def result_lines(entries):
    """The Figures section a call's RESULT.md ends with: each figure's file in the call's folder and its title."""
    if not entries:
        return []
    lines = ['## Figures']
    for e in entries:
        lines.append(f'- {e["name"]} not drawn: {e["error"]}' if e.get('error')
                     else f'- figures/{e["file"]}: {e["title"]}')
    return lines + ['']


def add_to_call(out, number):
    """Draw the call's figures and add their Figures section to its RESULT.md and to `out.text`."""
    try:
        lines = result_lines(draw_call(out, number))
    except Exception as error:         # never costs the call its result
        lines = ['## Figures', f'- not drawn: {type(error).__name__}: {error}', '']
    if lines:
        out.text = out.text.rstrip('\n') + '\n\n' + '\n'.join(lines)
        Path(out.result_path).write_text(out.text)


# ---- hic figure ------------------------------------------------------------------------------------------------

def _given_jobs(keys, work, figure):
    """({measure: [Job]}, the calls, the jobs given as folders) of what `hic figure render` was given: job
    folders (job.json in them) as they are, and calls (a run log number, a call id or the start of it, a call's folder
    or a file in it) with their jobs as a report finds them (a query's: every step's, of which the figure reads its
    own measures')."""
    from hicrun import calls as records
    from hicrun.ui.history import History
    history, found, chosen, folders = None, {}, [], []
    for key in keys:
        path = Path(key).expanduser()
        if path.is_dir() and (path / 'job.json').is_file():
            job = job_of_folder(path)
            found.setdefault(job.measure, []).append(job)
            folders.append(job)
            continue
        history = history or History(work)
        number = int(key) if str(key).isdigit() else (records.call_of(key, work) or {}).get('number')
        call = next((c for c in history.calls if c['number'] == number), None) if number else None
        if call is None:
            raise SystemExit(f'hic figure: {key!r} is no call or job folder here (hic history lists the calls)')
        chosen.append(call)
    if chosen:
        for measure, jobs in jobs_of(history, chosen, work).items():
            found.setdefault(measure, []).extend(jobs)
        if figure.get('track_scope') == 'session':
            # Explicit track calls take precedence. Only borrow from a session shared by all selected calls.
            numbers = {c['number'] for c in chosen}
            sessions = [s for s in history.sessions if numbers <= {c['number'] for c in s['items']}]
            if len(sessions) == 1:
                for measure, jobs in jobs_of(history, sessions[0]['items'], work).items():
                    if measure in figure['tracks']:
                        found.setdefault(measure, jobs)
    return found, chosen, folders


def _figure_help(figures):
    lines = ['Figures (NAME: draws from; what it shows):']
    for name, figure in figures.items():
        tracks = f', tracks from {", ".join(figure["tracks"])}' if figure.get('tracks') else ''
        across = f'; one panel each {", ".join(figure["across"])}' if figure.get('across') else ''
        params = ', '.join(f'{k}={v.get("default")}' for k, v in (figure.get('parameters') or {}).items())
        lines.append(f'  {name}: {", ".join(measures_of(figure))}{tracks}{across}. {figure["title"]}'
                     + (f' (--param {params})' if params else ''))
    return '\n'.join(lines)


def main(argv=None):
    try:
        figures = catalog()
    except OSError:
        figures = {}
    p = argparse.ArgumentParser(prog='hic figure', description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = p.add_subparsers(dest='command', required=True)
    sub.add_parser('list', help='the figures the asset set offers, with the measures each draws from')
    r = sub.add_parser('render', help='draw one figure from calls or job folders',
                       formatter_class=argparse.RawDescriptionHelpFormatter,
                       description='Draw one of the library\'s figures from the tables of the calls given (their jobs), '
                                   'with matching tracks from those calls or, when the figure allows it, their shared '
                                   'session. Several calls with the same settings are one '
                                   'figure: region_tracks draws each call\'s region as a column (six loci: six '
                                   'contact_map_ratio calls, one region each, then one render).\n\n' + _figure_help(figures))
    r.add_argument('name')
    r.add_argument('calls', nargs='+', metavar='CALL',
                   help='a call (run log number, call id, its folder or RESULT.md) or a job folder (job.json in it)')
    r.add_argument('--out', help='folder to write the PNG into (default: the session\'s figures/ in a session, else .)')
    r.add_argument('--file', help='the PNG\'s name (default NAME-call<N>[-<M>...].png from calls, else NAME.png)')
    r.add_argument('--param', action='append', default=[], metavar='KEY=VALUE')
    args = p.parse_args(argv)
    if args.command == 'list':
        print(_figure_help(figures))
        return 0
    if args.name not in figures:
        raise SystemExit(f'hic figure: no figure {args.name!r}; hic figure list names them')
    figure = figures[args.name]
    given = dict(item.partition('=')[::2] for item in args.param)
    work = Path(config.work()).expanduser().resolve()
    found, chosen, folders = _given_jobs(args.calls, work, figure)
    own = {m: jobs for m, jobs in found.items() if m in measures_of(figure) or m is None}
    # a job folder given of a measure the figure does not read is refused; a call's other jobs (a query's other
    # steps) are left out
    other = [job.label for job in folders if job.measure not in own and job.measure not in (figure.get('tracks') or {})]
    if other or not any(own.values()):
        raise SystemExit(f'hic figure: {args.name} draws {", ".join(measures_of(figure))}'
                         + (f' with tracks of {", ".join(figure["tracks"])}' if figure.get('tracks') else '')
                         + (f'; not these: {", ".join(other)}' if other else '; give one of its calls or job folders'))
    jobs = [job for m in measures_of(figure) + [None] for job in own.get(m, [])]
    jobs = [job for job in jobs if all((job.out / f).is_file() for f in reads_of(figure, job.measure)[:1])] or jobs
    groups = _figure_groups(figure, jobs)
    if len(groups) > 1:
        print(f'hic figure: these jobs differ in settings or repeat a map, so {len(groups)} figures', file=sys.stderr)
    from hicrun import runlog
    sid = runlog.session_id()          # hic ask's, hic serve's or the chat session hic session start opened
    out = Path(args.out) if args.out else (work / 'sessions' / sid / 'figures' if sid and (work / 'sessions' / sid).is_dir()
                                           else Path('.'))
    stem = (Path(args.file).stem if args.file else
            args.name + ('-call' + '-'.join(str(c['number']) for c in chosen) if chosen else ''))
    for k, group in enumerate(groups, 1):
        tracks = _tracks_for(figure, group, found)
        entry = render(figure, group, out / f'{stem}{f"-{k}" if len(groups) > 1 else ""}.png', given, tracks)
        print(out / entry['file'])
    return 0


if __name__ == '__main__':
    sys.exit(main())
