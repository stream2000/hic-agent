"""Figures: the pictures a finished session is shown with, drawn from the tables its jobs wrote.

  hic figure list                       the figures the asset set offers
  hic figure render NAME JOBDIR...      draw one figure from job folders (their out/ holds the tables) into --out

A figure is an asset: <assets>/figures/NAME.yaml says which measure's tables it reads (`measure`: one name, or a list
when any of them gives the tables, with `reads` then per measure), what to look for in it and its parameters (each with
a level and a source, like a measure's), and <assets>/figures/NAME.py draws it: draw(jobs, params, plt, read). A figure
that draws other measures' tables beside its own (`tracks:` {measure: {file, column, label}}, the tracks of a region
under its map) is handed them with those measures' jobs from the same session:
draw(..., tracks={measure: {file, column, label, jobs}}). The report of a session (hicrun.report) draws every figure
whose measure ran in the session, once, after the agent has finished. The agent never sees a figure and none is written
to RESULT.md: figures are made for people, from the same tables the result was read from, so they do not change what
the agent was told. The report layout is <assets>/reports/default.yaml.
"""
import argparse
import csv
import importlib.util
import json
import sys
from pathlib import Path

import yaml

from hicrun import config

PARAM_TYPES = {'int': int, 'float': float, 'bool': lambda v: v if isinstance(v, bool) else str(v).lower() in ('1', 'true', 'yes'),
               'str': str}


class Job:
    """A job whose tables a figure reads: its label, the folder holding them, the parameters it ran with, its inputs;
    `conditions` is {map label: condition} of a group job's maps (the registry's conditions); `reading` the label of
    the measure call that made it (a query's step: own, pooled, baseline, ...; None for a call without a label)."""

    def __init__(self, label, out, params=None, condition=None, call=None, measure=None, inputs=None, reading=None):
        self.label, self.out, self.params, self.condition, self.call, self.measure = label, Path(out), params or {}, condition, call, measure
        self.reading = reading
        self.inputs = inputs or {}
        maps = self.inputs.get('maps') if isinstance(self.inputs, dict) else None
        self.conditions = {m['label']: m.get('group') or m['label'] for m in maps if isinstance(m, dict) and m.get('label')} \
            if isinstance(maps, list) else {}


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


def _read(job, name, raw=False):
    path = job.out / name
    with path.open(newline='', encoding='utf-8') as handle:
        rows = list(csv.reader(handle, delimiter='\t'))
    if raw:
        return rows
    return [dict(zip(rows[0], row)) for row in rows[1:]] if rows else []


def jobs_of(history, calls, work):
    """The jobs of a session's calls that left tables behind, by measure: {measure: [Job]} in call order."""
    from hicrun.ui.history import local
    found, seen = {}, set()
    readings = {j: call_label(row.get('folder')) for row in history.ledger if row.get('kind') == 'measure'
                for j in row.get('jobs') or []}
    for call in calls:
        record = call['record']
        ids = list(record.get('jobs') or [record.get('job')])
        ids += [row['id'] for row in history.ledger if row.get('kind') == 'job' and isinstance(row.get('caller'), dict)
                and row['caller'].get('id') == record.get('id')]
        for job_id in dict.fromkeys(i for i in ids if i):
            row = history.by_id.get(job_id)
            if not row or job_id in seen:
                continue
            seen.add(job_id)
            folder = local(work, row.get('folder'), moved=True)
            if folder and (folder / 'out').is_dir():
                found.setdefault(row.get('measure'), []).append(
                    Job(row.get('label') or job_id, folder / 'out', row.get('params'),
                        (row.get('context') or {}).get('condition'), call['number'], row.get('measure'), row.get('inputs'),
                        readings.get(job_id)))
    return found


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
               measure=record.get('measure'), inputs=record.get('inputs'))


def _groups(jobs):
    """The jobs a figure draws together: the same parameters (else their curves are not on one footing), the same
    reading (a query computes one measure several ways: each is a figure of its own, named by it), and one job a
    label (a second job of the same map or group, from another call, starts another figure), in the order they came."""
    groups = {}
    for job in jobs:
        sets = groups.setdefault((json.dumps(job.params, sort_keys=True, default=str), job.reading), [])
        free = next((g for g in sets if all(other.label != job.label for other in g)), None)
        if free is None:
            sets.append([job])
        else:
            free.append(job)
    return [g for sets in groups.values() for g in sets]


def plan(history, calls, work, assets=None):
    """[(figure, jobs, tracks)] the session has the tables for, in report order; tracks: the figure's `tracks:`
    with the jobs of each measure in the same session (None for a figure without tracks)."""
    figures = catalog(assets)
    order = (layout(assets).get('figures') or {}).get('order') or []
    by_measure = jobs_of(history, calls, work)
    out = []
    for name in sorted(figures, key=lambda n: (order.index(n) if n in order else len(order), n)):
        figure = figures[name]
        tracks = track_jobs(figure, lambda m: by_measure.get(m, []))
        for measure in measures_of(figure):
            # a job that left no table (a failed or stopped call) draws nothing, and does not hold a place in a group
            done = [job for job in by_measure.get(measure, [])
                    if all((job.out / file).is_file() for file in reads_of(figure, measure)[:1])]
            out += [(figure, jobs, tracks) for jobs in _groups(done)]
    return out


