"""subcompartment_profile composes with subcompartment_states (class_segments and the mapping bind to its slots) and runs on a typed
labelled partition with registered signal tracks and an interval set; the card rows name the cell a mark comes from."""
from pathlib import Path

import pandas as pd
import yaml

from hicagent.compiler import input_refs
from tests.helpers.engine import toy_workspace


def declare(tmp_path, name, contents, kind, adapter, **facts):
    path = tmp_path / name
    path.write_text(contents)
    base = dict(assembly='synth1', coordinate_system='0-based-half-open', condition='Control', cell='toy', source='synthetic', role='test')
    return dict(path=str(path), type=kind, adapter=adapter, declare={**base, **facts})


def external(tmp_path):
    return {'mark': declare(tmp_path, 'mark.bedGraph', 'chrA\t0\t100000\t8\nchrA\t100000\t200000\t2\n', 'signal_track', 'signal_bedgraph',
                            sample='H3K9me3', signal_unit='count', signal_normalization='raw'),
            'nads': declare(tmp_path, 'nads.bed', 'chrA\t0\t50000\n', 'peak_set', 'peak_bed', cell='HeLa', role='nucleolus-associated domains')}


def test_profile_composes_with_the_states_and_binds_classes_and_sides(tmp_path):
    ws = toy_workspace(tmp_path)
    params = {'signal_sets': ['mark'], 'profile_annotation_sets': ['nads'], 'chroms': ['chrA', 'chrB'], 'compartment_chroms': ['chrA', 'chrB'], 'compartment_bin_size': 50_000,
              'subcompartment_n_states': 2, 'subcompartment_seeds': [0]}
    plan = ws.compose(['subcompartment_profile', 'subcompartment_states'], params=params, external_sets=external(tmp_path), plan_only=True)
    assert plan['status'] == 'completed', (plan.get('errors'), plan.get('needs'))
    receipt = ws.store.read_receipt(plan['run_id'])
    steps = {step['operator']: step for step in receipt['expanded'] if step['operator'] in ('bin_signal', 'class_comparison', 'association_null', 'class_profile')}
    assert set(steps) == {'bin_signal', 'class_comparison', 'association_null', 'class_profile'}
    classes = receipt['measure_ports']['subcompartment_states.class_segments']['refs']
    sides = receipt['measure_ports']['subcompartment_states.subcompartment_mapping']['refs']
    read = {slot: {ref for ref in input_refs(value)} for slot, value in steps['class_profile']['in'].items()}
    assert set(classes) <= read['segments'] and set(sides) <= read['mapping']
    assert set(classes) <= {ref for value in steps['association_null']['in'].values() for ref in input_refs(value)}


def test_profile_runs_on_a_typed_partition_and_the_card_rows_carry_the_cell(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    ws = toy_workspace(tmp_path)
    classes = ['one', 'two', 'three']
    rng = pd.Series(range(90)).sample(frac=1.0, random_state=3).to_numpy() % 3
    starts = [i * 2000 for i in range(90)]
    marks = tmp_path / 'mark.bedGraph'
    marks.write_text(''.join(f'chrA\t{s}\t{s + 2000}\t{10 + (5 if c == 0 else 0) + (i % 3) * 0.1}\n' for i, (s, c) in enumerate(zip(starts, rng))))
    nads = tmp_path / 'nads.bed'
    nads.write_text(''.join(f'chrA\t{s}\t{s + 2000}\n' for s, c in zip(starts, rng) if c == 1))
    producer = tmp_path / 'synthetic_partition.py'
    producer.write_text(f"""
import pandas as pd
from hicagent.asset_api import StepOutput

def run(ctx, inputs, params):
    labels = {list(rng)!r}
    classes = {classes!r}
    seg = pd.DataFrame([('chrA', i * 2000, i * 2000 + 2000, classes[c], 'odd', 'toy') for i, c in enumerate(labels)],
                       columns=['chrom', 'start', 'end', 'name', 'fit', 'sample'])
    side = pd.DataFrame({{'sample': 'toy', 'condition': 'Control', 'class': classes, 'side': ['B', 'B', 'A']}})
    seg.to_parquet(ctx.staging / 'segments.parquet', index=False)
    side.to_parquet(ctx.staging / 'mapping.parquet', index=False)
    return StepOutput(files={{'segments': ctx.staging / 'segments.parquet', 'mapping': ctx.staging / 'mapping.parquet'}})
""")
    flow = tmp_path / 'profile.yaml'
    flow.write_text(yaml.safe_dump({
        'format': 1, 'kind': 'query', 'name': 'profile-toy',
        'steps': [
            {'id': 'states', 'script': producer.name, 'in': {}, 'inputs': {},
             'outputs': {'segments': {'type': 'domain_set', 'identity': {'reference': {'assembly': 'synth1', 'chroms': [['chrA', 20000000], ['chrB', 16000000]]},
                                                                          'binning': {'bin_size': 2000}, 'sample': 'toy', 'condition': 'Control'}},
                         'mapping': 'metric_table'}},
            {'include': {'measure': 'subcompartment_profile'}, 'as': 'prof',
             'bind': {'profile_segments': 'states.segments', 'profile_mapping': 'states.mapping'}},
        ],
        'outputs': {'names': {'type': 'metric_table', 'from': 'prof.names'}, 'profile': {'type': 'metric_table', 'from': 'prof.profile'}},
    }))
    sets = {'mark': declare(tmp_path, 'mark.bedGraph', marks.read_text(), 'signal_track', 'signal_bedgraph', sample='H3K9me3',
                            signal_unit='count', signal_normalization='raw', cell='toy'),
            'nads': declare(tmp_path, 'nads.bed', nads.read_text(), 'peak_set', 'peak_bed', cell='HeLa', role='nucleolus-associated domains')}
    result = ws.run(flow=flow, params={'signal_sets': ['mark'], 'profile_annotation_sets': ['nads'], 'null_draws': 400}, external_sets=sets)
    assert result['status'] == 'completed', result.get('errors') or result.get('failed_steps')
    def table(row):
        path = Path(ws.store.resolve(row['object_id']).path)
        return pd.read_parquet(path) if path.suffix == '.parquet' else pd.read_csv(path, sep='\t')
    out = {row['name']: table(row) for row in result['outputs']}
    profile, names = out['profile'], out['names']
    assert set(names['class']) == set(classes) and set(names['side']) == {'A', 'B'}
    by_track = profile.groupby('track').provenance.agg(set)
    assert by_track['H3K9me3'] == {'same_cell'} or by_track['H3K9me3'] == {'cell_not_declared'}
    nad = profile[profile.track_kind.eq('interval_overlap')]
    assert len(nad) == 3 and set(nad.provenance) == {'reference_line'} and set(nad.track_cell) == {'HeLa'}
    assert nad.set_index('class').loc['two', 'direction'] == 'up'
