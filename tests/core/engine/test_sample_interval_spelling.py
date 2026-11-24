"""A shared TAD selection is measured in each sample's chromosome spelling."""
import json
from pathlib import Path

import numpy as np
import pandas as pd
import pytest
import yaml

from hicagent import open_workspace
from hicagent.schema import sha256_file
from tests.helpers.library import write_cooler

RES = 1000
PREFIXED = {'chr1': 16}

FLOW = """
format: 1
kind: query
name: sample-tad-measure
question: Measure the same fixed TAD intervals in each sample.
parameters:
  chroms: {type: 'list[string]', default: []}
inputs:
  matrices: {type: matrix, select: {bin_size: 1000}}
  tads: {type: tad_set, count: 1, select: {external_sets: [fixed]}}
steps:
- id: expected
  operator: expected
  in: {matrix: matrices}
  for_each: matrices
  params: {view: chrom, chroms: $chroms, smooth: false}
- id: measure
  operator: measure_domains
  in: {matrix: matrices, expected: {from: expected.expected, match: sample}, domains: tads}
  for_each: matrices
outputs:
  summary: {type: metric_table, from: measure.summary}
"""


def panel(tmp_path, monkeypatch, third):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv('HICAGENT_MAX_PROCS', '2')
    samples = {}
    for index, axis in enumerate((PREFIXED, PREFIXED, third), 1):
        sample = f'S{index}'
        path = write_cooler(tmp_path / f'{sample}.cool', axis, lambda i, j, _: np.full(len(i), 20 + index),
                            resolution=RES, internal=False)
        samples[sample] = dict(condition='Control', replicate=index, files={'mcool': {
            'path': str(path), 'sha256': sha256_file(path), 'size': path.stat().st_size, 'mtime_ns': path.stat().st_mtime_ns,
            'resolutions': {RES: {'chromsizes': {c: n * RES for c, n in axis.items()}, 'weight_columns': ['weight']}}}})
    raw = dict(assembly='toy_panel', samples=samples, defaults={'bin_size': RES, 'reference_condition': 'Control'})
    (tmp_path / 'toy.yaml').write_text(yaml.safe_dump(raw))
    tads = tmp_path / 'fixed.bed'
    tads.write_text('chr1\t1000\t6000\nchr1\t8000\t13000\n')
    declaration = dict(path=str(tads), type='tad_set', adapter='boundary_table', options={'header': False},
                       declare={'assembly': 'toy_panel', 'coordinate_system': '0-based half-open',
                                'condition': 'Control', 'cell': 'toy', 'source': 'synthetic', 'role': 'fixed TADs'})
    flow = tmp_path / 'flow.yaml'
    flow.write_text(FLOW)
    ws = open_workspace('toy', root=tmp_path / 'ws', registry_dir=tmp_path)
    return ws, dict(flow=flow, external_sets={'fixed': declaration})


def summaries(ws, result):
    assert result['status'] == 'completed', result
    rows = []
    for output in result['outputs']:
        if output['name'] == 'summary':
            rows.extend([output] if 'object_id' in output else json.loads(Path(output['manifest']).read_text()))
    return pd.concat(pd.read_parquet(ws.store.resolve(row['object_id']).path) for row in rows).set_index('sample')


def test_fixed_tads_reach_every_sample_in_a_mixed_spelling_panel(tmp_path, monkeypatch):
    ws, call = panel(tmp_path, monkeypatch, {'1': 16})
    result = ws.run(**call, params={'chroms': ['chr1']})
    table = summaries(ws, result)
    assert table.n_features.to_dict() == {'S1': 2, 'S2': 2, 'S3': 2}, result.get('dataset_notes')
    assert table.value.to_dict() == pytest.approx({'S1': 1, 'S2': 1, 'S3': 1})
    assert not result.get('dataset_notes')


@pytest.mark.parametrize('third', [{'1': 17}, {'chr1': 16, '1': 16}], ids=['different-length', 'ambiguous'])
def test_compile_refuses_incompatible_chromosome_aliases(tmp_path, monkeypatch, third):
    ws, call = panel(tmp_path, monkeypatch, third)
    result = ws.run(**call, plan_only=True)
    assert result['status'] == 'needs_input', result
    assert any(error.get('sample') == 'S3' and {'chr1', '1'} <= set(error['chromosomes'])
               for error in result['errors']), result['errors']


def test_a_sample_with_no_interval_gets_a_data_note(tmp_path, monkeypatch):
    ws, call = panel(tmp_path, monkeypatch, {'chr2': 16})
    result = ws.run(**call)
    assert summaries(ws, result).n_features.to_dict() == {'S1': 2, 'S2': 2, 'S3': 0}
    notes = ws.store.read_receipt(result['run_id'])['dataset_notes']
    assert any('S3' in note and 'interval' in note and 'chr2' in note for note in notes)
    assert result['dataset_notes'] == notes
