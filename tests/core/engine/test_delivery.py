"""C-DELIV-1: results reach the caller. The bundle is copied into the caller's result directory (also when it is populated),
for_each outputs arrive, sub-directory tables merge per file name, reuse re-delivers, and the delivered files do not depend on
which step finished first. Real runs on the synthetic registry with small script flows."""
import io
import json
from pathlib import Path

import pandas as pd
import pytest
import yaml

from hicagent.delivery import reshape
from hicagent.schema import sha256_file
from tests.helpers.delivery import root_delivery, script_flow


PER_SAMPLE = '''from hicagent.schema import StepOutput

def run(ctx, inputs, params):
    path = ctx.staging / 'values.tsv'
    path.write_text('sample\\tvalue\\n' + inputs['source'][0].facts['sample'] + '\\t1\\n')
    return StepOutput(files={'values': path}, facts={'values': {}}, stats={})
'''


def test_a_delivery_into_a_populated_result_directory_keeps_the_callers_files_and_replaces_its_own(project, tmp_path):
    ws, flow, _, _ = project
    result = tmp_path / 'result' / 'learned-delivery'
    result.mkdir(parents=True)
    (result / 'README.md').write_text('agent notes')
    prior = tmp_path / 'result' / 'stage1'
    prior.mkdir()
    (prior / 'qc.tsv').write_text('sample\tvalue\nfirst\t1\n')
    root_delivery(flow)
    first = ws.run(flow=str(flow))
    assert first['status'] == 'completed', first
    assert (result / 'README.md').read_text() == 'agent notes' and (prior / 'qc.tsv').read_text() == 'sample\tvalue\nfirst\t1\n'
    assert first['delivery_info']['preserved_files'] == ['result/learned-delivery/README.md']
    assert json.loads((result / 'measurement.json').read_text()) == {'value': 1}
    root_delivery(flow, value=2)
    second = ws.run(flow=str(flow))
    assert second['status'] == 'completed', second
    assert json.loads((result / 'measurement.json').read_text()) == {'value': 2} and (result / 'README.md').read_text() == 'agent notes'
    assert (result / 'index.json').is_file()


@pytest.mark.parametrize('edited', [['measurement.json', 'index.json', 'provenance.json', 'receipt.json']])
def test_files_of_an_earlier_delivery_the_caller_changed_stay_and_the_rerun_delivers_to_a_new_folder(project, tmp_path, edited):
    ws, flow, _, _ = project
    root_delivery(flow)
    first = ws.run(flow=str(flow))
    assert first['status'] == 'completed', first
    result = tmp_path / 'result' / 'learned-delivery'
    for name in edited:
        (result / name).write_text('{"agent": true}')
    second = ws.run(flow=flow)
    assert second['status'] == 'completed' and second['how']['steps']['reused'] == second['how']['steps']['total'] == 1
    assert second['delivery_folder'] == 'result/learned-delivery-2' and not second['delivery_info']['preserved_files']
    assert all((result / name).read_text() == '{"agent": true}' for name in edited)
    assert second['asset_coverage']['untracked_files'] == sorted('result/learned-delivery/' + name for name in edited)
    moved = tmp_path / 'result' / 'learned-delivery-2'
    assert json.loads((moved / 'measurement.json').read_text()) == {'value': 1}
    assert json.loads((moved / 'receipt.json').read_text()) == ws.store.read_receipt(second['run_id'])
    provenance = json.loads((moved / 'provenance.json').read_text())
    assert provenance['receipt']['sha256'] == sha256_file(tmp_path / provenance['receipt']['path'])


