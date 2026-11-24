"""Synthetic inputs for running the shipped library offline: dataset toy, the bundled fixture's four samples
(tests/fixtures/synth: 2 control and 2 treated, chrA and chrB, assembly synth1 in the test-only
set tests/asset-sets/synth)."""
from pathlib import Path

import cooler
import yaml

from hicagent.schema import sha256_file

ROOT = Path(__file__).resolve().parents[2]
SYNTH = ROOT / 'tests/fixtures/synth'


def corner_loops(path):
    """A headerless six-column BEDPE (the registered-loop contract, _custardpy.bedpe_product)."""
    rows = [f'{c}\t{s}\t{s + 50000}\t{c}\t{s + 1000000 - 50000}\t{s + 1000000}'
            for c, n in (('chrA', 20), ('chrB', 16)) for s in range(1000000, (n - 2) * 1000000, 1000000)]
    path.write_text('\n'.join(rows) + '\n')
    return path


def dots_grid(path):
    """A registry edit with a real 25 kb layer for plan tests that select pooled dots."""
    from tests.helpers.library import write_cooler

    resolution = 25_000
    chromsizes = {'chrA': 20_000_000, 'chrB': 16_000_000}
    write_cooler(path, {chrom: length // resolution for chrom, length in chromsizes.items()},
                 lambda i, j, _: (i == j) * 10, resolution=resolution)
    mcool = dict(path=str(path), sha256=sha256_file(path), size=path.stat().st_size, mtime_ns=path.stat().st_mtime_ns,
                 resolutions={resolution: dict(chromsizes=chromsizes, weight_columns=['weight'])})

    def change(raw):
        raw['defaults']['bin_size'] = resolution
        for sample in raw['samples'].values():
            sample['files']['mcool'] = mcool

    return change


def synthetic_registry(tmp):
    """A registry directory with dataset toy: the synthetic fixture's four samples, loops registered per sample."""
    registry = tmp / 'registry'
    registry.mkdir()
    loops = corner_loops(tmp / 'corners.bedpe')
    samples = {}
    for name, condition, replicate, source in [('C1', 'Control', 1, 'ctrl_rep1'), ('C2', 'Control', 2, 'ctrl_rep2'),
                                               ('T1', 'Treatment', 1, 'treat_rep1'), ('T2', 'Treatment', 2, 'treat_rep2')]:
        path = SYNTH / f'{source}.mcool'
        resolutions = {}
        for uri in cooler.fileops.list_coolers(str(path)):
            c = cooler.Cooler(f'{path}::{uri}')
            resolutions[int(c.binsize)] = {'chromsizes': {str(k): int(v) for k, v in c.chromsizes.items()},
                                           'weight_columns': ['weight']}
        samples[name] = {'condition': condition, 'replicate': replicate, 'files': {'mcool': {
            'path': str(path), 'sha256': sha256_file(path), 'size': path.stat().st_size,
            'mtime_ns': path.stat().st_mtime_ns, 'resolutions': resolutions},
            'features': {'loop': {'path': str(loops), 'sha256': sha256_file(loops), 'size': loops.stat().st_size,
                                  'mtime_ns': loops.stat().st_mtime_ns, 'algorithm': 'synthetic domain corners'}}}}
    raw = {'assembly': 'synth1', 'samples': samples,
           'conditions': {'Control': {'aliases': []}, 'Treatment': {'aliases': []}},
           'defaults': {'reference_condition': 'Control', 'bin_size': 50000, 'exclude_samples': []}}
    (registry / 'toy.yaml').write_text(yaml.safe_dump(raw))
    return registry
