"""The data adapter (hicagent.contract): one decision per input fact, from the registry record and the file itself.
Synthetic files only: a .hic written with the layout the adapter reads, coolers written by cooler."""
import cooler
import numpy as np
import pandas as pd
import pytest
import yaml

from hicagent import contract
from hicagent.formats.cooler import layers as cooler_layers
from hicagent.dataset import Dataset
from tests.helpers.hic_file import write_hic


def cool(path, chroms, weight=1.0, internal=None, pixels=None):
    """A cooler of `chroms` ({name: bins}) at 1 kb with a `weight` column (scalar, or per-bin array)."""
    bins = pd.concat([pd.DataFrame({'chrom': c, 'start': np.arange(n) * 1000, 'end': (np.arange(n) + 1) * 1000})
                      for c, n in chroms.items()], ignore_index=True).assign(weight=weight)
    bins['chrom'] = pd.Categorical(bins.chrom, categories=list(chroms))
    pairs = pixels if pixels is not None else [(0, 0, 4)]
    table = pd.DataFrame({'bin1_id': [p[0] for p in pairs], 'bin2_id': [p[1] for p in pairs],
                          'count': [p[2] for p in pairs]})
    uri = f'{path}::{internal}' if internal else str(path)
    cooler.create_cooler(uri, bins, table, ordered=True, columns=['count'], dtypes={'count': int})
    return path


def record(path, **extra):
    return {'path': str(path), 'size': path.stat().st_size, 'mtime_ns': path.stat().st_mtime_ns, 'sha256': 'a' * 64, **extra}


def dataset(tmp_path, samples, **raw):
    (tmp_path / 'toy.yaml').write_text(yaml.safe_dump({'assembly': 'hg19', 'samples': samples, **raw}))
    return Dataset('toy', tmp_path)


def sample(files, **extra):
    return {'condition': 'C', 'replicate': 1, 'files': files, **extra}


# ---- chromosomes ----------------------------------------------------------------------------------------------

def test_a_panel_spelling_chr1_and_1_shares_its_chromosomes_by_the_one_rule(tmp_path):
    hic = write_hic(tmp_path / 'a.hic', chroms=[('1', 100), ('2', 90)], resolutions=[5000])
    mcool = cool(tmp_path / 'b.cool', {'chr1': 4, 'chr2': 4})
    data = dataset(tmp_path, {
        'A': sample({'mcool': {'resolutions': {1000: record(mcool, chromsizes={'chr1': 100, 'chr2': 90})}}}),
        'B': sample({'hic': record(hic, chromsizes={'1': 100, 'X': 80}, resolutions=[5000], normalizations=['KR'])})})
    assert contract.dataset_chroms(data) == {'chr1': 100}
    one = contract.of_sample(data, 'B')
    assert one.spell(['chr1', 'chrX'], {}) == ['1', 'X']
    assert one.has_chrom('chr1') and not one.has_chrom('chr2')


def test_chrM_and_MT_are_one_chromosome_only_when_both_lengths_are_known_and_agree():
    mt = contract.Contract(chroms=contract.chrom_records({'1': 10, 'MT': 16569}))
    assert mt.spell(['chrM']) == ['chrM']                              # no length for the request: left as written
    assert mt.spell(['chrM'], {'chrM': 16569}) == ['MT']
    assert mt.spell(['chrM'], {'chrM': 16571}) == ['chrM']             # hg19 chrM is not GRCh37 MT


def test_default_chromosomes_come_from_one_rule():
    table = {'chroms': ['chr1', 'chr2', 'chrX', 'chrM'], 'chromsizes_lengths': {'chr1': 10, 'chr2': 9, 'chrX': 8, 'chrM': 1}}
    shared = {'1': 10, '2': 9, 'X': 8, 'MT': 1, 'GL000220.1': 5}
    assert contract.default_chroms(shared, 'autosomes', table) == ['1', '2']
    assert contract.default_chroms(shared, 'autosomes') == ['1', '2']
    assert contract.default_chroms(shared, 'primary', table, leave=['chrY', 'chrM']) == ['1', '2', 'X']
    assert contract.default_chroms(shared, 'primary', None, leave=['chrM']) == ['1', '2', 'X']


# ---- .hic ---------------------------------------------------------------------------------------------------------