def test_a_second_workspace_in_the_same_folder_delivers_only_its_own_files(project, tmp_path):
    from hicagent.api import open_workspace
    ws, flow, assets, registry = project
    root_delivery(flow, value=1)
    first = ws.run(flow=str(flow))
    other = open_workspace('toy', root=tmp_path / 'workspace-2', assets_dir=assets, registry_dir=registry)
    root_delivery(flow, value=2)
    second = other.run(flow=str(flow))
    assert first['status'] == second['status'] == 'completed'
    assert (first['delivery_folder'], second['delivery_folder']) == ('result/learned-delivery', 'result/learned-delivery-2')
    assert not second['delivery_info']['preserved_files']
    assert json.loads((tmp_path / 'result/learned-delivery-2/measurement.json').read_text()) == {'value': 2}
    assert json.loads((tmp_path / 'result/learned-delivery/measurement.json').read_text()) == {'value': 1}
    assert all(b['file'].startswith('learned-delivery-2/') for b in second['basis'])     # every file the receipt names is this run's
    assert not second['asset_coverage']['untracked_files'] and not second['asset_coverage']['attachments']
    third = other.run(flow=str(flow))                                                   # its next run reuses its own folder
    assert third['delivery_folder'] == 'result/learned-delivery-2' and not third['delivery_info']['preserved_files']


@pytest.mark.parametrize('per_sample', [True])
def test_the_bundle_is_copied_to_the_caller_with_its_provenance_and_reuse_redelivers_the_same_files(project, tmp_path, monkeypatch, per_sample):
    ws, flow, _, _ = project
    (flow.parent / 'deliver.py').write_text('''from hicagent.schema import StepOutput
import json

def run(ctx, inputs, params):
    tag = inputs['source'][0].object_id
    dest = ctx.staging / 'result' / 'stage1' / tag
    dest.mkdir(parents=True)
    path = dest / 'groups.json'
    path.write_text(json.dumps({'groups': {tag: ['C1']}}))
    (dest / 'notes.md').write_text('caller-facing notes')
    (ctx.staging / 'internal.txt').write_text('not a delivery')
    return StepOutput(files={'grouping': path}, facts={'grouping': {}}, stats={})
''')
    query = {'format': 1, 'kind': 'query', 'name': 'delivery-test', 'question': 'delivery test',
             'inputs': {'source': {'type': 'matrix', 'select': {'samples': ['C1', 'C2'], 'bin_size': 50000}}},
             'steps': [{'id': 'deliver', 'script': 'deliver.py', 'in': {'source': 'source'}, 'inputs': {'source': 'matrix'},
                        'outputs': {'grouping': 'grouping_record'}}], 'outputs': {'delivery': {'type': 'grouping_record', 'from': 'deliver'}}}
    if per_sample:
        query['steps'][0]['for_each'] = 'source'
    flow.write_text(yaml.safe_dump(query))
    work = tmp_path / 'work'
    work.mkdir()
    monkeypatch.chdir(work)
    result = ws.run(flow=str(flow))
    assert result['status'] == 'completed', result
    delivered = sorted(p.relative_to(work).as_posix() for p in (work / 'result').rglob('*') if p.is_file())
    records = ('receipt.json', 'provenance.json', 'index.json', 'engine-notes.md', 'README.md', 'parameters.tsv')
    artifacts = [p for p in delivered if Path(p).name not in records]
    assert len(artifacts) == (4 if per_sample else 2) and not (work / 'internal.txt').exists()   # the script's own files, per object
    expected = {p: (work / p).read_bytes() for p in artifacts}
    for path in (work / 'result').rglob('provenance.json'):
        provenance = json.loads(path.read_text())
        copy = work / provenance['receipt']['path']
        assert json.loads(copy.read_text()) == ws.store.read_receipt(result['run_id']) and provenance['receipt']['sha256'] == sha256_file(copy)
        for name, info in provenance['files'].items():
            assert info['sha256'] == sha256_file(work / name)
            if info['source'] != 'engine_record':
                assert info['step'] == 'deliver' and info['object_id'] in provenance['objects']
    assert {b['source'] for b in result['basis']} == {'candidate_query', 'engine_record'}
    again_work = tmp_path / 'second-work'
    again_work.mkdir()
    monkeypatch.chdir(again_work)
    again = ws.run(flow=flow)                                                  # a fresh caller receives the cached outputs
    assert again['status'] == 'completed' and again['how']['steps']['reused'] == again['how']['steps']['total']
    assert all((again_work / p).read_bytes() == content for p, content in expected.items())
    for path in (again_work / 'result').rglob('provenance.json'):
        provenance = json.loads(path.read_text())
        assert provenance['run_id'] == again['run_id'] != result['run_id']
        assert all(info['sha256'] == sha256_file(again_work / name) for name, info in provenance['files'].items())


