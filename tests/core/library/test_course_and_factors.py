"""C-LIB-4 time course, recovery and factor comparison (time-course-endpoints, structure-change-recovery,
treatment-factor-comparison): endpoint readings and the step ruler, the recovered fraction and its denominator, each
factor's effect on its own ruler, a comparison between two non-control conditions, and effect similarity and statistics
operators against scipy / numpy. Tables are written by hand (synthetic) and read through the operators."""
import re

import numpy as np
import pandas as pd
import pytest

from assets.operators._common import read_table
from hicagent.schema import StepContext, StepInput
from tests.helpers.library import context as fresh, defaults as _defaults, operator_module, shipped, write_cooler

LAYERED = shipped()
trajectory_steps, sample_pair_difference = LAYERED.operators['trajectory_steps'], LAYERED.operators['sample_pair_difference']
pair_contrast, factor_comparison, effect_similarity = (LAYERED.operators[n] for n in ('pair_contrast', 'factor_comparison', 'effect_similarity'))


def defaults(name, **changes):
    return _defaults(LAYERED, name, **changes)


ORDER = ['Control', 't20', 't40', 't60']


def course_outputs(tmp_path, readings, difference='abs_difference', ruler='Control'):
    tmp_path = tmp_path / f'run{len(list(tmp_path.glob("run*")))}'
    tmp_path.mkdir(parents=True)
    frame = pd.DataFrame([dict(sample=s, condition=c, value=v) for s, (c, v) in readings.items()])
    frame.to_parquet(tmp_path / 'values.parquet')
    pairs = sample_pair_difference.run(fresh(tmp_path, 'p'), {'values': [StepInput('values', 'metric_table', tmp_path / 'values.parquet', None, {})]},
                                       defaults('sample_pair_difference', value='value', difference=difference))
    obj = StepInput('pairs', 'metric_table', pairs.files['pairs'], None, pairs.facts['pairs'])
    return trajectory_steps.run(fresh(tmp_path, 's'), {'pairs': [obj]},
                                defaults('trajectory_steps', order=ORDER, ruler_condition=ruler))


def course(tmp_path, readings, **kwargs):
    out = course_outputs(tmp_path, readings, **kwargs)
    return (read_table(out.files['endpoints'])[0], read_table(out.files['endpoint_summary'])[0],
            read_table(out.files['sample_values'])[0])


def scales(tmp_path, readings, **kw):
    """(linear points, linear summary row, log2 points, log2 summary row), points indexed by time point."""
    points, summary, _ = course(tmp_path, readings, **kw)
    lin, log = (points[points.scale == k].set_index('time_point') for k in ('linear', 'log2'))
    return lin, summary[summary.scale == 'linear'].iloc[0], log, (summary[summary.scale == 'log2'].iloc[0] if 'log2' in set(summary.scale) else None)


CONTROL = {'C1': ('Control', 4.0), 'C2': ('Control', 4.4), 'C3': ('Control', 3.8)}     # mean 4.0667, pairs 0.2 / 0.4 / 0.6


def test_within_variation_steps_stay_inconclusive_even_when_the_endpoint_exceeds_the_reference_ruler(tmp_path):
    readings = {f'{condition}-{i}': (condition, 4.0 + shift + spread)
                for condition, shift in zip(ORDER, (0.0, 0.4, 0.8, 1.2))
                for i, spread in enumerate((-0.3, 0.0, 0.3))}
    course = course_outputs(tmp_path, readings)
    steps, summary, endpoint = (read_table(course.files[name])[0]
                                for name in ('steps', 'summary', 'endpoint_summary'))
    assert steps.verdict.eq('within_replicate_variation').all()
    assert steps.strength.eq('not_clear').all()
    assert summary.iloc[0]['shape'] == 'no_clear_change'
    assert summary.iloc[0]['strength'] == 'not_clear'
    assert endpoint.endpoint_vs_ruler.eq('beyond_ruler_pairs').all()


def _effect_onset_fraction_and_last_step_against_the_control_fluctuation(tmp_path):
    points, summary, log, _ = scales(tmp_path, {**CONTROL, 't20': ('t20', 3.0), 't40': ('t40', 2.0), 't60': ('t60', 1.0)})
    mean = (4.0 + 4.4 + 3.8) / 3
    assert np.allclose(points.effect, [3.0 - mean, 2.0 - mean, 1.0 - mean])        # the quantity's own unit, linear
    assert np.isclose(points.loc['t20', 'ruler_max'], 0.6) and (points.n_ruler_pairs == 3).all()
    assert list(points.effect_vs_ruler) == ['beyond_ruler_pairs'] * 3 and summary.onset == 't20'
    assert np.isclose(summary.onset_threshold, 0.6)                                # the threshold is the largest control pair
    # the ratio of effects, (t - control) / (endpoint - control): the loop_recovery fraction's form; the endpoint is 1
    assert np.allclose(points.fraction_of_endpoint, [(3.0 - mean) / (1.0 - mean), (2.0 - mean) / (1.0 - mean), 1.0])
    assert points.loc['t20', 'fraction_min'] <= points.loc['t20', 'fraction_of_endpoint'] <= points.loc['t20', 'fraction_max']
    assert (points.fraction_status == 'ok').all()
    # the log2 scale: the fraction is the quotient of the log2 effects, not the ratio of the raw values
    assert np.allclose(log.fraction_of_endpoint, [np.log2(3.0 / mean) / np.log2(1.0 / mean), np.log2(2.0 / mean) / np.log2(1.0 / mean), 1.0])
    # the last step t40 -> t60 (1.0) against the control's largest replicate-pair difference (0.6): still moving
    assert summary.last_step == 't40 -> t60' and np.isclose(summary.last_step_difference, 1.0)
    assert summary.last_step_vs_ruler == 'beyond_ruler_pairs' and 'absolute difference' in summary.scale_unit