@pytest.mark.parametrize('version', [8, 9])
def test_the_vectors_a_hic_holds_are_read_per_resolution_from_its_footer(tmp_path, version):
    path = write_hic(tmp_path / 'a.hic', chroms=[('1', 100), ('2', 90)], resolutions=[5000, 10000, 25000], version=version,
                     vectors={5000: ['KR', 'VC'], 10000: ['KR'], 25000: ['SCALE', 'KR']}, genome='hg19')
    data = dataset(tmp_path, {'A': sample({'hic': record(path, chromsizes={'1': 100, '2': 90},
                                                          resolutions=[5000, 10000, 25000],
                                                          normalizations=['KR', 'VC', 'SCALE'])})})
    one = contract.of_sample(data, 'A', 'hic')
    assert one.held_vectors() == {5000: ['KR', 'VC'], 10000: ['KR'], 25000: ['KR', 'SCALE']}
    assert one.vectors_at(10000) == ['KR'] and one.vectors_at([5000, 25000]) == ['KR']
    assert one.vectors_at() == ['KR', 'VC', 'SCALE']               # no resolution named: the registry's file-level list
    assert one.vectors_at(1000) == ['KR', 'VC', 'SCALE']           # a resolution the file does not list: the same
    assert contract.vector(one, 5000) == 'KR'                       # no SCALE there: the next of the order
    assert contract.vector(one, 25000) == 'SCALE'
    assert contract.vector(one, 10000, order=('SCALE',)) is None


def test_a_hic_that_cannot_be_read_falls_back_to_the_declared_list(tmp_path):
    data = dataset(tmp_path, {'A': sample({'hic': {'path': str(tmp_path / 'absent.hic'), 'resolutions': [5000],
                                                   'chromsizes': {'1': 100}, 'normalizations': ['KR', 'VC']}})})
    one = contract.of_sample(data, 'A', 'hic')
    assert one.held_vectors() is None and one.vectors_at(5000) == ['KR', 'VC']


def test_a_hic_chromosome_without_a_matrix_record_is_empty(tmp_path):
    path = write_hic(tmp_path / 'a.hic', chroms=[('1', 100), ('2', 90), ('MT', 16)], resolutions=[5000], cis=[1, 2])
    data = dataset(tmp_path, {'A': sample({'hic': record(path, chromsizes={'1': 100, '2': 90, 'MT': 16},
                                                          resolutions=[5000], normalizations=[])})})
    assert contract.of_sample(data, 'A', 'hic').empty_chroms() == {'M'}


def test_the_divisive_vectors_are_one_table():
    assert all(contract.is_divisive(v) for v in ('KR', 'VC', 'VC_SQRT', 'SCALE'))
    assert not contract.is_divisive('weight') and not contract.is_divisive('juicer_kr_mult')


# ---- coolers ------------------------------------------------------------------------------------------------------

def test_a_coolers_layer_is_found_in_the_files_own_groups_not_by_its_name(tmp_path):
    multi = cool(tmp_path / 'looks_single.cool', {'chr1': 4}, internal='/resolutions/1000')
    single = cool(tmp_path / 'looks_multi.mcool', {'chr1': 4})
    assert cooler_layers(multi) == [{'bin_size': 1000, 'group': '/resolutions/1000'}]
    assert [row['group'] for row in cooler_layers(single)] == ['']
    assert cooler_layers(tmp_path / 'absent.cool') is None


def test_weights_one_predicate_says_unusable_for_nan_attributes_or_unconverged_all_nan_weights(tmp_path):
    finite = cool(tmp_path / 'f.cool', {'chr1': 4})
    nan = cool(tmp_path / 'n.cool', {'chr1': 4}, weight=np.nan)

    def built(path, attrs):
        layer = record(path, chromsizes={'chr1': 4000}, weight_columns=['weight'], weight_attributes={'weight': attrs})
        data = dataset(tmp_path, {'S': sample({'mcool': {'resolutions': {1000: layer}}})})
        return contract.of_sample(data, 'S', 'mcool', 1000)
    cases = {
        'converged': (finite, {'converged': True, 'scale': 1.0}, (True, ())),
        'store_final': (finite, {'converged': False, 'scale': 1.0}, (True, ())),           # D114: used, and said
        'nan_attributes': (finite, {'converged': True, 'scale': float('nan')}, (False, ('nan_attributes',))),
        'store_nan': (nan, {'converged': False, 'scale': 1.0}, (False, ('all_nan',))),
        'nan_without_converged_false': (nan, {'scale': 1.0}, (True, ())),
    }
    for name, (path, attrs, expected) in cases.items():
        assert built(path, attrs).usable_weights()['weight'] == expected, name
    assert built(nan, {'converged': False}).rebalanceable()
    assert not built(finite, {'scale': float('nan')}).rebalanceable()   # NaN attributes alone: the weights are not NaN


