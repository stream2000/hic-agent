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
import json
import shutil
from pathlib import Path

import yaml

from hicrun import config, figure_draw
from hicrun.artifacts import atomic_text
from hicrun.run import clause_matches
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


def parameters(figure, given=None, job=None):
    """The figure's parameters: defaults overlaid with what is given; an unknown name is refused."""
    spec = figure.get('parameters') or {}
    given = given or {}
    unknown = sorted(set(given) - set(spec))
    if unknown:
        raise ValueError(f'figure {figure["name"]} has no parameter {", ".join(unknown)}: it takes {", ".join(spec) or "none"}')
    params = {}
    for key, info in spec.items():
        value = info.get('default')
        if job and info.get('from_job'):
            value = job.params.get(info['from_job'], value)
        if given.get(key) is not None:
            value = PARAM_TYPES.get(info.get('type'), lambda v: v)(given[key])
        if info.get('choices') and value not in info['choices']:
            raise ValueError(f'{figure["name"]}: {key}={value!r} must be one of {info["choices"]}')
        params[key] = value
    return params


def _job(row, by_id, number, reading, out, *, depth='', reference=None, source=None):
    """Build the same input for automatic figures and subsequent redraws."""
    context = row.get('context') or {}
    params = row.get('params', source.params if source else {}) or {}
    query = _query_params(by_id, row)
    if reference:
        query['reference'] = reference
    return Job(row.get('label') or (source.label if source else row['id']), out,
               {**params, **context.get('render', {})}, context.get('condition'), number,
               source.measure if source else row.get('measure'), row.get('inputs'), reading,
               context.get('dataset'), query, depth)


def jobs_of(history, calls, work):
    """Replay the selected sources. Older calls have only job and query ledger links."""
    from hicrun.ui.history import local
    found = {}
    folders = {j: row.get('folder') for row in history.ledger if row.get('kind') == 'measure'
               for j in row.get('jobs') or []}
    for call in calls:
        record = call['record']
        sources = (call.get('detail') or {}).get('sources')
        if sources is None:
            ids = list(record.get('jobs') or [record.get('job')])
            ids += [row['id'] for row in history.ledger if row.get('kind') == 'job' and isinstance(row.get('caller'), dict)
                    and row['caller'].get('id') == record.get('id')]
            sources = [{'job': j, 'folder': folders.get(j)} for j in dict.fromkeys(ids) if j]
        for source in sources:
            row = history.by_id.get(source['job'])
            if not row:
                continue
            folder = local(work, row.get('folder'), moved=True)
            if folder and (folder / 'out').is_dir():
                job = _job(row, history.by_id, call['number'], call_label(source.get('folder')), folder / 'out',
                           depth=source.get('depth', ''), reference=(record.get('design') or {}).get('reference'))
                found.setdefault(job.measure, []).append(job)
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
    context = record.get('context') or {}
    ledger = folder.parents[2] / 'ledger.jsonl' if len(folder.parents) > 2 else None
    if ledger and ledger.is_file():
        for line in ledger.read_text().splitlines():
            try:
                row = json.loads(line)
            except ValueError:
                continue
            if (row.get('kind') == 'job' and row.get('measure') == record.get('measure')
                    and row.get('folder') and Path(row['folder']).name == folder.name):
                context = row.get('context') or context
    params = {**(record.get('params') or {}), **context.get('render', {})}
    return Job(record.get('label') or folder.name, folder / 'out', params, context.get('condition'),
               measure=record.get('measure'), inputs=record.get('inputs'), dataset=context.get('dataset'))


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
               job.call if per_call else None, job.depth, job.dataset)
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
    if figure.get('per_job'):
        return [[job] for job in jobs]
    # Only figures with explicit panels can keep two calls' tracks apart within one picture.
    across = figure.get('across') or ()
    return _groups(jobs, across, per_call=bool(figure.get('tracks') and not across))


