"""The `contact_scale` axis of loop_anchor_pair_contacts (L27, DESIGN-READINGS axis 2): beside the O/E reading, each sample's
contacts at the same pairs and pixels scaled to one total per map (GENOVA's equal-total scaling). Synthetic maps only.

The property: O/E divides each sample by its own distance expectation, so a change of the contact decay (here every contact beyond
100 kb x 1.4 in the treated map) cancels in O/E and shows in the scaled contacts."""
import cooler
import cooltools
import numpy as np
import pandas as pd
import pytest
import yaml

from hicagent.schema import StepContext, StepInput
from tests.helpers.library import operator_module
from tests.helpers.library_tree import REPO

common = operator_module('_common')
BIN, N, TOTAL = 10000, 300, 100_000_000
PAIRS = [(500000, 900000), (800000, 1500000), (1000000, 2300000), (1200000, 1800000)]


def p_of_s(distance_bins, long_range_gain):
    counts = 1e5 / (1.0 + distance_bins) ** 1.1
    return np.where(distance_bins >= 10, counts * long_range_gain, counts)


def measured(tmp_path, name, long_range_gain, scaled=True):
    """One sample's summary table: a decaying map whose contacts beyond 100 kb are `long_range_gain` times the base decay."""
    ctx = StepContext(tmp_path / name, tmp_path, 1, {}, 'test')
    ctx.staging.mkdir(parents=True)
    bins = pd.DataFrame({'chrom': 'chrA', 'start': np.arange(N) * BIN, 'end': (np.arange(N) + 1) * BIN})
    ii, jj = np.triu_indices(N)
    counts = np.round(p_of_s(jj - ii, long_range_gain))
    path = tmp_path / f'{name}.cool'
    cooler.create_cooler(str(path), bins, pd.DataFrame({'bin1_id': ii, 'bin2_id': jj, 'count': counts}))
    clr = cooler.Cooler(str(path))
    with clr.open('r+') as h:
        h['bins'].create_dataset('weight', data=np.ones(N))
        h['bins/weight'].attrs['ignore_diags'] = 2
    view = pd.DataFrame([['chrA', 0, N * BIN, 'chrA']], columns=['chrom', 'start', 'end', 'name'])
    exp = cooltools.expected_cis(clr, view_df=view, smooth=False, ignore_diags=0, nproc=1)
    matrices = [StepInput(name, 'matrix', path, None, {'sample': name, 'condition': name[0]})]
    expecteds = [StepInput('e' + name, 'expected_table', common.write_table(ctx, f'e{name}.parquet', exp), None, {'source_matrix': name})]
    frame = pd.DataFrame({'chrom1': 'chrA', 'start1': [a for a, _ in PAIRS], 'end1': [a + BIN for a, _ in PAIRS],
                          'chrom2': 'chrA', 'start2': [b for _, b in PAIRS], 'end2': [b + BIN for _, b in PAIRS]})
    ref = StepInput('loops', 'loop_set', common.write_table(ctx, 'loops.parquet', frame), None, {})
    params = dict(feature_kind='loop', view='chrom', chroms=[], weight='weight', flank=50000, center_window=1, min_diag=2,
                  min_distance=100000, max_distance=2000000, batch_size=2, expected_value_col='balanced.avg',
                  common_support='center', result_key='primary', depth_seed=None, shift_controls=0, min_shift=100000,
                  max_shift=300000, shift_seed=0, backgrounds=[], scaled_total=TOTAL if scaled else None)
    result = operator_module('measure_features').run(ctx, {'matrices': matrices, 'expecteds': expecteds, 'reference_set': [ref]}, params)
    table = common.read_table(result.files['summary'])[0]
    return table.set_index('metric').value, counts, ii, jj


def test_scaled_contacts_rise_where_a_long_range_gain_leaves_o_e_flat(tmp_path):
    base, base_counts, ii, jj = measured(tmp_path, 'C1', 1.0)
    gain, gain_counts, _, _ = measured(tmp_path, 'T1', 1.4)
    assert gain['center_oe'] == pytest.approx(base['center_oe'], rel=1e-3)          # O/E divides the gain out: flat
    assert gain['scaled_contacts'] > 1.2 * base['scaled_contacts']                   # the scaled contacts keep it
    # the definition: the mean balanced contacts at the pairs' centre pixels times the total over the balanced cis total
    for value, counts in ((base, base_counts), (gain, gain_counts)):
        total = counts.sum()                                                         # weight 1: the upper triangle with the diagonal
        assert value['balanced_cis_total'] == pytest.approx(total)
        at_pairs = np.mean([counts[(ii == a // BIN) & (jj == b // BIN)][0] for a, b in PAIRS])
        assert value['scaled_contacts'] == pytest.approx(at_pairs * TOTAL / total, rel=1e-9)


def test_the_scaled_reading_is_off_unless_asked_and_moves_no_other_row(tmp_path):
    off, _, _, _ = measured(tmp_path / 'off', 'C1', 1.4, scaled=False)
    on, _, _, _ = measured(tmp_path / 'on', 'C1', 1.4)
    assert 'scaled_contacts' not in off.index and 'balanced_cis_total' not in off.index
    pd.testing.assert_series_equal(off, on.drop(['scaled_contacts', 'balanced_cis_total']))


def test_the_measure_declares_the_axis_with_oe_the_default_and_scaled_computed_beside():
    spec = yaml.safe_load((REPO / 'sets/core/measures/loop_anchor_pair_contacts.yaml').read_text())
    axis = spec['readings']['contact_scale']
    options = {o['name']: o for o in axis['options']}
    assert axis['kind'] == 'school' and [o['name'] for o in axis['options'] if o.get('default')] == ['oe']
    assert options['scaled']['computed'] == 'beside' and options['scaled']['cost'] == 'cheap' and options['scaled']['sets'] == {}
    tagged = [r for r in spec['summary']['rows'] if r.get('reading') == 'contact_scale:scaled']
    assert len(tagged) == 1 and tagged[0]['where']['metric'] == 'scaled_contacts'
    assert spec['verdict']['scaled']['result_key'] == tagged[0]['contrast'] == 'loop_anchor_pair_contacts_scaled'
    fragment = yaml.safe_load((REPO / 'sets/core/fragments/loop-anchor-pair-contacts/fragment.yaml').read_text())
    step = next(s for s in fragment['steps'] if s['id'] == 'measure')
    assert step['params']['scaled_total'] == TOTAL
