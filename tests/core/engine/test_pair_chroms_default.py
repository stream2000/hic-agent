"""A step whose chromosome default differs from a shared parameter's (`param_or:<name>:<rule>`): the chromosome-pair
O/E reads every chromosome the matrices cover except chrY and chrM, as its source's map does (Lieberman-Aiden et al.
2009 Fig. 2B: 1-22 and X), while the quality checks beside it keep the autosomes; a caller who gives the shared
chroms, or a dataset that sets its own, still decides both. Toy template, nothing runs."""
import pytest

from hicagent.compiler import compile_query
from hicagent.param_use import rename_default
from hicagent.planner import rules
from tests.helpers.engine import env, operator

RULE = 'param_or:chroms:dataset.matrix_chroms_except:chrY,chrM'
SIZES = {'chr1': 100, 'chr2': 90, 'chrX': 80, 'chrY': 30, 'chrM': 1, 'chrUn_gl000220': 2}


@pytest.fixture
def plan(env):
    library, dataset, store, _ = env
    library.references = {'hg38': {'chroms': ['chr1', 'chr2', 'chrX', 'chrY', 'chrM']}}
    library.operators['qc'] = operator({'matrices': {'type': 'matrix', 'count': {'min': 1}}}, {'table': {'type': 'track'}},
                                       {'chroms': {'type': 'list[string]'}})
    for row in dataset.samples.values():
        row['files'] = {'mcool': {'chromsizes': dict(SIZES)}}
    dataset.defaults = {'bin_size': 25_000, 'reference_condition': 'Control'}
    query = {
        'name': 'toy-pairs',
        'parameters': {'reference_condition': {'type': 'condition'},
                       'chroms': {'type': 'list[string]', 'default_from': 'assembly.autosomes'},
                       'pair_chroms': {'type': 'list[string]', 'default_from': RULE, 'dataset_key': 'chroms'}},
        'inputs': {'matrices': {'type': 'matrix', 'select': {'conditions': ['$reference_condition', 'KD'], 'bin_size': 25_000}}},
        'steps': [{'id': 'checks', 'operator': 'qc', 'in': {'matrices': 'matrices'}, 'params': {'chroms': '$chroms'}},
                  {'id': 'pairs', 'operator': 'qc', 'in': {'matrices': 'matrices'}, 'params': {'chroms': '$pair_chroms'}}],
        'outputs': {'checks': {'type': 'track', 'from': 'checks'}, 'pairs': {'type': 'track', 'from': 'pairs'}}}

    def run(params=None, defaults=None):
        dataset.defaults.update(defaults or {})
        result = compile_query(library, dataset, store, query, params=params or {})
        assert not result['errors'], result['errors']
        return result['params']['chroms'], result['params']['pair_chroms']
    return run


def test_by_default_the_pairs_read_chrX_and_the_quality_checks_keep_the_autosomes(plan):
    assert plan() == (['chr1', 'chr2'], ['chr1', 'chr2', 'chrX'])


def test_a_callers_chroms_decides_the_pairs_too_unless_the_pairs_are_given_their_own(plan):
    assert plan({'chroms': ['chr1', 'chr2']}) == (['chr1', 'chr2'], ['chr1', 'chr2'])
    assert plan({'chroms': ['chr1'], 'pair_chroms': ['chr1', 'chrX']}) == (['chr1'], ['chr1', 'chrX'])


def test_a_datasets_own_chroms_decides_the_pairs(plan):
    assert plan(defaults={'chroms': ['chr2', 'chrX']}) == (['chr2', 'chrX'], ['chr2', 'chrX'])


def test_a_composed_plan_renames_the_parameter_the_rule_reads():
    # a composition lifts a family's chroms to qc_chroms: the rule then reads the renamed parameter
    assert rules.reads_for({'default_from': RULE}) >= {'chroms'}
    assert rename_default(RULE, {'chroms': 'qc_chroms'}) == 'param_or:qc_chroms:dataset.matrix_chroms_except:chrY,chrM'


def test_a_callers_chroms_read_only_by_the_pairs_is_not_reported_unused(env):
    library, dataset, store, _ = env
    library.references = {'hg38': {'chroms': ['chr1', 'chr2', 'chrX']}}
    library.operators['qc'] = operator({'matrices': {'type': 'matrix', 'count': {'min': 1}}}, {'table': {'type': 'track'}},
                                       {'chroms': {'type': 'list[string]'}})
    for row in dataset.samples.values():
        row['files'] = {'mcool': {'chromsizes': {'chr1': 100, 'chr2': 90, 'chrX': 80}}}
    query = {'name': 'toy-pairs-only',
             'parameters': {'reference_condition': {'type': 'condition'},
                            'chroms': {'type': 'list[string]', 'default_from': 'assembly.autosomes'},
                            'pair_chroms': {'type': 'list[string]', 'default_from': RULE, 'dataset_key': 'chroms'}},
             'inputs': {'matrices': {'type': 'matrix', 'select': {'conditions': ['$reference_condition'], 'bin_size': 25_000}}},
             'steps': [{'id': 'pairs', 'operator': 'qc', 'in': {'matrices': 'matrices'}, 'params': {'chroms': '$pair_chroms'}}],
             'outputs': {'pairs': {'type': 'track', 'from': 'pairs'}}}
    result = compile_query(library, dataset, store, query, params={'chroms': ['chr1', 'chr2']})
    assert not result['errors'] and result['params']['pair_chroms'] == ['chr1', 'chr2']
    assert 'chroms' not in result['unused_params']