@pytest.mark.parametrize('samples', [['C1', 'C2']])
def test_for_each_outputs_arrive_as_one_long_table_with_a_manifest_and_a_rerun_reuses_them(project, tmp_path, monkeypatch, samples):
    ws, flow, _, _ = project
    script_flow(flow, 'per-sample-delivery', PER_SAMPLE, samples, for_each=True)
    first_work = tmp_path / 'caller'
    first_work.mkdir()
    monkeypatch.chdir(first_work)
    first = ws.run(flow=str(flow))

    def verify(result, caller):
        assert result['status'] == 'completed', result
        group = result['delivery_info']['output_groups']['values']
        rows = json.loads((caller / group['manifest']).read_text())
        assert len(rows) == group['count'] == len(samples) and {row['sample'] for row in rows} == set(samples)
        delivered = result['delivery_info']['files']
        assert group['manifest'] in delivered
        assert {t['file'] for row in rows for t in row['paths'].values()} == {f'{result["delivery_folder"]}/values/values.tsv'}
        for row in rows:                        # each object's table is its rows of the long table, cell for cell
            for relative, target in row['paths'].items():
                table = pd.read_csv(caller / target['file'], sep='\t', dtype=str)
                for column, value in target['rows'].items():
                    table = table[table[column] == value]
                source = ws.store.root / 'objects' / row['object_id'] / 'data' / relative
                original = pd.read_csv(source, sep='\t', dtype=str)
                pd.testing.assert_frame_equal(table[list(original.columns)].reset_index(drop=True), original)
                assert row['sha256'][relative] == sha256_file(source) and target['file'] in delivered
        return rows
    rows = verify(first, first_work)
    second_work = tmp_path / 'next-caller'
    second_work.mkdir()
    monkeypatch.chdir(second_work)
    second = ws.run(flow=flow)
    assert second['how']['steps']['reused'] == second['how']['steps']['total'] == len(samples)
    assert verify(second, second_work) == rows

    def keys(receipt):
        return {json.dumps([job['id'], job['inputs']], sort_keys=True): job['reuse_key'] for job in receipt['steps']}
    assert keys(ws.store.read_receipt(first['run_id'])) == keys(ws.store.read_receipt(second['run_id']))


