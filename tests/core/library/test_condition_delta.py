"""Exact-object condition contrasts feed the existing association step."""
import numpy as np
import pandas as pd
import pytest

from tests.helpers.engine import toy_workspace
from tests.helpers.library import context, operator_module, table_input


def test_signed_condition_deltas_correlate_across_bins(tmp_path):
    keys = ['chrom', 'start', 'end']
    bins = pd.DataFrame({'chrom': ['chrA'] * 5, 'start': range(0, 50, 10), 'end': range(10, 60, 10)})
    delta = operator_module('condition_delta')

    def build(axis, before, after, mode='difference'):
        tracks = []
        for condition, samples in [('Control', before), ('Treatment', after)]:
            for index, readings in enumerate(samples):
                name = f'{axis}-{condition}-{index}'
                table = bins.assign(value=readings)
                path = tmp_path / f'{name}.tsv'
                table.iloc[::-1].to_csv(path, sep='\t', index=False)
                tracks.append(table_input(path, sample=name, condition=condition))
        result = delta.run(context(tmp_path, f'{axis}-{mode}'), {'values': tracks}, dict(
            delta_keys=keys, delta_value='value', delta_mode=mode, reference_condition='Control'))
        return result.files['delta']

    x = build('x', [[2, 1, 0, -3, 4], [4, 3, 2, -1, 4]],
              [[2, 2, 2, 2, 3], [2, 2, 4, 2, np.nan]])
    y = build('y', [[1, 1, 1, 1, 1]], [[2, 2 ** 2, 2 ** 4, 2 ** 6, 1]], 'log2_ratio')
    xd = pd.read_parquet(x).sort_values('start')
    yd = pd.read_parquet(y).sort_values('start')
    np.testing.assert_allclose(xd.delta, [-1, 0, 2, 4, np.nan])
    np.testing.assert_allclose(yd.delta, [1, 2, 4, 6, 0])
    assert xd.n_comparison.tolist() == [2, 2, 2, 2, 1]

    association = operator_module('feature_association')
    result = association.run(context(tmp_path, 'association'), {'x': [table_input(x)], 'y': [table_input(y)]},
                             dict(keys=keys, by=[], x_column='delta', y_column='delta', x_name='x', y_name='y',
                                  bootstrap_reps=0, bootstrap_seed=0, interval_tail=0.025, reference_condition=None,
                                  strata=None, strata_sign=False, residual_strata=None, residual_covariate=None,
                                  result_key='track_delta'))
    row = pd.read_parquet(result.files['associations']).iloc[0]
    assert (row.n, row.n_missing) == (4, 1)
    assert row.spearman == pytest.approx(1)
    assert row.pearson == pytest.approx(1)


def test_oci_gc_association_plans_from_native_measures(tmp_path):
    ws = toy_workspace(tmp_path)
    plan = ws.compose(measures=['open_chromatin_index', 'oci_feature_association'],
                      params={'signal_track': 'gc', 'bin_size': 50000}, plan_only=True)
    assert plan['status'] == 'completed' and plan.get('plan_only'), plan.get('errors')
    assert 'oci_feature_association.associations' in plan['measure_ports']
    assert any(' = feature_association(' in step for step in plan['plan'])
