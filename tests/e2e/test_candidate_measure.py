"""Prove a signed boundary contrast and its evidence through confirmation and workspace replay."""
import math
from pathlib import Path
import shutil
from statistics import median

import pandas as pd
import pytest
import yaml

from hicagent import open_workspace
from tests.helpers.engine import toy_workspace
from tests.helpers.output_content import assert_clean_outputs
from tests.helpers.synthetic import SYNTH

NAME = 'boundary_weakening_A_minus_B'
BOUNDARIES = 'boundary_per_boundary_change'
AXIS = 'reference_pc1'


def outputs(receipt):
    return {row['name']: row for row in receipt['outputs']}


def read_output(ws, receipt, name):
    return pd.read_parquet(ws.store.resolve(outputs(receipt)[name]['object_id']).path)


def expected_pairs(changes, axis):
    # Look up coordinates row by row and subtract the two raw readings.
    rows = []
    for (control, treated), positions in changes.groupby(['sample_a', 'sample_b']):
        assert set(positions.condition_a) == {'Control'}
        assert set(positions.condition_b) == {'Treatment'}
        a, b, unassigned = [], [], 0
        for pos in positions.rename(columns={'class': 'classification'}).itertuples():
            delta = pos.value_b - pos.value_a
            if pos.classification == 'not_evaluable' or not math.isfinite(delta):
                continue
            chrom, interval = pos.feature_id.rsplit(':', 1)
            start, end = map(int, interval.split('-'))
            midpoint = (start + end) // 2
            e1 = next((row.E1 for row in axis.itertuples()
                       if row.chrom == chrom and row.start <= midpoint < row.end), math.nan)
            if not math.isfinite(e1) or e1 == 0:
                unassigned += 1
            else:
                (a if e1 > 0 else b).append(delta)
        median_a = median(a) if a else math.nan
        median_b = median(b) if b else math.nan
        rows.append(dict(pair_label=f'{control}/{treated}', n_A=len(a), n_B=len(b), n_unassigned=unassigned,
                         median_A=median_a, median_B=median_b, delta_A_minus_B=median_a - median_b))
    return pd.DataFrame(rows).set_index('pair_label').sort_index()


def assert_evidence(receipt, origin, names):
    for output, expected in names.items():
        definitions = outputs(receipt)[output]['supporting_definitions']
        assert {item['name']: item['origin'] for item in definitions} == expected | (
            {NAME: origin} if output in ('estimate', 'pairs', 'plot') else {})
        assert all(item['revision'] for item in definitions)


def assert_only_script_recomputed(cold, changed):
    original = {(job['id'], job['job']): job for job in cold['steps'] if job['id'] != 'draw'}
    after = {(job['id'], job['job']): job for job in changed['steps']}
    assert after.keys() == original.keys()
    for key, job in after.items():
        before = original[key]
        assert job['status'] == 'completed'
        assert job['inputs'] == before['inputs']
        if job['id'] == 'difference':
            assert job['reused_from'] is None
            assert job['reuse_key'] != before['reuse_key']
        else:
            assert job['reused_from'] == cold['run_id']
            assert job['reuse_key'] == before['reuse_key']
            assert job['outputs'] == before['outputs']


