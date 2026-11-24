import pytest
import yaml

from hicagent.schema import sha256_file
from tests.helpers.engine import toy_workspace
from tests.helpers.library import copy_repository
from tests.helpers.synthetic import corner_loops, dots_grid


def test_a_sourced_estimate_is_recorded_for_each_job_and_totals_on_the_plan(tmp_path, monkeypatch):
    monkeypatch.setenv('HICAGENT_MAX_PROCS', '1')
    ws = toy_workspace(tmp_path)
    lib = ws.library()
    cost = {'basis': 'Synthetic reference', 'observations': [{
        'wall_s': [3600, 7200], 'cores': 1, 'host': 'fixture', 'source': 'fixture/receipt.json',
        'workload': 'one synthetic map per job',
    }]}
    monkeypatch.setitem(lib.operators['call_loops'].spec, 'cost', cost)
    monkeypatch.setattr(ws, 'library', lambda: lib)
    plan = ws.compose(['loop_count_per_sample'], params={'chroms': ['chrA'], 'registered_sample_loops': []}, plan_only=True)
    assert plan['status'] == 'completed', plan.get('errors')
    calls = [step for step in ws.store.read_receipt(plan['run_id'])['expanded'] if step['operator'] == 'call_loops']
    assert [row['step'] for row in plan.get('plan_costs', [])] == [step['id'] for step in calls]
    for row in plan['plan_costs']:
        assert row['wall_s_per_job'] == [3600, 7200]
        assert row['wall_s_total'] == [3600 * row['jobs'], 7200 * row['jobs']]
        assert row['observations'][0]['source'] == 'fixture/receipt.json'


def test_a_cost_observation_without_source_is_refused_on_load(tmp_path):
    from hicagent.library import load
    from hicagent.library.sets import assemble_sources

    repo = copy_repository(tmp_path / 'assets')
    path = repo / 'sets/core/operators/hiccups_loops.yaml'
    manifest = yaml.safe_load(path.read_text())
    manifest['operators']['hiccups_loops']['cost'] = {
        'basis': 'Synthetic reference', 'observations': [{
            'wall_s': [3600, 3600], 'cores': 1, 'host': 'fixture', 'workload': 'one map',
        }]}
    path.write_text(yaml.safe_dump(manifest))
    with pytest.raises(ValueError, match=r'hiccups_loops\.cost.*source'):
        load(assemble_sources(repo, ["core"], tmp_path / "assembled"))


def with_hics(tmp_path, raw, vectors):
    for name, sample in raw['samples'].items():
        sample['files'].pop('features', None)
        path = tmp_path / f'{name}.hic'
        path.write_bytes(name.encode())
        sample['files']['hic'] = {
            'path': str(path), 'sha256': sha256_file(path), 'size': path.stat().st_size,
            'mtime_ns': path.stat().st_mtime_ns, 'resolutions': [5000, 10000, 25000],
            'normalizations': vectors, 'chromsizes': {'chrA': 7500000, 'chrB': 5000000},
        }


def test_per_sample_hiccups_discloses_cost_and_another_caller(tmp_path):
    ws = toy_workspace(tmp_path, lambda raw: with_hics(tmp_path, raw, ['SCALE']))
    params = {'chroms': ['chrA']}
    plan = ws.compose(['loop_count_per_sample'], params=params, plan_only=True)
    assert plan['status'] == 'completed', plan.get('errors')
    expanded = ws.store.read_receipt(plan['run_id'])['expanded']
    hiccups = {s['id'] for s in expanded if s['operator'] == 'hiccups_loops'}
    assert hiccups
    alternative = ws.compose(['loop_count_per_sample'], params={**params, 'hiccups_sample_loops': []}, plan_only=True)
    assert alternative['status'] == 'completed', alternative.get('errors')
    called = {s['operator'] for s in ws.store.read_receipt(alternative['run_id'])['expanded']}
    assert 'call_loops' in called and 'hiccups_loops' not in called
    rows = [r for r in plan.get('plan_costs', []) if r['step'] in hiccups]
    assert {r['step'] for r in rows} == hiccups
    assert all({'parameter': 'hiccups_sample_loops', 'value': []} in
               [{k: a[k] for k in ('parameter', 'value')} for a in r['alternatives']] for r in rows)


