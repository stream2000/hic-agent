"""chromosome_pair_blocks and cis_trans_plateau (F3, retro Q10-4 / L24): synthetic tables only.

A planted block of chromosomes (a higher O/E inside than outside) is found, with a small p on both nulls; a matrix with no
planted structure gives a block that is not unusual once the pick is counted (p_selected is not small), while the label null
is the optimistic one; fewer chromosomes than twice the minimum, or a pair with no O/E, is a row with the reason and no block;
the null is reproducible and one sample's p does not depend on the other samples. The plateau is where the log-log slope
of the cis curve stays level; cis reaches trans is a separate reading; a curve with no plateau is a row with the reason."""
from pathlib import Path

import numpy as np
import pandas as pd
import pytest
import yaml

from tests.helpers.library import SET, context, defaults, operator_module, shipped, table_input

CHROMS = [f'chr{i}' for i in range(1, 13)]


def pairs_table(rng, block=(), boost=2.0, chroms=CHROMS, sample='s1', condition='ctl', zero=None):
    rows = []
    for i, a in enumerate(chroms):
        for b in chroms[i + 1:]:
            oe = float(np.exp(rng.normal(0, 0.08)))
            if a in block and b in block:
                oe *= boost
            if zero == (a, b):
                oe = 0.0
            rows.append(dict(sample=sample, condition=condition, chrom1=a, chrom2=b, oe=oe))
    return pd.DataFrame(rows)


def run_blocks(tmp_path, frames, **changes):
    module = operator_module('chromosome_pair_blocks')
    tmp_path.mkdir(parents=True, exist_ok=True)
    inputs = []
    for k, frame in enumerate(frames):
        path = tmp_path / f'pairs{k}.parquet'
        frame.to_parquet(path)
        inputs.append(table_input(path, name=f'pairs{k}'))
    ctx = context(tmp_path, 'blocks' + str(len(list(tmp_path.glob('blocks*')))))
    params = defaults(shipped(), 'chromosome_pair_blocks', **{'B': 200, **changes})
    out = module.run(ctx, {'pairs': inputs}, params)
    return pd.read_parquet(out.files['blocks']), pd.read_parquet(out.files['block_members'])


def test_a_planted_block_is_found_with_its_ratio_and_a_small_p_on_both_nulls(tmp_path):
    planted = ('chr3', 'chr5', 'chr7', 'chr11')
    blocks, members = run_blocks(tmp_path, [pairs_table(np.random.default_rng(1), block=planted)])
    row = blocks.iloc[0]
    assert set(row.block_chroms.split(',')) == set(planted) and row.n_block == 4 and row.not_evaluable == ''
    assert 1.6 < row.oe_ratio < 2.4 and row.mean_oe_within > 1.5 > row.mean_oe_between * 1.0
    assert row.p_label <= 0.02 and row.p_selected <= 0.02 and row.p_floor == pytest.approx(1 / 201)
    assert set(members.loc[members.in_block, 'chrom']) == set(planted) and len(members) == len(CHROMS)
    assert 'average-linkage' in row.selected_by and row.n == len(CHROMS)


def test_with_no_planted_block_the_pick_is_not_unusual_once_it_is_counted(tmp_path):
    ps = []
    for seed in range(8):
        blocks, _ = run_blocks(tmp_path / str(seed), [pairs_table(np.random.default_rng(100 + seed))])
        ps.append(blocks.iloc[0])
    p_selected = np.array([r.p_selected for r in ps])
    p_label = np.array([r.p_label for r in ps])
    # the pick is the best node of the tree: the label null (a random set of that size) is optimistic about it, the
    # selection-included null is not: its p is near uniform, the label p is small more often
    assert (p_selected < 0.05).mean() <= 0.25
    assert p_label.mean() < p_selected.mean()


def test_the_same_seed_gives_the_same_p_and_one_samples_p_does_not_depend_on_the_others(tmp_path):
    a = pairs_table(np.random.default_rng(3), block=('chr2', 'chr4', 'chr6'), sample='a')
    b = pairs_table(np.random.default_rng(4), block=('chr1', 'chr8', 'chr9'), sample='b', condition='trt')
    both, _ = run_blocks(tmp_path / 'x', [a, b])
    alone, _ = run_blocks(tmp_path / 'y', [a])
    again, _ = run_blocks(tmp_path / 'z', [a, b])
    cols = ['block_chroms', 'oe_ratio', 'p_label', 'p_selected']
    pd.testing.assert_frame_equal(both[cols], again[cols])
    pd.testing.assert_frame_equal(both[cols].iloc[[0]].reset_index(drop=True), alone[cols])
    assert list(both['sample']) == ['a', 'b'] and list(both.condition) == ['ctl', 'trt']


def test_too_few_chromosomes_or_a_pair_with_no_oe_is_a_row_with_the_reason_and_no_block(tmp_path):
    few = pairs_table(np.random.default_rng(5), chroms=CHROMS[:5])
    zero = pairs_table(np.random.default_rng(6), zero=('chr1', 'chr2'), sample='z')
    blocks, members = run_blocks(tmp_path, [few, zero])
    short, empty = blocks.iloc[0], blocks.iloc[1]
    assert short.n_block == 0 and short.block_chroms == '' and np.isnan(short.oe_ratio)
    assert '6 chromosomes needed for a block of 3' in short.not_evaluable and short.n == 5 and short.min_n == 6
    assert 'O/E of 0' in empty.not_evaluable and np.isnan(empty.p_selected) and empty.n_block == 0
    assert members.empty