def _a_levelled_off_course_has_a_late_onset_and_a_last_step_inside_the_control_fluctuation(tmp_path):
    points, summary, _, _ = scales(tmp_path, {**CONTROL, 't20': ('t20', 3.9), 't40': ('t40', 2.0), 't60': ('t60', 1.8)})
    assert list(points.effect_vs_ruler) == ['within_ruler_pairs', 'beyond_ruler_pairs', 'beyond_ruler_pairs']
    assert summary.onset == 't40'                                                 # t20 is inside the control fluctuation
    assert summary.last_step_vs_ruler == 'within_ruler_pairs'                    # 0.2 against a ruler of 0.6
    assert points.loc['t20', 'fraction_of_endpoint'] < 0.1 and points.loc['t40', 'fraction_of_endpoint'] > 0.9


def _an_endpoint_inside_the_control_fluctuation_makes_the_ratio_unreliable_not_a_number_to_read(tmp_path):
    points, summary, _, _ = scales(tmp_path, {**CONTROL, 't20': ('t20', 4.1), 't40': ('t40', 4.0), 't60': ('t60', 4.3)})
    assert (points.fraction_status == 'unreliable').all() and summary.fraction_status == 'unreliable'
    assert summary.onset == 'none' and summary.endpoint_vs_ruler == 'within_ruler_pairs'


def test_onset_fraction_and_last_step_are_read_against_the_control_fluctuation(tmp_path):
    _effect_onset_fraction_and_last_step_against_the_control_fluctuation(tmp_path / 'a')
    _a_levelled_off_course_has_a_late_onset_and_a_last_step_inside_the_control_fluctuation(tmp_path / 'b')
    _an_endpoint_inside_the_control_fluctuation_makes_the_ratio_unreliable_not_a_number_to_read(tmp_path / 'c')


def _single_sample_time_points_are_weak_evidence_and_no_control_replicate_means_no_ruler(tmp_path):
    points, summary, _, _ = scales(tmp_path, {**CONTROL, 't20': ('t20', 3.0), 't40': ('t40', 2.0), 't60': ('t60', 1.0)})
    assert points.evidence.str.startswith('weak').all() and summary.evidence.startswith('weak')
    assert summary.onset_evidence.startswith('weak')
    points, summary, _, _ = scales(tmp_path, {'C1': ('Control', 4.0), 't20': ('t20', 3.0), 't40': ('t40', 2.0), 't60': ('t60', 1.0)})
    assert (points.effect_vs_ruler == '').all() and (points.n_ruler_pairs == 0).all()
    assert summary.onset == 'no_ruler' and (points.fraction_status == 'no_ruler').all()


def _every_sample_has_its_own_value_with_the_quantity_its_unit_and_the_sample_set(tmp_path):
    readings = {**CONTROL, 't20': ('t20', 3.0), 't40': ('t40', 2.0), 't60': ('t60', 1.0)}
    tmp = tmp_path / 'sv'
    tmp.mkdir(parents=True)
    pd.DataFrame([dict(sample=s, condition=c, value=v) for s, (c, v) in readings.items()]).to_parquet(tmp / 'values.parquet')
    pairs = sample_pair_difference.run(fresh(tmp, 'p'), {'values': [StepInput('values', 'metric_table', tmp / 'values.parquet', None, {})]},
                                       defaults('sample_pair_difference', value='value'))
    obj = StepInput('pairs', 'metric_table', pairs.files['pairs'], None, pairs.facts['pairs'])
    out = trajectory_steps.run(fresh(tmp, 's'), {'pairs': [obj]}, defaults(
        'trajectory_steps', order=ORDER, ruler_condition='Control', quantity='the number of loops a sample calls', value_unit='loops'))
    frame = read_table(out.files['sample_values'])[0]
    assert len(frame) == 6 and set(frame.condition) == set(ORDER)
    assert (frame.quantity == 'the number of loops a sample calls').all() and (frame.value_unit == 'loops').all()
    assert frame.sample_set.nunique() == 1 and frame.sample_set.iloc[0].startswith('6 samples: ') and 'C1' in frame.sample_set.iloc[0]
    assert np.isclose(frame.set_index('sample').loc['t40', 'value'], 2.0)