def test_new_boundary_measure_matches_inputs_plot_and_saved_recipe(tmp_path):
    ws = toy_workspace(tmp_path)
    source = tmp_path / 'authored'
    shutil.copytree(Path(__file__).resolve().parents[1] / 'fixtures/candidate', source)
    flow = source / 'flow.yaml'
    params = {'chroms': ['chrA', 'chrB']}
    pointer = ws.local / 'measures' / f'{NAME}.yaml'

    explanation = ws.explain(flow=flow, params=params)
    assert explanation['status'] == 'ready', explanation['receipt'].get('errors')
    explained = ws.store.read_receipt(explanation['explain_run_id'])
    assert not explained['steps']
    assert not pointer.exists()

    result = ws.run_plan(explanation['plan_id'])
    assert result['status'] == 'completed', result
    cold = ws.store.read_receipt(result['run_id'])
    [script] = [job for job in cold['steps'] if job['id'] == 'difference']
    assert script['reused_from'] is None
    assert_clean_outputs(ws.store.root, [script], ws.dataset.path.parent, SYNTH, tmp_path / 'corners.bedpe')

    positions = read_output(ws, cold, 'positions')
    assert set(positions.branch) == {'main'} and set(positions.window_bp) == {500000}
    expected = expected_pairs(positions, read_output(ws, cold, 'track'))
    pairs = read_output(ws, cold, 'pairs').set_index('pair_label').sort_index()
    pd.testing.assert_frame_equal(pairs, expected, check_exact=False)
    contrasts = expected.delta_A_minus_B.dropna()
    assert len(contrasts) > 1 and median(contrasts) != 0
    delivery = tmp_path / cold['delivery_folder']
    estimate = pd.read_csv(delivery / 'boundary_difference/estimate.tsv', sep='\t').iloc[0]
    assert estimate['pairs'] == len(contrasts)
    assert estimate.estimate == pytest.approx(median(contrasts))
    plot = pd.read_csv(delivery / 'plots/boundary_difference.tsv', sep='\t').set_index('pair_label').sort_index()
    pd.testing.assert_series_equal(plot.delta_A_minus_B, expected.delta_A_minus_B, check_exact=False)
    assert (delivery / 'plots/boundary_difference.png').stat().st_size > 0

    registered = {BOUNDARIES: 'registered definition', AXIS: 'registered definition'}
    candidate_outputs = {name: registered for name in ('estimate', 'pairs')}
    flow_outputs = {'positions': {BOUNDARIES: registered[BOUNDARIES]}, 'track': {AXIS: registered[AXIS]},
                    'plot': registered, **candidate_outputs}
    assert_evidence(cold, 'new script', flow_outputs)

    helper = source / 'summary_stat.py'
    helper.write_text(helper.read_text().replace('return values.median()', 'return values.median() + 1.0'))
    authored = yaml.safe_load(flow.read_text())
    # The plot is a downstream consumer. Leave it out to isolate the script's cache miss.
    estimate_only = {**authored, 'steps': authored['steps'][:-1],
                     'outputs': {name: spec for name, spec in authored['outputs'].items() if name != 'plot'}}
    flow.write_text(yaml.safe_dump(estimate_only, sort_keys=False))
    changed_result = ws.run(flow=flow, params=params)
    assert changed_result['status'] == 'completed', changed_result
    changed = ws.store.read_receipt(changed_result['run_id'])
    assert_only_script_recomputed(cold, changed)
    assert read_output(ws, changed, 'estimate').estimate.item() == pytest.approx(median(contrasts) + 1.0)

    # Request just the plot so its failure leaves the run failed even though the measurement completed.
    failed_name = f'{NAME}_after_plot_failure'
    authored['steps'][2]['defines'] = failed_name
    authored['steps'][3]['params']['x'] = 'absent_column'
    authored['outputs'] = {'plot': authored['outputs']['plot']}
    flow.write_text(yaml.safe_dump(authored, sort_keys=False))
    failed_pointer = ws.local / 'measures' / f'{failed_name}.yaml'
    assert not failed_pointer.exists()
    failed_result = ws.run(flow=flow, params=params)
    # A failed job can return to the caller before the execution thread has published.
    ws._threads[failed_result['run_id']].join()
    failed = ws.store.read_receipt(failed_result['run_id'])
    assert failed['status'] == 'failed', failed['errors']
    jobs = {job['id']: job for job in failed['steps']}
    assert jobs['difference']['status'] == 'completed'
    assert jobs['draw']['status'] == 'failed'
    [table] = jobs['draw']['inputs']['tables']
    assert table in jobs['difference']['outputs']

    shutil.rmtree(source)
    reopened = open_workspace('toy', root=ws.store.root, registry_dir=ws.dataset.path.parent,
                              assets_dir=ws.assets_dir)
    replay_result = reopened.run(flow=cold['call']['flow'], params=params)
    assert replay_result['status'] == 'completed', replay_result
    replay = reopened.store.read_receipt(replay_result['run_id'])
    assert all(job['reused_from'] == cold['run_id'] for job in replay['steps'])
    assert_evidence(replay, 'new script', flow_outputs)
    for name in flow_outputs:
        assert outputs(replay)[name]['object_id'] == outputs(cold)[name]['object_id']

    assert failed_pointer.is_file()
    assert reopened.describe(failed_name)['defined_by']['run_id'] == failed['run_id']
    assert pointer.is_file()
    brief = reopened.describe(NAME)
    assert brief['basis'] == 'workspace candidate'
    assert brief['defined_by']['run_id'] == cold['run_id']
    repeated_result = reopened.compose([NAME], params=params)
    assert repeated_result['status'] == 'completed', repeated_result
    repeated = reopened.store.read_receipt(repeated_result['run_id'])
    assert all(job['reused_from'] == cold['run_id'] for job in repeated['steps'])
    assert_evidence(repeated, 'workspace candidate', candidate_outputs)
    for name in candidate_outputs:
        row = outputs(repeated)[name]
        assert row['object_id'] == outputs(cold)[name]['object_id']
        assert next(item['revision'] for item in row['supporting_definitions'] if item['name'] == NAME) == brief['revision']
