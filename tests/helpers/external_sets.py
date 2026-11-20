"""Helpers for runs that declare their own files (external sets): a one-sample dataset (hg38, chr1 of 100 kb), a flow that
counts the rows of a supplied set, and synthetic assembly candidates (two assemblies of one species, one SHIFT off the other)."""
import gzip
import shutil
from pathlib import Path

import pandas as pd
import yaml

from hicagent import assembly_check, open_workspace
from hicagent.assembly_check import load_candidates
from hicagent.dataset import Dataset
from tests.helpers.library import copy_repository

ROOT = Path(__file__).resolve().parents[2]
SPACING, SHIFT = 5000, 2500


def registry(tmp_path):
    """One sample, one 25 kb matrix file that must never be read: (dataset, the file)."""
    file = tmp_path / 'raw.mcool'
    file.write_bytes(b'registered data; must never be read to build identities')
    sample = {'condition': 'Control', 'replicate': 1, 'files': {'mcool': {
        'path': str(file), 'sha256': 'a' * 64, 'size': file.stat().st_size, 'mtime_ns': file.stat().st_mtime_ns,
        'resolutions': {25000: {'chromsizes': {'chr1': 100000}, 'weight_columns': ['weight']}}}}}
    raw = {'assembly': 'hg38', 'samples': {'Control_1': sample}, 'conditions': {'Control': {'aliases': ['mock']}},
           'defaults': {'bin_size': 25000}}
    (tmp_path / 'toy.yaml').write_text(yaml.safe_dump(raw))
    return Dataset('toy', tmp_path), file


def declaration(path, type_='loop_set', adapter='loop_bedpe', assembly='hg38'):
    return dict(path=str(path), type=type_, adapter=adapter, options={'header': False},
                declare=dict(assembly=assembly, coordinate_system='0-based half-open', condition='untreated', cell='HCT-116',
                             source='provided BEDPE', role='fixed untreated loop anchors'))


def prepare(tmp_path, dataset='toy', registry_dir=None, type_='loop_set'):
    """A workspace on the one-sample dataset with a copy of the shipped assets and a flow `external-row-count`."""
    assets = copy_repository(tmp_path / 'assets')
    if registry_dir is None:
        record, _ = registry(tmp_path)
        record.raw['defaults']['reference_condition'] = 'Control'
        record.path.write_text(yaml.safe_dump(record.raw))
        registry_dir = tmp_path
    flow = dict(format=1, kind='query', name='external-row-count', question='Count supplied intervals.',
                parameters={'sets': {'type': 'list'}}, inputs={'source': {'type': type_, 'select': {'external_sets': '$sets'}}},
                steps=[dict(id='count', script='count.py', **{'in': {'source': 'source'}},
                            inputs={'source': {'type': type_, 'count': 1}}, outputs={'counts': {'type': 'metric_table'}})],
                outputs={'counts': {'type': 'metric_table', 'from': 'count'}})
    (tmp_path / 'flow.yaml').write_text(yaml.safe_dump(flow))
    (tmp_path / 'count.py').write_text('''import pandas as pd
from hicagent.schema import StepOutput
from assets.operators._common import write_table

def run(ctx, inputs, params):
    frame = pd.read_parquet(inputs['source'][0].path)
    path = write_table(ctx, 'counts.parquet', pd.DataFrame({'rows': [len(frame)]}), tsv=True)
    return StepOutput(files={'counts': path}, facts={'counts': {}}, stats={})
''')
    return open_workspace(dataset, root=tmp_path / 'workspace', assets_dir=assets, registry_dir=registry_dir)


def run_file(ws, tmp_path, path, record=None, **kwargs):
    return ws.run(flow=tmp_path / 'flow.yaml', params={'sets': ['supplied']}, external_sets={'supplied': record or declaration(path)}, **kwargs)


def candidates(tmp_path, length_a=100_000, length_b=100_000):
    """Two assemblies of one species: chr1, TSSs every SPACING bp, B's SHIFT bp off A's."""
    loci = tmp_path / 'known_loci'
    loci.mkdir(exist_ok=True)
    checks = tmp_path / 'assembly_check'
    shutil.rmtree(checks, ignore_errors=True)     # only these two assemblies are candidates
    checks.mkdir()
    for name, length, offset in (('hg38', length_a, 1000), ('hg19', length_b, 1000 + SHIFT)):
        text = 'chrom\tpos\n' + ''.join(f'chr1\t{p}\n' for p in range(offset, length - 1000, SPACING))
        # Fixture identity must depend on its loci, not when this test ran.
        (loci / f'{name}.tsv.gz').write_bytes(gzip.compress(text.encode(), mtime=0))
        (checks / f'{name}.yaml').write_text(
            f'species: Homo sapiens\nlengths: {{chr1: {length}}}\ntss: {{path: known_loci/{name}.tsv.gz}}\n')
    assembly_check._sites.cache_clear()
    return load_candidates(tmp_path)


def at(sites, width=200):
    return pd.DataFrame({'chrom': 'chr1', 'start': [p - width // 2 for p in sites], 'end': [p + width // 2 for p in sites]})