def test_the_block_size_is_bounded_by_the_parameters(tmp_path):
    frame = pairs_table(np.random.default_rng(7), block=('chr1', 'chr2', 'chr3', 'chr4', 'chr5'))
    blocks, _ = run_blocks(tmp_path, [frame], max_block_share=0.34)
    assert blocks.iloc[0].n_block <= 4 and blocks.iloc[0].max_block_share == 0.34
    blocks, _ = run_blocks(tmp_path / 'm', [frame], min_block_size=4)
    assert blocks.iloc[0].n_block >= 4 and blocks.iloc[0].min_block_size == 4


# ----------------------------------------------------------------------------------------------------- the plateau
def decay_curve(sample='s1', chrom='chr1', knee=80, last=250, aggregate=1e-12, floor=0.0, slope=-1.0, contacts=5000):
    """A 1 Mb-band cis curve (probability per bp^2): a power law of `slope` up to `knee` Mb, level after it (a level `floor` times
    the value at the knee, 0 = it keeps the power law)."""
    mid = (np.arange(last) + 0.5) * 1e6
    prob = 1e-9 * (mid / 1e6) ** slope
    if floor:
        at_knee = 1e-9 * knee ** slope
        prob = np.where(mid / 1e6 > knee, at_knee, prob)
    return pd.DataFrame(dict(sample=sample, condition='ctl', chrom=chrom, distance_mid_bp=mid, cis_probability=prob,
                             cis_contacts=np.full(last, contacts), trans_aggregate=aggregate))


def run_plateau(tmp_path, *frames, **params):
    module = operator_module('cis_trans_plateau')
    tmp_path.mkdir(parents=True, exist_ok=True)
    inputs = []
    for k, frame in enumerate(frames):
        path = tmp_path / f'curve{k}.parquet'
        frame.to_parquet(path)
        inputs.append(table_input(path, name=f'probabilities{k}'))
    ctx = context(tmp_path, 'plateau' + str(len(list(tmp_path.glob('plateau*')))))
    out = module.run(ctx, {'probabilities': inputs}, {**defaults(shipped(), 'cis_trans_plateau'), **params})
    return pd.read_parquet(out.files['plateau']), pd.read_parquet(out.files['cis_vs_trans'])


def test_the_plateau_is_where_the_curve_stops_falling_and_follows_the_knee_not_a_fixed_distance(tmp_path):
    """A power law that goes level at 40 Mb and one that goes level at 120 Mb: the plateau follows the curve (to within the
    smoothing window), so the rule is not a distance."""
    early, late = decay_curve(knee=40, floor=1), decay_curve(sample='s2', knee=120, floor=1)
    table, _ = run_plateau(tmp_path, early, late)
    first, second = table.iloc[0], table.iloc[1]
    assert first.plateau_reached and second.plateau_reached
    assert 40e6 <= first.plateau_distance_bp <= 40e6 * 1.3 and 120e6 <= second.plateau_distance_bp <= 120e6 * 1.3
    assert first.plateau_slope >= -first.max_decay_slope and first.not_evaluable == ''
    assert first.level_span_factor >= first.min_level_span and list(table['sample']) == ['s1', 's2']


def test_a_curve_that_keeps_falling_has_no_plateau_and_says_so_even_far_above_the_trans_level(tmp_path):
    table, _ = run_plateau(tmp_path, decay_curve())
    row = table.iloc[0]
    assert not row.plateau_reached and np.isnan(row.plateau_distance_bp)
    assert row.last_slope == pytest.approx(-1.0, abs=0.05)
    assert 'still falling at the longest measurable band' in row.not_evaluable and row.n_bands == 250


def test_a_level_run_shorter_than_the_span_a_plateau_needs_is_not_one(tmp_path):
    # level from 70 Mb on a 100 Mb chromosome: the smoothed slope is no steeper than the limit from ~76 Mb, a span of 1.3x
    table, _ = run_plateau(tmp_path, decay_curve(knee=70, last=100, floor=1))
    row = table.iloc[0]
    assert not row.plateau_reached and np.isnan(row.plateau_distance_bp)
    assert 'less than the 1.5x a plateau needs' in row.not_evaluable and row.level_span_factor < 1.5


def test_a_band_with_no_contacts_or_too_few_bands_gives_no_slope_and_no_plateau(tmp_path):
    short = decay_curve(last=3)
    table, _ = run_plateau(tmp_path, short)
    assert not table.iloc[0].plateau_reached and 'not defined' in table.iloc[0].not_evaluable