@pytest.mark.parametrize('same', [False, True])
def test_jobs_writing_one_delivered_file_name_fail_the_delivery_unless_their_bytes_are_identical(project, tmp_path, monkeypatch, same):
    ws, flow, _, _ = project
    value = '"x"' if same else "inputs['source'][0].facts['sample']"
    script_flow(flow, 'same-name-delivery', f'''from hicagent.schema import StepOutput

def run(ctx, inputs, params):
    dest = ctx.staging / 'result' / 'stage'
    dest.mkdir(parents=True)
    path = dest / 'summary.tsv'
    path.write_text('sample\\tvalue\\n' + {value} + '\\t1\\n')
    return StepOutput(files={{'values': path}}, facts={{'values': {{}}}}, stats={{}})
''', ['C1', 'C2'], for_each=True)
    work = tmp_path / 'caller'
    work.mkdir()
    monkeypatch.chdir(work)
    result = ws.run(flow=str(flow))
    if same:
        assert result['status'] == 'completed', result
        return
    assert result['status'] == 'failed' and result['errors'][0]['where'] == 'delivery'
    assert not (work / 'result/same-name-delivery/stage/summary.tsv').exists()          # nothing of it is published
    two = flow.parent / 'two.yaml'                                                      # two steps writing one name are no collision
    for name, value in (('first', '1'), ('second', '2')):
        (flow.parent / f'{name}.py').write_text(f'''from hicagent.schema import StepOutput

def run(ctx, inputs, params):
    dest = ctx.staging / 'result' / 'stage'
    dest.mkdir(parents=True)
    path = dest / 'summary.tsv'
    path.write_text('value\\n{value}\\n')
    return StepOutput(files={{'values': path}}, facts={{'values': {{}}}}, stats={{}})
''')
    two.write_text(yaml.safe_dump(dict(
        format=1, kind='query', name='two-steps', question='two steps',
        inputs={'source': {'type': 'matrix', 'select': {'samples': ['C1'], 'bin_size': 50000}}},
        steps=[dict(id=n, script=f'{n}.py', **{'in': {'source': 'source'}}, inputs={'source': 'matrix'}, outputs={'values': 'metric_table'})
               for n in ('first', 'second')],
        outputs={'first': {'type': 'metric_table', 'from': 'first'}, 'second': {'type': 'metric_table', 'from': 'second'}})))
    assert ws.run(flow=str(two))['status'] == 'completed'


def test_a_second_identical_run_reuses_two_steps_that_share_one_object(project, tmp_path, monkeypatch):
    ws, flow, _, _ = project
    (flow.parent / 'count.py').write_text('''from hicagent.schema import StepOutput

def run(ctx, inputs, params):
    path = ctx.staging / 'summary.tsv'
    path.write_text('metric\\tvalue\\n')
    return StepOutput(files={'summary': path}, facts={'summary': {}}, stats={})
''')
    (flow.parent / 'combine.py').write_text('''from hicagent.schema import StepOutput

def run(ctx, inputs, params):
    path = ctx.staging / 'combined.tsv'
    path.write_text('tables\\n' + str(len(inputs['values'])) + '\\n')
    return StepOutput(files={'combined': path}, facts={'combined': {}}, stats={})
''')
    count = dict(script='count.py', inputs={}, outputs={'summary': 'metric_table'}, **{'in': {}})
    flow.write_text(yaml.safe_dump(dict(
        format=1, kind='query', name='shared-object', question='two identical counts compared together', inputs={},
        steps=[dict(id='domains', **count), dict(id='loops', **count),
               dict(id='compare', script='combine.py', **{'in': {'values': ['domains', 'loops']}},
                    inputs={'values': {'type': 'metric_table', 'count': {'min': 1}}}, outputs={'combined': 'metric_table'})],
        outputs={'combined': {'type': 'metric_table', 'from': 'compare'}})))
    first = ws.run(flow=str(flow))
    assert first['status'] == 'completed', first
    steps = {job['id']: job for job in ws.store.read_receipt(first['run_id'])['steps']}
    assert steps['domains']['outputs'] == steps['loops']['outputs']
    again = tmp_path / 'again'
    again.mkdir()
    monkeypatch.chdir(again)
    second = ws.run(flow=flow)        # once failed to compile with "same object bound more than once"
    assert second['status'] == 'completed' and second['how']['steps']['reused'] == second['how']['steps']['total'] == 3
    assert [o for o in second['outputs'] if o['name'] == 'combined'][0]['object_id'] == [o for o in first['outputs'] if o['name'] == 'combined'][0]['object_id']