def test_single_sample_time_points_are_weak_evidence_no_control_replicate_means_no_ruler_and_every_sample_keeps_its_value(tmp_path):
    _single_sample_time_points_are_weak_evidence_and_no_control_replicate_means_no_ruler(tmp_path / 'a')
    _every_sample_has_its_own_value_with_the_quantity_its_unit_and_the_sample_set(tmp_path / 'b')


def _both_scales_are_given_each_naming_its_scale_and_unit_with_the_ruler_on_the_same_scale(tmp_path):
    # the pair table is made on the log2 rule, yet the linear rows are the linear difference of the samples' values and
    # the log2 rows the log2 ratio: change and ruler are on one scale in each
    lin, lin_summary, log, log_summary = scales(
        tmp_path, {**CONTROL, 't20': ('t20', 3.0), 't40': ('t40', 2.0), 't60': ('t60', 1.0)}, difference='abs_log2_ratio')
    mean = (4.0 + 4.4 + 3.8) / 3
    assert 'absolute difference' in lin_summary.scale_unit and 'log2' in log_summary.scale_unit
    assert np.isclose(lin.loc['t60', 'ruler_max'], 0.6) and np.isclose(log.loc['t60', 'ruler_max'], np.log2(4.4 / 3.8))
    assert np.isclose(log.loc['t60', 'effect'], np.log2(1.0 / mean)) and np.isclose(lin.loc['t60', 'effect'], 1.0 - mean)
    assert lin_summary.last_step_agreement == 'same' and log_summary.onset_agreement == 'same'


def _a_count_near_zero_can_conclude_differently_on_the_two_scales_and_the_tables_say_so(tmp_path):
    # control counts 100/120/80, then 60, 40, 20: the last step 40 -> 20 is a linear difference of 20 inside the control
    # pairs (largest 40) and a log2 ratio of 1.0 beyond them (largest 0.585); the onset moves with the scale too
    counts = {'C1': ('Control', 100.0), 'C2': ('Control', 120.0), 'C3': ('Control', 80.0),
              't20': ('t20', 60.0), 't40': ('t40', 40.0), 't60': ('t60', 20.0)}
    lin, lin_summary, log, log_summary = scales(tmp_path, counts)
    assert lin_summary.last_step_vs_ruler == 'within_ruler_pairs' and log_summary.last_step_vs_ruler == 'beyond_ruler_pairs'
    assert lin_summary.onset == 't40' and log_summary.onset == 't20'
    for summary in (lin_summary, log_summary):
        assert summary.last_step_agreement == 'depends_on_scale' and summary.onset_agreement == 'depends_on_scale'
    assert np.isclose(lin_summary.last_step_difference, 20) and np.isclose(lin_summary.ruler_max, 40)
    assert np.isclose(log_summary.last_step_difference, 1.0) and np.isclose(log_summary.ruler_max, np.log2(120 / 80))
    assert np.isclose(lin_summary.onset_threshold, 40) and np.isclose(log_summary.onset_threshold, np.log2(120 / 80))


def _a_quantity_with_a_value_that_is_not_positive_has_the_linear_scale_only(tmp_path):
    slopes = {'C1': ('Control', -1.0), 'C2': ('Control', -1.1), 'C3': ('Control', -0.9),
              't20': ('t20', -0.8), 't40': ('t40', -0.7), 't60': ('t60', -0.6)}
    lin, lin_summary, log, log_summary = scales(tmp_path, slopes)
    assert log_summary is None and log.empty and lin_summary.last_step_agreement == 'one_scale_only'


def _the_fraction_of_the_endpoint_depends_on_the_scale_when_the_ranges_of_the_two_scales_do_not_overlap(tmp_path):
    # a count that falls to a tenth: 61 of 188 -> 19 is three quarters of the endpoint's effect as a difference, half of it
    # as a log2 ratio, whichever control sample is used
    counts = {'C1': ('Control', 224.0), 'C2': ('Control', 169.0), 'C3': ('Control', 171.0),
              't20': ('t20', 61.0), 't40': ('t40', 42.0), 't60': ('t60', 19.0)}
    lin, lin_summary, log, log_summary = scales(tmp_path, counts)
    assert lin.loc['t20', 'fraction_max'] < 1 and log.loc['t20', 'fraction_max'] < lin.loc['t20', 'fraction_min']
    assert lin_summary.fraction_agreement == log_summary.fraction_agreement == 'depends_on_scale'


def _an_endpoint_equal_to_the_control_mean_has_no_point_fraction(tmp_path):
    counts = {'C1': ('Control', 100.), 'C2': ('Control', 120.), 'C3': ('Control', 80.),
              't20': ('t20', 70.), 't40': ('t40', 85.), 't60': ('t60', 100.)}
    linear, summary, logarithmic, log_summary = scales(tmp_path, counts)
    for series, end in [(linear, summary), (logarithmic, log_summary)]:
        assert series['fraction_of_endpoint'].isna().all()
        assert (series['fraction_status'] == 'unreliable').all()
        assert end['endpoint_effect'] == 0


