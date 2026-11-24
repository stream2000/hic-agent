"""The measure summary (stage 3, S3-3): `operators/measure_summary.py` reads a measure's delivered tables through its `summary:` row
specs and writes `levels` and `contrasts`. Nothing wires it yet. These tests hold the function to the generic properties of
stage-3 DESIGN §6 on small synthetic tables: P1 row-kind purity, P2 one value per independent unit, P3 label and order
invariance, P4 antisymmetry, P5 an honest p, P8 every declared reading delivered, P10 BH inside a family, P12 a computed reading has
rows and a listed one none, P13 leave-out, P14 a scoped target's rows are exactly the overlapping rows; and by hand the unit that
follows the table, strata, pairs, quality, today's verdict columns and the step itself. Synthetic data only."""
import ast
import math
import sys

import numpy as np
import pandas as pd
import pytest

from assets.operators import measure_summary as ms
from hicagent.schema import StepContext, StepInput
from tests.helpers.library import context as fresh, defaults as _defaults, shipped
from tests.helpers.library_tree import REPO

ROW = {'table': 'saddle/strength.tsv', 'where': {'metric': 'strength'}, 'value': 'value', 'by': ['condition']}
SUMMARY = {'rows': [ROW]}


def strength(ctl, trt, metric='strength', other=None, table=None):
    """One row per sample: control samples c1.., treated t1.. (`other`: a third condition's values, o1..)."""
    rows = [(f'c{i + 1}', 'Ctl', metric, v) for i, v in enumerate(ctl)] + [(f't{i + 1}', 'Trt', metric, v) for i, v in enumerate(trt)]
    rows += [(f'o{i + 1}', 'Oth', metric, v) for i, v in enumerate(other or [])]
    return pd.DataFrame(rows, columns=['sample', 'condition', 'metric', 'value'])


def run(frame, summary=SUMMARY, **params):
    params.setdefault('reference_condition', 'Ctl')
    return ms.summarize({'saddle/strength.tsv': frame}, summary, measure='m', **params)


def one(frame, **params):
    levels, contrasts = run(frame, **params)
    assert len(contrasts) == 1, contrasts
    return levels, contrasts.iloc[0]


def flags(row):
    return set(x for x in str(row['flags']).split(';') if x)


# --------------------------------------------------------------------------------------- the unit follows the table


def test_one_value_per_sample_gets_the_exact_rank_sum_over_samples_with_its_levels_and_floor():
    levels, row = one(strength([1, 2, 3, 4], [5, 6, 7, 8]))
    assert row['test'] == 'rank_sum_samples' and row['unit'] == 'replicates' and row['design'] == 'replicated'
    assert row['p'] == pytest.approx(2 / 70) and row['p_floor'] == pytest.approx(2 / 70) and (row['n_ref'], row['n_cond']) == (4, 4)
    assert row['effect'] == 4.0 and row['effect_kind'] == 'difference' and row['n_assignments'] == 70 and bool(row['exact'])
    assert (row['m'], row['q']) == (1, row['p'])          # a genome-wide quantity is one test: uncorrected
    assert row['test_chosen_by'] == 'default' and row['reference'] == 'Ctl' and row['condition'] == 'Trt'
    by = levels.set_index('condition')
    assert by.loc['Ctl', 'value'] == 2.5 and by.loc['Trt', 'value'] == 6.5 and by.loc['Trt', 'n'] == 4
    assert by.loc['Ctl', 'samples'] == 'c1;c2;c3;c4' and by.loc['Trt', 'sample_values'] == 't1=5;t2=6;t3=7;t4=8'
    assert (by.loc['Ctl', 'value_low'], by.loc['Ctl', 'value_high']) == (1.0, 4.0) and set(levels['row_kind']) == {'metric=strength'}
    assert 'p_floor_above_alpha' not in flags(row)


def test_two_or_fewer_samples_on_a_side_give_no_p_and_the_mechanical_flags():
    _, row = one(strength([1, 2], [5, 6]))
    assert row['test'] == 'none' and row['p'] == '' and row['q'] == '' and row['ci_low'] == ''
    assert {'n_too_small_for_test', 'outside_replicate_range'} <= flags(row)
    assert row['effect'] == 4.0 and row['p_floor'] == pytest.approx(1 / 3)
    _, row = one(strength([1, 2, 3], [5]))
    assert row['p'] == '' and {'single_sample_side', 'n_too_small_for_test'} <= flags(row)
    _, row = one(strength([1, 4], [2, 3]))
    assert 'within_replicate_range' in flags(row)


def test_a_position_table_is_tested_over_positions_and_says_so_with_the_replicate_test_beside_it():
    rng = np.random.default_rng(3)
    rows = [(f'{c}{i}', cond, pos, 10.0 + (3.0 if cond == 'Trt' else 0.0) + i * 0.01 + rng.normal(0, 0.5))
            for cond, c in (('Ctl', 'c'), ('Trt', 't')) for i in range(3) for pos in range(500)]
    positions = pd.DataFrame(rows, columns=['sample', 'condition', 'pos', 'score'])
    per_sample = positions.groupby(['sample', 'condition'], as_index=False)['score'].mean().rename(columns={'score': 'value'}).assign(metric='strength')
    summary = {'rows': [ROW], 'positions': {'table': 'positions.tsv', 'value': 'score', 'by': ['pos']}}
    levels, contrasts = ms.summarize({'saddle/strength.tsv': per_sample, 'positions.tsv': positions}, summary, measure='m',
                                     reference_condition='Ctl')
    main = contrasts[contrasts['reading'] == 'primary'].iloc[0]
    assert main['test'] == 'rank_sum_positions' and main['unit'] == 'positions of pooled maps'
    assert (main['n_ref'], main['n_cond']) == (500, 500) and main['p'] < 1e-100         # P2's contrast: positions are not replicates
    assert 'unit_positions_not_replicates' in flags(main)
    beside = contrasts[contrasts['reading'] == 'test:replicate_permutation'].iloc[0]
    assert beside['unit'] == 'replicates' and (beside['n_ref'], beside['n_cond']) == (3, 3) and beside['p'] == pytest.approx(0.10)
    assert 'p_floor_above_alpha' in flags(beside)
    by = levels.set_index('condition')
    assert by.loc['Trt', 'n'] == 3 and by.loc['Trt', 'n_positions'] == 't0=500;t1=500;t2=500'       # P2: n counts samples


def test_a_positions_condition_value_is_the_mean_over_the_samples_finite_there_and_two_samples_still_get_the_test_with_flags():
    positions = pd.DataFrame([('c1', 'Ctl', p, v) for p, v in enumerate([1, 2, 3, 4, 5])]
                             + [('c2', 'Ctl', p, v) for p, v in enumerate([3, 4, np.nan, 6, 7])]
                             + [('t1', 'Trt', p, v) for p, v in enumerate([11, 12, 13, 14, 15])]
                             + [('t2', 'Trt', p, v) for p, v in enumerate([13, 14, 15, 16, 17])], columns=['sample', 'condition', 'pos', 'score'])
    frame = positions.groupby(['sample', 'condition'], as_index=False)['score'].mean().rename(columns={'score': 'value'}).assign(metric='strength')
    summary = {'rows': [ROW], 'positions': {'table': 'positions.tsv', 'value': 'score', 'by': ['pos']}}
    _, contrasts = ms.summarize({'saddle/strength.tsv': frame, 'positions.tsv': positions}, summary, measure='m', reference_condition='Ctl')
    row = contrasts.iloc[0]
    assert len(contrasts) == 1 and row['test'] == 'rank_sum_positions' and (row['n_ref'], row['n_cond']) == (4, 5)   # position 2 is not finite in c2
    assert row['effect'] == pytest.approx(14.0 - 4.0)          # the positions finite in both control samples: 0, 1, 3, 4 -> 2, 3, 5, 6
    assert {'unit_positions_not_replicates', 'n_too_small_for_test'} <= flags(row)


def test_a_table_of_sample_pairs_gets_the_distance_permutation_and_flags_only_at_two_per_side():
    names = {'Ctl': ['c1', 'c2', 'c3'], 'Trt': ['t1', 't2', 't3']}
    pairs = []
    for cond, members in names.items():
        for i, a in enumerate(members):
            for b in members[i + 1:]:
                pairs.append((a, cond, b, cond, 0.1))
    for a in names['Ctl']:
        for b in names['Trt']:
            pairs.append((a, 'Ctl', b, 'Trt', 0.9))
    table = pd.DataFrame(pairs, columns=['sample_a', 'condition_a', 'sample_b', 'condition_b', 'difference'])
    summary = {'rows': [{'table': 'pairs.tsv', 'value': 'difference', 'by': ['condition']}]}
    levels, contrasts = ms.summarize({'pairs.tsv': table}, summary, measure='m', reference_condition='Ctl')
    row = contrasts.iloc[0]
    assert row['test'] == 'distance_permutation' and row['p'] == pytest.approx(2 / 20) and row['effect'] == pytest.approx(0.8)
    assert levels.set_index('condition').loc['Ctl', 'value'] == pytest.approx(0.1) and levels['n'].tolist() == [3, 3]
    small = table[~table[['sample_a', 'sample_b']].isin(['c3', 't3']).any(axis=1)]
    _, contrasts = ms.summarize({'pairs.tsv': small}, summary, measure='m', reference_condition='Ctl')
    assert contrasts.iloc[0]['p'] == '' and 'n_too_small_for_test' in flags(contrasts.iloc[0])


def test_a_table_of_cross_condition_pairs_only_gets_the_mean_of_the_pairs_ending_in_each_condition_not_a_blank():
    pairs = [(a, 'Ctl', b, 'Trt', 0.1 * (i + 1)) for i, (a, b) in enumerate((a, b) for a in ('c1', 'c2') for b in ('t1', 't2'))]
    table = pd.DataFrame(pairs, columns=['sample_a', 'condition_a', 'sample_b', 'condition_b', 'difference'])
    summary = {'rows': [{'table': 'pairs.tsv', 'value': 'difference', 'by': ['condition_b']}]}
    levels, _ = ms.summarize({'pairs.tsv': table}, summary, measure='m', reference_condition='Ctl')
    by = levels.set_index('condition')
    assert by.loc['Trt', 'value'] == pytest.approx(0.25) and 'across_pairs' in flags(by.loc['Trt'])
    assert by.loc['Ctl', 'value'] == '' and 'no_pairs_of_this_condition' in flags(by.loc['Ctl'])


