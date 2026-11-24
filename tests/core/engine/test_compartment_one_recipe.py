"""N4 (NL-4 option ii): compartment calls on a `.hic` run the same E1 recipe as on a cooler. The `.hic` goes through the converted
cooler with its stored vector (hic_to_cooler, lane G), so cooltools runs on both, and the compartment method is no longer chosen by
the matrix format.

A plan-only compile of every measure that exposes `compartment_method` or `reference_e1_method`, on a toy registry whose four samples
are coolers and on the same registry with every sample registered as a `.hic` only: the same steps, plus the conversion, and every
compartment_call names cooltools. Synthetic registry (the bundled maps; the `.hic` is a placeholder file the plan never opens)."""
import copy
import functools
from pathlib import Path

import pytest
import yaml

from hicagent import composing
from hicagent.compiler import compile_query
from hicagent.dataset import Dataset
from hicagent.workspace.store import Store
from tests.helpers.library import shipped
from tests.helpers.library_tree import REPO
from tests.helpers.synthetic import synthetic_registry

PARAMETERS = ('compartment_method', 'reference_e1_method')


@functools.cache
def measures():
    """Every measure of the core and lab sets that exposes one of the recipe parameters."""
    found = []
    for name in ('core', 'lab'):
        for path in sorted((REPO / 'sets' / name / 'measures').glob('*.yaml')):
            data = yaml.safe_load(path.read_text())
            if isinstance(data, dict) and data.get('measure') and set(PARAMETERS) & set(data.get('parameters') or {}):
                found.append(data['measure'])
    return found


def registries(tmp_path):
    """(cooler dataset, .hic-only dataset, the bin size): the same four samples registered as coolers or as `.hic` files."""
    directory = synthetic_registry(tmp_path)
    cooler = Dataset('toy', directory)
    raw = yaml.safe_load((directory / 'toy.yaml').read_text())
    placeholder = tmp_path / 'placeholder.hic'
    placeholder.write_bytes(b'x')
    for sample in raw['samples'].values():
        layers = sample['files'].pop('mcool')['resolutions']
        sizes = sorted(layers)
        sample['files']['hic'] = {'path': str(placeholder), 'sha256': 'b' * 64, 'size': 1, 'mtime_ns': placeholder.stat().st_mtime_ns,
                                  'resolutions': sizes, 'normalizations': ['KR', 'VC'], 'chromsizes': layers[sizes[0]]['chromsizes']}
    hic_directory = tmp_path / 'hic-registry'
    hic_directory.mkdir()
    (hic_directory / 'toy.yaml').write_text(yaml.safe_dump(raw))
    return cooler, Dataset('toy', hic_directory), sizes[0]


def plan(tmp_path, dataset, measure, size, **params):
    library = shipped()
    flow = composing.generate(library, composing.request_of([measure]))['flow']
    return compile_query(library, dataset, Store(tmp_path / f'work-{measure}-{len(params)}'), flow,
                         params={'bin_size': size, 'view': 'chrom', 'chroms': ['chrA'], 'reference_condition': 'Control',
                                 'conditions': ['Treatment'], **params})


def calls(compiled):
    return [s for s in compiled['steps'] if s['operator'] == 'compartment_call']


def test_the_measures_found_are_the_compartment_family():
    assert set(measures()) >= {'compartment_sign', 'compartment_strength', 'compartment_switching', 'pc1_correlation',
                               'reference_pc1', 'signal_by_compartment', 'compartment_domain_reference'}


@pytest.mark.parametrize('measure', sorted(measures()))
def test_a_hic_plans_the_same_steps_as_a_cooler_plus_its_conversion(tmp_path, measure):
    cooler, hic, size = registries(tmp_path)
    on_cooler, on_hic = plan(tmp_path, cooler, measure, size), plan(tmp_path, hic, measure, size)
    # the same stated problems on both (a required input a bare toy does not give), none of them about the recipe
    assert [e['where'] for e in on_hic['errors']] == [e['where'] for e in on_cooler['errors']], on_hic['errors']
    assert not [e for e in on_hic['errors'] if 'compartment' in e['where'] or 'matrix format' in e['what']], on_hic['errors']
    steps = lambda compiled: [s['operator'] for s in compiled['steps']]   # noqa: E731
    assert [o for o in steps(on_hic) if o != 'hic_to_cooler'] == steps(on_cooler)
    assert steps(on_hic).count('hic_to_cooler') >= 1 and 'hic_to_cooler' not in steps(on_cooler)
    for compiled in (on_cooler, on_hic):
        assert {s['params']['method'] for s in calls(compiled)} <= {'cooltools'}, [s['params'] for s in calls(compiled)]
        for name in PARAMETERS:
            assert compiled['params'].get(name, 'cooltools') == 'cooltools'


def test_the_recipe_is_a_plain_default_not_a_rule_that_reads_the_registry(tmp_path):
    cooler, hic, size = registries(tmp_path)
    for dataset in (cooler, hic):
        compiled = plan(tmp_path, dataset, 'compartment_sign', size)
        assert compiled['params']['compartment_method'] == 'cooltools'


def test_naming_the_native_recipe_still_reads_the_hic_without_a_conversion(tmp_path):
    _, hic, size = registries(tmp_path)
    compiled = plan(tmp_path, hic, 'compartment_sign', size, compartment_method='custardpy_juicer')
    assert not compiled['errors'], compiled['errors']
    assert {s['params']['method'] for s in calls(compiled)} == {'custardpy_juicer'}
    assert 'hic_to_cooler' not in [s['operator'] for s in compiled['steps']]


def test_a_dense_juicer_matrix_has_no_conversion_so_the_default_refuses_and_names_the_way_on(tmp_path):
    """A dense Juicer matrix cannot be turned into a cooler. The default recipe then refuses before anything runs, and the refusal names
    the operator and method that do read it."""
    cooler, _, size = registries(tmp_path)
    raw = yaml.safe_load((cooler.path).read_text())
    folder = tmp_path / 'dense'
    folder.mkdir()
    for name, sample in raw['samples'].items():
        layers = sample['files'].pop('mcool')['resolutions']
        chroms = layers[size]['chromsizes']
        records = {}
        # one folder per sample: samples sharing a file would rewrite it after the earlier ones registered its mtime
        (folder / name).mkdir()
        for chrom in chroms:
            path = folder / name / f'observed.VC_SQRT.{chrom}.matrix.gz'
            path.write_bytes(b'x')
            records[chrom] = {'path': str(path), 'sha256': 'c' * 64, 'size': 1, 'mtime_ns': path.stat().st_mtime_ns}
        sample['files']['juicer_dense'] = {'normalization': 'VC_SQRT', 'resolutions': {size: {'chromsizes': chroms, 'files': records}}}
    directory = tmp_path / 'dense-registry'
    directory.mkdir()
    (directory / 'toy.yaml').write_text(yaml.safe_dump(raw))
    dense = Dataset('toy', directory)
    refused = plan(tmp_path, dense, 'compartment_sign', size)
    [error] = [e for e in refused['errors'] if e['what'] == 'matrix format the operator does not read']
    assert error['format'] == 'juicer_dense' and 'custardpy_juicer' in error['hint']
    assert not plan(tmp_path, dense, 'compartment_sign', size, compartment_method='custardpy_juicer')['errors']
