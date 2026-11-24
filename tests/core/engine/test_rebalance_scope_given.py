"""E3 (row 16): a chromosome of a default scope with no balanceable bin is skipped with a data note. Q05 EC-r2: one the
caller named is skipped the same way, and the note says the call named it (the agent named all nuclear chromosomes to ask
for coverage, and the refusal took the whole compartment part away); only a scope with no usable chromosome is refused. Q05 P3-r1: the pooled balance of the assembly's autosomes raised for chr16 and chr29-32 at 100 kb and
the run was partial after 1129 s. The operator learns from the engine (operator parameter `chroms_given`, filled from how
the call gave `chroms`) whether the caller named the scope."""
import cooler
import numpy as np
import pandas as pd
import pytest

from hicagent.compiler import compile_query
from tests.helpers.engine import Dataset, Store
from tests.helpers.library import context, defaults, matrix_input, operator_module, shipped


@pytest.fixture
def whole_genome(tmp_path):
    """chr1 and chr2 deep; chr3 holds one pixel, so every one of its bins is filtered."""
    path = tmp_path / 'three.cool'
    bins = pd.DataFrame([(chrom, i * 100_000, (i + 1) * 100_000) for chrom in ('chr1', 'chr2', 'chr3') for i in range(20)],
                        columns=['chrom', 'start', 'end'])
    pairs = [(i, j, 10 + (i * 3 + j) % 9) for i in range(40) for j in range(i, 40)] + [(40, 42, 3)]
    cooler.create_cooler(str(path), bins, pd.DataFrame(pairs, columns=['bin1_id', 'bin2_id', 'count']), ordered=True)
    return matrix_input(path, sample='three', internal=False)


def balance(tmp_path, matrix, **params):
    ctx = context(tmp_path, 'balance')
    result = operator_module('rebalance_matrix').run(ctx, {'matrix': [matrix]}, defaults(shipped(), 'rebalance_matrix', **params))
    return result


def test_a_default_scope_skips_a_chromosome_with_no_balanceable_bin_and_says_so(tmp_path, whole_genome):
    scope = ['chr1', 'chr2', 'chr3']
    result = balance(tmp_path, whole_genome, chroms=scope, chroms_given=False, cis_only=True)
    bins = cooler.Cooler(str(result.files['matrix'])).bins()[:]
    assert bins.loc[bins.chrom.eq('chr3'), 'weight'].isna().all()
    assert bins.loc[bins.chrom.ne('chr3')].groupby('chrom', observed=True).weight.count().gt(0).all()
    [note] = [n for n in result.stats['data_notes'] if 'filtered out' in n]
    assert 'chr3' in note and 'skipped' in note


def test_a_scope_the_caller_named_skips_the_chromosome_and_says_the_call_named_it(tmp_path, whole_genome):
    result = balance(tmp_path, whole_genome, chroms=['chr1', 'chr2', 'chr3'], chroms_given=True, cis_only=True)
    bins = cooler.Cooler(str(result.files['matrix'])).bins()[:]
    assert bins.loc[bins.chrom.eq('chr3'), 'weight'].isna().all()
    assert bins.loc[bins.chrom.ne('chr3')].groupby('chrom', observed=True).weight.count().gt(0).all()
    [note] = [n for n in result.stats['data_notes'] if 'filtered out' in n]
    assert 'chr3' in note and 'skipped' in note and 'the call named it' in note
    assert result.stats['skipped_chroms'] == {'chroms': ['chr3'], 'why': 'no balanceable bins'}


def test_a_direct_call_that_does_not_say_reads_a_listed_scope_as_named(tmp_path, whole_genome):
    result = balance(tmp_path, whole_genome, chroms=['chr1', 'chr2', 'chr3'], cis_only=True)
    assert any('the call named it' in n for n in result.stats['data_notes'])


def test_a_default_scope_with_every_chromosome_filtered_is_still_refused(tmp_path, whole_genome):
    with pytest.raises(operator_module('_limits').DataUnavailable, match='chr3'):
        balance(tmp_path, whole_genome, chroms=['chr3'], chroms_given=False, cis_only=True)


def _pooled_balance(params):
    library, dataset, store = shipped(), Dataset(), Store()
    for sample in ('c1', 'c2'):
        store.add('mat-' + sample, 'matrix', sample, 'Control', binning={'bin_size': 25_000})
    query = {
        'name': 'scoped-pool',
        'parameters': {'reference_condition': {'type': 'condition', 'default': 'Control'},
                       'chroms': {'type': 'list[string]', 'default': ['chr1', 'chr2']}},
        'inputs': {'matrices': {'type': 'matrix', 'select': {'conditions': ['$reference_condition']}}},
        'steps': [{'include': 'pooled-reference', 'as': 'pooled'}],
        'outputs': {'matrix': {'type': 'matrix', 'from': 'pooled.matrix'}},
    }
    plan = compile_query(library, dataset, store, query, params=params)
    assert not plan['errors'] and not plan['needs'], (plan['errors'], plan['needs'])
    return next(step for step in plan['steps'] if step['operator'] == 'rebalance_matrix')['params']


def test_the_plan_tells_the_balance_whether_the_caller_named_the_scope():
    assert _pooled_balance({})['chroms_given'] is False
    named = _pooled_balance({'chroms': ['chr1']})
    assert named['chroms'] == ['chr1'] and named['chroms_given'] is True


# ---- item 6: the equal-depth branch ----------------------------------------------------------------------------------

def test_the_equal_depth_balance_skips_a_chromosome_the_draw_left_without_a_balanceable_bin_whoever_named_it():
    """Q11 (every session) and Q01: chroms given with chrY and chrM broke the equal-depth branch of loop_strength: after the
    draw to the shallowest sample's depth every bin of chrY and chrM was filtered, the balance raised, and 27 steps were
    not computed. The depth fragment's balance steps say the scope is not the caller's to refuse on."""
    import yaml
    from tests.helpers.library_tree import REPO
    steps = yaml.safe_load((REPO / 'sets/core/fragments/depth-draw/fragment.yaml').read_text())['steps']
    balances = [s for s in steps if s.get('operator') == 'rebalance_matrix']
    assert len(balances) == 2 and all(s['params']['chroms_given'] is False for s in balances)