def test_a_table_of_cross_condition_pairs_only_gets_the_mean_of_the_pairs_ending_in_each_condition_not_a_blank():
    pairs = [(a, 'Ctl', b, 'Trt', 0.1 * (i + 1)) for i, (a, b) in enumerate((a, b) for a in ('c1', 'c2') for b in ('t1', 't2'))]
    table = pd.DataFrame(pairs, columns=['sample_a', 'condition_a', 'sample_b', 'condition_b', 'difference'])
    summary = {'rows': [{'table': 'pairs.tsv', 'value': 'difference', 'by': ['condition_b']}]}
    levels, _ = ms.summarize({'pairs.tsv': table}, summary, measure='m', reference_condition='Ctl')
    by = levels.set_index('condition')
    assert by.loc['Trt', 'value'] == pytest.approx(0.25) and 'across_pairs' in flags(by.loc['Trt'])
    assert by.loc['Ctl', 'value'] == '' and 'no_pairs_of_this_condition' in flags(by.loc['Ctl'])


def test_a_paired_design_is_the_sign_flip_test_on_the_declared_pairs():
    ctl, trt = [10, 11, 12, 13, 14], [11.5, 12.7, 14.1, 14.9, 16.2]
    design = {'comparisons': [{'reference': 'Ctl', 'condition': 'Trt', 'design': 'paired',
                               'pairs': [[f't{i + 1}', f'c{i + 1}'] for i in range(5)]}]}
    _, row = one(strength(ctl, trt), design=design)
    assert row['test'] == 'sign_flip' and row['unit'] == 'sample pairs' and row['design'] == 'paired'
    assert row['p'] == pytest.approx(2 / 32) and row['p_floor'] == pytest.approx(2 / 32) and row['n_ref'] == 5
    assert 'p_floor_above_alpha' in flags(row)                   # 0.0625 is above alpha
    short = {'comparisons': [{**design['comparisons'][0], 'pairs': design['comparisons'][0]['pairs'][:2]}]}
    _, row = one(strength(ctl, trt), design=short)
    assert row['p'] == '' and 'n_too_small_for_test' in flags(row) and 'declared_pairs_partial' in flags(row)


def test_strata_give_one_row_per_stratum_and_a_combined_van_elteren_row():
    ctl, trt = [1, 2, 3, 4, 5, 6, 7], [5, 6, 7, 8, 9, 10, 11, 12]
    cohort = {**{f'c{i}': 'one' for i in (1, 2, 3, 4)}, **{f'c{i}': 'two' for i in (5, 6, 7)},
              **{f't{i}': 'one' for i in (1, 2, 3, 4)}, **{f't{i}': 'two' for i in (5, 6, 7, 8)}}
    design = {'comparisons': [{'reference': 'Ctl', 'condition': 'Trt', 'design': 'replicated', 'strata': cohort}]}
    levels, contrasts = run(strength(ctl, trt), design=design)
    by = contrasts.set_index('stratum')
    assert set(by.index) == {'one', 'two', ''}
    assert by.loc['', 'test'] == 'van_elteren' and by.loc['one', 'test'] == 'rank_sum_samples'
    assert (by.loc['one', 'n_ref'], by.loc['one', 'n_cond']) == (4, 4) and (by.loc['two', 'n_ref'], by.loc['two', 'n_cond']) == (3, 4)
    assert by.loc['', 'n_assignments'] == math.comb(8, 4) * math.comb(7, 3)
    assert by.loc['one', 'p'] == pytest.approx(2 / 70) and by.loc['two', 'p'] == pytest.approx(2 / math.comb(7, 3))
    assert set(levels['stratum']) == {'', 'one', 'two'} and levels[(levels['condition'] == 'Trt') & (levels['stratum'] == 'two')]['n'].iloc[0] == 4
    # a sample with no cohort forms its own stratum and is said
    cohort.pop('t1')
    _, contrasts = run(strength(ctl, trt), design={'comparisons': [{**design['comparisons'][0], 'strata': cohort}]})
    assert 'unstratified_samples' in flags(contrasts[contrasts['stratum'] == ''].iloc[0])


def test_a_pinned_test_replaces_the_default_and_says_who_chose_it():
    frame = strength([1, 2, 3, 4], [5, 6, 7, 8])
    levels, contrasts = run(frame, summary={**SUMMARY, 'test': {'pin': 'replicate_permutation', 'source': {'paper': 'gassler2017'}}})
    row = contrasts.iloc[0]
    assert row['test'] == 'replicate_permutation' and row['test_chosen_by'] == 'verify' and row['test_source'] == 'paper:gassler2017'
    _, row = one(frame, test='replicate_permutation', test_chosen_by='caller')
    assert row['test'] == 'replicate_permutation' and row['test_chosen_by'] == 'caller'
    with pytest.raises(ValueError):
        run(frame, test='rank_sum_positions')                    # no `positions:` to rank
    with pytest.raises(ValueError):
        run(frame, test='extreme_ruler')


def test_a_log2_ratio_effect_is_reported_on_the_log_scale_and_refused_for_non_positive_values():
    _, row = one(strength([1, 2, 4], [8, 16, 32]), summary={**SUMMARY, 'effect': 'log2_ratio'})
    assert row['effect_kind'] == 'log2_ratio' and row['effect'] == pytest.approx(math.log2(8))
    _, row = one(strength([0, 1, 2], [8, 16, 32]), summary={**SUMMARY, 'effect': 'log2_ratio'})
    assert row['p'] == '' and 'log2_ratio_needs_positive_values' in flags(row)


# ------------------------------------------------------------------------------------------------ the properties


def test_P1_a_summary_reads_only_the_rows_of_its_own_declared_kind():
    ctl, trt = [1, 2, 3, 4], [5, 6, 7, 9]
    mine = pd.concat([strength(ctl, trt).assign(set_id='reference_loops', metric='center_oe')])
    spec = {'rows': [{'table': 'saddle/strength.tsv', 'where': {'set_id': 'reference_loops', 'metric': 'center_oe'},
                      'value': 'value', 'by': ['condition']}]}
    base = ms.summarize({'saddle/strength.tsv': mine}, spec, measure='m', reference_condition='Ctl')
    foreign = strength([100, 90, 80, 70], [1, 1, 1, 1]).assign(set_id='site_pairs', metric='center_oe')
    for mixed in (pd.concat([mine, foreign], ignore_index=True), pd.concat([foreign, mine], ignore_index=True),
                  pd.concat([mine, foreign], ignore_index=True).sample(frac=1, random_state=1)):
        out = ms.summarize({'saddle/strength.tsv': mixed}, spec, measure='m', reference_condition='Ctl')
        for a, b in zip(base, out):
            pd.testing.assert_frame_equal(a, b)
    assert set(base[0]['row_kind']) == {'set_id=reference_loops,metric=center_oe'}
    # the same table, two allele rows kept apart as two quantities, never averaged
    alleles = pd.concat([strength(ctl, trt).assign(allele='mat'), strength([9, 8, 7, 6], [1, 2, 2, 1]).assign(allele='pat')])
    both = {'rows': [{'table': 'saddle/strength.tsv', 'where': {'allele': a}, 'value': 'value', 'by': ['condition']} for a in ('mat', 'pat')]}
    levels, contrasts = ms.summarize({'saddle/strength.tsv': alleles}, both, measure='m', reference_condition='Ctl')
    assert set(levels['row_kind']) == {'allele=mat', 'allele=pat'}
    assert levels[(levels['row_kind'] == 'allele=mat') & (levels['condition'] == 'Trt')]['value'].iloc[0] == 6.75
    assert levels[(levels['row_kind'] == 'allele=pat') & (levels['condition'] == 'Trt')]['value'].iloc[0] == 1.5


def test_P2_n_is_distinct_samples_never_rows():
    frame = pd.concat([strength([1, 2, 3], [7, 8, 9])] * 5, ignore_index=True)         # every sample has five rows
    levels, contrasts = run(frame)
    assert levels['n'].tolist() == [3, 3] and (contrasts.iloc[0]['n_ref'], contrasts.iloc[0]['n_cond']) == (3, 3)
    assert 'multiple_rows_per_sample' in flags(levels.iloc[0]) and contrasts.iloc[0]['p'] == pytest.approx(0.10)


def test_P3_renaming_samples_and_shuffling_rows_changes_nothing():
    frame = strength([1.5, 2.5, 3.1, 4.2], [5.5, 6.1, 7.3, 8.8], other=[2.0, 3.0, 4.0])
    base = run(frame)
    renamed = frame.assign(sample=frame['sample'].map(lambda s: 'x_' + s[::-1])).sample(frac=1, random_state=4)
    out = run(renamed)
    pd.testing.assert_frame_equal(base[1], out[1])
    value = ['condition', 'n', 'value', 'value_low', 'value_high']
    pd.testing.assert_frame_equal(base[0][value].sort_values('condition').reset_index(drop=True),
                                  out[0][value].sort_values('condition').reset_index(drop=True))


def test_P4_swapping_reference_and_condition_negates_the_effect_and_keeps_p():
    frame = strength([1, 2, 3, 4], [4.5, 6, 7, 9])
    _, a = one(frame, reference_condition='Ctl')
    _, b = one(frame, reference_condition='Trt')
    assert b['reference'] == 'Trt' and b['effect'] == pytest.approx(-a['effect']) and b['p'] == pytest.approx(a['p'])
    ratio = {**SUMMARY, 'effect': 'log2_ratio'}
    _, a = one(frame, summary=ratio, reference_condition='Ctl')
    _, b = one(frame, summary=ratio, reference_condition='Trt')
    assert b['effect'] == pytest.approx(-a['effect']) and b['p'] == pytest.approx(a['p'])


@pytest.mark.parametrize('ctl, trt, floor, above, has_p', [
    ([1, 2], [3, 4], 1 / 3, False, False),               # 2 v 2: no p
    ([1, 2, 3], [4, 5, 6], 0.10, True, True),
    ([1, 2, 3, 4], [5, 6, 7, 8], 2 / 70, False, True),
    ([1, 2, 3, 4], [5, 6, 7, 8, 9, 10], 2 / 210, False, True)])