def test_each_consumer_of_one_object_made_by_two_steps_lists_its_own_upstream_step_in_parameters_tsv(project, tmp_path):
    ws, flow, _, _ = project
    (flow.parent / 'count.py').write_text('''from hicagent.schema import StepOutput

def run(ctx, inputs, params):
    path = ctx.staging / 'summary.tsv'
    path.write_text('metric\\tvalue\\nn\\t' + str(params['n']) + '\\n')
    return StepOutput(files={'summary': path}, facts={'summary': {}}, stats={})
''')
    (flow.parent / 'use.py').write_text('''from hicagent.schema import StepOutput

def run(ctx, inputs, params):
    dest = ctx.staging / 'result' / params['tag']
    dest.mkdir(parents=True)
    path = dest / 'used.tsv'
    path.write_text('tag\\n' + params['tag'] + '\\n')
    return StepOutput(files={'used': path}, facts={'used': {}}, stats={})
''')
    count = dict(script='count.py', inputs={}, outputs={'summary': 'metric_table'}, parameters={'n': {'type': 'int'}},
                 params={'n': 3}, **{'in': {}})
    use = lambda source, tag: dict(id='use_' + source, script='use.py', **{'in': {'values': source}}, parameters={'tag': {'type': 'string'}},
                                   params={'tag': tag}, inputs={'values': 'metric_table'}, outputs={'used': 'metric_table'})
    flow.write_text(yaml.safe_dump(dict(
        format=1, kind='query', name='shared-producer', question='two identical counts read apart', inputs={},
        steps=[dict(id='domains', **count), dict(id='loops', **count), use('domains', 'one'), use('loops', 'two')],
        outputs={'one': {'type': 'metric_table', 'from': 'use_domains'}, 'two': {'type': 'metric_table', 'from': 'use_loops'}})))
    result = ws.run(flow=str(flow))
    assert result['status'] == 'completed', result
    steps = {job['id']: job for job in ws.store.read_receipt(result['run_id'])['steps']}
    assert steps['domains']['outputs'] == steps['loops']['outputs']                     # one object, two producing steps
    for tag, own in (('one', {'use_domains', 'domains'}), ('two', {'use_loops', 'loops'})):
        table = pd.read_csv(tmp_path / result['delivery_folder'] / tag / 'parameters.tsv', sep='\t')
        assert set(table.step) == own, (tag, table)


def test_delivery_follows_this_runs_step_whoever_first_made_the_object_and_a_single_job_output_is_delivered(project, tmp_path, monkeypatch):
    ws, flow, _, _ = project
    source = {'source': {'type': 'matrix', 'select': {'samples': ['C1'], 'bin_size': 50000}}}
    (flow.parent / 'per_sample.py').write_text(PER_SAMPLE)
    single = flow.parent / 'single.yaml'
    single.write_text(yaml.safe_dump(dict(
        format=1, kind='query', name='single-job', question='one value', inputs=source,
        steps=[dict(id='whole', script='per_sample.py', **{'in': {'source': 'source'}}, inputs={'source': 'matrix'}, outputs={'values': 'metric_table'})],
        outputs={'values': {'type': 'metric_table', 'from': 'whole'}})))
    flow.write_text(yaml.safe_dump(dict(
        format=1, kind='query', name='per-sample-delivery', question='per-sample values', inputs=source,
        steps=[dict(id='measure', script='per_sample.py', **{'in': {'source': 'source'}}, inputs={'source': 'matrix'},
                    outputs={'values': 'metric_table'}, for_each='source')],
        outputs={'values': {'type': 'metric_table', 'from': 'measure'}})))
    for name, path in (('single', single), ('each', flow)):
        work = tmp_path / name
        work.mkdir()
        monkeypatch.chdir(work)
        result = ws.run(flow=str(path))
        assert result['status'] == 'completed', result
        if name == 'single':
            group = result['delivery_info']['output_groups']['values']
            assert group['count'] == 1 and group['per_object'] is False                   # one object of one job, delivered as such
    assert result['how']['steps']['reused'] == 1                                         # the object was first made by the other flow
    group = result['delivery_info']['output_groups']['values']
    assert group['count'] == 1 and (work / f'{result["delivery_folder"]}/values/values.tsv').exists()
    row = json.loads((work / group['manifest']).read_text())[0]
    assert result['delivery_info']['files'][row['paths']['values.tsv']['file']]['step'] == 'measure'