def test_a_cis_only_balance_reports_the_chromosomes_that_did_not_converge():
    one = contract.Contract(chroms=contract.chrom_records({'chr1': 10, 'chr2': 9, 'chrY': 5}),
                            weights={'weight': {'converged': [True, True, False], 'scale': [1.0, 1.0, None]}})
    assert one.unconverged() == {'weight': ['chrY']}
    assert one.usable_weights() == {'weight': (True, ())}          # a NaN in the list is one chromosome, not the layer
    assert contract.Contract(weights={'w': {'converged': False}}).unconverged() == {'w': ['*']}


def test_a_cooler_chromosome_with_no_pixels_is_empty(tmp_path):
    path = cool(tmp_path / 'e.cool', {'chr1': 4, 'chrM': 2}, pixels=[(0, 0, 4), (1, 2, 3)])
    one = contract.Contract(format='cool', layer={'path': str(path), 'internal': ''}, file={'path': str(path)})
    assert one.empty_chroms() == {'M'}


# ---- resolutions and lineage -----------------------------------------------------------------------------------

def test_shared_resolutions_by_format_or_by_any_format():
    both = sample({'mcool': {'resolutions': {10000: {}}}, 'hic': {'resolutions': [5000], 'normalizations': []}})
    other = sample({'mcool': {'resolutions': {5000: {}, 10000: {}}}})
    assert contract.shared_resolutions([both, other]) == [5000, 10000]
    assert contract.shared_resolutions([both, other], 'mcool') == [10000]
    assert contract.shared_resolutions([both, other], 'mcool,hic') == [5000, 10000]
    assert contract.matrix_format(both, 5000) == 'hic'


def test_every_format_carries_the_same_six_lineage_fields(tmp_path):
    mcool = cool(tmp_path / 'a.cool', {'chr1': 4})
    hic = write_hic(tmp_path / 'a.hic', chroms=[('chr1', 100)], resolutions=[5000])
    lineage = dict(map_kind='merged', merged_from=['A1', 'A2'], members=['A1', 'A2'], source_samples=['A1', 'A2'],
                   pooled=True, biological_replicate_status='not_independent')
    data = dataset(tmp_path, {'M': sample({'mcool': {'resolutions': {1000: record(mcool, chromsizes={'chr1': 4000})}},
                                           'hic': record(hic, chromsizes={'chr1': 100}, resolutions=[5000],
                                                         normalizations=[])}, **lineage),
                              'A1': sample({}), 'A2': sample({})})
    for format in ('mcool', 'hic'):
        one = contract.of_sample(data, 'M', format, 1000 if format == 'mcool' else 5000)
        assert one.lineage == lineage and one.is_pool() and one.is_merged() and one.merged_from() == ['A1', 'A2']
    assert not contract.of_sample(data, 'A1', None).is_pool()


def test_a_hic_depth_is_read_for_the_requested_chromosomes_whatever_spelling_the_file_uses(tmp_path):
    from hicagent.hic_depth import cis_depth
    sums = {1: {5000: 100}, 2: {5000: 30}, 3: {5000: 7}}
    path = write_hic(tmp_path / 'a.hic', chroms=[('1', 100), ('2', 90), ('X', 80)], resolutions=[5000], sums=sums)
    assert cis_depth(path, 5000, ['1', '2'])[0] == 130
    assert cis_depth(path, 5000, ['chr1', 'chr2'])[0] == 130      # a request in the other spelling
    assert cis_depth(path, 5000, ['chrX'])[0] == 7
    assert cis_depth(path, 5000, ['chr9']) is None                 # a chromosome the file does not have
    assert cis_depth(path, 5000, [])[0] == 137                     # none named: every chromosome


def test_the_native_hiccups_switch_and_the_default_vector_read_the_same_table(tmp_path):
    """One table per resolution, read at the resolutions a rule concerns: the default vector and a step's fallback take the
    first of SCALE, KR the file holds there; the native-HiCCUPS switch asks for KR alone (the vector the native step fixes)."""
    res = [5000, 10000, 25000]
    files = {'scale': {r: ['SCALE', 'VC'] for r in res}, 'kr': {r: ['KR'] for r in res},
             'gap': {5000: ['KR'], 10000: ['KR'], 25000: ['VC']}}
    held = {}
    for name, vectors in files.items():
        path = write_hic(tmp_path / f'{name}.hic', chroms=[('1', 100)], resolutions=res, vectors=vectors)
        data = dataset(tmp_path, {'A': sample({'hic': record(path, chromsizes={'1': 100}, resolutions=res,
                                                             normalizations=['KR', 'SCALE', 'VC'])})})
        held[name] = contract.of_sample(data, 'A', 'hic')
    assert contract.common_vector([held['scale']], resolutions=res) == 'SCALE'
    assert contract.common_vector([held['kr']], resolutions=res) == 'KR'
    assert contract.common_vector([held['scale'], held['kr']], resolutions=res) is None
    assert contract.common_vector([held['gap']], resolutions=res) is None            # KR is missing at 25 kb
    assert contract.common_vector([held['scale']], order=('KR',), resolutions=res) is None   # native HiCCUPS: KR alone
    # the registry lists KR, SCALE and VC for each; none of the files holds all three at every resolution
    assert all(one.vector_disagreement() for one in held.values())
    path = write_hic(tmp_path / 'same.hic', chroms=[('1', 100)], resolutions=res, vectors={r: ['KR', 'VC'] for r in res})
    data = dataset(tmp_path, {'A': sample({'hic': record(path, chromsizes={'1': 100}, resolutions=res,
                                                         normalizations=['KR', 'VC'])})})
    assert contract.of_sample(data, 'A', 'hic').vector_disagreement() is None


