"""The pooling axis computed on the synthetic toy data: each of the two measures runs once and delivers both readings with their own
pair table and verdict, and the new readings' numbers are the ones the tables they come from give. Periodic and on demand (E2E)."""
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

from tests.core.engine.test_composing import ws  # noqa: F401
from tests.helpers.external_sets import declaration


def tables(result, name):
    folder = Path(result['delivery_folder'])
    found = sorted(folder.rglob(name))
    assert len(found) == 1, (name, found)
    return pd.read_csv(found[0], sep='\t')


def test_site_pair_contacts_delivers_the_equal_weight_reading_beside_the_pooled_one(ws, tmp_path):  # noqa: F811
    sites = tmp_path / 'sites.bed'
    sites.write_text(''.join(f'chrA\t{x}\t{x + 100}\n' for x in range(2_000_000, 4_000_000, 500_000)))
    external = {'toy_sites': declaration(sites, type_='peak_set', adapter='peak_bed', assembly='synth1')}
    plan = ws.compose(['site_pair_contacts'], params={'site_pair_sets': ['toy_sites']}, external_sets=external, plan_only=True)
    assert plan['status'] == 'completed', plan.get('errors')
    expanded = ws.store.read_receipt(plan['run_id'])['expanded']
    differences = {s['params']['result_key']: s for s in expanded if s.get('operator') == 'sample_pair_difference'}
    assert {'site_pair_contacts', 'site_pair_contacts_equal_weight'} <= set(differences)
    contrasts = {s['params'].get('analysis') or s['params'].get('result_key') for s in expanded if s.get('operator') == 'pair_contrast'}
    assert {'site_pair_contacts', 'site_pair_contacts_equal_weight'} <= contrasts

    result = ws.run_plan(plan['plan_id'])
    assert result['status'] == 'completed', (result.get('errors'), result.get('failed_steps'))
    summary = tables(result, 'measure_loops/summary.tsv')
    pairs = tables(result, 'sample_pair_difference/pairs.tsv')
    contrast = tables(result, 'pair_contrast/contrast.tsv')
    # the pileup labels both readings site_pair_contacts; the pair table tells them by metric, the verdicts by their own analysis
    assert set(pairs.metric) == {'pooled_observed_over_shifted_control', 'center_oe_over_shifted_control'}, sorted(set(pairs.metric))
    assert {'site_pair_contacts', 'site_pair_contacts_equal_weight'} <= set(contrast.analysis), sorted(set(contrast.analysis))
    equal = pairs[pairs.metric.eq('center_oe_over_shifted_control')]
    own = summary[summary.metric.eq('center_oe_over_shifted_control')].set_index('sample')['value']
    for row in equal.itertuples():                 # the pair table reads the equal-weight number of each sample, as the summary has it
        assert row.value_a == pytest.approx(own[row.sample_a]) and row.value_b == pytest.approx(own[row.sample_b])
    assert contrast[contrast.analysis.eq('site_pair_contacts_equal_weight')].verdict.notna().all()


def test_adjacent_domain_contacts_delivers_the_pooled_reading_beside_the_equal_block_one(ws):  # noqa: F811
    plan = ws.compose(['adjacent_domain_contacts'], plan_only=True)
    assert plan['status'] == 'completed', plan.get('errors')
    expanded = ws.store.read_receipt(plan['run_id'])['expanded']
    operators = {s['operator'] for s in expanded}
    assert 'pooled_feature_mean' in operators
    differences = {s['params']['result_key'] for s in expanded if s.get('operator') == 'sample_pair_difference'}
    assert {'adjacent_domain_contacts', 'adjacent_domain_contacts_pooled'} <= differences

    result = ws.run_plan(plan['plan_id'])
    assert result['status'] == 'completed', (result.get('errors'), result.get('failed_steps'))
    values = tables(result, 'measure_domains/values.tsv')
    summary = tables(result, 'measure_domains/summary.tsv')
    pooled = tables(result, 'pooled_feature_mean/summary.tsv')
    assert set(pooled.metric) == {'adjacent_domain_oe_pooled'}
    blocks = values[values.metric.eq('adjacent_domain_oe')]
    for row in pooled.itertuples():                # every finite pixel of every block once, from the block table of that sample
        mine = blocks[blocks['sample'].eq(row.sample)]
        if 'window_bp' in pooled:                  # and of that window
            mine = mine[mine.window_bp.eq(row.window_bp)]
        mine = mine[mine.value.notna() & (mine.n_valid > 0)]
        if len(mine):
            assert row.value == pytest.approx((mine.value * mine.n_valid).sum() / mine.n_valid.sum())
    equal = summary[summary.metric.eq('adjacent_domain_oe')]
    assert set(equal['sample']) == set(pooled['sample'])
    assert tables(result, 'pair_contrast/contrast.tsv').analysis.isin(['adjacent_domain_contacts_pooled']).any()
    assert np.isfinite(pooled.value).any()