def planned_tables(tmp_path, base, name, frames):
    planned = {}
    for step, frame in frames.items():
        path = tmp_path / step / name
        path.parent.mkdir(parents=True)
        (frame.to_parquet if name.endswith('parquet') else (lambda p: frame.to_csv(p, sep='\t', index=False)))(path)
        planned[f'{base}/{step}/{name}'] = dict(source=path, digest=step, info={'object_id': step, 'inputs': {}}, base=base, sample=None)
    return planned


def test_tables_of_one_file_name_in_several_subdirectories_merge_whatever_their_columns_and_order(tmp_path):
    common = {'branch': 'main', 'condition': 'T', 'verdict': 'beyond_replicate_variation', 'margin': 0.1}
    bands = planned_tables(tmp_path / 'a', 'pair_contrast', 'contrast.tsv', {      # with and without a distance band
        'boundary_retention': pd.DataFrame([{**common, 'analysis': 'boundary_retention', 'window_bp': 200000}]),
        'decay_slope': pd.DataFrame([{**common, 'analysis': 'decay_slope', 'low_bp': lo, 'high_bp': hi} for lo, hi in ((100000, 1000000), (1000000, 10000000))])})
    out = reshape(bands)
    assert list(out) == ['pair_contrast/contrast.tsv']
    merged = pd.read_csv(io.StringIO(out['pair_contrast/contrast.tsv']['text']), sep='\t')
    assert len(merged) == 3 and merged[merged.analysis == 'decay_slope'].low_bp.tolist() == [100000, 1000000]
    assert merged[merged.analysis == 'boundary_retention'].low_bp.isna().all()
    row = {'metric': 'm', 'sample_a': 'C_1', 'condition_a': 'C', 'sample_b': 'T_1', 'condition_b': 'T', 'value_a': 1.0, 'value_b': 2.0, 'difference': 1.0}
    order = planned_tables(tmp_path / 'b', 'sample_pair_difference', 'pairs.tsv', {   # the same columns in another order
        'loop_strength': pd.DataFrame([{'analysis': 'loop_strength', 'branch': 'main', **row}]),
        'loop_strength_union': pd.DataFrame([{'branch': 'main', 'analysis': 'loop_strength_union', **row, 'difference': 3.0}])})
    merged = pd.read_csv(io.StringIO(reshape(order)['sample_pair_difference/pairs.tsv']['text']), sep='\t')
    assert dict(zip(merged.analysis, merged.difference)) == {'loop_strength': 1.0, 'loop_strength_union': 3.0}
    base = {'feature_kind': 'x', 'sample': 'S', 'condition': 'C', 'region_id': 'all', 'metric': 'm', 'value': 1}   # source columns kept
    source = planned_tables(tmp_path / 'c', 'count_features', 'summary.tsv', {
        'domains': pd.DataFrame([{**base, 'feature_kind': 'domain'}]),
        'matrices': pd.DataFrame([{**base, 'feature_kind': 'tad', 'annotation_caller': 'Arrowhead', 'annotation_resolution_bp': 25000, 'annotation_file': 'f.bedpe'}])})
    merged = pd.read_csv(io.StringIO(reshape(source)['count_features/summary.tsv']['text']), sep='\t')
    assert merged.feature_kind.tolist() == ['domain', 'tad'] and pd.isna(merged.annotation_caller[0])
    tracks = {}                                                                           # per-sample tracks get sample and condition columns
    for sample, condition in (('a_1', 'A'), ('b_1', 'B')):
        path = tmp_path / 'd' / sample / 'pc1.parquet'
        path.parent.mkdir(parents=True)
        pd.DataFrame({'chrom': ['x'], 'start': [0], 'end': [10], 'E1': [0.5]}).to_parquet(path)
        tracks[f'tracks/{sample}/pc1.parquet'] = dict(source=path, digest=sample, base='tracks', sample=sample, condition=condition, info={'object_id': sample, 'inputs': {}})
    merged = pd.read_csv(io.StringIO(reshape(tracks)['tracks/pc1.tsv']['text']), sep='\t')
    assert merged.columns.tolist() == ['sample', 'condition', 'chrom', 'start', 'end', 'E1'] and merged.condition.tolist() == ['A', 'B']


