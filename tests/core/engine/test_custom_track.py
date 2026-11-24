"""Custom coordinate grids and their annotations through the caller's flow interface."""
import pandas as pd
import pytest
import yaml

from hicagent.delivery_summary import card
from hicagent.mcp_server import wire
from hicagent.schema import StepContext, StepInput
from tests.core.engine.test_script_steps import _flow
from tests.helpers.library import operator_module

GRID = '''
from hicagent.asset_api import StepOutput
import pandas as pd

def run(ctx, inputs, params):
    path = ctx.staging / 'grid.parquet'
    pd.DataFrame({'chrom': ['chrA', 'chrA'], 'start': [0, 100], 'end': [100, 175],
                  'E1': [1., 0.]}).to_parquet(path, index=False)
    return StepOutput(files={'track': path}, facts={'track': {'binning': {'bin_size': 100}}})
'''


def custom_grid(project, monkeypatch):
    ws, _, _, _ = project
    folder = ws.store.root.parent / 'caller-grid'
    folder.mkdir()
    monkeypatch.chdir(folder)
    (folder / 'grid.py').write_text(GRID)
    grid = {'id': 'grid', 'script': 'grid.py', 'in': {}, 'inputs': {},
            'outputs': {'track': {'type': 'pc1_track'}}}
    flow = {'format': 1, 'kind': 'query', 'name': 'custom-grid', 'question': 'Annotate a grid.',
            'inputs': {}, 'steps': [grid], 'outputs': {'track': {'type': 'pc1_track', 'from': 'grid.track'}}}
    return ws, flow, grid


def test_explain_requires_the_facts_consumed_from_a_custom_grid(project, monkeypatch):
    ws, flow, grid = custom_grid(project, monkeypatch)
    flow['steps'].append({'id': 'gc', 'operator': 'bin_signal', 'in': {'tracks': 'grid.track'},
                          'params': {'signal_track': 'gc'}})
    flow['outputs'] = {'bins': {'type': 'metric_table', 'from': 'gc.bins'}}
    result = ws.explain(flow=flow)
    assert result['status'] == 'needs_input'
    assert set(result['receipt']['errors'][0]['missing']) == {'reference', 'binning', 'chromosomes', 'sample'}

    grid['outputs']['track']['identity'] = {'reference': {'assembly': 'synth1', 'chroms': [['chrA', 175]]},
                                            'binning': {'bin_size': 100}, 'sample': 'custom'}
    assert ws.explain(flow=flow)['status'] == 'ready'


def test_a_short_terminal_bin_names_the_unknown_chromosome_length(project, monkeypatch):
    ws, flow, _ = custom_grid(project, monkeypatch)
    run = ws.run(flow=flow)
    assert run['status'] == 'failed'
    assert 'supply chromosome lengths' in run['errors'][0]['what']
    assert 'multi-bin' not in run['errors'][0]['what']


def test_detail_reads_a_completed_annotation_from_a_failed_run(project):
    ws, _, _, _ = project
    folder = ws.store.root.parent / 'caller'
    path, flow = _flow(folder)
    (folder / 'fail.py').write_text('def run(ctx, inputs, params):\n    raise ValueError("later failure")\n')
    flow['steps'].append({'id': 'later', 'script': 'fail.py', 'in': {'source': 'classes.result'},
                          'inputs': {'source': {'type': 'metric_table'}},
                          'outputs': {'result': {'type': 'metric_table'}}})
    flow['outputs']['result']['from'] = 'later.result'
    path.write_text(yaml.safe_dump(flow))
    run = ws.run(flow=path)
    assert run['status'] == 'failed'
    receipt = ws.store.read_receipt(run['run_id'])
    [oid] = receipt['steps'][0]['outputs']
    result = wire(ws.detail(object_id=oid, columns=['oe'], where={'contact_class': 'BB'}))
    assert not result.is_error and '0.5' in result.content[0].text and 'failed' in result.content[0].text
    with pytest.raises(ValueError, match='metric-absent'):
        ws.detail(object_id='metric-absent', run_id=run['run_id'])


def test_exact_signal_aligns_custom_chromosomes_and_reports_partial_support(tmp_path):
    track = pd.DataFrame({'chrom': ['1', '1'], 'start': [0, 100], 'end': [100, 200], 'E1': [.1, .2]})
    grid = tmp_path / 'grid.parquet'
    track.to_parquet(grid, index=False)
    gc = tmp_path / 'gc.tsv'
    pd.DataFrame({'chrom': ['chr1'], 'start': [0], 'end': [100], 'GC': [.42]}).to_csv(gc, sep='\t', index=False)
    obj = StepInput('pc1-grid', 'pc1_track', grid, None,
                    {'sample': 'grid', 'reference': {'assembly': 'test'}, 'binning': {'bin_size': 100}})
    ctx = StepContext(tmp_path / 'staging', tmp_path, 1,
                      {'test': {'gc': {100: gc}, 'chromsizes_lengths': {'chr1': 200}}}, 'run')
    op = operator_module('bin_signal')
    out = op.run(ctx, {'tracks': [obj]}, {'signal_track': 'gc'})
    table = pd.read_parquet(out.files['bins'])
    assert table.chrom.tolist() == ['1', '1']
    assert table.value.iloc[0] == .42 and pd.isna(table.value.iloc[1])
    assert out.stats['fraction_covered'] == .5
    note = card(out.files['bins'].with_suffix('.tsv'), 'bins.tsv', {})
    assert '50.0%' in note['text']
    track.assign(start=[200, 300], end=[300, 400]).to_parquet(grid, index=False)
    with pytest.raises(ValueError):
        op.run(ctx, {'tracks': [obj]}, {'signal_track': 'gc'})


def test_signal_missing_facts_are_a_caller_error(tmp_path):
    grid = tmp_path / 'grid.parquet'
    pd.DataFrame({'chrom': ['1'], 'start': [0], 'end': [100], 'E1': [.1]}).to_parquet(grid, index=False)
    obj = StepInput('pc1-grid', 'pc1_track', grid, None, {'sample': 'grid'})
    ctx = StepContext(tmp_path / 'staging', tmp_path, 1, {}, 'run')
    with pytest.raises(ValueError, match='binning'):
        operator_module('bin_signal').run(ctx, {'tracks': [obj]}, {'signal_track': 'gc'})
