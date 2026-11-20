"""Builders shared by the library core tests (tests/core/library): the shipped asset set, operators called directly,
small coolers written in tmp_path. Synthetic data only."""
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