def test_P5_the_p_is_never_below_its_floor_and_the_floor_is_said_when_it_is_above_alpha(ctl, trt, floor, above, has_p):
    _, row = one(strength(ctl, trt))
    assert row['p_floor'] == pytest.approx(floor)
    assert ('p_floor_above_alpha' in flags(row)) is above
    assert (row['p'] != '') is has_p
    if has_p:
        assert row['p'] >= row['p_floor'] - 1e-12 and row['p'] > 0


def test_P8_every_declared_reading_is_delivered_with_the_primary_first_and_a_listed_one_has_no_rows():
    primary = strength([1, 2, 3, 4], [5, 6, 7, 8])
    own = strength([4, 3, 2, 1], [8, 7, 6, 5], metric='strength_own')
    summary = {'rows': [ROW, {'reading': 'e1_grouping:own', 'table': 'saddle/strength.tsv', 'where': {'metric': 'strength_own'},
                              'value': 'value', 'by': ['condition']}]}
    levels, contrasts = ms.summarize({'saddle/strength.tsv': pd.concat([primary, own])}, summary, measure='m', reference_condition='Ctl')
    assert list(dict.fromkeys(levels['reading'])) == ['primary', 'e1_grouping:own']
    assert list(dict.fromkeys(contrasts['reading'])) == ['primary', 'e1_grouping:own']
    assert set(contrasts['reading']) == {'primary', 'e1_grouping:own'}              # P12: nothing for a reading left listed
    assert set(levels['row_kind']) == {'metric=strength', 'metric=strength_own'}


def test_P8_a_companion_that_moves_the_other_way_flags_the_primary_unless_both_are_within_replicate_variation():
    both = pd.concat([strength([1, 2, 3, 4], [5, 6, 7, 8]).assign(analysis='strength'),
                      strength([5, 6, 7, 8], [1, 2, 3, 4], metric='strength_own').assign(analysis='strength_own')])
    summary = {'rows': [ROW, {'reading': 'e1_grouping:own', 'table': 'saddle/strength.tsv', 'where': {'metric': 'strength_own'},
                              'value': 'value', 'by': ['condition']}]}

    def primary(frame, today=None):
        _, contrasts = ms.summarize({'saddle/strength.tsv': frame}, summary, measure='m', reference_condition='Ctl', contrast=today)
        return flags(contrasts[contrasts['reading'] == 'primary'].iloc[0])

    found = primary(both)
    assert {'reading_direction_differs:e1_grouping:own', 'not_robust:e1_grouping:own'} <= found
    assert 'reading_verdict_differs:e1_grouping:own' not in found                  # no verdict column: nothing to grade
    verdicts = lambda a, b: pd.DataFrame([('Ctl', 'Trt', 'strength', *a), ('Ctl', 'Trt', 'strength_own', *b)],
                                         columns=['reference_condition', 'condition', 'analysis', 'verdict', 'strength'])
    within = ('within_replicate_variation', 'not_clear')
    assert primary(both, verdicts(within, within)) == set()                        # both within: no direction to disagree on
    same_way = pd.concat([strength([1, 2, 3, 4], [5, 6, 7, 8]).assign(analysis='strength'),
                          strength([1, 2, 3, 4], [4, 5, 6, 7], metric='strength_own').assign(analysis='strength_own')])
    found = primary(same_way, verdicts(('beyond_replicate_variation', 'clear'), ('beyond_replicate_variation', 'marginal')))
    assert {'reading_verdict_differs:e1_grouping:own', 'not_robust:e1_grouping:own'} <= found
    assert 'reading_direction_differs:e1_grouping:own' not in found
    assert primary(same_way, verdicts(('beyond_replicate_variation', 'clear'), ('beyond_replicate_variation', 'clear'))) == set()


def test_P10_BH_is_inside_one_comparison_and_q_is_monotone_in_p():
    rng = np.random.default_rng(2)
    rows = []
    for region in range(10):
        shift = {'Trt': region * 0.6, 'Oth': 5.0 - region * 0.5}
        for cond, base in (('Ctl', 0.0), ('Trt', shift['Trt']), ('Oth', shift['Oth'])):
            rows += [(f'{cond[0].lower()}{i}', cond, f'chr{region}', metric, base + i * 0.3 + rng.normal(0, 0.4))
                     for i in range(5) for metric in ('strength',)]
    frame = pd.DataFrame(rows, columns=['sample', 'condition', 'chrom', 'metric', 'value'])
    spec = {'rows': [{'table': 'saddle/strength.tsv', 'where': {'metric': 'strength'}, 'value': 'value', 'by': ['chrom', 'condition']}]}
    _, contrasts = ms.summarize({'saddle/strength.tsv': frame}, spec, measure='m', reference_condition='Ctl')
    assert len(contrasts) == 20 and set(contrasts['region']) == {f'chr{r}' for r in range(10)}
    for cond, part in contrasts.groupby('condition'):                                  # one family per condition
        assert set(part['m']) == {10} and part['family'].nunique() == 1
        order = part.sort_values('p')
        assert (np.diff(order['q'].astype(float)) >= -1e-12).all()
        p = order['p'].astype(float).to_numpy()
        expected = np.minimum.accumulate((p * 10 / np.arange(1, 11))[::-1])[::-1].clip(max=1)
        assert order['q'].astype(float).to_numpy() == pytest.approx(expected)
    assert contrasts['family'].nunique() == 2                                           # the families never mix
    # 3 v 3 in ten regions: every floor 0.10 is above alpha / 10, so the family cannot pass
    small = frame[frame['sample'].str[1].astype(int) < 3]
    _, contrasts = ms.summarize({'saddle/strength.tsv': small}, spec, measure='m', reference_condition='Ctl')
    assert all('family_cannot_pass' in flags(r) and 'p_floor_above_alpha' in flags(r) for _, r in contrasts.iterrows())


def test_P13_leave_out_is_the_summary_recomputed_without_the_flagged_sample():
    frame = strength([1, 2, 3, 4, 5], [6, 7, 8, 9, 40])
    req = [{'id': 'converged', 'fact': 'converged', 'criterion': {'value': True}, 'consequence': 'unchecked',
            'sensitivity': 'leave_out', 'units': 'balanced maps'}]
    quality = {'t5': {'converged': [{'unit': 't5 weight', 'result': 'unchecked', 'measured': {'value': False}}]},
               't1': {'converged': [{'unit': 't1 weight', 'result': 'pass', 'measured': {'value': True}}]}}
    levels, contrasts = run(frame, requirements=req, quality=quality)
    companion = contrasts[contrasts['reading'] == 'leave_out:without_t5']
    assert len(companion) == 1 and set(contrasts['reading']) == {'primary', 'leave_out:without_t5'}
    assert 'left_out:t5' in flags(companion.iloc[0])
    direct_levels, direct = run(frame[frame['sample'] != 't5'])
    cols = ['effect', 'p', 'p_floor', 'n_ref', 'n_cond', 'test', 'ci_low', 'ci_high']
    assert companion[cols].iloc[0].tolist() == direct[cols].iloc[0].tolist()
    shown = levels[levels['reading'] == 'leave_out:without_t5'].set_index('condition')
    assert shown.loc['Trt', 'n'] == 4 and shown.loc['Trt', 'value'] == 7.5 and shown.loc['Trt', 'left_out'] == 't5'
    main = contrasts[contrasts['reading'] == 'primary'].iloc[0]
    assert main['effect'] != companion.iloc[0]['effect']
    assert 'reading_direction_differs:leave_out:without_t5' not in flags(main)          # same direction


def test_quality_gives_units_flags_and_the_evaluable_fraction_on_the_rows_of_the_samples_judged():
    frame = strength([1, 2, 3, 4], [5, 6, 7, 8])
    req = [{'id': 'orientation', 'fact': 'orientation', 'criterion': {'min_abs_rho': 0.1}, 'consequence': 'unchecked', 'units': 'oriented units'},
           {'id': 'finite_table', 'fact': 'finite_fraction', 'criterion': {'above': 0}, 'consequence': 'refuse', 'units': 'bins'}]
    quality = {'t1': {'orientation': [{'unit': 't1 chr1', 'result': 'pass', 'measured': {'rho': 0.5}},
                                      {'unit': 't1 chr2', 'result': 'unchecked', 'measured': {'rho': 0.02}}],
                      'finite_table': [{'unit': 't1', 'result': 'pass', 'measured': {'value': 0.8}}]},
               't2': {'finite_table': [{'unit': 't2', 'result': 'pass', 'measured': {'value': 0.6}}]}}
    levels, contrasts = run(frame, requirements=req, quality=quality)
    trt = levels.set_index('condition').loc['Trt']
    assert (trt['units_ok'], trt['units_total']) == (3, 4) and trt['evaluable_fraction'] == pytest.approx(0.7)
    assert 'quality_unchecked:orientation:1/2' in flags(trt) and not any('finite' in f for f in flags(trt))
    assert levels.set_index('condition').loc['Ctl', 'units_total'] == ''
    row = contrasts.iloc[0]
    assert (row['units_ok'], row['units_total']) == (3, 4) and 'quality_unchecked:orientation:1/2' in flags(row)


ORIENTATION = [{'id': 'orientation', 'fact': 'orientation', 'criterion': {'min_abs_rho': 0.1}, 'consequence': 'unchecked',
                'units': 'oriented units'}]


def oriented(sample, *rhos):
    """The quality record of one E1 track: one unit per region, `pass` at |rho| >= 0.1 as the check judges it."""
    return {sample: {'orientation': [{'unit': f'{sample} chr{i + 1}', 'result': 'pass' if abs(r) >= 0.1 else 'unchecked',
                                      'measured': {'rho': r, 'basis': 'GC', 'region': f'chr{i + 1}', 'sample': sample}}
                                     for i, r in enumerate(rhos)]}}


