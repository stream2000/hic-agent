"""C-CHECK-1: the check framework. An unknown fact gives unchecked, not pass; a checker error is unchecked and does not
block; accept is honored; and each check family's trap twin is caught (once per family, not per check x twin)."""
import json
from importlib.util import module_from_spec, spec_from_file_location
from pathlib import Path
from types import SimpleNamespace

import pytest
import yaml

from hicagent.checks import FactView, run_check
from hicagent.schema import sha256_json
from hicagent.workspace.store import Store
from tests.helpers.executor import check, compiled, execute, executor, step
from tests.helpers.library import SET


ROOT = Path(__file__).resolve().parents[3]
FAMILIES = sorted(p.parent.parent.name for p in (SET / 'checks').glob('*/tests/cases.yaml'))


def load(name):
    path = SET / 'checks' / name
    spec = spec_from_file_location(name, path / 'check.py')
    module = module_from_spec(spec)
    spec.loader.exec_module(module)
    return SimpleNamespace(judge=module.judge, manifest=yaml.safe_load((path / 'check.yaml').read_text()))


def judge(name, identities, objects, params=None):
    return run_check(SimpleNamespace(checks={name: load(name)}), name, objects, params or {}, SimpleNamespace(get=identities.__getitem__))


def cases(name):
    return yaml.safe_load((SET / 'checks' / name / 'tests/cases.yaml').read_text())


def register(store, oid, facts, kind='matrix', source='engine'):
    return store.register({'format': 1, 'object_id': oid, 'type': kind, 'content': {'hash': sha256_json(facts), 'files': []},
                           'unknown': {}, 'provenance': {'kind': 'import'}, 'label': {'origin': 'no_query', 'checks': None},
                           'facts': {k: {'value': v, 'source': source} for k, v in facts.items()}})


def case_store(tmp_path, case, patch=None, source='engine'):
    store = Store(tmp_path)
    for oid, values in case['facts'].items():
        kind = 'pc1_track' if oid == 'track' else 'expected_table' if oid == 'expected' else 'matrix'
        register(store, oid, values | (patch or {}).get(oid, {}), kind, source)
    return store


def verdict_of(name, case, which, tmp_path):
    """The result of a check on the case's trap, its twin or its unknown facts, whichever way the case is written."""
    if 'identities' in case:      # facts written as identities
        ids = case['identities'] | case.get(which, {}) if which in ('twin', 'replay') else case['identities']
        if which == 'unknown':
            ids = {oid: {'facts': {}} for oid in case['identities']}
        return judge(name, ids, case['objects'], case['params'])
    library = SimpleNamespace(checks={name: load(name)})
    if which == 'trap':
        store = case_store(tmp_path / 'trap', case, case['trap'])
    elif which in ('twin', 'replay'):
        store = case_store(tmp_path / which, case)
    else:
        store = Store(tmp_path / 'unknown')
        for oid in case['facts']:
            register(store, oid, {})
    return run_check(library, name, case['objects'], case['params'], store)


def test_every_check_family_catches_its_trap_passes_its_twin_and_says_unchecked_for_unknown_facts(tmp_path):
    assert len(FAMILIES) >= 8
    for name in FAMILIES:
        case = cases(name)
        trap = verdict_of(name, case, 'trap', tmp_path / name)
        assert trap['result'] == 'mismatch' and trap['hint'] and len(trap['line']) < 500, name
        for fix in ('twin', 'replay'):                       # the corrected request and the replay of its hint pass
            if fix in case:
                assert verdict_of(name, case, fix, tmp_path / name)['result'] == 'pass', (name, fix)
        assert verdict_of(name, case, 'unknown', tmp_path / name)['result'] == 'unchecked', name
    for name in FAMILIES:                                    # no family flags another family's legitimate twin
        case = cases(name)
        if 'identities' not in case:
            continue
        ids = case['identities'] | case['twin']
        for other in (n for n in FAMILIES if 'identities' in cases(n)):
            assert judge(other, ids, case['objects'], case['params'])['result'] != 'mismatch', (name, other)