def _tracks_for(figure, group, by_measure):
    """Match each panel's dataset, track scope and shared layer parameters. The figure reads sample
    membership from its tables (a group job can draw several samples)."""
    session = figure.get('track_scope') == 'session'

    def matches(track):
        return any((session or job.call == track.call) and job.dataset == track.dataset
                   and (not track.depth or job.depth == track.depth)
                   and all(job.params[k] == track.params[k] for k in figure.get('track_match', ())
                           if k in job.params and k in track.params) for job in group)

    return track_jobs(figure, lambda m: _unique([j for j in by_measure.get(m, []) if matches(j)], per_call=not session))


def plan(history, calls, work, assets=None, by_measure=None, figures=None):
    """[(figure, jobs, tracks)] in report order, from the given calls or a finished result's own jobs."""
    if figures is None:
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
                            if clause_matches(figure.get('when', {}), job.params)
                            and not clause_matches(figure.get('unless', []), job.params)
                            and all((job.out / file).is_file() for file in reads_of(figure, measure)[:1])])
            for group in _figure_groups(figure, done):
                source = own
                if figure.get('track_scope') == 'session' and own is not session:
                    source = {m: [*own.get(m, []), *session.get(m, [])] for m in figure['tracks']}
                out.append((figure, group, _tracks_for(figure, group, source)))
    return out


def _unique(jobs, *, per_call=False):
    """Deduplicate reused computations only within the same reading and presentation."""
    seen, out = set(), []
    for job in jobs:
        key = (job.out.resolve(), job.dataset, job.reading, job.depth, job.query.get('reference'),
               json.dumps(job.params, sort_keys=True, default=str))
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
    """Draw `figure` from `jobs` (and the jobs of its `tracks:` measures) into `path`; returns what the page
    needs to place it (`jobs`: the folders of the tables it drew, by which a report finds a figure a call drew)."""
    params = parameters(figure, given, jobs[0] if jobs else None)
    depth = jobs[0].depth if jobs else ''
    spec = {'name': figure['name'], 'script': str(figure['_script']), 'params': params, 'path': str(path),
            'depth': depth,
            'jobs': [job.fields() for job in jobs],
            'tracks': {m: {**s, 'jobs': [job.fields() for job in s['jobs']]} for m, s in (tracks or {}).items()}
            if figure.get('tracks') else None,
            'features': registered(figure, jobs) if figure.get('registered') else None,
            'design': design(figure, jobs) if figure.get('registry') else None}
    # A drawing can identify the calls it actually plotted after selecting series and capping panels.
    # The same JSON-compatible result travels through figure_draw in the image.
    result = figure_draw.render(spec)
    if isinstance(result, dict):
        left_out, calls = result['left_out'], result['calls']
    else:
        left_out = result
        drawn = [*jobs, *(job for spec in (tracks or {}).values() for job in spec['jobs'])]
        calls = sorted({job.call for job in drawn if job.call is not None})
    readings = {job.reading for job in jobs}
    reading = next(iter(readings)) if len(readings) == 1 else None
    label = ', '.join(filter(None, [reading, depth]))
    tables = {str(j.out): [f for f in reads_of(figure, j.measure) if (j.out / f).is_file()] for j in jobs}
    for track in (tracks or {}).values():
        for job in track['jobs']:
            file = track.get('file')
            if file and (job.out / file).is_file():
                tables.setdefault(str(job.out), []).append(file)
    return {'name': figure['name'], 'title': figure['title'] + (f' ({label})' if label else ''),
            **({'job_file': figure['job_file']} if figure.get('job_file') else {}),
            'depth': depth, 'tables': tables, 'reference': jobs[0].query.get('reference') if jobs else None,
            'file': path.name, 'reading': reading, 'look_for': ' '.join(figure['look_for'].split()),
            'calls': calls, 'samples': [job.label for job in jobs],
            'left_out': left_out, 'parameters': params,
            'job_params': jobs[0].params if jobs else {}, 'jobs': _key(jobs)}