def test_every_row_of_a_summary_that_judges_orientation_says_how_many_oriented_units_it_rests_on_even_when_all_met_it():
    frame = strength([1, 2, 3, 4], [5, 6, 7, 8])
    quality = {**oriented('t1', 0.5, 0.02), **oriented('t2', 0.4, 0.3), **oriented('c1', 0.6)}
    levels, contrasts = run(frame, requirements=ORIENTATION, quality=quality)
    by = levels.set_index('condition')
    assert 'rests_on:orientation:3/4' in flags(by.loc['Trt']) and 'quality_unchecked:orientation:3/4' in flags(by.loc['Trt'])
    assert 'rests_on:orientation:1/1' in flags(by.loc['Ctl']) and not any(f.startswith('quality_unchecked') for f in flags(by.loc['Ctl']))
    assert 'rests_on:orientation:4/5' in flags(contrasts.iloc[0])            # both sides: the one unit that fails is counted once
    # nothing judged for the samples of a row: it says so, it never reads as checked
    levels, _ = run(frame, requirements=ORIENTATION, quality=oriented('t1', 0.5))
    assert 'rests_on:orientation:0/0' in flags(levels.set_index('condition').loc['Ctl'])
    # a summary that does not judge orientation says nothing of it
    levels, _ = run(frame, requirements=[], quality={})
    assert not any(f.startswith('rests_on') for f in flags(levels.iloc[0]))


def test_the_units_of_an_object_that_belongs_to_no_sample_of_the_tables_count_for_every_row():
    frame = strength([1, 2, 3, 4], [5, 6, 7, 8])
    quality = {**oriented('pooled_reference', 0.5, 0.03), **oriented('t1', 0.4)}
    levels, contrasts = run(frame, requirements=ORIENTATION, quality=quality)
    by = levels.set_index('condition')
    assert 'rests_on:orientation:1/2' in flags(by.loc['Ctl']) and (by.loc['Ctl', 'units_ok'], by.loc['Ctl', 'units_total']) == (1, 2)
    assert 'rests_on:orientation:2/3' in flags(by.loc['Trt'])               # its own unit and the shared ones
    assert 'rests_on:orientation:2/3' in flags(contrasts.iloc[0])


def test_a_table_of_sample_pairs_and_a_pooled_table_carry_the_quality_of_the_samples_they_rest_on():
    pairs = []
    for cond, members in {'Ctl': ['c1', 'c2', 'c3'], 'Trt': ['t1', 't2', 't3']}.items():
        pairs += [(a, cond, b, cond, 0.1) for i, a in enumerate(members) for b in members[i + 1:]]
    pairs += [(a, 'Ctl', b, 'Trt', 0.9) for a in ('c1', 'c2', 'c3') for b in ('t1', 't2', 't3')]
    table = pd.DataFrame(pairs, columns=['sample_a', 'condition_a', 'sample_b', 'condition_b', 'difference'])
    quality = {**oriented('t1', 0.5, 0.02), **oriented('t2', 0.4), **oriented('c1', 0.7)}
    summary = {'rows': [{'table': 'pairs.tsv', 'value': 'difference', 'by': ['condition']}]}
    levels, contrasts = ms.summarize({'pairs.tsv': table}, summary, measure='m', reference_condition='Ctl',
                                     requirements=ORIENTATION, quality=quality)
    by = levels.set_index('condition')
    assert (by.loc['Trt', 'units_ok'], by.loc['Trt', 'units_total']) == (2, 3) and 'rests_on:orientation:2/3' in flags(by.loc['Trt'])
    assert 'rests_on:orientation:1/1' in flags(by.loc['Ctl'])
    assert 'rests_on:orientation:3/4' in flags(contrasts.iloc[0])
    pooled = pd.DataFrame({'condition': ['A', 'B'], 'frac': [0.2, 0.4]})
    levels, _ = ms.summarize({'t.tsv': pooled}, {'rows': [{'table': 't.tsv', 'value': 'frac', 'by': ['condition']}]}, measure='m',
                             requirements=ORIENTATION, quality=quality)
    assert all('rests_on:orientation:3/4' in flags(r) and 'no_sample_column' in flags(r) for _, r in levels.iterrows())


def test_the_facts_of_the_summary_name_every_judged_unit_that_fails_a_requirement_with_what_was_measured():
    quality = {**oriented('t1', 0.5, 0.02), **oriented('pooled_reference', 0.06)}
    facts = ms._quality_facts(ORIENTATION, quality)
    record = facts['orientation']
    assert (record['n'], record['k'], record['units']) == (3, 1, 'oriented units')
    assert [(u['unit'], u['measured']['rho']) for u in record['not_established']] == [('pooled_reference chr1', 0.06), ('t1 chr2', 0.02)]


def test_today_s_verdict_is_copied_into_the_contrast_row_matched_on_the_identity_columns():
    frame = strength([1, 2, 3, 4], [5, 6, 7, 8]).assign(window_bp=200000)
    spec = {'rows': [ROW]}
    today = pd.DataFrame([('Ctl', 'Trt', 'beyond_replicate_variation', 'clear', 0.3, 0.1, 200000),
                          ('Ctl', 'Trt', 'within_replicate_variation', 'not_clear', -0.1, 0.1, 400000)],
                         columns=['reference_condition', 'condition', 'verdict', 'strength', 'margin', 'noise', 'window_bp'])
    _, contrasts = ms.summarize({'saddle/strength.tsv': frame}, spec, measure='m', reference_condition='Ctl', contrast=today)
    row = contrasts.iloc[0]
    assert row['window_bp'] == 200000
    assert (row['today_verdict'], row['today_strength'], row['today_margin'], row['today_noise']) == ('beyond_replicate_variation', 'clear', 0.3, 0.1)


def test_split_half_only_marks_a_verdict_whose_only_ruler_is_the_split_halves():
    frame = strength([1, 2, 3, 4], [5, 6, 7, 8])
    today = lambda verdict: pd.DataFrame([('Ctl', 'Trt', verdict, 'weak', 0.3, 0.1)], columns=[
        'reference_condition', 'condition', 'verdict', 'strength', 'margin', 'noise'])
    for verdict, marked in (('beyond_split_half_noise', True), ('within_split_half_noise', True),
                            ('beyond_replicate_variation', False), ('within_replicate_variation', False)):
        _, contrasts = ms.summarize({'saddle/strength.tsv': frame}, SUMMARY, measure='m', reference_condition='Ctl', contrast=today(verdict))
        assert ('split_half_only' in flags(contrasts.iloc[0])) is marked, verdict
    # no verdict table (a measure without a verdict): no flag
    assert 'split_half_only' not in flags(run(frame)[1].iloc[0])


def test_a_table_of_sample_pairs_is_read_per_sample_with_unpair_and_gives_the_same_rows_as_a_table_of_samples():
    values = {'c1': 1.0, 'c2': 2.0, 'c3': 3.0, 't1': 5.0, 't2': 6.0, 't3': 8.0}
    cond = {s: 'Ctl' if s.startswith('c') else 'Trt' for s in values}
    names = list(values)
    pairs = pd.DataFrame([(a, cond[a], values[a], b, cond[b], values[b], 'main', 200000) for i, a in enumerate(names) for b in names[i + 1:]],
                         columns=['sample_a', 'condition_a', 'value_a', 'sample_b', 'condition_b', 'value_b', 'branch', 'window_bp'])
    per_sample = pd.DataFrame([(s, cond[s], v, 'main', 200000) for s, v in values.items()],
                              columns=['sample', 'condition', 'value', 'branch', 'window_bp'])
    how = {'sample': ['sample_a', 'sample_b'], 'condition': ['condition_a', 'condition_b'], 'value': ['value_a', 'value_b']}
    by = ['window_bp', 'condition']
    unpaired = {'rows': [{'table': 'p.tsv', 'value': 'value', 'by': by, 'unpair': how}]}
    direct = {'rows': [{'table': 'p.tsv', 'value': 'value', 'by': by}]}
    got = ms.summarize({'p.tsv': pairs}, unpaired, measure='m', reference_condition='Ctl')
    want = ms.summarize({'p.tsv': per_sample}, direct, measure='m', reference_condition='Ctl')
    for a, b in zip(got, want):
        pd.testing.assert_frame_equal(a, b)
    assert got[1].iloc[0]['test'] == 'rank_sum_samples' and got[1].iloc[0]['n_ref'] == 3 and got[1].iloc[0]['n_cond'] == 3
    # a sample is one unit however many pairs it is in
    assert set(got[0]['n']) == {3}


def _retention(across_a_to_b, across_b_to_a, within=0.9):
    """A directional table of sample pairs (a's features kept in b), 3 control samples and 3 treated: within pairs both ways at
    `within`, the across pairs control -> treated at `across_a_to_b` and treated -> control at `across_b_to_a`."""
    ctl, trt = ['c1', 'c2', 'c3'], ['t1', 't2', 't3']
    rows = [(a, 'Ctl', b, 'Ctl', within) for a in ctl for b in ctl if a != b] + [(a, 'Trt', b, 'Trt', within) for a in trt for b in trt if a != b]
    rows += [(a, 'Ctl', b, 'Trt', across_a_to_b) for a in ctl for b in trt] + [(b, 'Trt', a, 'Ctl', across_b_to_a) for a in ctl for b in trt]
    return pd.DataFrame(rows, columns=['sample_a', 'condition_a', 'sample_b', 'condition_b', 'frac_retained_in_b'])


def test_a_directional_table_of_pairs_is_read_in_its_declared_direction_only():
    pairs = _retention(across_a_to_b=0.2, across_b_to_a=0.8)
    row = {'table': 'p.tsv', 'value': 'frac_retained_in_b', 'by': []}
    stats = {}
    for orientation in ('reference_to_condition', 'condition_to_reference'):
        summary = {'rows': [row], 'direction': 'similarity', 'orientation': orientation}
        _, contrasts = ms.summarize({'p.tsv': pairs}, summary, measure='m', reference_condition='Ctl')
        stats[orientation] = contrasts.iloc[0]
        assert stats[orientation]['test'] == 'distance_permutation' and stats[orientation]['n_ref'] == 3
    # similarity: across (0.2) below within (0.9) is the separation; read the other way the across pairs are 0.8
    assert stats['reference_to_condition']['effect'] == pytest.approx(0.2 - 0.9)
    assert stats['condition_to_reference']['effect'] == pytest.approx(0.8 - 0.9)
    # without an orientation both directions are written into one symmetric table (the later row wins): the number is neither
    both = ms.summarize({'p.tsv': pairs}, {'rows': [row], 'direction': 'similarity'}, measure='m', reference_condition='Ctl')[1].iloc[0]
    assert both['effect'] == pytest.approx(0.8 - 0.9)