def test_a_rise_after_the_plateau_does_not_cancel_it_and_is_reported(tmp_path):
    """The far end of a chromosome can rise (telomere-to-telomere contacts, a shrinking area). The curve stopped falling at 60 Mb:
    that is the plateau; the rise is read in max_slope_after."""
    curve = decay_curve(knee=60, last=250, floor=1)
    far = curve.distance_mid_bp > 200e6
    curve.loc[far, 'cis_probability'] *= np.exp((curve.loc[far, 'distance_mid_bp'] - 200e6) / 20e6)
    table, _ = run_plateau(tmp_path, curve)
    row = table.iloc[0]
    assert row.plateau_reached and 60e6 <= row.plateau_distance_bp <= 60e6 * 1.3
    assert row.max_slope_after > 1.0 and abs(row.plateau_slope) < 0.25


def test_thin_bands_past_the_longest_measurable_one_do_not_move_the_plateau(tmp_path):
    curve = decay_curve(knee=60, last=250, floor=1)
    thin = curve.distance_mid_bp > 200e6
    curve.loc[thin, 'cis_contacts'] = 3
    curve.loc[thin, 'cis_probability'] = curve.loc[thin, 'cis_probability'] * np.where(np.arange(thin.sum()) % 2, 1e-4, 1e3)
    table, _ = run_plateau(tmp_path, curve)
    row = table.iloc[0]
    assert row.plateau_reached and row.last_distance_bp == 199.5e6 and row.min_band_contacts == 100


def test_cis_reaches_trans_is_its_own_reading_never_the_plateau(tmp_path):
    """The curve levels off well above trans: a plateau and no crossing. A curve that falls to trans and goes below: a crossing."""
    above = decay_curve(knee=60, floor=1, aggregate=1e-12)           # level at 1e-9 / 60 ~ 1.7e-11, 17x trans
    falls = decay_curve(sample='s2', aggregate=1e-9 * 100 ** -1.0)   # the power law hits trans at 100 Mb
    table, vs = run_plateau(tmp_path, above, falls)
    assert table.iloc[0].plateau_reached
    one, two = vs.iloc[0], vs.iloc[1]
    assert not one.cis_reaches_trans and np.isnan(one.cis_reaches_trans_distance_bp)
    assert one.last_cis_over_trans == pytest.approx(1e-9 / 60 / 1e-12, rel=1e-6) and one.last_distance_bp == 249.5e6
    assert one.bands_at_or_below_trans == 0 and 'never reaches the trans level' in one.reason
    assert two.cis_reaches_trans and two.cis_reaches_trans_distance_bp == pytest.approx(100.5e6)
    assert two.last_cis_over_trans < 1 and two.bands_at_or_below_trans > 100 and two.reason == ''
    assert 'plateau' not in ' '.join(vs.columns)


def test_the_ratio_is_read_at_the_longest_band_with_enough_contacts(tmp_path):
    curve = decay_curve(knee=60, floor=1)
    curve.loc[curve.distance_mid_bp > 200e6, 'cis_contacts'] = 5      # too thin to count as measurable
    _, vs = run_plateau(tmp_path, curve)
    row = vs.iloc[0]
    assert row.last_distance_bp == 199.5e6 and row.last_cis_contacts == 5000 and row.min_band_contacts == 100
    _, none = run_plateau(tmp_path / 'thin', decay_curve(contacts=5))
    assert np.isnan(none.iloc[0].last_cis_over_trans) and 'no distance band holds 100 contacts' in none.iloc[0].ratio_reason
    assert row.ratio_reason == ''     # a ratio with a value carries no reason; the blank crossing's reason is its own column


def test_the_levelling_rule_has_no_default_that_is_null_and_each_has_a_basis():
    params = yaml.safe_load((Path(SET) / 'operators' / 'cis_trans_plateau.yaml').read_text())['operators']['cis_trans_plateau']['params']
    assert set(params) == {'slope_window_factor', 'max_decay_slope', 'min_level_span', 'min_band_contacts'}
    assert all(p['default'] is not None and 'Library choice' in p['basis'] for p in params.values())


# ------------------------------------------------------------------------------------------- the library-wide check
def test_a_table_whose_group_was_picked_by_a_statistic_names_the_pick_and_carries_a_p_that_counts_it():
    """Class: a group (a block, a cluster) picked by the data and then given a p that treats it as chosen beforehand. A delivered
    table that carries a p of the group (a `p_*` column) and `selected_by` (the statistic that picked it) must also carry
    `p_selected` (the null repeats the pick), and a `p_selected` needs `selected_by`. A table with `selected_by` and no p (a rule
    that cuts groups, a peak pick) is not a member. One member today: chromosome_pairs/blocks.tsv."""
    members, problems = [], []
    for path in sorted((Path(SET) / 'measures').glob('*.yaml')):
        measure = yaml.safe_load(path.read_text())
        name = path.stem
        for item in (measure or {}).get('delivers') or []:
            columns = set(item.get('columns') or [])
            has_p = any(c.startswith('p_') and c != 'p_floor' for c in columns)
            if 'p_selected' in columns or ('selected_by' in columns and has_p):
                members.append((name, item['table']))
                if not {'selected_by', 'p_selected'} <= columns:
                    problems.append((name, item['table'], 'needs both selected_by and p_selected'))
    assert members and not problems, (members, problems)