def test_a_dataset_lists_unusable_layers_by_the_one_predicate_and_decides_nan_attributes_once(tmp_path):
    nan = cool(tmp_path / 'n.cool', {'chr1': 4}, weight=np.nan)
    finite = cool(tmp_path / 'f.cool', {'chr1': 4})

    def layer(path, attrs):
        return {1000: record(path, chromsizes={'chr1': 4000}, weight_columns=['weight'], weight_attributes={'weight': attrs})}
    data = dataset(tmp_path, {
        'A': sample({'mcool': {'resolutions': layer(nan, {'converged': False, 'scale': float('nan')})}}),
        'B': sample({'mcool': {'resolutions': layer(finite, {'converged': True, 'scale': float('nan')})}}),
        'C': sample({'mcool': {'resolutions': layer(nan, {'converged': False, 'scale': 1.0})}}),
        'D': sample({'mcool': {'resolutions': layer(finite, {'converged': False, 'scale': 1.0})}})})
    assert data.unbalanced == {('A', 1000): ['weight'], ('B', 1000): ['weight'], ('C', 1000): ['weight']}
    assert data.nan_weights == {('A', 1000): ['weight'], ('C', 1000): ['weight']}
    assert [data.rebalanceable(n, 1000) for n in 'ABC'] == [True, False, True]     # D is used, as cooler's store_final
    # the NaN is decided from the registry as registered, however late the contract is built: A is NaN-attributed and
    # all-NaN, and says both after the Dataset exists; the registry is not rewritten
    assert contract.of_sample(data, 'A', 'mcool', 1000).usable_weights()['weight'] == (False, ('nan_attributes', 'all_nan'))
    assert contract.of_sample(data, 'B', 'mcool', 1000).usable_weights()['weight'] == (False, ('nan_attributes',))
    scale = data.samples['A']['files']['mcool']['resolutions'][1000]['weight_attributes']['weight']['scale']
    assert scale != scale                                                               # still NaN in the registry


def test_a_registered_merged_cooler_is_a_pool_though_its_object_carries_no_map_kind(tmp_path):
    """The object of a cooler sample has no map_kind or merged_from fact (they would move its id); the contract completes
    them from the registry, so a pool replaces the registered merged map's sources the same for a cooler and a .hic."""
    from hicagent.compiler import pooled_maps
    mcool = cool(tmp_path / 'a.cool', {'chr1': 4})
    layer = {1000: record(mcool, chromsizes={'chr1': 4000})}
    data = dataset(tmp_path, {
        'R1': sample({'mcool': {'resolutions': layer}}), 'R2': sample({'mcool': {'resolutions': layer}}),
        'M': sample({'mcool': {'resolutions': layer}}, map_kind='merged', merged_from=['R1', 'R2'])})

    class Store:
        def get(self, name):
            return {'object_id': name, 'type': 'matrix', 'facts': {'sample': {'value': name, 'source': 'declared'},
                                                                  'condition': {'value': 'C', 'source': 'declared'}}}
    kept, apart = pooled_maps(data, Store(), ['R1', 'R2', 'M'])
    assert kept == ['M'] and apart == {'M': ['R1', 'R2']}
    assert contract.of(Store(), 'M', data).is_merged() and not contract.of(Store(), 'R1', data).is_merged()
    assert data.derived_only('C') is False                                  # R1 and R2 are measurements
    only = dataset(tmp_path, {'M': sample({'mcool': {'resolutions': layer}}, map_kind='merged', merged_from=['X'])})
    assert only.derived_only('C') is False        # a merged map registered alone is still a default comparison condition (f3f84a2b8)