def test_a_row_without_a_verdict_copies_no_today_columns_and_one_with_a_verdict_does():
    frame = strength([1, 2, 3, 4], [5, 6, 7, 8]).assign(window_bp=200000)
    today = pd.DataFrame([('Ctl', 'Trt', 'beyond_replicate_variation', 'clear', 0.3, 0.1, 200000)],
                         columns=['reference_condition', 'condition', 'verdict', 'strength', 'margin', 'noise', 'window_bp'])
    for contrast, copied in ((None, True), ('m', True), (False, False)):
        row = dict(ROW, **({} if contrast is None else {'contrast': contrast}))
        _, contrasts = ms.summarize({'saddle/strength.tsv': frame}, {'rows': [row]}, measure='m', reference_condition='Ctl', contrast=today)
        assert (contrasts.iloc[0]['today_verdict'] == 'beyond_replicate_variation') is copied, contrast


def test_a_headline_ranks_the_levels_or_marks_the_extremes_and_tests_nothing():
    rows = [(f's{i}', 'Ctl', region, 'strength', v + i * 0.1) for i in range(3) for region, v in
            (('chr1', 1.0), ('chr2', 3.0), ('chr3', 2.0))]
    frame = pd.DataFrame(rows, columns=['sample', 'condition', 'chrom', 'metric', 'value'])
    spec = {'rows': [{'table': 'saddle/strength.tsv', 'where': {'metric': 'strength'}, 'value': 'value', 'by': ['chrom', 'condition']}],
            'headline': {'extremes': ['max', 'min']}}
    levels, contrasts = ms.summarize({'saddle/strength.tsv': frame}, spec, measure='m')
    assert contrasts.empty
    by = levels.set_index('region')
    assert flags(by.loc['chr2']) == {'extreme:max'} and flags(by.loc['chr1']) == {'extreme:min'} and flags(by.loc['chr3']) == set()


def test_extremes_compare_the_last_region_column_inside_the_earlier_ones():
    frame = pd.DataFrame([('s', 'Ctl', a, b, v) for a, b, v in (('chr1', 'chr2', 1.0), ('chr1', 'chr3', 5.0), ('chr1', 'chr4', 3.0),
                                                                 ('chr2', 'chr3', 9.0), ('chr2', 'chr4', 2.0))],
                         columns=['sample', 'condition', 'chrom1', 'chrom2', 'oe'])
    spec = {'rows': [{'table': 't.tsv', 'value': 'oe', 'by': ['chrom1', 'chrom2']}], 'headline': {'extremes': ['max', 'min']}}
    levels, _ = ms.summarize({'t.tsv': frame}, spec, measure='m')
    by = levels.set_index('region')
    assert 'extreme:max' in flags(by.loc['chr1|chr3']) and 'extreme:min' in flags(by.loc['chr1|chr2'])      # the partners of chr1
    assert 'extreme:max' in flags(by.loc['chr2|chr3']) and 'extreme:min' in flags(by.loc['chr2|chr4'])      # the partners of chr2
    assert 'extreme' not in ';'.join(by.loc['chr1|chr4', 'flags'].split(';')[:1])


def test_a_headline_order_ranks_the_quantities_of_one_region_in_each_scope():
    pairs = pd.DataFrame([('mESC', 'cortex', 200000, 1807, 1360, 625), ('mESC', 'cortex', 480000, 970, 754, 465)],
                         columns=['condition_a', 'condition_b', 'window_bp', 'matched', 'only_A', 'only_B'])
    spec = {'rows': [{'table': 'pairs.tsv', 'value': c, 'by': ['window_bp', 'condition_a', 'condition_b']} for c in ('matched', 'only_A', 'only_B')],
            'headline': {'order': 'levels'}}
    levels, contrasts = ms.summarize({'pairs.tsv': pairs}, spec, measure='m')
    assert contrasts.empty and set(levels['quantity']) == {'matched', 'only_A', 'only_B'}
    for window in (200000, 480000):
        rank = {r['quantity']: [f for f in flags(r) if f.startswith('rank:')] for _, r in levels[levels['window_bp'] == window].iterrows()}
        assert rank == {'matched': ['rank:1'], 'only_A': ['rank:2'], 'only_B': ['rank:3']}


def test_a_table_with_no_sample_column_gives_pooled_levels_with_no_n_and_no_test():
    table = pd.DataFrame([('A', 'x', 0.4), ('A', 'y', 0.6), ('B', 'x', 0.9)], columns=['condition', 'set', 'frac'])
    levels, contrasts = ms.summarize({'t.tsv': table}, {'rows': [{'table': 't.tsv', 'value': 'frac', 'by': ['set', 'condition']}]},
                                     measure='m', reference_condition='A')
    assert contrasts.empty
    by = levels.set_index(['region', 'condition'])
    assert by.loc[('x', 'A'), 'value'] == 0.4 and by.loc[('y', 'A'), 'value'] == 0.6 and by.loc[('x', 'B'), 'value'] == 0.9
    assert (levels['n'] == '').all() and (levels['samples'] == '').all()
    assert all('no_sample_column' in flags(r) for _, r in levels.iterrows())
    pooled, _ = ms.summarize({'t.tsv': table}, {'rows': [{'table': 't.tsv', 'value': 'frac', 'by': ['condition']}]}, measure='m')
    row = pooled.set_index('condition').loc['A']
    assert row['value'] == pytest.approx(0.5) and row['statistic'] == 'mean' and 'multiple_rows_per_group' in flags(row)


def test_a_table_or_column_the_spec_names_but_the_data_lacks_is_a_flagged_row_never_an_error_or_a_silent_skip():
    frame = strength([1, 2, 3], [4, 5, 6])
    levels, _ = run(frame, summary={'rows': [{**ROW, 'value': 'missing'}]})
    assert [flags(r) for _, r in levels.iterrows()] == [{'value_column_missing:missing'}] and levels.iloc[0]['quantity'] == 'missing'
    levels, _ = run(frame, summary={'rows': [{**ROW, 'by': ['chrom', 'condition']}]})
    assert all('by_column_missing:chrom' in flags(r) for _, r in levels.iterrows()) and len(levels) == 2
    levels, _ = run(frame.assign(value='text'))
    assert [flags(r) for _, r in levels.iterrows()] == [{'no_finite_values'}]
    levels, _ = run(frame.drop(columns='condition'))
    assert len(levels) == 1 and 'no_condition_column' in flags(levels.iloc[0]) and levels.iloc[0]['n'] == 6
    levels, contrasts = ms.summarize({}, SUMMARY, measure='m')
    assert contrasts.empty and [flags(r) for _, r in levels.iterrows()] == [{'table_not_found'}]


def test_two_quantities_of_one_table_are_two_rows_and_their_readings_pair_on_the_quantity():
    frame = pd.DataFrame([('c1', 'Ctl', 1.0, 10.0), ('c2', 'Ctl', 2.0, 11.0), ('c3', 'Ctl', 3.0, 12.0),
                          ('t1', 'Trt', 4.0, 30.0), ('t2', 'Trt', 5.0, 31.0), ('t3', 'Trt', 6.0, 32.0)],
                         columns=['sample', 'condition', 'a', 'b'])
    levels, contrasts = ms.summarize({'t.tsv': frame}, {'rows': [{'table': 't.tsv', 'value': 'a', 'by': ['condition']},
                                                                 {'table': 't.tsv', 'value': 'b', 'by': ['condition']}]},
                                     measure='m', reference_condition='Ctl')
    assert sorted(contrasts['quantity']) == ['a', 'b'] and sorted(set(levels['quantity'])) == ['a', 'b']
    assert contrasts.set_index('quantity').loc['b', 'effect'] == 20.0 and contrasts.set_index('quantity').loc['a', 'effect'] == 3.0


def test_P14_a_scoped_targets_rows_are_exactly_the_rows_that_overlap_it():
    rows = []
    for cond, names in (('Ctl', 'c1 c2 c3'), ('Trt', 't1 t2 t3')):
        for s_i, s in enumerate(names.split()):
            for start in (0, 1000, 2000, 3000):
                rows.append((s, cond, 'chr1', start, start + 500, 'strength', (5.0 if cond == 'Trt' else 1.0) + start / 1000 + s_i * 0.1))
            rows.append((s, cond, 'chr2', 0, 500, 'strength', 99.0))
    frame = pd.DataFrame(rows, columns=['sample', 'condition', 'chrom', 'start', 'end', 'metric', 'value'])
    scope = {'part': 'region_a', 'type': 'interval', 'measure': 'm', 'intervals': [['chr1', 900, 2100]]}
    levels, contrasts = run(frame, scopes=[scope])
    mine = contrasts[contrasts['target'] == 'region_a']
    inside = frame[(frame['chrom'] == 'chr1') & (frame['start'] < 2100) & (frame['end'] > 900)]
    assert set(inside['start']) == {1000, 2000}
    _, direct = run(inside)
    cols = ['effect', 'p', 'n_ref', 'n_cond', 'test']
    assert mine[cols].iloc[0].tolist() == direct[cols].iloc[0].tolist()
    scoped = levels[(levels['target'] == 'region_a') & (levels['condition'] == 'Trt')].iloc[0]
    assert scoped['value'] == pytest.approx(np.mean([5.0 + 1 + i * 0.1 for i in range(3)] + [5.0 + 2 + i * 0.1 for i in range(3)]))
    assert levels[levels['target'] == 'region_a']['value_high'].max() < 99               # chr2's rows are not in the target
    # a target that no row overlaps is said, not averaged from nothing
    nothing = {'part': 'far', 'type': 'interval', 'measure': 'm', 'intervals': [['chr7', 0, 10]]}
    levels, contrasts = run(frame, scopes=[nothing])
    gone = levels[levels['target'] == 'far']
    assert len(gone) == 1 and 'target_no_rows' in flags(gone.iloc[0]) and gone.iloc[0]['n'] == 0 and contrasts[contrasts['target'] == 'far'].empty
    # another measure's target is not this measure's
    assert run(frame, scopes=[{**scope, 'measure': 'other'}])[0]['target'].eq('').all()
    # names against a name column
    named = frame.assign(name=frame['chrom'] + ':' + frame['start'].astype(str))
    by_name = {'part': 'pick', 'type': 'gene', 'names': ['chr1:1000', 'chr1:2000']}
    got = run(named, scopes=[by_name])[1]
    assert got[got['target'] == 'pick'][cols].iloc[0].tolist() == direct[cols].iloc[0].tolist()


