"""Optional calculations are suggested in the plan and run only on opt-in."""
from types import SimpleNamespace
import struct

import pytest

from hicagent import depth_rule
from hicagent.mcp_server import branch_lines, lifecycle_wire
from tests.helpers.engine import toy_workspace


def compile_plan(ws, measures, **kwargs):
    result = ws.compose(measures, plan_only=True, **kwargs)
    assert result['status'] == 'completed', result.get('errors') or result.get('needs')
    return result


def operators(plan, name):
    return [step for step in plan['plan'] if f'= {name}(' in step]


def test_label_check_is_opt_in_and_advice_follows_the_design(tmp_path):
    ws = toy_workspace(tmp_path)
    plain = compile_plan(ws, ['decay_slope'])
    assert not operators(plain, 'replicate_similarity')
    assert not any(row['switch'] == 'label_check' for row in plain['how']['hints'])
    assert any('label_check=' in line for line in branch_lines(plain))

    wording_only = compile_plan(ws, ['decay_slope'], question='Check sample labels')
    assert wording_only['how']['hints'] == plain['how']['hints']
    assert wording_only['plan'] == plain['plan']

    pooled = compile_plan(ws, ['compartment_strength'])
    hint, = [row for row in pooled['how']['hints'] if row['switch'] == 'label_check']
    assert hint['value'] == ['enabled'] and not operators(pooled, 'replicate_similarity')
    record = ws.store.read_receipt(pooled['run_id'])
    assert hint in record['how']['hints']
    enabled = compile_plan(ws, ['compartment_strength'], params={'label_check': hint['value']})
    assert len(operators(enabled, 'replicate_similarity')) == 2
    assert operators(enabled, 'replicate_merge_check')

    named = compile_plan(ws, ['decay_slope', 'replicate_scc'])
    assert any(row['switch'] == 'label_check' for row in named['how']['hints'])
    assert not operators(named, 'merge_replicates')
    assert len(operators(named, 'replicate_similarity')) == 2
    assert not operators(named, 'replicate_merge_check')


def test_same_depth_gap_recommends_the_fixed_draws_without_running_them(tmp_path, monkeypatch):
    ws = toy_workspace(tmp_path)
    measure = ['compartment_strength']
    def contacts(dataset, store, samples, bin_size, chroms, bases):
        return {sample: depths[sample] for sample in samples}

    monkeypatch.setattr(depth_rule, 'cis_contacts', contacts)
    depths = dict.fromkeys(['C1', 'C2', 'T1', 'T2'], 100)
    equal = compile_plan(ws, measure)
    assert not operators(equal, 'downsample_matrix')
    assert not any(row['switch'].endswith('depth_seeds') for row in equal['how']['hints'])
    assert any('compartment_depth_seeds=' in line for line in branch_lines(equal))

    depths.update(T1=300, T2=300)
    gap = compile_plan(ws, measure)
    hint, = [row for row in gap['how']['hints'] if row['switch'] == 'compartment_depth_seeds']
    assert not operators(gap, 'downsample_matrix')
    assert gap['depth_reads']['compartment_strength']['branch'] == 'main'
    plan = ws.store.get_record('plans', gap['plan_id'])
    notes = lifecycle_wire(plan).structured_content['plan_notes']
    assert any(f"consider {hint['switch']}=" in line for line in notes)
    opted_in = compile_plan(ws, measure, params={hint['switch']: hint['value']})
    assert len(operators(opted_in, 'downsample_matrix')) == 3
    assert opted_in['depth_reads']['compartment_strength']['branch'] == 'depth'


@pytest.mark.parametrize('version', [8, 9])
def test_hic_stored_depth_comes_from_the_requested_layer_and_chromosomes(tmp_path, version):
    # A tiny Juicer file with matrix headers and a footer index, no pixel data to scan.
    resolution = 25000
    wide = 'q' if version == 9 else 'i'
    header = b'HIC\0' + struct.pack('<iq', version, 0) + b'toy\0'
    if version == 9:
        header += struct.pack('<qq', 0, 0)
    header += struct.pack('<ii', 0, 3)
    header += b''.join(chrom + b'\0' + struct.pack('<' + wide, 100000)
                       for chrom in (b'All', b'chrA', b'chrB'))
    header += struct.pack('<iii', 2, 50000, resolution)
    matrices, entries = bytearray(), bytearray()
    for c1, c2, count in [(0, 0, 500), (1, 1, 175), (1, 2, 250), (2, 2, 125)]:
        room = struct.pack('<iii', c1, c2, 2)
        for bins, total in [(50000, 900), (resolution, count)]:
            room += b'BP\0' + struct.pack('<iffffiiii', 0, total, 0, 0, 0, bins, 10, 1, 0)
        entries += f'{c1}_{c2}'.encode() + b'\0' + struct.pack('<qi', len(header) + len(matrices), len(room))
        matrices.extend(room)
    footer = struct.pack('<' + wide + 'i', len(entries) + 4, 4) + entries
    offset = len(header) + len(matrices)
    path = tmp_path / 'map.hic'
    path.write_bytes(header[:8] + struct.pack('<q', offset) + header[16:] + matrices + footer)
    dataset = SimpleNamespace(samples={'sample': {'files': {'hic': {'path': path, 'resolutions': [50000, resolution]}}}})
    convention = {}
    assert depth_rule.cis_contacts(dataset, None, ['sample'], resolution, ['chrA'], convention) == {'sample': 175}
    depths = {'sample': 175, 'reference': 100, 'rep': 110}
    comparison = [('reference', [('reference', 'rep')], [('reference', 'sample')])]
    assert depth_rule.coverage(depths, comparison, convention)[0]['covered'] is None
    assert depth_rule.coverage({**depths, 'sample': 500}, comparison, convention)[0]['covered'] is False
    assert depth_rule.cis_contacts(dataset, None, ['sample'], resolution, []) == {'sample': 300}
    assert depth_rule.cis_contacts(dataset, None, ['sample'], resolution, ['chrB']) == {'sample': 125}
    path.write_bytes(b'HIC\0')
    assert depth_rule.cis_contacts(dataset, None, ['sample'], resolution, []) == {'sample': None}

@pytest.mark.parametrize('measure, question, switch, operator', [
    ('compartment_strength', 'Give the saddle strength for both E1 groupings.',
     'saddle_groupings', '.saddle_own = saddle('),
    ('compartment_strength', 'Give saddle strength on the per-sample E1.',
     'saddle_groupings', '.saddle_own = saddle('),
    ('boundary_retention', 'Is boundary retention above chance?',
     'random_baseline', '= chance_baseline('),
])
def test_side_product_switches_restore_jobs_without_wording_based_advice(tmp_path, measure, question, switch, operator):
    ws = toy_workspace(tmp_path)
    plain = compile_plan(ws, [measure])
    assert not any(operator in line for line in plain['plan'])
    assert not any(row['switch'] == switch for row in plain['how']['hints'])
    assert any(f'{switch}=' in line for line in branch_lines(plain))

    asked = compile_plan(ws, [measure], question=question)
    assert asked['plan'] == plain['plan']
    assert asked['how']['hints'] == plain['how']['hints']
    omitted, = [row for row in asked['how']['not_run'] if row['switch'] == switch]
    assert not omitted['recommended']
    enabled = compile_plan(ws, [measure], question=question, params={switch: omitted['value']})
    assert any(operator in line for line in enabled['plan'])
