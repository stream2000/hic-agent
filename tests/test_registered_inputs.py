"""A measure can bind a unique assembly-matched annotation and name it in its Problem."""
import ast
from pathlib import Path

import pytest
import yaml

import hicrun
from hicrun import api, config, measure_page
from hicrun.result import check_record
from hicrun.run import JobResult


@pytest.fixture
def call(tmp_path, monkeypatch):
    candidates = {}
    counts = {name: str(tmp_path / name) for name in ('reference', 'condition', 'third')}
    for path in counts.values():
        Path(path).touch()                     # a given file must be there before any job starts
    seen = []
    record = {
        'name': 'pseudobulk_expression', 'per': 'group', 'recipe': 'pseudobulk.py',
        'inputs': {'counts': '{condition: matrix}', 'genes': 'optional: gene annotation'},
        'registered_inputs': {'genes': {'type': 'gene_set', 'role': 'gene_annotation'}},
        'outputs': {'recovery': {'columns': {'n_dropped': 'feature rows lost'}}},
        'summary': {'table': 'recovery', 'columns': ['n_dropped']},
        'problems': [{'kind': 'validity', 'when': 'n_dropped > 0', 'object': 'truncated count matrices',
                      'count': 'n_dropped', 'means': 'Use complete gene rows.', 'action': 'Give genes=.',
                      'registered_input': 'genes'}],
    }

    check_record(record)

    def run_many(jobs, **kwargs):
        seen.append(jobs[0]['inputs'])
        folder = tmp_path / 'job'
        folder.mkdir(exist_ok=True)
        table = folder / 'recovery.tsv'
        table.write_text('n_dropped\n1\n')
        return [JobResult(jobs[0]['label'], folder, {'recovery': str(table)}, {}, {}, [], 0, False)]

    monkeypatch.setattr(api.catalog, 'get', lambda name: ('measure', record))
    monkeypatch.setattr(api, 'run_many', run_many)
    monkeypatch.setattr(measure_page, "_write_card", lambda result, rows: None)
    monkeypatch.setattr(config, 'work', lambda: tmp_path / 'work')
    reg = tmp_path / 'data.yaml'

    def register(name, assembly='example', role='gene annotation'):
        path = tmp_path / f'{name}.tsv'
        path.touch()
        candidates[name] = {'type': 'gene_set', 'path': str(path), 'declare': {'assembly': assembly, 'role': role}}
        return str(path)

    def measure(**kwargs):
        reg.write_text(yaml.safe_dump({'assembly': 'example', 'external_sets': candidates}))
        return hicrun.measure(record['name'], str(reg), counts=counts, **kwargs)

    return register, measure, counts, seen


def test_unique_matching_annotation_binds_automatically_and_is_named(call):
    register, measure, _, seen = call
    annotation = register('correct_release')
    override = register('other_assembly', 'different')
    register('marker_list', role='differential_expression')
    result = measure()
    assert seen[-1]['genes'] == annotation
    assert 'correct_release' in result.problems[0]['means']
    measure(genes=Path(override))
    assert seen[-1]['genes'] == override


def test_ambiguous_annotation_lists_candidates_and_a_copyable_call(call):
    register, measure, counts, seen = call
    example = register('version_one')
    register('version_two')
    register('different_version', 'different')
    result = measure()
    assert 'genes' not in seen[-1]
    action = result.problems[0]['action']
    assert 'version_one' in action and 'version_two' in action and 'different_version' not in action
    rerun = action.split('`')[1]
    command = ast.parse(rerun, mode='eval').body
    hicrun.measure(*(ast.literal_eval(arg) for arg in command.args),
                   **{item.arg: ast.literal_eval(item.value) for item in command.keywords})
    assert seen[-1] == {'counts': counts, 'genes': example}