# --------------------------------------------------------------------------------------------------- the step itself


def test_the_step_writes_levels_and_contrasts_through_its_spec(tmp_path):
    layered = shipped()
    op = layered.operators['measure_summary']
    (tmp_path / 'saddle').mkdir()
    path = tmp_path / 'saddle' / 'strength.parquet'
    strength([1, 2, 3, 4], [5, 6, 7, 8]).to_parquet(path)
    obj = StepInput('t', 'metric_table', path, None, {})
    params = _defaults(layered, 'measure_summary', summary=SUMMARY, measure='m', reference_condition='Ctl')
    out = op.run(fresh(tmp_path, 'summary'), {'tables': [obj]}, params)
    from assets.operators._common import read_table
    levels, contrasts = read_table(out.files['levels'])[0], read_table(out.files['contrasts'])[0]
    assert levels['n'].tolist() == [4, 4] and contrasts['test'].tolist() == ['rank_sum_samples']
    assert out.stats == {'n_levels': 2, 'n_contrasts': 1}
    assert set(levels['inputs']) == {'t'} and set(contrasts['inputs']) == {'t'}      # the ids of the input objects, not blanks
    again = op.run(fresh(tmp_path, 'again'), {'tables': [obj]}, params)
    pd.testing.assert_frame_equal(read_table(again.files['contrasts'])[0], contrasts)             # the same inputs, the same table


# ------------------------------------------------------------------ a declared table is found among the files of the input objects


def _stored(root, oid, rel, frame, main):
    """One object of a step's output as the store keeps it: `<root>/objects/<oid>/data/<rel>` (the file written), and the object's
    `path`, the output's main file. A second output of the same step holds the same bundle, hard-linked."""
    path = root / 'objects' / oid / 'data' / rel
    path.parent.mkdir(parents=True, exist_ok=True)
    frame.to_parquet(path)
    return path


def _object(oid, path):
    return StepInput(oid, 'metric_table', path, None, {})


def test_a_declared_table_is_found_by_its_delivered_name_in_each_layout_an_object_keeps_its_files(tmp_path):
    import os
    frame = lambda *v: pd.DataFrame({'sample': [f's{i}' for i in range(len(v))], 'value': list(v)})
    # (a) the layout a real run has: flat files, one bundle per step shared by its outputs (here `samples` and `conditions` of
    #     region_contact_counts, found empty before this was checked): each output's object is found by its own file name, once
    samples = _stored(tmp_path, 'a1', 'samples.parquet', frame(1, 2), 'samples')
    conditions = _stored(tmp_path, 'a1', 'conditions.parquet', frame(7), 'conditions')
    for name in ('samples.parquet', 'conditions.parquet'):
        (tmp_path / 'objects/a2/data').mkdir(parents=True, exist_ok=True)
        os.link(tmp_path / 'objects/a1/data' / name, tmp_path / 'objects/a2/data' / name)
    objects = [_object('a1', samples), _object('a2', tmp_path / 'objects/a2/data/conditions.parquet')]
    assert ms._table_of(objects, 'region_contact_counts/samples.tsv')['value'].tolist() == [1, 2]
    assert ms._table_of(objects, 'region_contact_counts/conditions.tsv')['value'].tolist() == [7]
    assert ms._table_of(objects, 'region_contact_counts/domain_windows.tsv') is None
    # (b) a sample folder between the operator's folder and the file: the delivered table is the files of every sample, in order
    ones = [_stored(tmp_path, f'b{i}', f'result/saddle/S{i}/strength.parquet', frame(i), 'strength') for i in (1, 2)]
    own = _stored(tmp_path, 'b3', 'result/saddle_own_e1/S1/strength.parquet', frame(99), 'strength')
    objects = [_object(f'b{i}', path) for i, path in zip((1, 2, 3), (*ones, own))]
    assert ms._table_of(objects, 'saddle/strength.tsv')['value'].tolist() == [1, 2]
    assert ms._table_of(objects, 'saddle_own_e1/strength.tsv')['value'].tolist() == [99]
    assert ms._table_of(objects, 'saddle_own/strength.tsv') is None      # a folder the file does not lie under
    # (c) a table that is only a sibling file of the object's own file (a step whose one output holds two tables): found once,
    #     though two objects of the step hold it
    summary = _stored(tmp_path, 'c1', 'result/loop_domains/summary.parquet', frame(5), 'summary')
    _stored(tmp_path, 'c1', 'result/loop_domains/strength_positions.parquet', frame(3, 4), 'summary')
    (tmp_path / 'objects/c2/data/result/loop_domains').mkdir(parents=True)
    for name in ('summary.parquet', 'strength_positions.parquet'):
        os.link(tmp_path / 'objects/c1/data/result/loop_domains' / name, tmp_path / 'objects/c2/data/result/loop_domains' / name)
    objects = [_object('c1', summary), _object('c2', tmp_path / 'objects/c2/data/result/loop_domains/summary.parquet')]
    assert ms._table_of(objects, 'loop_domains/strength_positions.tsv')['value'].tolist() == [3, 4]
    assert ms._table_of(objects, 'loop_domains/summary.tsv')['value'].tolist() == [5]
    # (d) a name only ends alike, and a file that is no table (a set's .bed beside its parquet) is never read as one
    near = _stored(tmp_path, 'd1', 'result/xsaddle/strength.parquet', frame(1), 'strength')
    assert ms._table_of([_object('d1', near)], 'saddle/strength.tsv') is None
    bed = tmp_path / 'objects/d2/data/boundaries.bed'
    bed.parent.mkdir(parents=True)
    bed.write_text('chr1\t0\t10\n')
    frame(2).to_parquet(bed.with_suffix('.parquet'))
    assert ms._table_of([_object('d2', bed)], 'match/boundaries.tsv')['value'].tolist() == [2]


# ------------------------------------------------------------------ a row spec's `contrast:` names the verdict its rows are graded by


def _alike_labelled(contrast_by_reading):
    """Two readings of one measure in a table that labels them alike (as loop_pileup does for site pairs: both metrics carry the
    measure's result_key as `analysis`), and a verdict table that grades each reading under its own analysis."""
    rows = [dict(analysis='m', sample=s, condition=c, metric=metric, value=v)
            for metric, values in (('pooled', [1.0, 1.1, 1.5, 1.6]), ('equal', [1.0, 1.1, 1.5, 1.6]))
            for s, c, v in zip(('c1', 'c2', 't1', 't2'), ('Ctl', 'Ctl', 'Trt', 'Trt'), values)]
    table = {'t/summary.tsv': pd.DataFrame(rows)}
    verdicts = pd.DataFrame([('Ctl', 'Trt', 'm', 'within_replicate_variation', 'none'),
                             ('Ctl', 'Trt', 'm_equal', 'beyond_replicate_variation', 'marginal')],
                            columns=['reference_condition', 'condition', 'analysis', 'verdict', 'strength'])
    primary = {'table': 't/summary.tsv', 'where': {'metric': 'pooled'}, 'value': 'value', 'by': ['condition'],
               **({'contrast': 'm'} if contrast_by_reading else {})}
    equal = {'reading': 'pooling:equal', 'table': 't/summary.tsv', 'where': {'metric': 'equal'}, 'value': 'value', 'by': ['condition'],
             **({'contrast': 'm_equal'} if contrast_by_reading else {})}
    return ms.summarize(table, {'rows': [primary, equal]}, measure='m', reference_condition='Ctl', contrast=verdicts)[1]


def test_a_reading_is_graded_by_the_verdict_its_row_spec_names_when_the_table_labels_both_readings_alike():
    contrasts = _alike_labelled(True)
    today = contrasts.set_index('reading')[['today_verdict', 'today_strength']]
    assert today.loc['primary'].tolist() == ['within_replicate_variation', 'none']
    assert today.loc['pooling:equal'].tolist() == ['beyond_replicate_variation', 'marginal']        # its own, not the primary's
    assert {'reading_verdict_differs:pooling:equal', 'not_robust:pooling:equal'} <= flags(contrasts[contrasts['reading'] == 'primary'].iloc[0])
    assert 'contrast' not in contrasts.columns and not [c for c in contrasts.columns if c.startswith('_')]
    # the spec is checked by the registry's row-spec rule (S3-1): `contrast` is a field of a summary row
    from hicagent.measure_schema import SUMMARY_ROW_FIELDS, row_spec_problems
    spec = {'table': 't/summary.tsv', 'where': {'metric': 'equal'}, 'value': 'value', 'by': ['condition'], 'contrast': 'm_equal'}
    assert row_spec_problems('x', spec, {'t/summary.tsv': {'value', 'metric', 'condition'}}, fields=SUMMARY_ROW_FIELDS) == []


def test_without_a_contrast_on_the_row_spec_the_table_s_analysis_column_still_decides():
    contrasts = _alike_labelled(False)              # both rows say analysis m: both are graded by m's verdict (the defect this fixes)
    assert set(contrasts['today_verdict']) == {'within_replicate_variation'}
    assert not {f for f in flags(contrasts[contrasts['reading'] == 'primary'].iloc[0]) if f.startswith('reading_verdict')}


