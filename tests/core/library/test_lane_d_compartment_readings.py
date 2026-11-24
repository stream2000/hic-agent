"""4b lane D, D2 and D3: the A/B interaction ratio takes the pooled control E1 as its baseline when none is named, and
compartment_switching can also read each condition against the one before it (switch_reference adjacent). Synthetic data only."""
import numpy as np
import pandas as pd

from tests.helpers.library import context, defaults, shipped, table_input, write_cooler, matrix_input
from tests.helpers.library_tree import library_tree


def composer():
    from hicagent.library import load
    from hicagent.planner.compose import Composer
    return Composer(load(library_tree(())))


def test_the_ab_ratio_without_a_named_baseline_adds_the_pooled_control_e1_and_binds_it():
    out = composer().compose({'name': 'ab', 'question': 'ab', 'measures': ['ab_interaction_ratio']})
    assert not out['problems'] and out['added'] == ['reference_pc1']
    assert out['measure_bindings'] == {'ab_baseline': {'consumer': 'ab_interaction_ratio', 'from': 'reference_pc1.reference_track',
                                                        'label': 'baseline'}}


def test_a_baseline_the_caller_names_is_kept_and_the_pooled_control_is_not_added():
    out = composer().compose({'name': 'ab', 'question': 'ab', 'measures': ['ab_interaction_ratio'],
                              'parameter_overrides': {'ab_baseline_sets': {'default': ['mine']}}})
    assert not out['problems'] and not out['added'] and out['measure_bindings'] == {}


def test_a_baseline_that_is_an_e1_track_is_read_from_its_E1_column_by_sign(tmp_path):
    """The default label column `compartment` is absent from an eigenvector track; its E1 is read by sign (positive = A)."""
    from tests.helpers.library import operator_module
    op = operator_module('contact_ratio_track')
    track = pd.DataFrame({'chrom': 'chrA', 'start': np.arange(4) * 100000, 'end': (np.arange(4) + 1) * 100000,
                          'E1': [0.5, -0.4, 0.0, np.nan]})
    track.to_parquet(tmp_path / 'pc1.parquet')
    read = op.read_baseline({'path': str(tmp_path / 'pc1.parquet')}, 'compartment')
    assert list(read.compartment) == ['A', 'B', '', '']
    track.drop(columns='E1').assign(other=1).to_parquet(tmp_path / 'none.parquet')
    try:
        op.read_baseline({'path': str(tmp_path / 'none.parquet')}, 'compartment')
    except ValueError as e:
        assert "no 'compartment' column" in str(e)
    else:
        raise AssertionError('a table with neither column must refuse')


def _pairs(cross):
    """Three conditions of two replicates; replicate pairs differ by .02-.03, the pairs across two conditions by cross[(a, b)]."""
    rows = []
    samples = {'E': ['e1', 'e2'], 'M': ['m1', 'm2'], 'Y': ['y1', 'y2']}
    names = [(c, s) for c, ss in samples.items() for s in ss]
    for i, (ca, sa) in enumerate(names):
        for cb, sb in names[i + 1:]:
            if ca == cb:
                value = 0.02 + 0.01 * (sa == 'e1')
            else:
                value = cross[(ca, cb)]
            rows.append(dict(branch='main', sample_a=sa, condition_a=ca, sample_b=sb, condition_b=cb, label_difference=value))
    return pd.DataFrame(rows)


def test_adjacent_steps_judge_each_condition_against_the_one_before_it_and_leave_the_control_reading_alone(tmp_path):
    pairs = _pairs({('E', 'M'): 0.20, ('E', 'Y'): 0.22, ('M', 'Y'): 0.015})
    pairs.to_parquet(tmp_path / 'pairs.parquet')
    out = shipped().operators['adjacent_switching'].run(
        context(tmp_path, 'adj'), {'pairs': [table_input(tmp_path / 'pairs.parquet', 'compartment_pairs', 'pairs')]},
        {'order': ['E', 'M', 'Y']})
    steps = pd.read_parquet(out.files['steps'])
    assert list(zip(steps.from_condition, steps.to_condition)) == [('E', 'M'), ('M', 'Y')]
    first, second = steps.iloc[0], steps.iloc[1]
    assert np.isclose(first.switching_fraction, 0.20) and first.n_pairs == 4 and first.verdict == 'beyond_replicate_variation'
    assert np.isclose(second.switching_fraction, 0.015) and second.verdict == 'within_replicate_variation'
    assert first.within_from_max >= 0.03 - 1e-9 and 'main' in set(steps.branch)
    # the verdict against the control is untouched: the pair table is read, never rewritten
    assert len(pd.read_parquet(tmp_path / 'pairs.parquet')) == len(pairs)


