"""A measure names the output table it reads from a given result (`input_tables:`), for any result or by the measure
that produced it; otherwise the first declared."""
from pathlib import Path

import pytest

from hicrun import api, measure_inputs
from hicrun.run import JobResult


def _split_half(tmp_path, with_halves=True):
    tables = {'split': str(tmp_path / 'split.tsv'), **({'halves': str(tmp_path / 'halves.tsv')} if with_halves else {})}
    job = JobResult('S1', tmp_path, tables, {}, {}, [], 0., False)
    record = {'outputs': {'split': {}, 'halves': {}}}
    return api.MeasureResult('compartment_split_half', record, {}, {}, {'S1': job}, Path(tmp_path))


def test_the_named_table_else_the_first(tmp_path):
    given = _split_half(tmp_path)
    reads = {'name': 'e1_concordance', 'input_tables': {'halves': 'halves'}}
    assert measure_inputs.input_tables(reads, 'halves', given) == {'S1': tmp_path / 'halves.tsv'}
    assert measure_inputs.input_tables(reads, 'tracks', given) == {'S1': tmp_path / 'split.tsv'}
    assert measure_inputs.input_tables({}, 'halves', given) == {'S1': tmp_path / 'split.tsv'}


def test_a_result_without_the_named_table_is_refused(tmp_path):
    with pytest.raises(api.MeasureError, match='halves'):
        measure_inputs.input_tables({'name': 'e1_concordance', 'input_tables': {'halves': 'halves'}}, 'halves',
                          _split_half(tmp_path, with_halves=False))


def test_the_table_named_for_the_producing_measure(tmp_path):
    reads = {'name': 'site_track_profile', 'input_tables': {'tracks': {'compartment_split_half': 'halves'}}}
    assert measure_inputs.input_tables(reads, 'tracks', _split_half(tmp_path)) == {'S1': tmp_path / 'halves.tsv'}
    other = JobResult('S1', tmp_path, {'e1': str(tmp_path / 'e1.tsv')}, {}, {}, [], 0., False)
    e1 = api.MeasureResult('compartment_eigenvector', {'outputs': {'e1': {}}}, {}, {}, {'S1': other}, Path(tmp_path))
    assert measure_inputs.input_tables(reads, 'tracks', e1) == {'S1': tmp_path / 'e1.tsv'}
    with pytest.raises(api.MeasureError, match='halves'):
        measure_inputs.input_tables(reads, 'tracks', _split_half(tmp_path, with_halves=False))


def test_group_result_input_tables_and_companion_tables(tmp_path, monkeypatch):
    """_bind honours input_tables on a per-group MeasureResult, and companion_tables binds an optional table
    from another input's MeasureResult when present (and skips it quietly when absent)."""
    import hicrun
    from hicrun import result as rs
    from test_result_file import _fake, _record as record_of, _registry

    ds = _registry(tmp_path, n=1)
    by_set_path = tmp_path / 'ls_by_set.tsv'
    by_set_path.write_text('loop_set\tsample\tcenter_oe\nall\twt1\t2.0\n')
    summary_path = tmp_path / 'ls_summary.tsv'
    summary_path.write_text('sample\tcenter_oe\nwt1\t2.0\n')
    job_with = JobResult('group', tmp_path, {'summary': str(summary_path), 'by_set': str(by_set_path)}, {}, {}, [], 0., False)
    job_without = JobResult('group', tmp_path, {'summary': str(summary_path)}, {}, {}, [], 0., False)
    ls_rec = {'outputs': {'summary': {}, 'by_set': {}}, 'per': 'group'}
    ls_with = api.MeasureResult('loop_strength', ls_rec, {}, {}, {'group': job_with}, Path(tmp_path), per='group')
    ls_without = api.MeasureResult('loop_strength', ls_rec, {}, {}, {'group': job_without}, Path(tmp_path), per='group')

    # _bind reads a declared input_table from a per-group MeasureResult
    rec = {'name': 'm', 'input_tables': {'by_set': {'loop_strength': 'by_set'}}}
    assert measure_inputs.bind('by_set', ls_with, None, rec)[0] == str(by_set_path)
    with pytest.raises(api.MeasureError, match='by_set'):
        measure_inputs.bind('by_set', ls_without, None, rec)

    # companion_tables validation in check_record
    bad = {'name': 'm', '_path': 'm.yaml', 'inputs': {'values': 'v', 'by_set': 'optional'},
           'companion_tables': {'by_set': {'from': 'missing', 'table': 'by_set'}}}
    with pytest.raises(rs.AssetError, match='companion_tables.by_set'):
        rs.check_record(bad)

    # companion_tables auto-binds by_set when values= is a MeasureResult carrying it, and omits it when absent
    seen = []
    rec_lr = record_of('lr', ['v'], per='group',
                       inputs={'values': 'v', 'by_set': 'optional'},
                       companion_tables={'by_set': {'from': 'values', 'table': 'by_set'}})

    def _run_many(jobs, **kw):
        seen.append(dict(jobs[0]['inputs']))
        out = tmp_path / f'lr_{len(seen)}.tsv'
        out.write_text('sample\tv\nwt1\t1.0\n')
        return [JobResult(jobs[0]['label'], tmp_path, {'summary': str(out)}, {}, {}, [], 0., False)]

    _fake(tmp_path, monkeypatch, {'lr': rec_lr}, lambda m, l: [{'sample': 'wt1', 'v': 1.0}])
    monkeypatch.setattr(api, 'run_many', _run_many)
    hicrun.measure('lr', ds, values=ls_with)
    hicrun.measure('lr', ds, values=ls_without)
    assert seen[0].get('by_set') == str(by_set_path)
    assert 'by_set' not in seen[1]
