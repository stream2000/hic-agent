"""Plan and execute the optional saddle grouping and boundary retention baseline."""
import csv
from pathlib import Path

from tests.helpers.engine import toy_workspace
from tests.helpers.library_tree import SYNTH_SET


def plan(ws, measure, params):
    result = ws.compose([measure], params=params, plan_only=True)
    assert result['status'] == 'completed', result.get('errors') or result.get('needs')
    return result


def run(ws, compiled, root):
    result = ws.run_plan(compiled['plan_id'])
    assert result['status'] == 'completed', result.get('errors') or result.get('failed_steps')
    return root / result['delivery_folder']


def records(folder, table, column, value):
    """Keep the raw bytes of each selected TSV record in the combined delivery."""
    lines = (folder / table).read_bytes().splitlines(keepends=True)
    rows = csv.DictReader((line.decode() for line in lines), delimiter='\t')
    return [line for line, row in zip(lines[1:], rows) if row[column] == value]


def ids(compiled, measure):
    return [r['id'] for r in compiled['how']['measure_recipes'] if r['measure'] == measure]


def test_saddle_groupings_skip_jobs_and_preserve_each_groupings_numbers(tmp_path):
    ws = toy_workspace(tmp_path, asset_sets=[str(SYNTH_SET)])
    measure = 'compartment_strength'
    params = dict(chroms=['chrA'], view='chrom', compartment_axis='gc', compartment_depth_seeds=[],
                  label_check=[], split_half_samples=[], exclude_samples=['T2'])
    default = plan(ws, measure, params)
    both = plan(ws, measure, dict(params, saddle_groupings=['shared', 'own']))
    assert default['plan'] == plan(ws, measure, dict(params, saddle_groupings=['shared']))['plan']
    output = run(ws, both, tmp_path)
    assert all(any(needle in line for line in default['plan'])
               for needle in ('.saddle = saddle(', 'reference_track.'))
    assert not any('.saddle_own = saddle(' in line for line in default['plan'])

    for grouping, removed, table_dir in [
        ('shared', ('.own_e1', '.saddle_own', 'compartment_strength_own_e1 ='), 'saddle'),
        ('own', ('.saddle = saddle(', 'reference_track.', 'compartment_strength ='), 'saddle_own_e1'),
    ]:
        single = plan(ws, measure, dict(params, saddle_groupings=[grouping]))
        assert len(single['plan']) < len(both['plan'])
        assert not any(needle in line for needle in removed for line in single['plan'])
        expected_id = ids(default, measure)[0]
        if grouping == 'own':
            expected_id = expected_id.replace('cooltools_e1]', 'cooltools_e1_own]')
        assert ids(single, measure) == [expected_id]
        kept = run(ws, single, tmp_path)
        strength = f'{table_dir}/strength.tsv'
        assert (kept / strength).read_bytes() == (output / strength).read_bytes()
        metric = measure if grouping == 'shared' else f'{measure}_own_e1'
        for table, column in [('sample_pair_difference/pairs.tsv', 'metric'), ('pair_contrast/contrast.tsv', 'analysis')]:
            expected = records(output, table, column, metric)
            assert expected and records(kept, table, column, metric) == expected
        assert f'Main table: {strength}' in (kept / 'README.md').read_text()
        for name in ('cards.md', 'README.md'):
            assert 'E1 only' in (kept / name).read_text()


def test_retention_baseline_leaves_observed_pairs_and_verdict_byte_identical(tmp_path):
    ws = toy_workspace(tmp_path, asset_sets=[str(SYNTH_SET)])
    measure = 'boundary_retention'
    params = dict(chroms=['chrA'], windows=[200_000], boundary_depth_seeds=[], label_check=[],
                  split_half_samples=[], exclude_samples=['T2'])
    default = plan(ws, measure, params)
    assert next(p['value'] for p in default['how']['params'] if p['name'] == 'random_draws') == 100
    both = plan(ws, measure, dict(params, random_baseline=['enabled']))
    disabled = plan(ws, measure, dict(params, random_baseline=[]))
    assert default['plan'] == disabled['plan']
    operators = ('= random_positions(', '.random_retention = set_retention(', '= chance_baseline(')
    assert all(any(op in line for line in both['plan']) for op in operators)
    assert not any(op in line for op in operators for line in disabled['plan'])
    assert ids(default, measure) == ids(disabled, measure)

    # A few random draws exercise the same delivery as the full baseline.
    enabled_output = run(ws, plan(ws, measure, dict(params, random_baseline=['enabled'], random_draws=3)), tmp_path)
    disabled_output = run(ws, disabled, tmp_path)
    baseline = Path('chance_baseline/boundary_retention.tsv')
    assert (enabled_output / baseline).is_file()
    assert not (disabled_output / baseline).exists()
    for table in ('replicate_retention/pairs.tsv', 'set_retention/summary.tsv', 'pair_contrast/contrast.tsv'):
        assert (disabled_output / table).read_bytes() == (enabled_output / table).read_bytes()
    card = (disabled_output / 'cards.md').read_text()
    assert 'random retention baseline was skipped' in card and '[enabled]' in card


def test_sample_loop_counts_do_not_require_union_strength(tmp_path, monkeypatch):
    # two real loop runs (about 120 s alone): integration tier, beside the plan-only switch tests in core
    monkeypatch.chdir(tmp_path)
    ws = toy_workspace(tmp_path)
    requested = ['loop_count_per_sample', 'loop_strength']
    params = {'sample_loop_calls': ['enabled'], 'registered_positions': ['enabled']}
    off = ws.compose(requested, params=params, plan_only=True)
    assert off['status'] == 'completed', off['errors']
    receipt = ws.store.read_receipt(off['run_id'])
    assert not any('union_strength' in step['id'] for step in receipt['expanded'])
    assert 'loop_count_per_sample' in {step['id'] for step in receipt['expanded']}
    assert receipt['switched_off_outputs']['loop_strength_union'] == ['union_strength']

    on = ws.compose(requested, params={**params, 'union_strength': ['enabled'], 'side_evidence': ['enabled']},
                    plan_only=True)
    assert on['status'] == 'completed', on['errors']
    steps = ws.store.read_receipt(on['run_id'])['expanded']
    assert 'loop_strength_union' in {step['id'] for step in steps}
    assert any('union_strength.measure' in step['id'] for step in steps)

    def asked_tables(plan):
        run = ws.run_plan(plan['plan_id'])
        assert run['status'] == 'completed', (run['errors'], run.get('failed_steps'))
        receipt = ws.store.read_receipt(run['run_id'])
        keys = {step['id']: step['reuse_key'] for step in receipt['steps'] if step['id'] in requested}
        tables = {output['name']: ws.store.resolve(output['object_id']).path.read_bytes()
                  for output in receipt['outputs'] if output['name'] in requested}
        assert keys.keys() == tables.keys() == set(requested)
        return keys, tables

    assert asked_tables(off) == asked_tables(on)