def test_both_scales_are_given_in_their_own_unit_and_a_conclusion_that_depends_on_the_scale_says_so(tmp_path):
    _both_scales_are_given_each_naming_its_scale_and_unit_with_the_ruler_on_the_same_scale(tmp_path / 'a')
    _a_count_near_zero_can_conclude_differently_on_the_two_scales_and_the_tables_say_so(tmp_path / 'b')
    _a_quantity_with_a_value_that_is_not_positive_has_the_linear_scale_only(tmp_path / 'c')
    _the_fraction_of_the_endpoint_depends_on_the_scale_when_the_ranges_of_the_two_scales_do_not_overlap(tmp_path / 'd')
    _an_endpoint_equal_to_the_control_mean_has_no_point_fraction(tmp_path / 'e')


def values(root, readings):
    """One value per sample: {sample: (condition, value)} as the table sample_pair_difference reads."""
    frame = pd.DataFrame([dict(sample=s, condition=c, value=v) for s, (c, v) in readings.items()])
    path = root / 'values.parquet'
    frame.to_parquet(path)
    return StepInput('values', 'metric_table', path, None, {})


# a control with three replicates, then three single-sample time points
READINGS = {'C1': ('Control', 4.0), 'C2': ('Control', 4.4), 'C3': ('Control', 3.8),
            't20': ('t20', 3.0), 't40': ('t40', 2.0), 't60': ('t60', 1.0)}


def step_course(tmp_path, difference, ruler='Control'):
    tmp_path.mkdir(parents=True)
    pairs = sample_pair_difference.run(fresh(tmp_path, 'p'), {'values': [values(tmp_path, READINGS)]},
                                       defaults('sample_pair_difference', value='value', difference=difference))
    obj = StepInput('pairs', 'metric_table', pairs.files['pairs'], None, pairs.facts['pairs'])
    out = trajectory_steps.run(fresh(tmp_path, 's'), {'pairs': [obj]},
                               defaults('trajectory_steps', order=['Control', 't20', 't40', 't60'], ruler_condition=ruler))
    return read_table(out.files['steps'])[0].set_index('step')


def test_a_step_and_the_control_pairs_are_on_one_scale_with_the_unit_named_and_a_single_sample_step_has_no_verdict(tmp_path):
    steps = step_course(tmp_path / "s0", 'abs_log2_ratio')
    assert set(steps.difference_unit) == {'absolute log2 ratio (|log2(b/a)|, unitless)'}
    # the control's three replicate pairs: |log2(4.4/4.0)|, |log2(3.8/4.0)|, |log2(3.8/4.4)|
    pairs = [abs(np.log2(b / a)) for a, b in ((4.0, 4.4), (4.0, 3.8), (4.4, 3.8))]
    assert np.allclose(steps.ruler_min, min(pairs)) and np.allclose(steps.ruler_max, max(pairs))
    assert (steps.n_ruler_pairs == 3).all() and (steps.ruler_condition == 'Control').all()
    # step 2 (t20 -> t40, single samples): one sample pair, |log2(2.0/3.0)|, the same scale as the ruler
    assert np.isclose(steps.loc[2, 'step_difference'], abs(np.log2(2.0 / 3.0))) and steps.loc[2, 'n_step_pairs'] == 1
    assert steps.loc[2, 'step_vs_ruler'] == 'beyond_ruler_pairs'
    # step 1 is the control (three replicates, mean 4.067) to t20: the difference of every Control-t20 pair, averaged
    assert steps.loc[1, 'n_step_pairs'] == 3
    steps = step_course(tmp_path / "s1", 'abs_difference')
    assert set(steps.difference_unit) == {'absolute difference (the unit of the quantity)'}
    assert np.isclose(steps.loc[2, 'step_difference'], 1.0)             # |2.0 - 3.0|
    assert np.isclose(steps.ruler_max.iloc[0], 0.6)                     # |3.8 - 4.4|, linear, not log2
    # the plain change of the means is linear in the quantity's unit, its log2 ratio beside it
    assert np.isclose(steps.loc[2, 'change'], -1.0) and np.isclose(steps.loc[2, 'change_log2'], np.log2(2.0 / 3.0))
    steps = step_course(tmp_path / "s2", 'abs_log2_ratio')
    assert steps.loc[2, 'call'] in ('no_replicates', 'not_evaluable')
    assert not np.isnan(steps.loc[2, 'ruler_max']) and steps.loc[2, 'step_vs_ruler'] != ''
    steps = step_course(tmp_path / "s3", 'abs_log2_ratio', ruler=None)
    assert steps.ruler_condition.eq('').all() and steps.ruler_min.isna().all() and steps.step_vs_ruler.eq('').all()
    assert not steps.step_difference.isna().any()                       # the step's own difference is still listed


# ---- recovered fraction and its denominator ---------------------------------------------------------------------