def test_a_count_row_counts_the_rows_of_each_category_and_a_beside_row_is_not_compared():
    rows = [(s, c, d) for s, c, n_pos, n_neg in (('c1', 'Ctl', 3, 1), ('c2', 'Ctl', 4, 1), ('c3', 'Ctl', 5, 2), ('t1', 'Trt', 6, 2),
                                                  ('t2', 'Trt', 7, 2), ('t3', 'Trt', 8, 3))
            for d in ['positive'] * n_pos + ['negative'] * n_neg]
    frame = pd.DataFrame(rows, columns=['sample', 'condition', 'direction'])
    levels, contrasts = ms.summarize({'segments.tsv': frame}, {'rows': [{'table': 'segments.tsv', 'count': 'direction', 'by': ['condition']}]},
                                     measure='m', reference_condition='Ctl')
    by = levels.set_index(['region', 'condition'])
    assert by.loc[('positive', 'Ctl'), 'value'] == 4.0 and by.loc[('negative', 'Trt'), 'value'] == pytest.approx(7 / 3)
    assert set(levels['quantity']) == {'n_rows'} and set(contrasts['region']) == {'positive', 'negative'}
    assert contrasts.set_index('region').loc['positive', 'test'] == 'rank_sum_samples'
    noisy = pd.DataFrame({'sample': ['c1', 'c2', 'c3', 't1', 't2', 't3'], 'condition': ['Ctl'] * 3 + ['Trt'] * 3, 'a': [1.0] * 6, 'base': [2, 3, 4, 7, 8, 9]})
    levels, contrasts = ms.summarize({'t.tsv': noisy}, {'rows': [{'table': 't.tsv', 'value': 'a', 'by': ['condition']},
                                                                 {'table': 't.tsv', 'value': 'base', 'by': ['condition'], 'beside': True}]},
                                     measure='m', reference_condition='Ctl')
    assert set(levels['quantity']) == {'a', 'base'} and set(contrasts['quantity']) == {'a'}
    levels, _ = ms.summarize({}, {'rows': [{'table': 't.tsv', 'value': 'a', 'optional': True}]}, measure='m')
    assert levels.empty
    levels, _ = ms.summarize({'t.tsv': noisy}, {'rows': [{'table': 't.tsv', 'where': {'sample': 'zzz'}, 'value': 'a'}]}, measure='m')
    assert levels.empty          # a spec whose where matches no row writes no row (a shared table holds other measures' rows)
    ranked, _ = ms.summarize({'t.tsv': noisy}, {'rows': [{'table': 't.tsv', 'value': 'a', 'by': ['condition']}, {'table': 't.tsv', 'value': 'base', 'by': ['condition'], 'beside': True}],
                                                'headline': {'order': 'levels'}}, measure='m')
    assert not any(f.startswith('rank:') for f in ';'.join(ranked['flags']).split(';'))      # one ranked quantity: no rank; the beside one is left out
    levels, _ = ms.summarize({'segments.tsv': frame}, {'rows': [{'table': 'segments.tsv', 'count': 'nope'}]}, measure='m')
    assert [flags(r) for _, r in levels.iterrows()] == [{'value_column_missing:nope'}]


def test_a_mapped_test_is_read_not_recomputed_and_runs_no_default_test_beside_it():
    frame = strength([1, 2, 3], [4, 5, 6])
    source = pd.DataFrame([('c1', 'Ctl', 0.3, 0.9, 0.01, 1.5, 'loops'), ('t1', 'Trt', 0.001, 0.004, 0.01, -2.0, 'loops')],
                          columns=['sample', 'condition', 'p_two_sided', 'q_bh', 'p_floor', 'log2_fold', 'set'])
    mapped = {'table': 'tests.tsv', 'columns': {'p': 'p_two_sided', 'q': 'q_bh', 'p_floor': 'p_floor', 'effect': 'log2_fold'},
              'unit': 'random draws of the gene sets', 'test': 'permutation of equal-size gene subsets (the source\'s)'}
    levels, contrasts = ms.summarize({'saddle/strength.tsv': frame, 'tests.tsv': source}, {**SUMMARY, 'from': mapped}, measure='m',
                                     reference_condition='Ctl')
    assert len(levels) == 2 and len(contrasts) == 2                           # the levels from `rows`, the contrasts only from `from`
    by = contrasts.set_index('condition')                                     # the row's own sample is the one tested
    assert set(contrasts['test']) == {'source'} and set(contrasts['design']) == {'association'}
    assert (by.loc['t1', 'p'], by.loc['t1', 'q'], by.loc['t1', 'p_floor'], by.loc['t1', 'effect']) == (0.001, 0.004, 0.01, -2.0)
    assert (by.loc['c1', 'p'], by.loc['c1', 'q']) == (0.3, 0.9)               # q is the source's, not adjusted again (m stays empty)
    assert set(contrasts['m']) == {''} and set(contrasts['unit']) == {'random draws of the gene sets'}
    assert 'p_floor_above_alpha' not in ';'.join(contrasts['flags'])
    floor = source.assign(p_floor=0.2).iloc[:1]
    _, contrasts = ms.summarize({'saddle/strength.tsv': frame, 'tests.tsv': floor}, {**SUMMARY, 'from': mapped}, measure='m')
    assert 'p_floor_above_alpha' in flags(contrasts.iloc[0])
    _, contrasts = ms.summarize({'saddle/strength.tsv': frame}, {**SUMMARY, 'from': mapped}, measure='m')
    assert [flags(r) for _, r in contrasts.iterrows()] == [{'table_not_found'}]


def test_the_summary_file_imports_no_engine_module():
    """measure_summary.py is plain pandas/numpy plus the set's own `_stats` and `_common`, never `hicagent` or `assets` itself."""
    tree = ast.parse((REPO / 'sets/core/operators/measure_summary.py').read_text())
    imported, relative = set(), set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            imported |= {alias.name.split('.')[0] for alias in node.names}
        elif isinstance(node, ast.ImportFrom):
            if node.level:
                relative |= {node.module.split('.')[0]} if node.module else {alias.name for alias in node.names}
            else:
                imported.add(node.module.split('.')[0])
    assert imported <= set(sys.stdlib_module_names) | {'numpy', 'pandas'}, sorted(imported)
    assert relative <= {'_stats', '_common'}, sorted(relative)


def test_a_table_is_written_with_one_type_per_column_whatever_mix_of_blank_and_numbers_its_rows_carry():
    """Pooled, count and beside rows leave a number blank in one row and filled in another, and a text column can hold a number:
    the writer needs one type per column (a blank number is NaN, a number in a text column is its text)."""
    frame = pd.DataFrame({'n': ['', 3, 4], 'value': [1.5, '', np.nan], 'flags': ['', 'a', 2.0], 'unit': ['', '', ''], 'ok': [True, False, True]})
    typed = ms._typed(frame)
    assert typed['n'].dtype.kind == 'f' and typed['n'].isna().tolist() == [True, False, False]
    assert typed['value'].dtype.kind == 'f' and typed['value'].isna().tolist() == [False, True, True]
    assert typed['flags'].tolist() == ['', 'a', '2.0']
    assert typed['unit'].tolist() == ['', '', '']
    import pyarrow as pa
    pa.Table.from_pandas(typed, preserve_index=False)            # what write_table does: no ArrowInvalid, no ArrowTypeError


def test_a_column_the_table_lacks_reads_as_empty_in_every_row():
    frame = strength([1, 2, 3], [4, 5, 6])
    assert len(ms.select(frame, {'analysis': {'not': 'registered_calls'}})) == 6      # no other analysis here
    assert len(ms.select(frame, {'analysis': [None, '']})) == 6
    assert ms.select(frame, {'analysis': 'registered_calls'}).empty
    assert ms.select(frame.drop(columns='sample'), {'sample': {'not': ''}}).empty       # no per-sample rows without a sample column


def test_a_row_spec_that_selects_nothing_from_a_shared_table_writes_no_rows_and_does_not_fail_on_its_grouping_columns():
    """A table shared by several measures (one `analysis` each) that holds none of this spec's rows has none of its grouping
    columns either: the step has nothing to say, it does not raise."""
    frame = strength([1, 2, 3], [4, 5, 6]).assign(analysis='other')
    row = {**ROW, 'where': {'analysis': 'boundary_count'}, 'by': ['window_bp', 'condition']}
    levels, contrasts = run(frame, {'rows': [row]})
    assert levels.empty and contrasts.empty


def test_P03_positions_are_found_when_the_scope_columns_have_blank_or_float_cells_and_the_replicate_test_gives_2_over_210_at_4_against_6():
    """Tables read from files: a blank `depth_seed` is NaN and a column with a gap holds 200000.0 where the other table holds
    200000. The positions must still be found (a silent fall back to one value per sample would hide the unit), and the replicate
    permutation beside the positions test is exact: C(10, 4) = 210 assignments, two as extreme as a perfect separation."""
    rng = np.random.default_rng(5)
    samples = [(f'c{i}', 'Ctl') for i in range(4)] + [(f't{i}', 'Trt') for i in range(6)]
    pos = pd.DataFrame([(s, c, 200000, np.nan, p, 1.0 + (0.4 if c == 'Trt' else 0.0) + 0.01 * i + rng.normal(0, 0.3))
                        for i, (s, c) in enumerate(samples) for p in range(200)],
                       columns=['sample', 'condition', 'window_bp', 'depth_seed', 'pos', 'score'])
    per_sample = pos.groupby(['sample', 'condition'], as_index=False).agg(value=('score', 'mean')).assign(
        metric='strength', window_bp=200000.0, depth_seed=np.nan)
    row = {**ROW, 'by': ['window_bp', 'condition']}
    summary = {'rows': [row], 'positions': {'table': 'positions.tsv', 'value': 'score', 'by': ['pos']}}
    _, contrasts = ms.summarize({'saddle/strength.tsv': per_sample, 'positions.tsv': pos}, summary, measure='m', reference_condition='Ctl')
    main = contrasts[contrasts['reading'] == 'primary'].iloc[0]
    assert main['test'] == 'rank_sum_positions' and (main['n_ref'], main['n_cond']) == (200, 200) and 'unit_positions_not_replicates' in flags(main)
    beside = contrasts[contrasts['reading'] == 'test:replicate_permutation'].iloc[0]
    assert (beside['n_ref'], beside['n_cond']) == (4, 6) and beside['p'] == pytest.approx(2 / 210) and beside['n_assignments'] == 210


