"""What a job's memory scales with (hicagent.memory.units): the stretch a region step reads, not its whole chromosome,
and for an operator that draws tables made from maps (through_tables), the maps those tables were made from (Q13 r1:
plot_region_map read 38 M rows of whole-chromosome 25 kb maps, peaked at 37 GB and was counted 0.7 GB, because a
table-only job had no units)."""
from types import SimpleNamespace

import pytest

from hicagent import memory
from hicagent.workspace.store import Store

CHROMS = [['c1', 100_000_000], ['c2', 50_000_000]]


def register(store, oid, facts, provenance=None):
    return store.register({'object_id': oid, 'type': 'toy', 'content': {'hash': 'sha256:' + '0' * 64, 'files': [],
                           'external': {'path': '/dev/null'}}, 'facts': facts, 'unknown': {},
                           'label': {'origin': 'dataset', 'checks': None}, 'provenance': provenance or {}})


def matrix(store, oid):
    return register(store, oid, {'binning': {'value': {'bin_size': 25_000}, 'source': 'data'},
                                 'reference': {'value': {'assembly': 'toy', 'chroms': CHROMS}, 'source': 'data'}})


def test_a_region_step_counts_the_bins_of_its_region_and_a_figure_counts_the_maps_behind_its_tables(tmp_path):
    store = Store(tmp_path / 'workspace')
    maps = [matrix(store, f'mat-{i}') for i in range(3)]
    whole = {'matrices': 3, 'chrom_bins': 4000, 'formats': ['cooler']}
    # no region: the largest chromosome (c1, 100 Mb at 25 kb); a region: its own stretch; region2 the longer of two
    assert memory.units(store, {'params': {}}, {'matrices': maps}) == whole
    assert memory.units(store, {'params': {'region': 'c1:10,000,000-12,000,000'}}, {'matrices': maps})['chrom_bins'] == 80
    assert memory.units(store, {'params': {'region': 'chrc2'}}, {'matrices': maps})['chrom_bins'] == 2000
    assert memory.units(store, {'params': {'region': 'c1:0-1000000', 'region2': 'c2'}},
                        {'matrices': maps})['chrom_bins'] == 2000
    # tables written by a step that read the three maps over c1:0-50Mb, bound to a figure
    made = {'inputs': {'matrices': maps}, 'params': {'region': 'c1:0-50000000'}}
    tables = {'pixels': [register(store, 'met-p', {}, made)], 'ratios': [register(store, 'met-r', {}, made)]}
    figure = SimpleNamespace(spec={'memory': {'gb': 0.5, 'dense_copies': 10, 'through_tables': True}}, container=None)
    plain = SimpleNamespace(spec={'memory': {'gb': 0.5}}, container=None)
    assert memory.units(store, {'params': {}}, tables, figure) == {'matrices': 3, 'chrom_bins': 2000, 'formats': ['cooler']}
    # an operator that does not ask for it keeps counting a table as no matrix (it keeps the undeclared table-only default)
    assert memory.units(store, {'params': {}}, tables, plain)['matrices'] == 0
    assert memory.units(store, {'params': {}}, tables)['matrices'] == 0


def test_a_per_pixel_declaration_counts_the_stored_pixels_of_the_largest_cooler_read(tmp_path):
    # rebalance_matrix holds a matrix's pixels in memory (cooler balance in memory): its need follows the matrix's
    # stored pixels, which neither the matrix count nor the bins tell apart (coverage wave: two pooled balances of 7-8
    # maps at 25 kb on hg38 peaked at 5.6 and 24.4 GB)
    import h5py

    store = Store(tmp_path / 'workspace')
    sizes = {'shallow': 2_000_000, 'deep': 300_000_000}
    ids = []
    for name, nnz in sizes.items():
        path = tmp_path / f'{name}.mcool'
        with h5py.File(path, 'w') as handle:
            handle.create_group('resolutions/25000').attrs['nnz'] = nnz
        ids.append(store.register({'object_id': f'mat-{name}', 'type': 'toy', 'content': {
            'hash': 'sha256:' + '0' * 64, 'files': [], 'external': {'path': str(path), 'internal': '/resolutions/25000'}},
            'facts': {'binning': {'value': {'bin_size': 25_000}, 'source': 'data'},
                      'reference': {'value': {'assembly': 'toy', 'chroms': CHROMS}, 'source': 'data'}},
            'unknown': {}, 'label': {'origin': 'dataset', 'checks': None}, 'provenance': {}}))
    balance = SimpleNamespace(spec={'memory': {'gb': 1.0, 'per_pixel_gb': 4.0e-8, 'matrices_at_once': 1}},
                              container=None)
    step = {'operator': 'balance', 'params': {}}
    shallow = memory.units(store, step, {'matrix': [ids[0]]}, balance)
    deep = memory.units(store, step, {'matrix': [ids[1]], 'like': [ids[0]]}, balance)
    assert (shallow['pixels'], deep['pixels']) == (2_000_000, 300_000_000)
    assert memory.job_gb(balance, step, shallow)[0] == pytest.approx(1.08)
    assert memory.job_gb(balance, step, deep)[0] == pytest.approx(13.0)
    # an operator that declares no per-pixel part does not open the files
    assert 'pixels' not in memory.units(store, step, {'matrix': ids}, SimpleNamespace(spec={'memory': {'gb': 1.0}},
                                                                                       container=None))