recover = operator_module('recovery_range').recover
CONDITIONS = ('control', 'treated', 'washout')


def recovery_table(values, **extra):
    return pd.DataFrame([dict(sample=s, condition=c, q=v, **extra) for s, c, v in values])


def test_the_recovered_fraction_is_given_against_the_denominator_and_its_ruler_by_group(tmp_path):
    big = recovery_table([('c1', 'control', 10.), ('c2', 'control', 10.4), ('t1', 'treated', 4.), ('t2', 'treated', 4.2),
                          ('w1', 'washout', 8.), ('w2', 'washout', 8.4)])
    row = recover(big, 'q', CONDITIONS)[1][0]
    assert row['recovery_fraction_of_means'] == pytest.approx((8.2 - 4.1) / (10.2 - 4.1))        # (recovery - treated) / (control - treated)
    assert row['denominator'] == pytest.approx(10.2 - 4.1) and row['ruler_max'] == pytest.approx(0.4) and row['n_ruler_pairs'] == 1
    assert (row['denominator_vs_ruler'], row['fraction_status']) == ('beyond_ruler_pairs', 'ok')
    # a loss within the control replicates' own difference still has a fraction, marked unreliable
    small = recovery_table([('c1', 'control', 10.), ('c2', 'control', 11.), ('t1', 'treated', 9.8), ('t2', 'treated', 9.9),
                            ('w1', 'washout', 10.4), ('w2', 'washout', 10.6)])
    row = recover(small, 'q', CONDITIONS)[1][0]
    assert np.isfinite(row['recovery_fraction_of_means']) and abs(row['denominator']) < row['ruler_max']
    assert (row['denominator_vs_ruler'], row['fraction_status']) == ('within_ruler_pairs', 'unreliable')
    # one control replicate in a group (insulation at one replicate's own positions): the ruler is the pair table's
    single = pd.DataFrame([dict(positions_from='c1', sample=s, condition=c, q=v) for s, c, v in
                           [('c2', 'control', 0.50), ('t1', 'treated', 0.20), ('t2', 'treated', 0.22),
                            ('w1', 'washout', 0.45), ('w2', 'washout', 0.47)]])
    pairs = pd.DataFrame([dict(pair='within_reference', abs_delta=0.04), dict(pair='across', abs_delta=0.3)])
    _, summary, groups = recover(single, 'q', CONDITIONS, pairs)
    assert groups == ['positions_from'] and summary[0]['ruler_max'] == 0.04 and summary[0]['n_ruler_pairs'] == 1
    assert summary[0]['fraction_status'] == 'ok' and recover(single, 'q', CONDITIONS)[1][0]['fraction_status'] == 'no_ruler'
    # groups (here two window sizes) are read apart: one summary each, all 8 x 2 sample combinations
    both = pd.concat([recovery_table([('c1', 'control', 10.), ('c2', 'control', 10.2), ('t1', 'treated', 4.), ('t2', 'treated', 4.1),
                                      ('w1', 'washout', 9.), ('w2', 'washout', 9.1)], window_bp=w) for w in (200000, 500000)])
    combos, summary, groups = recover(both, 'q', CONDITIONS)
    assert groups == ['window_bp'] and len(summary) == 2 and len(combos) == 16


# ---- factor comparison -----------------------------------------------------------------------------------------

FACTORS = ['Control', 'A', 'B', 'C']
CONTROL3 = lambda a, b, c: {'C1': ('Control', a), 'C2': ('Control', b), 'C3': ('Control', c)}


def endpoints(root, key, readings):
    """The endpoints table of trajectory_steps for one quantity, wired the way a template does."""
    root = root / key
    root.mkdir(parents=True)
    pd.DataFrame([dict(sample=s, condition=c, value=v) for s, (c, v) in readings.items()]).to_parquet(root / 'values.parquet')
    pairs = sample_pair_difference.run(fresh(root, 'p'), {'values': [StepInput('values', 'metric_table', root / 'values.parquet', None, {})]},
                                       defaults('sample_pair_difference', value='value', difference='abs_difference'))
    obj = StepInput('pairs', 'metric_table', pairs.files['pairs'], None, pairs.facts['pairs'])
    out = trajectory_steps.run(fresh(root, 's'), {'pairs': [obj]},
                               defaults('trajectory_steps', order=FACTORS, ruler_condition='Control', result_key=key))
    return StepInput('endpoints', 'metric_table', out.files['endpoints'], None, out.facts['endpoints'])


def compare(root, quantities, **params):
    tables = [endpoints(root, key, readings) for key, readings in quantities.items()]
    out = factor_comparison.run(fresh(root, 'f'), {'endpoints': tables}, defaults('factor_comparison', **params))
    return {k: read_table(v)[0] for k, v in out.files.items()}