def test_a_summary_none_of_whose_declared_tables_was_delivered_writes_two_empty_tables_and_says_which_it_looked_for(tmp_path):
    """S3-6b: no data row and a flag, not a silent absence; a table that was delivered (even one with no row of the spec) is no flag."""
    layered = shipped()
    op = layered.operators['measure_summary']
    (tmp_path / 'other').mkdir()
    path = tmp_path / 'other' / 'thing.parquet'
    strength([1, 2, 3, 4], [5, 6, 7, 8]).to_parquet(path)
    obj = StepInput('t', 'metric_table', path, None, {})
    summary = {'rows': [ROW, {**ROW, 'table': 'saddle/values.tsv'}], 'positions': {'table': 'saddle/positions.tsv', 'value': 'score', 'by': ['pos']}}
    params = _defaults(layered, 'measure_summary', summary=summary, measure='m', reference_condition='Ctl')
    out = op.run(fresh(tmp_path, 'none'), {'tables': [obj]}, params)
    from assets.operators._common import read_table
    assert out.stats == {'n_levels': 0, 'n_contrasts': 0}
    assert len(read_table(out.files['levels'])[0]) == 0 and len(read_table(out.files['contrasts'])[0]) == 0
    for fact in out.facts.values():
        assert fact['summary_flags'] == ['no_declared_table_delivered']
        assert fact['tables_looked_for'] == ['saddle/positions.tsv', 'saddle/strength.tsv', 'saddle/values.tsv']
        assert fact['summary_line'] == 'no summary: none of saddle/positions.tsv, saddle/strength.tsv, saddle/values.tsv was delivered'
    (tmp_path / 'saddle').mkdir()
    path = tmp_path / 'saddle' / 'strength.parquet'
    strength([1, 2, 3, 4], [5, 6, 7, 8]).to_parquet(path)
    there = StepInput('t2', 'metric_table', path, None, {})
    out = op.run(fresh(tmp_path, 'one'), {'tables': [there]}, params)
    # the two rows of the delivered table, and S3-7's flagged `table_not_found` row for the declared table that is missing beside it
    assert out.stats['n_levels'] == 3 and 'summary_flags' not in out.facts['levels']


def test_a_plan_with_no_second_condition_gets_the_levels_and_contrasts_with_no_row_flagged_no_second_condition(tmp_path):
    """S3-6b (L24): the planner sets `no_contrast` when the dataset holds one condition; the levels are as usual, the contrasts have no
    row and their facts say why (the delivery records the line for the table it does not write)."""
    layered = shipped()
    op = layered.operators['measure_summary']
    (tmp_path / 'saddle').mkdir()
    path = tmp_path / 'saddle' / 'strength.parquet'
    strength([1, 2, 3, 4], [5, 6, 7, 8]).to_parquet(path)
    obj = StepInput('t', 'metric_table', path, None, {})
    base = _defaults(layered, 'measure_summary', summary=SUMMARY, measure='m', reference_condition='Ctl')
    out = op.run(fresh(tmp_path, 'with'), {'tables': [obj]}, base)
    assert out.stats == {'n_levels': 2, 'n_contrasts': 1} and 'summary_line' not in out.facts['contrasts']
    reason = 'no second condition: the dataset holds one condition'
    out = op.run(fresh(tmp_path, 'without'), {'tables': [obj]}, {**base, 'reference_condition': None, 'no_contrast': reason})
    assert out.stats['n_levels'] == 2 and out.stats['n_contrasts'] == 0
    assert out.facts['contrasts']['summary_flags'] == ['no_second_condition'] and out.facts['contrasts']['summary_line'] == f'no contrasts: {reason}'
    assert 'summary_line' not in out.facts['levels']


def test_the_step_stores_a_table_whose_columns_mix_numbers_and_blanks(tmp_path):
    """A condition with two samples has no p (a blank) beside one with four (a number): the tables still store, the column numeric."""
    layered = shipped()
    op = layered.operators['measure_summary']
    (tmp_path / 'saddle').mkdir()
    path = tmp_path / 'saddle' / 'strength.parquet'
    strength([1, 2, 3, 4], [5, 6, 7, 8], other=[9, 10]).to_parquet(path)
    obj = StepInput('t', 'metric_table', path, None, {})
    params = _defaults(layered, 'measure_summary', summary=SUMMARY, measure='m', reference_condition='Ctl')
    out = op.run(fresh(tmp_path, 'mixed'), {'tables': [obj]}, params)
    from assets.operators._common import read_table
    contrasts = read_table(out.files['contrasts'])[0].set_index('condition')
    assert contrasts.loc['Trt', 'p'] == pytest.approx(2 / 70) and pd.isna(contrasts.loc['Oth', 'p'])
    assert 'n_too_small_for_test' in contrasts.loc['Oth', 'flags']


def test_positions_belong_to_the_primary_row_of_their_own_kind_and_a_companion_reading_is_tested_over_its_own_values():
    """A table that holds several metrics per position (centre O/E, over the donut): the positions declared are those of one metric.
    A companion reading, or a row of another metric, is not ranked over them (it would repeat the primary's p under its own name)."""
    rng = np.random.default_rng(7)
    samples = [(f'c{i}', 'Ctl') for i in range(3)] + [(f't{i}', 'Trt') for i in range(3)]
    pos = pd.DataFrame([(s, c, m, p, 1.0 + (0.5 if c == 'Trt' else 0.0) + rng.normal(0, 0.3)) for s, c in samples
                        for m in ('centre', 'donut') for p in range(100)], columns=['sample', 'condition', 'metric', 'pos', 'score'])
    per_sample = pos.groupby(['sample', 'condition', 'metric'], as_index=False).agg(value=('score', 'mean'))
    primary = {'table': 'saddle/strength.tsv', 'where': {'metric': 'centre'}, 'value': 'value', 'by': ['condition']}
    donut = {**primary, 'where': {'metric': 'donut'}, 'reading': 'bg:donut'}
    other = {**primary, 'where': {'metric': 'donut'}}                                  # an untagged row of another metric
    summary = {'rows': [primary, donut, other], 'positions': {'table': 'positions.tsv', 'where': {'metric': 'centre'}, 'value': 'score', 'by': ['pos']}}
    _, contrasts = ms.summarize({'saddle/strength.tsv': per_sample, 'positions.tsv': pos}, summary, measure='m', reference_condition='Ctl')
    by = {(r['row_kind'], r['reading']): r for _, r in contrasts.iterrows() if r['reading'] != 'test:replicate_permutation'}
    assert by[('metric=centre', 'primary')]['test'] == 'rank_sum_positions'
    assert by[('metric=donut', 'bg:donut')]['test'] == 'rank_sum_samples' and by[('metric=donut', 'primary')]['test'] == 'rank_sum_samples'


# ---------------------------------------------------------- 4b lane F: a row carries the unit, the reason and the left-out items its table holds


def test_a_row_spec_gives_its_own_unit_a_unit_column_of_the_table_comes_next_and_the_measures_unit_is_the_last_word():
    frame = strength([1, 2, 3, 4], [5, 6, 7, 8])
    both = {'rows': [{**ROW, 'unit': 'balanced contacts per pixel'}, {**ROW, 'where': {'metric': 'other'}}]}
    two = pd.concat([frame, frame.assign(metric='other')], ignore_index=True)
    levels, _ = run(two, summary=both, unit='O/E ratio')
    assert set(levels.loc[levels['row_kind'] == 'metric=strength', 'unit']) == {'balanced contacts per pixel'}
    assert set(levels.loc[levels['row_kind'] == 'metric=other', 'unit']) == {'O/E ratio'}      # no unit of its own: the measure's
    levels, _ = run(frame.assign(unit='bp'), unit='O/E ratio')                                     # the table says it
    assert set(levels['unit']) == {'bp'}


def test_a_reason_column_is_copied_into_the_row_of_a_condition_that_has_no_value_and_that_row_is_kept():
    frame = strength([1, 2, 3, 4], [5, 6, 7, 8])
    single = pd.DataFrame({'sample': ['s1', 's2'], 'condition': ['Solo', 'Solo2'], 'metric': 'strength', 'value': [np.nan, np.nan],
                           'reason': ['needs two samples per condition; 1 sample', 'needs two samples per condition; 1 sample']})
    levels, _ = run(pd.concat([frame, single], ignore_index=True), summary={'rows': [{**ROW, 'reason': 'reason'}]})
    by = levels.set_index('condition')
    assert by.loc['Ctl', 'reason'] == '' and by.loc['Ctl', 'value'] == 2.5
    for name in ('Solo', 'Solo2'):                                                                 # kept, flagged, with the cause
        assert 'no_finite_values' in flags(by.loc[name]) and by.loc[name, 'n'] == 1
        assert by.loc[name, 'reason'] == 'needs two samples per condition; 1 sample'
    nothing = frame.assign(value=np.nan, reason='no replicate pair in either condition')
    levels, _ = run(nothing, summary={'rows': [{**ROW, 'reason': 'reason'}]})
    assert set(levels['reason']) == {'no replicate pair in either condition'} and all('no_finite_values' in flags(r) for _, r in levels.iterrows())


def test_left_out_items_are_copied_from_a_column_of_the_table_or_from_a_companion_table():
    frame = strength([1, 2, 3, 4], [5, 6, 7, 8]).assign(left_out='chr16, chr30: 51 bins needed')
    levels, _ = run(frame, summary={'rows': [{**ROW, 'left_out': 'left_out'}]})
    assert set(levels['left_out']) == {'chr16, chr30: 51 bins needed'}
    companion = pd.DataFrame({'chrom': ['ALL', 'chr1'], 'left_out': ['chr16', 'chr1 only']})
    spec = {'rows': [{**ROW, 'left_out': {'table': 'sim/similarity.tsv', 'where': {'chrom': 'ALL'}, 'column': 'left_out'}}]}
    levels, _ = ms.summarize({'saddle/strength.tsv': strength([1, 2, 3, 4], [5, 6, 7, 8]), 'sim/similarity.tsv': companion}, spec,
                             measure='m', reference_condition='Ctl')
    assert set(levels['left_out']) == {'chr16'}
    levels, _ = run(strength([1, 2, 3, 4], [5, 6, 7, 8]))                                          # not declared: empty, as before
    assert set(levels['left_out']) == {''}


def test_a_requirement_that_judged_no_unit_adds_the_no_units_flag_and_a_judged_one_does_not():
    frame = strength([1, 2, 3, 4], [5, 6, 7, 8])
    levels, _ = run(frame, requirements=ORIENTATION, quality={})
    assert all('quality_unchecked:orientation:no_units' in flags(r) and 'rests_on:orientation:0/0' in flags(r) for _, r in levels.iterrows())
    levels, _ = run(frame, requirements=ORIENTATION, quality={**oriented('c1', 0.5), **oriented('t1', 0.5)})
    assert not any('no_units' in f for _, r in levels.iterrows() for f in flags(r))
