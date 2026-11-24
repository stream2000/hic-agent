"""A step finished in one workspace is copied, not recomputed, in a fresh workspace running the same plan
(step_store / HICAGENT_STEP_STORE), and only when content, code, parameters and input labels are the same."""
from types import SimpleNamespace

import pytest

from hicagent.delivery_summary import parameter_rows
from hicagent.library.load import Operator
from tests.helpers.executor import OPERATOR, Store, compiled, executor, step


@pytest.fixture
def lab(tmp_path, monkeypatch):
    monkeypatch.setenv("HICAGENT_SCRATCH", str(tmp_path / "scratch"))
    monkeypatch.setenv("HICAGENT_MAX_PROCS", "1")
    monkeypatch.setenv("HICAGENT_STEP_STORE", str(tmp_path / "shared"))
    source = tmp_path / "operator.py"
    source.write_text(OPERATOR)
    data = tmp_path / "input-a.txt"
    data.write_text("A")
    return SimpleNamespace(tmp=tmp_path, run=executor._load_run(source), data=data,
                           signal=tmp_path / "ran", shared=tmp_path / "shared")


def workspace(lab, name, version="source-1", sample="A"):
    """A fresh workspace over the same input bytes; its dataset calls the sample `sample`."""
    library = SimpleNamespace(root=lab.tmp, version="library-1", references={}, checks={},
                              types={"toy": {"prefix": "toy", "storage": "text"}},
                              operators={"copy": Operator(spec={}, run=lab.run, version=version)})
    store = Store(lab.tmp / name)
    store.identities["input-a"] = {
        "object_id": "input-a", "type": "toy",
        "content": {"hash": executor._file_hash(lab.data), "files": [], "external": {"path": str(lab.data)}},
        "facts": {k: {"value": v, "source": "declared"} for k, v in {
            "sample": sample, "condition": "Control", "replicate": 1,
            "reference": {"assembly": "test", "chroms": [["chr1", 1000]], "lengths": "exact"},
            "binning": {"bin_size": 25, "digest": "input-digest"}}.items()},
        "unknown": {}, "label": {"origin": "dataset", "checks": None}, "provenance": {}}
    return library, store


def plan(lab, version="source-1", second_value="x"):
    steps = [step("first", params={"signal": str(lab.signal)}),
             step("second", ref="first", params={"value": second_value, "signal": str(lab.signal) + "-second"})]
    for s in steps:
        s["version"] = s["code"] = version
    return compiled(steps)


def run(lab, name, **kwargs):
    library, store = workspace(lab, name, version=kwargs.get("version", "source-1"), sample=kwargs.get("sample", "A"))
    run_id, _ = store.new_run()
    receipt = executor.execute(library, store, plan(lab, kwargs.get("version", "source-1"), kwargs.get("value", "x")),
                               {"run_id": run_id})
    assert receipt["status"] == "completed", receipt["errors"]
    rows = {row["id"]: row for row in receipt["steps"]}
    return store, rows


def ran(lab):
    """Which steps executed their operator since the last call."""
    out = {name for name, path in (("first", lab.signal), ("second", lab.signal.with_name("ran-second")))
           if path.exists()}
    for path in (lab.signal, lab.signal.with_name("ran-second")):
        path.unlink(missing_ok=True)
    return out


def test_a_fresh_workspace_copies_every_finished_step_and_gets_the_same_objects(lab):
    first, rows1 = run(lab, "ws1")
    assert ran(lab) == {"first", "second"}
    assert len(list(lab.shared.rglob("entry.json"))) == 2
    second, rows2 = run(lab, "ws2")
    assert ran(lab) == set()                                         # no operator ran
    for name in ("first", "second"):
        assert rows2[name]["step_store"] and rows2[name]["reused_from"] is None
        assert rows2[name]["outputs"] == rows1[name]["outputs"]      # content-derived ids: the same objects
        a, b = first.resolve(rows1[name]["outputs"][0]), second.resolve(rows2[name]["outputs"][0])
        assert a.path.read_bytes() == b.path.read_bytes()
    assert second.get(rows2["second"]["outputs"][0])["facts"]["sample"]["value"] == "A"


