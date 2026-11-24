"""Builders shared by the library core tests (tests/core/library): the shipped asset set, operators called directly,
small coolers written in tmp_path. Synthetic data only."""
import functools
import importlib
import shutil
import sys
import types
from pathlib import Path
from types import SimpleNamespace

import cooler
import numpy as np
import pandas as pd

from hicagent.library import load
from hicagent.schema import StepContext, StepInput

from tests.helpers.library_tree import REPO, ROOT, SYNTH_SET, TEST_SETS, library_tree  # noqa: F401  (the library the tests run on)

SYNTH = ROOT / 'tests/fixtures/synth'                  # the synthetic maps (mcool, cool) and their tables
SYNTH1 = SYNTH_SET / 'references/synth1'                # the reference files of the assembly synth1 (fasta, sizes, arms, GC)
SET = library_tree()
_LIB = []


@functools.cache
def closure_set(operators_dir):
    from hicagent.library.closure import ClosureSet
    return ClosureSet(Path(operators_dir))


def code_files(library, spec):
    """The files of the operators directory that the code of an implementation reaches (its closure, with the `sources:` it
    still declares): what a test reads to know what an operator's code does or names."""
    return closure_set(library.root / 'operators').operator(spec['impl'].partition(':')[0], spec.get('sources') or []).files


def reached_helper(operators_dir, impl):
    """(module file, edit) for a helper module that the implementation `impl` reaches: the edit (text -> text) adds a
    statement to the body of the first function of that module that the closure of `impl` takes, so it moves the code of
    `impl` (a comment or an unused definition would not)."""
    import ast

    from hicagent.library.closure import ClosureSet
    parts = ClosureSet(Path(operators_dir)).operator(impl).parts
    for module in sorted({file for file, _, _ in parts} - {impl}):
        if not module.endswith('.py') or not (Path(operators_dir) / module).is_file():
            continue
        reached = {unit for file, unit, _ in parts if file == module}
        if any(isinstance(n, ast.FunctionDef) and n.name in reached
               for n in ast.parse((Path(operators_dir) / module).read_text()).body):
            break
    else:
        raise AssertionError(f'{impl} reaches no function of another module')

    def edit(text):
        node = next(n for n in ast.parse(text).body if isinstance(n, ast.FunctionDef) and n.name in reached)
        lines = text.split('\n')
        lines.insert(node.end_lineno, ' ' * (node.col_offset + 4) + '_edited = 1')
        return '\n'.join(lines)
    return module, edit


def rule_module(rule):
    """The module (a file of the set's rules/) that defines the named rule, as the engine loaded it."""
    return sys.modules[shipped().rules[rule]['fn'].__module__]


def shipped():
    """The shipped library (core + lab + the test set), loaded once per process."""
    if not _LIB:
        _LIB.append(load(SET))
    return _LIB[0]


def operator_module(name):
    """<library>/operators/<name>.py as a module, for the functions an operator exposes besides run()."""
    package = 'library_core_operators'
    if package not in sys.modules:
        parent = types.ModuleType(package)
        parent.__path__ = [str(SET / 'operators')]
        sys.modules[package] = parent
    return importlib.import_module(package + '.' + name)


def defaults(lib, operator, **changes):
    """The declared defaults of an operator's parameters, with changes."""
    return {**{k: v['default'] for k, v in lib.operators[operator].spec['params'].items() if 'default' in v}, **changes}


def context(root, name, nproc=1, references=None):
    ctx = StepContext(Path(root) / name, Path(root), nproc, references or {}, 'test')
    ctx.staging.mkdir(parents=True, exist_ok=True)
    return ctx


def table_input(path, kind='metric_table', name=None, **facts):
    return StepInput(name or Path(path).stem, kind, Path(path), None, facts)


def write_cooler(path, chroms, counts, resolution=100000, internal=True, ignore_diags=2):
    """A cooler of `chroms` ({name: n bins}) at `resolution`, balanced with weight 1; counts(i, j) gives the count of
    each upper-triangle pixel (global bin ids i <= j) or 0. internal: under /resolutions/<res> as an mcool is read."""
    names = list(chroms)
    bins = pd.concat([pd.DataFrame({'chrom': c, 'start': np.arange(n) * resolution, 'end': (np.arange(n) + 1) * resolution})
                      for c, n in chroms.items()], ignore_index=True).assign(weight=1.0)
    bins['chrom'] = pd.Categorical(bins.chrom, categories=names)
    i, j = np.triu_indices(len(bins))
    values = np.asarray(counts(i, j, bins), dtype=float)
    keep = values > 0
    pixels = pd.DataFrame({'bin1_id': i[keep], 'bin2_id': j[keep], 'count': np.rint(values[keep]).astype(int)})
    uri = f'{path}::/resolutions/{resolution}' if internal else str(path)
    cooler.create_cooler(uri, bins, pixels, ordered=True, columns=['count'], dtypes={'count': int})
    with cooler.Cooler(uri).open('r+') as handle:
        handle['bins/weight'].attrs['ignore_diags'] = ignore_diags
    return Path(path)


def matrix_input(path, sample='S1', condition='Control', resolution=100000, internal=True, chroms=None):
    return StepInput(f'matrix-{sample}', 'matrix', Path(path), f'/resolutions/{resolution}' if internal else None, {
        'sample': sample, 'condition': condition, 'replicate': 1,
        'reference': {'assembly': 'synth1', 'chroms': chroms or [], 'lengths': 'exact'},
        'binning': {'bin_size': resolution}, 'weights': {'weight': {'ignore_diags': 2}}})


def copy_repository(target):
    """A private, editable copy of the asset repository (sets/core, sets/lab) at target."""
    shutil.copytree(REPO, target, ignore=shutil.ignore_patterns('deferred', '__pycache__', '.git'))
    return Path(target)


def copy_synth_set(target):
    """A private, editable copy of the test set synth (the synthetic assembly synth1) at target."""
    shutil.copytree(SYNTH_SET, target, ignore=shutil.ignore_patterns('__pycache__'))
    return Path(target)