def test_the_parameter_table_gives_an_expected_step_one_diagonal_setting_the_mask_in_effect(project, tmp_path):
    """R4 (11-19): ignore_diags 0 was listed beside a masked 2; cooltools dots on that expected gives 127 loops, with
    ignore_diags 0 it gives 137. The table now has one ignore_diags row: the larger of the parameter and the weight's mask."""
    import cooler
    from hicagent.delivery_summary import parameter_rows
    ws, flow, _, _ = project
    flow.write_text(yaml.safe_dump(dict(
        format=1, kind='query', name='expected-mask', question='expected of the reference maps',
        parameters={'reference_condition': {'type': 'condition'}, 'chroms': {'type': 'list[string]', 'default_from': 'assembly.autosomes'},
                    'bin_size': {'type': 'int', 'default_from': 'dataset.shared_resolution_near:10000'}},
        inputs={'matrices': {'type': 'matrix', 'select': {'conditions': ['$reference_condition'], 'bin_size': '$bin_size'}}},
        steps=[{'id': 'exp', 'operator': 'expected', 'in': {'matrix': 'matrices'}, 'for_each': 'matrices',
                'params': {'view': 'chrom', 'chroms': '$chroms', 'weight': 'weight', 'ignore_diags': 0, 'smooth': False,
                           'aggregate_smoothed': True, 'smooth_sigma': 0.1, 'intra_only': True, 'chunksize': 10000000}}],
        outputs={'expected': {'type': 'expected_table', 'from': 'exp.expected'}})))
    result = ws.run(flow=str(flow))
    assert result['status'] == 'completed', (result.get('errors'), result.get('needs'))
    receipt = ws.store.read_receipt(result['run_id'])
    jobs = [job for job in receipt['steps'] if job['id'] == 'exp']
    with cooler.Cooler(ws.store.resolve(jobs[0]['inputs']['matrix'][0]).uri).open() as handle:
        mask = int(handle['bins/weight'].attrs.get('ignore_diags', 2))
    assert mask > 0                                                       # the case where the two settings differed
    rows = [row for row in parameter_rows(receipt, jobs, ws.store) if row[0].startswith('exp')]
    diagonal = [row for row in rows if row[1] in ('ignore_diags', 'balanced masked diagonals')]
    assert [(row[1], str(row[2])) for row in diagonal] == [('ignore_diags', str(mask))], rows


def test_an_output_group_with_no_delivered_file_gets_no_manifest_and_no_record_only_folder(tmp_path):
    """Every table of an output was empty (recorded as not produced): its folder would hold a manifest and
    the engine notes and nothing else, and the folder README has no table to describe (a StopIteration)."""
    from hicagent.foreach_delivery import write_manifests

    class Sink:
        info = {}

        def write_json(self, path, value):
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(json.dumps(value))
            return True

    entry = dict(object_id='o1', sample=None, label={}, sha256={}, names={'levels.tsv': 'result/q/out/levels.tsv'})
    groups = {'out': dict(base='result/q/out', entries=[entry], per_object=False)}
    copied = {}
    write_manifests(groups, {}, tmp_path, Sink(), copied)
    assert copied == {} and not (tmp_path / 'result/q/out/manifest.json').exists()
    located = {'result/q/out/levels.tsv': ('result/q/out/levels.tsv', {})}
    write_manifests(groups, located, tmp_path, Sink(), copied)
    assert list(copied) == ['result/q/out/manifest.json']
