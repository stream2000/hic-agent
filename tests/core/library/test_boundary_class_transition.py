"""4b lane E4 (P16): class x A/B-transition enrichment. The operator's near share, odds ratio and random baseline are
hand counts on a synthetic scene; the measure composes beside the compartment and boundary-multifactor families."""
import numpy as np
import pandas as pd

from hicagent.schema import StepContext, StepInput
from tests.helpers.engine import toy_workspace
from tests.helpers.library import defaults, operator_module, shipped

BIN = 25000


def inputs(tmp_path):
    starts = [100000, 200000, 300000, 400000, 500000, 600000, 700000, 800000]
    classes = ['A', 'A', 'A', 'B', 'B', 'B', 'filtered', 'A']
    accepted = [True] * 6 + [False, True]
    positions = pd.DataFrame({'chrom': 'chrA', 'start': starts, 'end': [s + BIN for s in starts], 'accepted': accepted,
                              'classification': classes})
    transitions = pd.DataFrame({'chrom': 'chrA', 'start': [105000, 310000, 395000], 'end': [130000, 335000, 420000]})
    sizes = tmp_path / 'sizes.tsv'
    sizes.write_text('chrA\t2000000\n')
    ctx = StepContext(tmp_path / 'step', tmp_path / 'tmp', 1, {'test': {'chromsizes': str(sizes)}})
    ctx.staging.mkdir(parents=True, exist_ok=True)
    positions.to_parquet(tmp_path / 'positions.parquet')
    transitions.to_parquet(tmp_path / 'transitions.parquet')
    facts = {'reference': {'assembly': 'test'}, 'sample': 'S1', 'condition': 'Treated'}
    return ctx, {'positions': [StepInput('positions', 'metric_table', tmp_path / 'positions.parquet', None, facts)],
                 'transitions': [StepInput('transitions', 'boundary_set', tmp_path / 'transitions.parquet', None, facts)]}


def test_each_class_share_at_a_transition_is_a_hand_count_with_the_other_classes_and_random_subsets_beside(tmp_path):
    from assets.operators._common import read_table
    ctx, given = inputs(tmp_path)
    module = operator_module('boundary_class_transition')
    params = defaults(shipped(), 'boundary_class_transition', transition_tolerance_bp=10000, random_draws=200)
    result = module.run(ctx, given, params)
    table = read_table(result.files['enrichment'])[0].set_index('classification')
    # accepted boundaries: A at 100k, 200k, 300k, 800k; B at 400k, 500k, 600k (the filtered one is left out)
    # near (<= 10 kb of a transition start 105k, 310k, 395k): 100k (5 kb), 300k (10 kb), 400k (5 kb)
    assert table.loc['A', ['n_accepted', 'n_class', 'n_near', 'n_rest', 'n_rest_near']].tolist() == [7, 4, 2, 3, 1]
    assert table.loc['B', ['n_class', 'n_near', 'n_rest', 'n_rest_near']].tolist() == [3, 1, 4, 2]
    assert table.loc['A', 'frac_near'] == 0.5 and table.loc['A', 'frac_rest_near'] == 1 / 3
    assert table.loc['A', 'fold_over_rest'] == 1.5 and 0 < table.loc['A', 'p_association'] <= 1
    assert 'filtered' not in table.index and (table.tolerance_bp == 10000).all()
    base = read_table(result.files['baseline'])[0].set_index('classification')
    assert base.loc['A', 'observed'] == 0.5 and base.loc['A', 'n'] == 4 and base.loc['A', 'n_draws'] == 200
    assert 3 / 7 - 1e-9 < base.loc['A', 'random_mean'] < 5 / 7 + 1e-9    # subsets of 4 of 7 boundaries, 3 of which are near
    assert base.loc['A', 'random_low'] <= base.loc['A', 'random_mean'] <= base.loc['A', 'random_high']
    again = module.run(ctx, given, params)
    assert read_table(again.files['baseline'])[0].equals(read_table(result.files['baseline'])[0])      # one seed, one draw


def test_a_class_with_no_boundary_gives_empty_chances_and_the_class_filter_limits_the_rows(tmp_path):
    from assets.operators._common import read_table
    ctx, given = inputs(tmp_path)
    module = operator_module('boundary_class_transition')
    only = module.run(ctx, given, defaults(shipped(), 'boundary_class_transition', class_labels=['B', 'none'], random_draws=20))
    table = read_table(only.files['enrichment'])[0].set_index('classification')
    assert list(table.index) == ['B', 'none'] and table.loc['none', 'n_class'] == 0 and np.isnan(table.loc['none', 'frac_near'])
    assert table.loc['none', 'min_n'] == 1 and '1 boundaries needed for a share of the class, none given' in table.loc['none', 'not_evaluable']
    assert table.loc['B', 'not_evaluable'] == '' or pd.isna(table.loc['B', 'not_evaluable'])
    base = read_table(only.files['baseline'])[0].set_index('classification')
    assert base.loc['none', 'n_draws'] == 0


def test_the_measure_composes_with_the_compartment_family_beside_the_multifactor_classes():
    from hicagent.planner.compose import Composer
    out = Composer(shipped()).compose({'name': 'x-class-transition', 'question': 'class transition',
                                       'measures': ['custard_boundary_multifactor_classes', 'boundary_class_transition']})
    assert not out['problems'], out['problems']
    includes = {(step.get('as'), step.get('include')) for step in out['query']['steps']}
    assert ('boundary_class_transition', 'boundary-class-transition') in includes       # the derived step runs in the multifactor family
    assert ('compartment_full', 'compartment-family') in includes                       # the PC1 tracks it reads: compartment_sign added
    assert {'measure': 'compartment_sign'} in out['query']['measures']
    params = out['query']['parameters']
    assert params['random_draws']['default'] == 1000 and params['transition_tolerance_bp']['default'] == 100000
    assert shipped().operators['boundary_class_transition'].spec['params']['random_draws']['default'] == 1000
