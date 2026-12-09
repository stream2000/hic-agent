"""Figures: the pictures a finished session is shown with, drawn from the tables its jobs wrote.

  hic figure list                       the figures the asset set offers
  hic figure render NAME JOBDIR...      draw one figure from job folders (their out/ holds the tables) into --out

A figure is an asset: <assets>/figures/NAME.yaml says which measure's tables it reads, what to look for in it and its
parameters (each with a level and a source, like a measure's), and <assets>/figures/NAME.py draws it. The report of a
session (hicrun.report) draws every figure whose measure ran in the session, once, after the agent has finished.
The agent never sees a figure and none is written to RESULT.md: figures are made for people, from the same tables the
result was read from, so they do not change what the agent was told. The report layout is <assets>/reports/default.yaml.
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
    """A job whose tables a figure reads: its label, the folder holding them, the parameters it ran with."""

    def __init__(self, label, out, params=None, condition=None, call=None, measure=None):
        self.label, self.out, self.params, self.condition, self.call, self.measure = label, Path(out), params or {}, condition, call, measure


def catalog(assets=None):
    root = Path(assets or config.assets()) / 'figures'
    figures = {}
    for path in sorted(root.glob('*.yaml')):
        record = yaml.safe_load(path.read_text())
        record['_script'] = path.with_suffix('.py')
        figures[record['name']] = record
    return figures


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
                        (row.get('context') or {}).get('condition'), call['number'], row.get('measure')))
    return found


def _groups(jobs):
    """Jobs that ran with different parameters are drawn apart: their curves are not on one footing."""
    groups = {}
    for job in jobs:
        groups.setdefault(json.dumps(job.params, sort_keys=True, default=str), []).append(job)
    return list(groups.values())


def plan(history, calls, work, assets=None):
    """[(figure, jobs)] the session has the tables for, in report order."""
    figures = catalog(assets)
    order = (layout(assets).get('figures') or {}).get('order') or []
    by_measure = jobs_of(history, calls, work)
    out = []
    for name in sorted(figures, key=lambda n: (order.index(n) if n in order else len(order), n)):
        figure = figures[name]
        for jobs in _groups(by_measure.get(figure['measure'], [])):
            if all((job.out / file).is_file() for job in jobs for file in figure.get('reads', [])[:1]):
                out.append((figure, jobs))
    return out


def render(figure, jobs, path, given=None):
    """Draw `figure` from `jobs` into the PNG `path`; returns what the page needs to place it."""
    try:
        import matplotlib
        matplotlib.use('Agg')
        import matplotlib.pyplot as plt
    except ImportError as error:
        raise RuntimeError('figures need matplotlib (the hicagent conda environment has it)') from error
    spec = importlib.util.spec_from_file_location('hicrun_figure_' + figure['name'], figure['_script'])
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    params = parameters(figure, given)
    fig, left_out = module.draw(jobs, params, plt, _read)
    path.parent.mkdir(parents=True, exist_ok=True)
    fig.savefig(path, dpi=130, bbox_inches='tight')
    plt.close(fig)
    return {'name': figure['name'], 'title': figure['title'], 'file': path.name, 'look_for': ' '.join(figure['look_for'].split()),
            'calls': sorted({job.call for job in jobs if job.call is not None}), 'samples': [job.label for job in jobs],
            'left_out': left_out, 'parameters': params,
            'job_params': jobs[0].params if jobs else {}}


def render_session(history, calls, work, folder, assets=None):
    """Draw every figure the session has tables for into `folder`; writes figures.json there and returns the entries.
    A figure that cannot be drawn is recorded with its reason instead of stopping the report."""
    folder = Path(folder)
    entries = []
    limit = (layout(assets).get('figures') or {}).get('max', 6)
    for index, (figure, jobs) in enumerate(plan(history, calls, work, assets)[:limit], 1):
        try:
            entries.append(render(figure, jobs, folder / f'{index:02d}-{figure["name"]}.png'))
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
    r.add_argument('jobs', nargs='+', help='job folders (the tables are in <folder>/out)')
    r.add_argument('--out', default='.', help='folder to write the PNG into')
    r.add_argument('--param', action='append', default=[], metavar='KEY=VALUE')
    args = p.parse_args(argv)
    figures = catalog()
    if args.command == 'list':
        for name, figure in figures.items():
            print(f'{name}\t{figure["measure"]}\t{figure["title"]}')
        return 0
    if args.name not in figures:
        raise SystemExit(f'hic figure: no figure {args.name!r}; hic figure list names them')
    figure = figures[args.name]
    given = dict(item.partition('=')[::2] for item in args.param)
    jobs = [Job(Path(j).name, Path(j) / 'out') for j in args.jobs]
    entry = render(figure, jobs, Path(args.out) / f'{args.name}.png', given)
    print(Path(args.out) / entry['file'])
    return 0


if __name__ == '__main__':
    sys.exit(main())