@pytest.mark.parametrize('normalization', ['KR', 'SCALE'])
def test_native_reference_job_shares_only_identical_sample_calls(tmp_path, monkeypatch, normalization):
    from hicagent import compiler
    from hicagent.mcp_server import plan_page

    def change(raw):
        del raw['samples']['C2']
        with_hics(tmp_path, raw, ['KR', 'SCALE'])

    ws = toy_workspace(tmp_path, change)
    keys = {}
    original = compiler.reuse_key

    def record(library, store, step, inputs):
        key = original(library, store, step, inputs)
        if step.get('operator') == 'hiccups_loops':
            keys[step['id'], tuple(inputs['hic'])] = key
        return key

    monkeypatch.setattr(compiler, 'reuse_key', record)
    plan = ws.compose(['loop_strength', 'loop_count_per_sample'], plan_only=True, params={
        'bin_size': 25_000, 'view': 'chrom', 'chroms': ['chrA'], 'hic_normalization': normalization,
    })
    assert plan['status'] == 'completed', plan['errors']
    (ref_hic, reference_key), = [(ids, key) for (step, ids), key in keys.items() if step == 'positions.pooled.loops']
    sample_keys = {ids: key for (step, ids), key in keys.items() if step.endswith('.calls.hiccups')}
    assert (sample_keys[ref_hic] == reference_key) is (normalization == 'KR')
    assert all(key != reference_key for ids, key in sample_keys.items() if ids != ref_hic)
    assert 'HiCCUPS' in next(line for line in plan_page(plan).splitlines() if line.startswith('Fixed loop positions:'))
    basis, = [row['basis'] for row in plan['how']['params'] if row['name'] == 'hiccups_cooler_loops']
    assert 'Per-sample cooler HiCCUPS is off' in basis


def test_fixed_positions_records_the_actual_source_and_offers_compatible_sets(tmp_path):
    path = corner_loops(tmp_path / 'fixed.bedpe')
    supported = dots_grid(tmp_path / 'supported.mcool')

    def registered(raw):
        supported(raw)
        record = {'adapter': 'loop_bedpe', 'options': {'header': False},
                  'file': {'path': str(path), 'sha256': sha256_file(path), 'size': path.stat().st_size,
                           'mtime_ns': path.stat().st_mtime_ns},
                  'declare': {'assembly': 'synth1', 'coordinate_system': '0-based half-open',
                              'condition': 'Control', 'cell': 'toy', 'source': 'fixture', 'role': 'fixed loops'}}
        raw['external_sets'] = {'toy_loops': record, 'other_build': {
            **record, 'declare': {**record['declare'], 'assembly': 'hg38'}}}

    ws = toy_workspace(tmp_path, registered)
    for anchors, source in [([], 'pooled_call'), (['toy_loops'], 'registered_set')]:
        plan = ws.compose(['loop_strength'], params={'chroms': ['chrA'], 'anchor_sets': anchors}, plan_only=True)
        assert plan['status'] == 'completed', plan.get('errors')
        rows = plan['how'].get('fixed_loop_positions', [])
        assert [(r['source'], r['condition']) for r in rows] == [(source, 'Control')]
        assert ws.store.read_receipt(plan['run_id'])['how']['fixed_loop_positions'] == rows
        if anchors:
            assert rows[0]['sets'] == anchors
        else:
            assert rows[0]['operator'] == 'call_loops'
            assert [a['value'] for a in rows[0]['alternatives'] if a['parameter'] == 'anchor_sets'] == [['toy_loops']]


def test_single_core_hmm_is_listed_with_a_measured_reference(monkeypatch):
    from hicagent.plan_cost import cost_lines, plan_costs
    from tests.helpers.library import shipped

    monkeypatch.setenv('HICAGENT_MAX_PROCS', '4')
    library = shipped()
    operator = 'trans_gaussian_hmm'
    step = dict(id='hmm', operator=operator, spec=library.operators[operator].spec, params={},
                reuse={'total': 1, 'reused': 0})
    compiled = dict(steps=[step], cost_switches={})
    costs = plan_costs(library, compiled, None, {'over_limit': [], 'admission': 'off'})
    assert len(costs) == 1
    row, = costs
    assert row['step'] == step['id'] and row['cores_exact'] == 1
    assert any(obs['cores'] == 1 and obs['wall_s'][0] >= 600 for obs in row['observations'])
    assert 'hours-scale' not in '\n'.join(cost_lines({'plan_costs': costs}))