def two_quantities(root, **params):
    """A and C fall alike on both quantities, B moves q1 a little (control replicates 10 / 10.5 / 9.5: the ruler is 1.0)."""
    return compare(root, {
        'q1': {**CONTROL3(10, 10.5, 9.5), 'a1': ('A', 4), 'a2': ('A', 4.2), 'b1': ('B', 7.5), 'b2': ('B', 7.7), 'c1': ('C', 4.1), 'c2': ('C', 3.9)},
        'q2': {**CONTROL3(20, 21, 19), 'a1': ('A', 10), 'a2': ('A', 10.4), 'b1': ('B', 20.3), 'b2': ('B', 20.5), 'c1': ('C', 10.2), 'c2': ('C', 9.8)}},
        **params)


def test_effects_are_signed_in_rulers_alike_conditions_join_first_and_a_zero_endpoint_effect_does_not_stop_the_course(tmp_path):
    got = two_quantities(tmp_path / 'a')
    e = got['effects']
    a = e[(e.quantity == 'q1') & (e.condition == 'A')].iloc[0]
    assert (a['used'], a['scale']) == ('log2', 'log2') and a['effect'] < 0 and a['effect_over_ruler'] < -1
    assert e[(e.quantity == 'q2') & (e.condition == 'B')].iloc[0][['effect', 'effect_over_ruler']].gt(0).all()     # small, within the ruler, still signed
    assert 'log2 ratio (signed)' in set(e['unit']) and not any(u.startswith('absolute') for u in e['unit'])
    s = got['similarity'].set_index(['condition_a', 'condition_b'])
    assert s.loc[('A', 'C'), 'cosine'] > 0.99 and s.loc[('A', 'B'), 'cosine'] < s.loc[('A', 'C'), 'cosine'] and (got['similarity'].n_quantities == 2).all()
    ruler = got['dendrogram'][got['dendrogram'].weighting == 'ruler']
    assert {ruler.iloc[0]['left'], ruler.iloc[0]['right']} == {'A', 'C'} and len(ruler) == 2                      # A and C join first, B last
    assert np.isclose(s.loc[('A', 'C'), 'join_height'], ruler.iloc[0]['height'])
    assert got['ratios'].empty                                                                                    # no denominator is guessed
    # the catch: an endpoint sample equal to a control sample (effect exactly 0 for that combination) had no fraction and failed the course
    table = read_table(endpoints(tmp_path / 'b', 'q', {**CONTROL3(10, 10.5, 9.5), 'a1': ('A', 4), 'a2': ('A', 4.2), 'b1': ('B', 7.5), 'b2': ('B', 7.7),
                                                      'c1': ('C', 10), 'c2': ('C', 9)}).path)[0]
    assert set(table['time_point']) == {'A', 'B', 'C'} and table['fraction_of_endpoint'].notna().all()


def test_ranking_marks_the_neighbours_it_cannot_tell_apart_and_the_ratio_names_its_denominator_and_unreliable_ones(tmp_path):
    got = two_quantities(tmp_path / 'a', ratio_denominator='A')
    r = got['ranking']
    comp = r[r.quantity == 'composite'].sort_values('rank')
    assert list(comp.condition)[-1] == 'B'                                          # the weakest effect is last
    top = comp.iloc[0]
    assert top['condition'] in ('A', 'C') and bool(top['tied_with_next']) and top['gap_to_next'] < 1       # A and C: under one ruler apart
    q1 = r[r.quantity == 'q1'].sort_values('rank')
    assert q1['rank'].tolist() == [1, 2, 3] and q1.n_quantities.eq(1).all()
    ratios = got['ratios']
    assert set(ratios.denominator) == {'A'} and set(ratios[ratios.quantity == 'q1'].scale) == {'linear', 'log2'}
    linear = ratios[(ratios.quantity == 'q1') & (ratios.scale == 'linear')].set_index('condition')
    mean = (10 + 10.5 + 9.5) / 3
    assert np.isclose(linear.loc['C', 'ratio'], (4.0 - mean) / (4.1 - mean)) and linear.loc['C', 'status'] == 'ok'
    # B's effect on q2 is within the control replicates' ruler: with B as the denominator its ratios are unreliable
    within = two_quantities(tmp_path / 'b', ratio_denominator='B')['ratios']
    assert within[(within.quantity == 'q2') & (within.scale == 'linear')].status.str.startswith('unreliable').all()
    assert 'composite' in set(within.quantity)