def test_the_adjacent_option_is_a_listed_second_reading_whose_default_is_the_control_reference():
    axis = composer().registry()['compartment_switching']['readings']['switch_reference']
    options = {o['name']: o for o in axis['options']}
    assert options['reference'].get('default') and options['reference']['sets'] == {}
    assert options['adjacent']['sets'] == {'switch_adjacent': 'enabled'} and not options['adjacent'].get('default')
    assert options['adjacent'].get('computed', 'listed') == 'listed'


# ---- through a plan (toy dataset, plan only): the rule, the adjacent step and the default baseline -------------------------------

def _planner(tmp_path, genes=('genes',)):
    from tests.helpers.engine import toy_workspace
    from tests.helpers.external_sets import declaration
    tmp_path.mkdir(parents=True, exist_ok=True)
    ws = toy_workspace(tmp_path)
    sets = {}
    for name in genes:
        annotation = tmp_path / f'{name}.bed'
        annotation.write_text('chrA\t0\t1000\tgene1\t0\t+\n')
        sets[name] = declaration(annotation, 'gene_set', 'gene_bed', assembly='synth1')

    def plan(measures, **params):
        done = ws.compose(measures, params={'chroms': ['chrA', 'chrB'], 'orientation_track': 'gene_density', **params},
                          external_sets=sets, plan_only=True)
        return done, ws.store.read_receipt(done['run_id'])['how']['params'] if done.get('run_id') else []
    plan.ws = ws
    return plan


def _row(rows, name):
    return next(r for r in rows if r['name'] == name)


def test_the_only_registered_gene_annotation_fills_orientation_gene_sets_and_two_leave_it_empty(tmp_path):
    one = _row(_planner(tmp_path / 'one')(['compartment_sign'])[1], 'orientation_gene_sets')
    assert one['value'] == ['genes'] and one['origin'] == 'rule:external_sets.gene_set'
    two = _row(_planner(tmp_path / 'two', ('genes', 'more'))(['compartment_sign'])[1], 'orientation_gene_sets')
    assert two['value'] == [] and two['origin'] != 'caller'


def test_the_adjacent_step_is_planned_only_with_the_switch_and_an_order_of_conditions(tmp_path):
    plan = _planner(tmp_path)

    def steps(**params):
        done, _ = plan(['compartment_switching'], **params)
        assert done['status'] == 'completed', done.get('errors')
        return [line for line in done['plan'] if 'adjacent_switching' in line]
    assert steps() == []
    assert steps(switch_adjacent=['enabled']) == []                                   # no order: nothing to step along
    assert steps(condition_order=['Control', 'Treatment']) == []                      # an order alone does not turn it on
    [line] = steps(switch_adjacent=['enabled'], condition_order=['Control', 'Treatment'])
    assert 'pairs<-full.switching.compare.pairs' in line


def test_the_switch_reference_axis_reads_the_control_reference_when_the_switch_is_off_and_adjacent_when_it_is_on(tmp_path):
    """An empty list switch is the default reading, not 'a value outside the declared readings ([])' (the card line it caused)."""
    ws_plan = _planner(tmp_path)

    def reading(**params):
        done, _ = ws_plan(['compartment_switching'], **params)
        assert done['status'] == 'completed', done.get('errors')
        rows = [r for r in ws_plan.ws.store.read_receipt(done['run_id'])['how']['readings'] if r['axis'] == 'switch_reference']
        assert len(rows) == 1
        return rows[0]
    off = reading()
    assert off['primary'] == 'reference' and off['chosen_by'] == 'default'
    assert [c['name'] for c in off['companions']] == ['adjacent'] and not off['companions'][0].get('computed')
    on = reading(switch_adjacent=['enabled'], condition_order=['Control', 'Treatment'])
    assert on['primary'] == 'adjacent'


def test_the_ab_ratio_plan_reads_its_baseline_from_the_pooled_control_track_unless_one_is_named(tmp_path):
    done, _ = _planner(tmp_path)(['ab_interaction_ratio'])
    assert done['status'] == 'completed', done.get('errors')
    ratio = next(line for line in done['plan'] if 'contact_ratio_track[ab]' in line)
    assert 'baseline<-reference_track.call.track' in ratio
    assert any(line.startswith('reference_track.pooled.raw') for line in done['plan'])