def test_a_checker_error_or_an_empty_judgement_is_unchecked_and_an_unknown_check_is_an_error(tmp_path):
    def broken(facts, params):
        raise RuntimeError('measured fact unavailable')
    loaded = load('bins_consistent')
    library = SimpleNamespace(checks={'test': loaded})
    loaded.judge = broken
    assert run_check(library, 'test', {}, {}, None)['result'] == 'unchecked'
    loaded.judge = lambda facts, params: []
    assert run_check(library, 'test', {}, {}, None)['result'] == 'unchecked'
    with pytest.raises(KeyError):
        run_check(library, 'unknown', {}, {}, None)
    store = Store(tmp_path)                                  # a fact of the wrong kind is unchecked too, with the error named
    register(store, 'track', {'gc_correlation': {'chrToy': {'E1': 'not a correlation'}}}, 'pc1_track')
    bad = run_check(SimpleNamespace(checks={'pc1_orientation': load('pc1_orientation')}), 'pc1_orientation', {'tracks': ['track']}, {}, store)
    assert bad['result'] == 'unchecked' and 'TypeError' in bad['line']
    ids = {'a': {'facts': {'novel': {'value': 3, 'source': 'declared'}}}}   # the fact view keeps every source and the missing
    view = FactView({'tracks': ['a']}, SimpleNamespace(get=ids.__getitem__))
    assert view.of('novel', 'tracks')['a'].source == 'declared' and view.get('novel', 'a').value == 3 and view.get('missing', 'a') is None


def test_mitochondrial_aliases_agree_and_a_partly_unknown_reference_is_pass_with_unchecked_parts():
    def identity(chrom, size):
        return {'facts': {'reference': {'value': {'chroms': [[chrom, size]], 'lengths': 'exact'}, 'source': 'data'}}}
    ids = {'a': identity('chrM', 100), 'b': identity('MT', 100), 'c': {'facts': {}}}
    result = judge('reference_consistent', ids, {'inputs': list(ids)})
    assert result['result'] == 'pass' and any(v['result'] == 'unchecked' for v in result['verdicts'])


def test_depth_draws_to_a_common_target_are_judged_per_region_and_relabelled_references_are_no_false_alarm():
    def draw(source, counts, refs=('m1', 'm2')):
        return {'facts': {'sampling': {'value': {'seed': 0, 'source_matrix': source, 'reference_matrix': list(refs), 'counts': counts}, 'source': 'data'}}}
    wrong = {'d1': draw('m1', {'chr1': {'source': 100, 'target': 60, 'effective_target': 60}, 'chr2': {'source': 80, 'target': 80, 'effective_target': 80}}),
             'd2': draw('m2', {'chr1': {'source': 50, 'target': 50, 'effective_target': 50}, 'chr2': {'source': 90, 'target': 80, 'effective_target': 80}})}
    result = judge('depth_draw_common_target', wrong, {'matrix': ['d1', 'd2']})
    assert result['result'] == 'mismatch'
    bad = [v for v in result['verdicts'] if v['result'] == 'mismatch']
    assert [v['unit'] for v in bad] == ['d1 × chr1'] and bad[0]['measured'] == 60     # the one region not drawn to the shallowest

    def whole(source, refs, target):    # the same reference files carry other object ids in the two jobs (a reused job keeps its ids)
        n = 100 if source == 'a1' else 50
        return draw(source, {'genome': {'source': n, 'target': target, 'effective_target': min(target, n)}}, refs)
    ids = {'d1': whole('a1', ['a1', 'a2'], 50), 'd2': whole('b2', ['b1', 'b2'], 50)}
    assert judge('depth_draw_common_target', ids, {'matrix': ['d1', 'd2']})['result'] == 'pass'
    ids['d2'] = whole('b2', ['b1', 'b2'], 40)                                         # a different target in the same region is caught
    assert judge('depth_draw_common_target', ids, {'matrix': ['d1', 'd2']})['result'] == 'mismatch'


def test_pc1_orientation_reads_partial_unknown_zero_and_the_stronger_e2_correlation_per_region(tmp_path):
    store = Store(tmp_path)
    register(store, 'track', {'gc_correlation': {
        'positive': {'E1': .9, 'E2': .1}, 'e2_stronger': {'E1': .1, 'E2': -.9}, 'missing_e2': {'E1': .2, 'E2': None}, 'unknown': {'E1': None, 'E2': .2},
        'zero': {'E1': 0., 'E2': .5}, 'negative_e2_stronger': {'E1': -.1, 'E2': .9}}}, 'pc1_track')
    result = run_check(SimpleNamespace(checks={'pc1_orientation': load('pc1_orientation')}), 'pc1_orientation', {'tracks': ['track']}, {}, store)
    verdicts = {v['unit'].split(' × ')[1]: v['result'] for v in result['verdicts']}
    assert verdicts == {'positive': 'pass', 'e2_stronger': 'mismatch', 'missing_e2': 'pass', 'unknown': 'unchecked',
                        'zero': 'mismatch', 'negative_e2_stronger': 'mismatch'}


# ---- the policy the executor applies to what a check says -----------------------------------------------------------------