def test_a_pair_with_a_high_cosine_lists_the_quantities_it_moves_in_the_opposite_direction(tmp_path):
    """A and C fall alike on two quantities with a huge effect in rulers and move the third in opposite directions."""
    got = compare(tmp_path, {
        'q1': {'C1': ('Control', 100), 'C2': ('Control', 101), 'C3': ('Control', 99), 'a1': ('A', 40), 'a2': ('A', 41), 'c1': ('C', 42), 'c2': ('C', 41),
               'b1': ('B', 70), 'b2': ('B', 71)},
        'q2': {**CONTROL3(50, 50.5, 49.5), 'a1': ('A', 20), 'a2': ('A', 21), 'c1': ('C', 21), 'c2': ('C', 22), 'b1': ('B', 33), 'b2': ('B', 34)},
        'q3': {**CONTROL3(10, 10.5, 9.5), 'a1': ('A', 14), 'a2': ('A', 14.2), 'c1': ('C', 6), 'c2': ('C', 6.2), 'b1': ('B', 11.8), 'b2': ('B', 12)}})
    pair = got['similarity'].set_index(['condition_a', 'condition_b']).loc[('A', 'C')]
    assert pair['cosine'] > 0.9 and (pair['n_same'], pair['n_opposite']) == (2, 1) and 'q3' in pair['differs_in']
    each = got['similarity_by_quantity']
    mine = each[(each.condition_a == 'A') & (each.condition_b == 'C')].set_index('quantity')
    assert mine.loc['q3', 'agreement'] == 'opposite direction' and mine.loc['q1', 'agreement'] == 'same direction'
    assert abs(mine['share_of_dot'].sum() - 1) < 1e-9 and mine.loc['q3', 'share_of_dot'] < 0 < mine.loc['q1', 'share_of_dot']
    assert len(each) == 3 * len(got['similarity']) and set(got['dendrogram'].weighting) == {'ruler', 'pattern'}
    assert got['similarity']['cosine_pattern'].notna().all()


# ---- a comparison between two non-control conditions ------------------------------------------------------------

def test_two_treatments_are_judged_by_the_same_rule_as_against_the_control(tmp_path):
    # control C and treatments A, B (alike) and D (far from both)
    readings = {'C1': ('C', 10.0), 'C2': ('C', 10.4), 'A1': ('A', 6.0), 'A2': ('A', 6.3), 'B1': ('B', 6.1), 'B2': ('B', 6.4),
                'D1': ('D', 2.0), 'D2': ('D', 2.2)}

    def pairs_of(name):
        frame = pd.DataFrame([dict(sample=s, condition=c, value=v) for s, (c, v) in readings.items()])
        frame.to_parquet(tmp_path / f'{name}.parquet')
        out = sample_pair_difference.run(fresh(tmp_path, name), {'values': [StepInput('values', 'metric_table', tmp_path / f'{name}.parquet', None, {})]},
                                         defaults('sample_pair_difference', value='value', difference='abs_difference'))
        return StepInput('pairs', 'metric_table', out.files['pairs'], None, {})

    def judge(name, reference, **changes):
        ctx = fresh(tmp_path, 'pc-' + name)
        out = pair_contrast.run(ctx, {'pairs': [pairs_of(name)]}, defaults('pair_contrast', value='difference', reference_condition=reference, **changes))
        return ctx, read_table(out.files['contrast'])[0]

    ctx, contrast = judge('with', 'C', between=['A', 'B', 'D'])
    between = read_table(ctx.staging / 'result/pair_contrast/between.parquet')[0].set_index(['reference_condition', 'condition'])
    assert set(between.index) == {('A', 'B'), ('A', 'D'), ('B', 'D')}                       # each pair once; the control is in none
    assert between.loc[('A', 'B'), 'verdict'] == 'within_replicate_variation'               # replicate pairs 0.3, across 0.1-0.4
    assert between.loc[('A', 'D'), 'verdict'] == 'beyond_replicate_variation'
    assert between.loc[('A', 'D'), 'margin'] > 0 and between.loc[('A', 'D'), 'n_within_reference'] == 1
    # the same row as comparing D against A as the control, and the verdicts against the control do not change
    row = judge('solo', 'A')[1].set_index('condition').loc['D']
    for column in ('verdict', 'margin', 'noise', 'strength', 'across_min', 'within_reference_max', 'within_condition_max'):
        assert row[column] == between.loc[('A', 'D'), column] or (pd.isna(row[column]) and pd.isna(between.loc[('A', 'D'), column]))
    plain_ctx, plain = judge('plain', 'C')
    assert contrast.equals(plain) and not (plain_ctx.staging / 'result/pair_contrast/between.parquet').exists()
    # conditions the table does not hold leave no table
    unknown_ctx, _ = judge('unknown', 'C', between=['A', 'ZZ'])
    assert not (unknown_ctx.staging / 'result/pair_contrast/between.parquet').exists()


# ---- effect similarity ------------------------------------------------------------------------------------------

def similarity_values(tmp_path, effects, noise=0.05, n_objects=60, seed=0, replicates=2, extra=None):
    """Control C (per object 2..8) and treated conditions with the given per-object effects; each sample its mean plus noise."""
    rng = np.random.default_rng(seed)
    base = np.linspace(2, 8, n_objects)
    rows = [dict(feature_id=f'f{i}', sample=f'{condition}_{k}', condition=condition, metric='center_oe', value=v)
            for condition, vec in {'C': np.zeros(n_objects), **effects}.items() for k in range(1, replicates + 1)
            for i, v in enumerate(base + vec + rng.normal(0, noise, n_objects))]
    path = tmp_path / 'values.parquet'
    pd.DataFrame(rows + (extra or [])).to_parquet(path)
    return StepInput('values', 'feature_values', path, None, {})