def test_a_changed_parameter_reruns_only_its_step(lab):
    run(lab, "ws1")
    ran(lab)
    _, rows = run(lab, "ws2", value="y")
    assert ran(lab) == {"second"}
    assert rows["first"].get("step_store") and not rows["second"].get("step_store")


def test_a_changed_operator_version_misses(lab):
    run(lab, "ws1")
    ran(lab)
    _, rows = run(lab, "ws2", version="source-2")
    assert ran(lab) == {"first", "second"}
    assert not any(row.get("step_store") for row in rows.values())


def test_a_corrupted_entry_is_a_miss_and_the_step_runs(lab):
    run(lab, "ws1")
    ran(lab)
    for path in lab.shared.rglob("result.txt"):
        path.write_text("tampered")
    _, rows = run(lab, "ws2")
    assert ran(lab) == {"first", "second"}
    assert not any(row.get("step_store") for row in rows.values())


def test_the_same_bytes_under_another_sample_label_are_not_taken(lab):
    run(lab, "ws1")
    ran(lab)
    store, rows = run(lab, "ws2", sample="Z")
    assert ran(lab) == {"first", "second"}
    assert store.get(rows["second"]["outputs"][0])["facts"]["sample"]["value"] == "Z"


def test_without_a_store_nothing_is_kept_outside_the_workspace(lab, monkeypatch):
    monkeypatch.delenv("HICAGENT_STEP_STORE")
    run(lab, "ws1")
    _, rows = run(lab, "ws2")
    assert ran(lab) == {"first", "second"}
    assert not lab.shared.exists() and not any("step_store" in row for row in rows.values())


def test_one_setting_keeps_conversions_too(monkeypatch, tmp_path):
    from hicagent import conversion
    from hicagent_config import Config
    monkeypatch.setenv("HICAGENT_STEP_STORE", str(tmp_path / "shared"))
    monkeypatch.delenv("HICAGENT_CONVERSION_STORE", raising=False)
    assert conversion.store_root(Config()) == tmp_path / "shared" / "conversions"
    monkeypatch.setenv("HICAGENT_CONVERSION_STORE", str(tmp_path / "own"))
    assert conversion.store_root(Config()) == tmp_path / "own"


@pytest.mark.parametrize(('read_size', 'size_bp', 'window_bp'), [
    (100, '100', '300'),
    ({'B': 200, 'A': 100}, '{"A":100,"B":200}', '{"A":300,"B":600}'),
])
def test_delivered_bin_parameters_follow_the_layer_read_even_on_reuse(lab, read_size, size_bp, window_bp):
    source = lab.tmp / 'read-layer.py'
    source.write_text(OPERATOR.replace('    names = params',
                                       f'    stats["read_bin_size"] = {read_size!r}\n    names = params'))
    lab.run = executor._load_run(source)

    def execute_once(library, store):
        analysis = step('analysis', params={'bin_size': 50, 'window': 3, 'signal': str(lab.signal)})
        analysis['spec']['params'] = {'window': {'unit': 'bins'}}
        run_id, _ = store.new_run()
        receipt = executor.execute(library, store, compiled([analysis]), {'run_id': run_id})
        assert receipt['status'] == 'completed', receipt['errors']
        job, = receipt['steps']
        rows = parameter_rows(receipt, [job], store)
        assert ('analysis', 'bin_size_bp', size_bp, 'computed') in rows
        assert ('analysis', 'window_bp', window_bp, 'computed') in rows
        return job

    library, store = workspace(lab, 'original')
    assert store.get('input-a')['facts']['binning']['value']['bin_size'] == 25
    execute_once(library, store)
    assert ran(lab) == {'first'}
    assert execute_once(library, store)['reused_from']
    assert ran(lab) == set()
    other_library, other_store = workspace(lab, 'fresh')
    assert execute_once(other_library, other_store)['step_store']
    assert ran(lab) == set()
