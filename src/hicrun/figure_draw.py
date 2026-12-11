"""Draw one library figure from a spec: the part of hicrun.figures that needs matplotlib. It imports nothing of hicrun,
so it runs where matplotlib is: in hicrun's own Python when that has it, else in the analysis image, as a recipe runs
(`<image python> figure_draw.py <spec.json>`, the asset set's figures/ and recipes/, the jobs' tables and the
registered files it reads bound read-only, the figure's folder read-write).

The spec (JSON): name, script (figures/<name>.py), params (typed), jobs [Job fields], tracks ({measure: {file, column,
label, jobs}}, or null for a figure without `tracks:`), features ({sample: {role: path}}, or null), design ({sample:
{registry field: value}}, or null), path (the PNG) and
result (where `{"left_out": n}` is written when it runs in the image)."""
import csv
import importlib.util
import json
import sys
from pathlib import Path

FIELDS = ('label', 'out', 'params', 'condition', 'call', 'measure', 'inputs', 'reading', 'dataset', 'query')


class Job:
    """A job whose tables a figure reads: its label, the folder holding them, the parameters it ran with, its inputs;
    `conditions` is {map label: condition} of a group job's maps (the registry's conditions); `reading` the label of
    the measure call that made it (a query's step: own, pooled, baseline, ...; None for a call without a label);
    `dataset` the registered dataset it read; `query` the parameters of the query that ran it as a step (its
    reference condition: the figure puts it first), {} for a measure called on its own."""

    def __init__(self, label, out, params=None, condition=None, call=None, measure=None, inputs=None, reading=None,
                 dataset=None, query=None):
        self.label, self.out, self.params, self.condition, self.call, self.measure = label, Path(out), params or {}, condition, call, measure
        self.reading, self.dataset, self.query = reading, dataset, query or {}
        self.inputs = inputs or {}
        maps = self.inputs.get('maps') if isinstance(self.inputs, dict) else None
        self.conditions = {m['label']: m.get('group') or m['label'] for m in maps if isinstance(m, dict) and m.get('label')} \
            if isinstance(maps, list) else {}

    def fields(self):
        return {k: str(self.out) if k == 'out' else getattr(self, k) for k in FIELDS}


def read(job, name, raw=False):
    """A table of a job's out/ folder: its rows as dicts (raw: the rows as lists, header first)."""
    path = job.out / name
    with path.open(newline='', encoding='utf-8') as handle:
        rows = list(csv.reader(handle, delimiter='\t'))
    if raw:
        return rows
    return [dict(zip(rows[0], row)) for row in rows[1:]] if rows else []


def load(script, name):
    """The figure's module, loaded with its folder and the asset set's recipes/ on the path, for the helpers it imports
    (figures/_figure.py, recipes/_mapplot.py); they are forgotten after, so another asset set's load reads its own."""
    script = Path(script)
    extra = [str(script.parent), str(script.parents[1] / 'recipes')]
    sys.path[:0] = extra
    try:
        spec = importlib.util.spec_from_file_location('hicrun_figure_' + name, script)
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
    finally:
        for place in extra:
            sys.path.remove(place)
        for helper in ('_figure', '_mapplot'):
            sys.modules.pop(helper, None)
    return module


def available():
    """Whether this Python draws figures: matplotlib is there and loads (12-11: in a sandbox whose system numpy could
    not load libblas, matplotlib was found but failed on import, and every figure failed instead of being drawn in the
    image). Asked once a process."""
    global _AVAILABLE
    if _AVAILABLE is None:
        try:
            if importlib.util.find_spec('matplotlib') is None:
                _AVAILABLE = False
            else:
                import matplotlib
                import numpy  # noqa: F401  (matplotlib's numpy: its C extensions must load)
                matplotlib.use('Agg')
                _AVAILABLE = True
        except Exception:
            _AVAILABLE = False
    return _AVAILABLE


_AVAILABLE = None


def draw(spec):
    """Draw the spec's figure into its PNG; returns how many of its objects it left out."""
    import matplotlib
    matplotlib.use('Agg')
    import matplotlib.pyplot as plt
    module = load(spec['script'], spec['name'])
    extra = {}
    if spec.get('tracks') is not None:
        extra['tracks'] = {m: {**s, 'jobs': [Job(**j) for j in s['jobs']]} for m, s in spec['tracks'].items()}
    if spec.get('features') is not None:
        extra['features'] = spec['features']
    if spec.get('design') is not None:
        extra['design'] = spec['design']
    fig, left_out = module.draw([Job(**j) for j in spec['jobs']], spec['params'], plt, read, **extra)
    path = Path(spec['path'])
    path.parent.mkdir(parents=True, exist_ok=True)
    fig.savefig(path, dpi=130, bbox_inches='tight')
    plt.close(fig)
    return left_out


if __name__ == '__main__':
    given = json.loads(Path(sys.argv[1]).read_text())
    Path(given['result']).write_text(json.dumps({'left_out': draw(given)}))