def similarity(tmp_path, effects, name='es', extra=None, replicates=2, **changes):
    tmp_path.mkdir(parents=True, exist_ok=True)
    obj = similarity_values(tmp_path, effects, replicates=replicates, extra=extra)
    out = effect_similarity.run(fresh(tmp_path, name), {'values': [obj]}, defaults('effect_similarity', reference_condition='C', **changes))
    return read_table(out.files['similarity'])[0].set_index(['condition_a', 'condition_b'])


def test_effect_similarity_is_the_correlation_of_effect_vectors_and_the_size_ratio_with_the_replicate_agreement_beside_it(tmp_path):
    rng = np.random.default_rng(1)
    pattern = rng.normal(0, 1, 60)
    table = similarity(tmp_path, {'A': -1.0 * pattern, 'B': -2.0 * pattern, 'D': rng.normal(0, 1, 60)})
    ab = table.loc[('A', 'B')]
    assert ab.r > 0.99 and ab.n_objects == 60 and ab.reading == 'as_alike_as_replicates'
    assert ab.magnitude_ratio == pytest.approx(2.0, rel=0.05) and ab.slope_b_on_a == pytest.approx(2.0, rel=0.05)
    assert ab.r_replicates_a_min > 0.9 and ab.n_replicate_pairs_a == 1
    ad = table.loc[('A', 'D')]
    assert abs(ad.r) < 0.4 and ad.reading == 'less_alike_than_replicates'             # an unrelated pattern is less alike than the replicates
    assert list(table.index) == [('A', 'B'), ('A', 'D'), ('B', 'D')]                  # each pair once, in the order of the conditions
    # opposite effects correlate negatively
    opposite = similarity(tmp_path / 'o', {'A': pattern, 'B': -pattern}, name='o').loc[('A', 'B')]
    assert opposite.r < -0.99 and opposite.slope_b_on_a == pytest.approx(-1.0, rel=0.05)
    # one sample per condition: no replicate ruler
    single = similarity(tmp_path / 's', {'A': pattern, 'B': pattern}, name='s', replicates=1).loc[('A', 'B')]
    assert single.r > 0.9 and single.reading == 'no_replicate_ruler' and np.isnan(single.r_replicates_a_min)
    # log2 ratio effects, and a filter that leaves another metric's huge values out
    small = np.random.default_rng(4).normal(0, 0.3, 60)
    extra = [dict(feature_id=f'f{i}', sample='C_1', condition='C', metric='other', value=1e6) for i in range(60)]
    row = similarity(tmp_path / 'l', {'A': small, 'B': small * 3}, name='l', extra=extra, effect='log2_ratio', filter={'metric': 'center_oe'}).iloc[0]
    assert row.effect == 'log2_ratio' and row.r > 0.9 and np.isfinite(row.magnitude_ratio)
    # a missing control or a missing key column stops the step instead of reading nothing
    (tmp_path / 'e').mkdir()
    obj = similarity_values(tmp_path / 'e', {'A': np.zeros(60), 'B': np.zeros(60)})
    with pytest.raises(ValueError, match='control condition Z has no sample'):
        effect_similarity.run(fresh(tmp_path / 'e', 'z'), {'values': [obj]}, defaults('effect_similarity', reference_condition='Z'))
    with pytest.raises(ValueError, match='no column'):
        effect_similarity.run(fresh(tmp_path / 'e', 'k'), {'values': [obj]}, defaults('effect_similarity', reference_condition='C', key=['nope']))


# ---- compartment-label replicate comparison (the function compartment_compare uses) ---------------------------------------------------------------------

def test_pc1_repeat_comparison_aligns_the_bins_by_coordinate_and_parameterizes_the_zero_bin():
    pc1 = operator_module('pc1_repeat_comparison')
    axis = pd.DataFrame({'chrom': 'chrToy', 'start': np.arange(5) * 10, 'end': (np.arange(5) + 1) * 10})
    a = axis.assign(E1=[-2., 0., 1., 3., np.nan])
    b = axis.assign(E1=[-1., -1., 2., 4., 8.]).iloc[::-1]                          # the same bins in the opposite order
    result = pc1.compare(a, b)
    assert result['r'] == np.corrcoef([-2., 0., 1., 3.], [-1., -1., 2., 4.])[0, 1] and result['n_valid'] == 4
    assert result['label_difference'] == .25                                      # the bin at exactly 0 is counted as A, so one of four differs
    assert pc1.compare(a, b, 'B')['label_difference'] == 0 and pc1.compare(a, b, 'exclude')['n_valid'] == 3
    assert pc1.compare(a, b.assign(chrom='Toy')) == result
    with pytest.raises(ValueError, match='chrToy.*chrOther'):
        pc1.compare(a, b.assign(chrom='chrOther'))
    with pytest.raises(ValueError, match='Insufficient common'):
        pc1.compare(a.iloc[:2], b)
    with pytest.raises(ValueError, match='Insufficient common'):
        pc1.compare(a, b.assign(E1=np.nan))
