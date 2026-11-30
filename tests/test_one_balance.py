"""One balancing per call: when a compared map could only be balanced per chromosome, every map is read cis-only."""
from pathlib import Path

from hicrun import api
from hicrun.run import JobResult

RECORD = {'parameters': {'balance_scope': {'default': 'stored', 'choices': ['stored', 'cis-only']}}}


def _result(label, scope, error=''):
    return JobResult(label, Path('/x') / label, {}, {}, {'weight_scope': scope}, [], 1.0, False, error)


def _jobs(*labels):
    return [{'label': l, 'params': {'balance_scope': 'stored'}} for l in labels]


def test_mixed_scopes_rerun_every_map_cis_only(monkeypatch):
    calls = []

    def fake_run_many(jobs, cores_per_job=None):
        calls.append([dict(j['params']) for j in jobs])
        return [_result(j['label'], 'cis-only') for j in jobs]

    monkeypatch.setattr(api, 'run_many', fake_run_many)
    jobs, params = _jobs('a', 'b', 'c'), {'balance_scope': 'stored'}
    results = [_result('a', 'genome-wide'), _result('b', 'cis-only'), _result('c', 'genome-wide')]
    again, note = api._one_balance(RECORD, 'sample', jobs, results, params, {}, 2)
    assert calls == [[{'balance_scope': 'cis-only'}] * 3]
    assert params['balance_scope'] == 'cis-only' and all(r.facts['weight_scope'] == 'cis-only' for r in again)
    assert note.startswith('b: only per-chromosome') and 'every one of the 3 maps' in note


def test_no_rerun_when_scopes_agree_or_the_caller_chose(monkeypatch):
    monkeypatch.setattr(api, 'run_many', lambda *a, **k: (_ for _ in ()).throw(AssertionError('no rerun')))
    same = [_result('a', 'genome-wide'), _result('b', 'genome-wide')]
    assert api._one_balance(RECORD, 'sample', _jobs('a', 'b'), same, {}, {}, 1) == (same, '')
    every = [_result('a', 'cis-only'), _result('b', 'cis-only')]
    assert api._one_balance(RECORD, 'sample', _jobs('a', 'b'), every, {}, {}, 1)[1] == ''
    mixed = [_result('a', 'genome-wide'), _result('b', 'cis-only')]
    assert api._one_balance(RECORD, 'sample', _jobs('a', 'b'), mixed, {}, {'balance_scope': 'stored'}, 1)[1] == ''
    assert api._one_balance({'parameters': {}}, 'sample', _jobs('a', 'b'), mixed, {}, {}, 1)[1] == ''
    assert api._one_balance(RECORD, 'group', _jobs('a', 'b'), mixed, {}, {}, 1)[1] == ''
    failed = [_result('a', 'genome-wide'), _result('b', 'cis-only', error='boom')]
    assert api._one_balance(RECORD, 'sample', _jobs('a', 'b'), failed, {}, {}, 1)[1] == ''
