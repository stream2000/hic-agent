"""The worker preserves result types and dispatch uses the execution-host budget."""

from types import SimpleNamespace

import pytest

from hicagent import executor, runners
from hicagent.container import ContainerRun
from hicagent.library.load import Operator
from hicagent.schema import StepContext
from hicagent.step import StepSpec
from hicagent.workspace.store import Store


def test_json_worker_preserves_numpy_integers_and_reports_unsupported_values(tmp_path):
    source = tmp_path / "operator.py"
    source.write_text("""
from decimal import Decimal

import numpy as np

from hicagent.schema import StepOutput

def run(ctx, inputs, params):
    values = {"integer": np.int64(17), "set": {3, 4}, "decimal": Decimal("0.25"), "nan": float('nan')}
    return StepOutput(files={}, facts={"out": {"value": values[params["kind"]]}})
""")
    ctx = StepContext(tmp_path, tmp_path, 1, {})

    def submit(runner, kind):
        spec = StepSpec.create(source, "run", None, None, ctx, {}, {"kind": kind}, {"mode": "host"})
        return runner.submit(spec).result()

    with runners.LocalRunner(max_workers=1, read=set(), write={tmp_path}, scratch=tmp_path) as runner:
        for kind, value_type in (("set", "set"), ("decimal", "Decimal")):
            output, error, *_ = submit(runner, kind)
            assert output is None
            assert "TypeError" in error and value_type in error
        output, error, *_ = submit(runner, "nan")
        assert output is None and "ValueError" in error and "JSON" in error
        output, error, *_ = submit(runner, "integer")
        value = output.facts["out"]["value"]
        assert error is None
        assert type(value) is int and value == 17


def test_remote_budget_refuses_job_before_dispatch(tmp_path, monkeypatch):
    config = tmp_path / "config.yaml"
    config.write_text("runner: runner_test:create\nrunner_options:\n  memory_limit_gb: 4\n")
    monkeypatch.setenv("HICAGENT_CONFIG", str(config))
    monkeypatch.setenv("HICAGENT_MEMORY_ADMISSION", "1")
    monkeypatch.delenv("HICAGENT_RUNNER", raising=False)
    monkeypatch.setattr(executor, "memory_limit", lambda: (32, "engine-host limit"))

    def unexpected_runner(*args, **kwargs):
        pytest.fail("the executor started a runner for a job that exceeds the remote budget")

    monkeypatch.setattr(executor, "make_runner", unexpected_runner)
    container = ContainerRun("test.sif", None, {}, {"peak_gb": 8})
    library = SimpleNamespace(operators={"demo": Operator({}, None, "v1", "demo", container)})
    step = {"id": "demo-step", "operator": "demo", "in": {}, "spec": {"outputs": {}}}
    compiled = {"query": {"name": "demo"}, "how": {}, "inputs": {}, "steps": [step]}
    store = Store(tmp_path / "workspace")
    run_id, _ = store.new_run()

    receipt = executor.execute(library, store, compiled, {"run_id": run_id})

    assert receipt["status"] == "failed" and receipt["steps"] == []
    assert receipt["memory_limit"] == {"gb": 4, "source": "runner_options.memory_limit_gb"}
    assert receipt["memory_admission"] == "on"
    assert receipt["memory_admission_source"] == "HICAGENT_MEMORY_ADMISSION"
    assert receipt["errors"][0]["peak_gb"] == 8
    assert receipt["errors"][0]["limit_gb"] == 4


def test_worker_rejects_workspace_ancestor_mount(tmp_path, monkeypatch):
    monkeypatch.setenv("HICAGENT_RUNNER", "image")
    monkeypatch.setenv("HICAGENT_SCRATCH", str(tmp_path / "scratch"))
    root = tmp_path / "workspace"
    store = Store(root)
    alias = tmp_path / "payload"
    alias.symlink_to(root, target_is_directory=True)
    monkeypatch.setattr(store, "resolve", lambda _: SimpleNamespace(path=alias, facts={}))

    def unexpected_runner(*args, **kwargs):
        pytest.fail("the executor passed a mount containing the database to the runner")

    monkeypatch.setattr(executor, "make_runner", unexpected_runner)
    library = SimpleNamespace(references={})
    compiled = {"query": {"name": "demo"}, "how": {}, "inputs": {"payload": ["input"]}, "steps": []}
    run_id, _ = store.new_run()

    receipt = executor.execute(library, store, compiled, {"run_id": run_id})

    assert receipt["status"] == "failed" and receipt["steps"] == []
    assert "workspace database" in receipt["errors"][0]["what"]