@pytest.mark.parametrize('result, accepted, status, label', [
    ('raise', False, 'completed', 'some_unchecked'),        # a checker that raises is unchecked and does not block
    ('mismatch', False, 'stopped', None),                   # a mismatch stops the run before the step
    ('mismatch', True, 'completed', 'some_accepted'),       # accept is honored and the output says so
])
def test_a_check_before_a_step_stops_on_mismatch_but_not_on_unchecked_and_accept_lets_it_through(setup, monkeypatch, result, accepted, status, label):
    calls, spec = check(setup, monkeypatch, result)
    first = step()
    first["checks_before"] = [spec]
    receipt = execute(setup, compiled([first]), accept=["gate"] if accepted else [])
    assert receipt["status"] == status and len(calls) == 1
    row = receipt["checks"][0]
    assert "verdicts" not in row and json.loads(Path(row["detail"]).read_text())[0]["accepted"] is accepted
    if status == "completed":
        assert setup[1].get(receipt["outputs"][0]["object_id"])["label"]["checks"] == label
    else:
        assert receipt["steps"] == []


def test_a_partly_unchecked_pass_labels_the_output_and_a_checker_exception_is_one_short_unchecked_line(setup, monkeypatch):
    _, spec = check(setup, monkeypatch, unchecked_unit=True)
    first = step()
    first["checks_before"] = [spec]
    result = execute(setup, compiled([first]))
    assert result["status"] == "completed" and result["checks"][0]["result"] == "pass"
    assert result["outputs"][0]["label"]["checks"] == "some_unchecked"

    def raising(*args):
        raise ValueError("cannot read facts\n" + "x" * 10000)
    monkeypatch.setattr(executor, "_run_check", raising)
    fresh = step(params={"value": "fresh"})
    fresh["checks_before"] = [spec]
    again = execute(setup, compiled([fresh]))
    assert again["status"] == "completed" and again["checks"][0]["result"] == "unchecked"
    assert len(again["checks"][0]["line"]) <= 240 and "\n" not in again["checks"][0]["line"]


def test_a_check_runs_once_per_group_a_static_one_not_at_all_and_an_accepted_static_one_marks_the_new_output(setup, monkeypatch):
    calls, spec = check(setup, monkeypatch)
    first, second = step(), step("second", params={"value": "second"})
    first["checks_before"] = second["checks_before"] = [spec, spec]
    plan = compiled([first, second])
    key = executor.check_key("gate", {"items": ["input-a"]})
    plan["checks"] = [{"key": key, "check": "gate", "result": "pass", "line": "static pass", "verdicts": [], "hint": "", "accepted": False}]
    result = execute(setup, plan)
    assert not calls and len(result["checks"]) == 1             # a static verdict stands in for the runtime check
    plan["checks"] = []
    assert len(execute(setup, plan)["checks"]) == 1 and len(calls) == 1
    reused = execute(setup, plan)                               # a reused step is checked again, once
    assert len(calls) == 2 and all(row["reused_from"] for row in reused["steps"])
    other, spec = check(setup, monkeypatch, "mismatch")
    accepted = compiled([step(params={"value": "static"})])
    accepted["checks"] = [{"key": executor.check_key("gate", {"items": ["input-a"]}), "check": "gate", "result": "mismatch",
                           "line": "static mismatch", "verdicts": [], "hint": "", "accepted": True}]
    done = execute(setup, accepted, accept=["gate"])
    assert done["status"] == "completed" and done["outputs"][0]["label"]["checks"] == "some_accepted" and not other


@pytest.mark.parametrize("position", ["before", "reused_after"])
def test_a_mismatch_submits_no_pending_job_and_a_parallel_after_mismatch_starts_nothing_downstream(setup, monkeypatch, position):
    gate = step("gate", params={"value": "gate"})
    if position == "reused_after":
        assert execute(setup, compiled([gate]))["status"] == "completed"
    _, spec = check(setup, monkeypatch, "mismatch")
    if position == "before":
        gate["checks_before"] = [spec]
    else:
        spec["on"] = ["out"]
        gate["checks_after"] = [spec]
    result = execute(setup, compiled([step("pending", params={"value": "pending"}), gate]))
    assert result["status"] == "stopped"
    assert [row["id"] for row in result["steps"]] == ([] if position == "before" else ["gate"])
    assert result["progress"] == {"steps_done": 0, "steps_total": 2}
    assert not list((setup[1].root / "runs" / result["run_id"] / "staging").iterdir())
    _, spec = check(setup, monkeypatch, "mismatch")             # for_each jobs: both finish, nothing after them starts
    spec["on"] = ["out"]
    each = step(each=True)
    each["checks_after"] = [spec]
    stopped = execute(setup, compiled([each, step("downstream", "first")], ["input-a", "input-b"]))
    assert stopped["status"] == "stopped" and len(stopped["steps"]) == 2 and all(row["id"] == "first" for row in stopped["steps"])
