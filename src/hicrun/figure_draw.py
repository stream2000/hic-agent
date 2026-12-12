"""Draw one library figure from a spec: the part of hicrun.figures that needs matplotlib. The standalone draw path imports no hicrun modules,
so it runs where matplotlib is: in hicrun's own Python when that has it, else in the analysis image, as a recipe runs
(`<image python> figure_draw.py <spec.json>`, the asset set's figures/, rules/ and recipes/, the jobs' tables and the
registered files it reads bound read-only, the figure's folder read-write).

The spec (JSON): name, script (figures/<name>.py), params (typed), jobs [Job fields], tracks ({measure: {file, column,
label, jobs}}, or null for a figure without `tracks:`), features ({sample: {role: path}}, or null), design ({sample:
{registry field: value}}, or null), path (the output file) and
result (where `{"left_out": n}` is written when it runs in the image)."""
import csv
import importlib.util
import json
import sys
import tempfile
import threading
from pathlib import Path

FIELDS = ('label', 'out', 'params', 'condition', 'call', 'measure', 'inputs', 'reading', 'dataset', 'query', 'depth')


class Job:
    """A job whose tables a figure reads: its label, the folder holding them, the parameters it ran with, its inputs;
    `conditions` is {map label: condition} of a group job's maps (the registry's conditions); `reading` the label of
    the measure call that made it (a query's step: own, pooled, baseline, ...; None for a call without a label);
    `dataset` the registered dataset it read; `query` the parameters of the query that ran it as a step (its
    reference condition: the figure puts it first), {} for a measure called on its own."""

    def __init__(self, label, out, params=None, condition=None, call=None, measure=None, inputs=None, reading=None,
                 dataset=None, query=None, depth=''):
        self.label, self.out, self.params, self.condition, self.call, self.measure = label, Path(out), params or {}, condition, call, measure
        self.reading, self.dataset, self.query = reading, dataset, query or {}
        self.depth = depth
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


# Matplotlib and the module search path are process-wide.
_LOCK = threading.RLock()


def load(script, name):
    with _LOCK:
        return _load(script, name)


def _load(script, name):
    """Load the figure with its asset helpers, isolating imports across asset sets."""
    script = Path(script).resolve()
    folders = (script.parent, script.parents[1] / 'recipes', script.parents[1] / 'rules')
    extra = [str(p) for p in folders if p.is_dir()]
    before = set(sys.modules)
    sys.path[:0] = extra
    try:
        spec = importlib.util.spec_from_file_location('hicrun_figure_' + name, script)
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
    finally:
        for place in extra:
            sys.path.remove(place)
        for helper in set(sys.modules) - before:
            path = getattr(sys.modules.get(helper), '__file__', None)
            if path and Path(path).parent in folders:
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
    """Render one figure, keeping prior session hard links intact on replacement."""
    with _LOCK:
        return _draw(spec)


def _draw(spec):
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
    before = set(plt.get_fignums())
    try:
        fig, left_out = module.draw([Job(**j) for j in spec['jobs']], spec['params'], plt, read, **extra)
        path = Path(spec['path'])
        path.parent.mkdir(parents=True, exist_ok=True)
        if spec.get('depth'):
            fig.text(0.5, 0, spec['depth'], transform=fig.transFigure, ha='center', va='top', fontsize=8)
        with tempfile.TemporaryDirectory(prefix='.draw-', dir=path.parent) as folder:
            ready = Path(folder) / path.name
            fig.savefig(ready, dpi=130, bbox_inches='tight')
            ready.replace(path)
        return left_out
    finally:
        for number in set(plt.get_fignums()) - before:
            plt.close(number)


def render(spec):
    """Draw in this Python when its matplotlib loads, else in the analysis image; a drawing that fails here (an older
    matplotlib than the figure's, a broken install: 12-11 replays, `width_ratios` on matplotlib 3.5) is drawn in the
    image instead, and only when that fails too is the first error raised."""
    if not available():
        return _draw_in_image(spec)
    try:
        return draw(spec)
    except Exception as here:
        try:
            return _draw_in_image(spec)
        except Exception:
            raise here from None


def _draw_in_image(spec):
    """Draw a figure in the analysis image (as its recipes run) when hicrun's own Python has no matplotlib: the
    install's Python holds PyYAML only. Returns what it left out."""
    import shutil
    import subprocess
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
        helpers = [script.parents[1] / name for name in ('recipes', 'rules')]
        read = sorted({str(Path(__file__).parent), str(script.parent), *(str(p) for p in helpers if p.is_dir()),
                       *(t for t in tables if Path(t).is_dir()), *(f for f in files if Path(f).is_file())})
        argv = engine.run_argv(image, [record['python'], Path(__file__), scratch / 'spec.json'],
                               read=read, write=[path.parent], env={'MPLCONFIGDIR': scratch / 'mpl',
                                                                    'PYTHONDONTWRITEBYTECODE': 1}, workdir=scratch)
        done = subprocess.run(argv, capture_output=True, text=True)
        if done.returncode or not (scratch / 'result.json').is_file():
            tail = (done.stderr or done.stdout or '').strip().splitlines()[-1:] or ['no output']
            raise RuntimeError(f'drawing in {name} failed (exit {done.returncode}): {tail[0]}')
        return json.loads((scratch / 'result.json').read_text())['left_out']
    finally:
        shutil.rmtree(scratch, ignore_errors=True)


if __name__ == '__main__':
    given = json.loads(Path(sys.argv[1]).read_text())
    Path(given['result']).write_text(json.dumps({'left_out': draw(given)}))