def _said(error):
    """A figure's error in one line, as the page and the report give it: the exception's last non-empty line (a
    library's ImportError runs to twenty lines of advice)."""
    lines = [line.strip() for line in str(error).splitlines() if line.strip()]
    return f'{type(error).__name__}: {lines[-1] if lines else ""}'[:300]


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

def result_jobs(call):
    """Group the finished call's table sources by measure, adding the job's recorded inputs and design."""
    from hicrun import ledger
    every = {r['id']: r for r in ledger.read() if r.get('id')}
    found = {}
    for source in call.sources:
        row = every.get(source.ledger_id, {})
        job = _job(row, every, call.number, call_label(source.folder), source.table_dir, depth=source.depth,
                   reference=call.reference, source=source)
        found.setdefault(source.measure, []).append(job)
    return {m: _unique(jobs) for m, jobs in found.items()}


def draw_call(call, assets=None):
    """Draw the figures of a call that just ended into <call folder>/figures/ (NAME.png, NAME-2.png
    for a second of the same figure; figures.json beside them) and return the entries. A figure that cannot be
    drawn is an entry with its error; the call stands. A comparison's figure of the measure it compared, from the same
    jobs, is that measure's file (a hard link), not drawn again."""
    own = result_jobs(call)
    if not own:
        return []
    applicable = {name: f for name, f in catalog(assets).items() if set(measures_of(f)) & own.keys()}
    if not applicable:
        return []
    work, number = call.work, call.number
    history, calls = None, []
    if any(f.get('track_scope') == 'session' for f in applicable.values()):
        from hicrun.ui.history import History
        history = History(work)
        sid = call.session_id
        session = next((s for s in history.sessions if s['id'] == sid), None)
        if not session:
            session = next((s for s in history.sessions if any(c['number'] == number for c in s['items'])), None)
        if session:
            calls = [c for c in session['items'] if c['number'] != number]
    folder = call.result_path.parent / 'figures'
    measured = call.measured_folder
    before = {(e['name'], tuple(e.get('jobs') or ())): e
              for e in read_entries(measured / 'figures') if not e.get('error')} \
        if measured and measured != call.result_path.parent else {}
    entries, counts = [], {}
    for figure, jobs, tracks in plan(history, calls, work, assets, own, applicable):
        counts[figure['name']] = counts.get(figure['name'], 0) + 1
        path = folder / (figure['name'] + (f'-{counts[figure["name"]]}' if counts[figure['name']] > 1 else '') + '.png')
        same = before.get((figure['name'], tuple(_key(jobs))))
        try:
            # Tracks and registry entries can change independently of a job's tables.
            if (same and not tracks and not figure.get('registry') and not figure.get('registered')
                    and same.get('depth', '') == jobs[0].depth
                    and same.get('parameters', {}) == parameters(figure, job=jobs[0])
                    and all(j.query.get('reference') == same.get('reference') for j in jobs)
                    and (measured / 'figures' / same['file']).is_file()):
                import os
                source = measured / 'figures' / same['file']
                folder.mkdir(parents=True, exist_ok=True)
                path.unlink(missing_ok=True)
                try:
                    os.link(source, path)
                except OSError:
                    shutil.copyfile(source, path)
                entries.append({**same, 'file': path.name})
                continue
            entries.append(render(figure, jobs, path, tracks=tracks))
        except Exception as error:     # a figure is an extra; the call stands without it
            entries.append({'name': figure['name'], 'title': figure['title'], 'error': _said(error)})
    if entries:
        folder.mkdir(parents=True, exist_ok=True)
        atomic_text(folder / 'figures.json', json.dumps(entries, indent=1, default=str))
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


def main(argv=None):
    """Compatibility entry point for callers of hicrun.figures.main."""
    from hicrun.figure_cli import main as cli
    return cli(argv)


if __name__ == '__main__':
    raise SystemExit(main())