def test_h1d_cost_uses_explicit_compartment_resolution_and_chromosome_parallelism(monkeypatch):
    from hicagent.plan_cost import cost_lines, plan_costs
    from tests.helpers.library import shipped

    monkeypatch.setenv('HICAGENT_MAX_PROCS', '64')
    library = shipped()
    operator = library.operators['compartment_call'].for_params({'method': 'custardpy_juicer'})
    step = dict(id='pc1', operator='compartment_call', spec=operator.spec,
                params={'method': 'custardpy_juicer', 'backend': 'library'}, reuse={'total': 2, 'reused': 0})
    param = dict(name='compartment_bin_size', value=25000, **{'from': 'caller'})
    compiled = dict(steps=[step], cost_switches={}, how={'params': [param]})
    memory = {'over_limit': [], 'admission': 'off'}
    cost, = plan_costs(library, compiled, None, memory)
    assert cost['explicit_bin'] == {'parameter': param['name'], 'value': param['value']}
    line = cost_lines({'plan_costs': [cost]})[-1]
    assert '4 chromosomes' in line and 'HICAGENT_JOB_CORES' in line and '64 cores/job' not in line
    for changed in ({'given_as': 'bin_size'}, {'from': 'dataset'}, {'value': 100000}):
        compiled['how']['params'] = [{**param, **changed}]
        assert not plan_costs(library, compiled, None, memory)


def test_h1d_cost_line_for_a_bare_bin_size_in_a_compartment_only_request(monkeypatch):
    from hicagent.plan_cost import plan_costs
    from tests.helpers.library import shipped

    monkeypatch.setenv('HICAGENT_MAX_PROCS', '64')
    library = shipped()
    operator = library.operators['compartment_call'].for_params({'method': 'custardpy_juicer'})
    step = dict(id='pc1', operator='compartment_call', spec=operator.spec,
                params={'method': 'custardpy_juicer', 'backend': 'library'}, reuse={'total': 2, 'reused': 0})
    # the standalone template names its slot bin_size; compartment_bin_size is its alias
    param = dict(name='bin_size', value=25000, given_as='bin_size (compartment-only request)', **{'from': 'caller'})
    compiled = dict(steps=[step], cost_switches={}, how={'params': [param]},
                    query={'parameter_aliases': {'compartment_bin_size': 'bin_size'}})
    memory = {'over_limit': [], 'admission': 'off'}
    cost, = plan_costs(library, compiled, None, memory)
    assert cost['explicit_bin'] == {'parameter': 'compartment_bin_size', 'value': 25000}


def test_the_explicit_fine_bin_h1d_cost_line_names_the_default_bin_as_the_way_out(monkeypatch):
    """Q07 r1 (coverage wave): the line fired when the agent set compartment_bin_size=25000 but offered no alternative."""
    from hicagent.plan_cost import cost_lines, plan_costs
    from tests.helpers.library import shipped

    monkeypatch.setenv('HICAGENT_MAX_PROCS', '64')
    library = shipped()
    operator = library.operators['compartment_call'].for_params({'method': 'custardpy_juicer'})
    step = dict(id='pc1', operator='compartment_call', spec=operator.spec,
                params={'method': 'custardpy_juicer', 'backend': 'library'}, reuse={'total': 2, 'reused': 0})
    compiled = dict(steps=[step], cost_switches={}, how={'params': [
        dict(name='compartment_bin_size', value=25000, **{'from': 'caller'})]})
    cost, = plan_costs(library, compiled, None, {'over_limit': [], 'admission': 'off'})
    assert [(a['parameter'], a.get('omit')) for a in cost['alternatives']] == [('compartment_bin_size', True)]
    line = cost_lines({'plan_costs': [cost]})[-1]
    assert 'Change the plan with omit compartment_bin_size (the 100 kb default, about 6 s per chromosome).' in line