def load(figure):
    """The figure's module, loaded with its folder and the asset set's recipes/ on the path, for the helpers it imports
    (figures/_figure.py, recipes/_mapplot.py); they are forgotten after, so another asset set's load reads its own."""
    script = Path(figure['_script'])
    extra = [str(script.parent), str(script.parents[1] / 'recipes')]
    sys.path[:0] = extra
    try:
        spec = importlib.util.spec_from_file_location('hicrun_figure_' + figure['name'], script)
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
    finally:
        for place in extra:
            sys.path.remove(place)
        for name in ('_figure', '_mapplot'):
            sys.modules.pop(name, None)
    return module


def render(figure, jobs, path, given=None, tracks=None):
    """Draw `figure` from `jobs` (and the jobs of its `tracks:` measures) into the PNG `path`; returns what the page
    needs to place it."""
    try:
        import matplotlib
        matplotlib.use('Agg')
        import matplotlib.pyplot as plt
    except ImportError as error:
        raise RuntimeError('figures need matplotlib (the hicagent conda environment has it)') from error
    module = load(figure)
    params = parameters(figure, given)
    fig, left_out = module.draw(jobs, params, plt, _read, **({'tracks': tracks or {}} if figure.get('tracks') else {}))
    path.parent.mkdir(parents=True, exist_ok=True)
    fig.savefig(path, dpi=130, bbox_inches='tight')
    plt.close(fig)
    drawn = [*jobs, *(job for spec in (tracks or {}).values() for job in spec['jobs'])]
    reading = jobs[0].reading if jobs else None
    return {'name': figure['name'], 'title': figure['title'] + (f' ({reading} reading)' if reading else ''),
            'file': path.name, 'reading': reading, 'look_for': ' '.join(figure['look_for'].split()),
            'calls': sorted({job.call for job in drawn if job.call is not None}), 'samples': [job.label for job in jobs],
            'left_out': left_out, 'parameters': params,
            'job_params': jobs[0].params if jobs else {}}


def render_session(history, calls, work, folder, assets=None):
    """Draw the figures the session has tables for into `folder`, at most the layout's max: one of each figure before a
    second of any (a session of five region maps and one loop call shows a region map and the loops before the other
    four maps), in report order; writes figures.json there and returns the entries. A figure that cannot be drawn is
    recorded with its reason instead of stopping the report."""
    folder = Path(folder)
    entries = []
    limit = (layout(assets).get('figures') or {}).get('max', 6)
    planned, seen = plan(history, calls, work, assets), {}
    rank = []
    for figure, _, _ in planned:
        seen[figure['name']] = seen.get(figure['name'], -1) + 1
        rank.append(seen[figure['name']])
    kept = sorted(sorted(range(len(planned)), key=lambda k: (rank[k], k))[:limit])
    for index, (figure, jobs, tracks) in enumerate((planned[k] for k in kept), 1):
        try:
            entries.append(render(figure, jobs, folder / f'{index:02d}-{figure["name"]}.png', tracks=tracks))
        except Exception as error:     # a figure is an extra; the report is made without it
            entries.append({'name': figure['name'], 'title': figure['title'], 'error': f'{type(error).__name__}: {error}'})
    if entries:
        folder.mkdir(parents=True, exist_ok=True)
        (folder / 'figures.json').write_text(json.dumps(entries, indent=1))
    return entries


def read_entries(folder):
    path = Path(folder) / 'figures.json'
    try:
        return json.loads(path.read_text()) if path.is_file() else []
    except ValueError:
        return []


def main(argv=None):
    p = argparse.ArgumentParser(prog='hic figure', description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = p.add_subparsers(dest='command', required=True)
    sub.add_parser('list', help='the figures the asset set offers')
    r = sub.add_parser('render', help='draw one figure from job folders')
    r.add_argument('name')
    r.add_argument('jobs', nargs='+', help='job folders (the tables are in <folder>/out); for a figure with tracks, '
                                           'the job folders of its track measures too')
    r.add_argument('--out', default='.', help='folder to write the PNG into')
    r.add_argument('--param', action='append', default=[], metavar='KEY=VALUE')
    args = p.parse_args(argv)
    figures = catalog()
    if args.command == 'list':
        for name, figure in figures.items():
            print(f'{name}\t{",".join(measures_of(figure))}\t{figure["title"]}')
        return 0
    if args.name not in figures:
        raise SystemExit(f'hic figure: no figure {args.name!r}; hic figure list names them')
    figure = figures[args.name]
    given = dict(item.partition('=')[::2] for item in args.param)
    jobs = [job_of_folder(Path(j)) for j in args.jobs]
    own = [job for job in jobs if job.measure in measures_of(figure) or job.measure is None]
    tracks = track_jobs(figure, lambda m: [job for job in jobs if job.measure == m])
    other = [job.label for job in jobs if job not in own and job.measure not in (figure.get('tracks') or {})]
    if other or not own:
        raise SystemExit(f'hic figure: {args.name} draws {", ".join(measures_of(figure))}'
                         + (f' with tracks of {", ".join(figure["tracks"])}' if figure.get('tracks') else '')
                         + (f'; not these job folders: {", ".join(other)}' if other else '; give one of its job folders'))
    entry = render(figure, own, Path(args.out) / f'{args.name}.png', given, tracks)
    print(Path(args.out) / entry['file'])
    return 0


if __name__ == '__main__':
    sys.exit(main())
