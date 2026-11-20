from pathlib import Path

import pytest

from hicagent.confirmed_sources import ConfirmedSourceError, freeze_sources, script_versions, source_fingerprints
from hicagent.schema import StepContext
from hicagent.step import StepSpec, run_step


@pytest.fixture
def workspace(tmp_path):
    return tmp_path / "workspace"


def compiled(script):
    entry, closure = script_versions(script)
    return {"steps": [{"id": "measure", "script": str(script), "version": closure,
                       "script_source_version": entry, "script_closure_version": closure, "params": {}}]}


def approved(plan, flow=None):
    # Explain reads the expanded step dictionaries from the complete receipt.
    return {"sources": source_fingerprints({"expanded": plan["steps"], "steps": []}, flow=flow)}


def run(script, tmp_path):
    context = StepContext(tmp_path, tmp_path, 1, {})
    job = StepSpec.create(script, "run", None, None, context, {}, {}, {"mode": "host"})
    result = run_step(job)
    assert result.error is None, result.error
    return result.output["files"]["out"].read_text()


def test_confirmed_flow_executes_verified_bytes_and_copies_no_unrelated_files(tmp_path, workspace):
    project = tmp_path / "project"
    project.mkdir()
    flow = project / "flow.yml"
    flow.write_text("steps:\n  - id: measure\n    script: measure.py\n")
    script = project / "measure.py"
    script.write_text("""from pathlib import Path
from hicagent.asset_api import StepOutput
from . import relative
from package import helper

def run(ctx, inputs, params):
    path = Path(ctx.staging, "out")
    path.write_text(relative.VALUE + helper.VALUE)
    return StepOutput(files={"out": path})
""")
    relative = project / "relative.py"
    relative.write_text('VALUE = "approved "')
    package = project / "package"
    package.mkdir()
    (package / "__init__.py").write_text("from . import helper\n")
    helper = package / "helper.py"
    helper.write_text('import json\nVALUE = json.loads(\'"result"\')\n')
    (project / "unrelated.py").write_text("should not be read or copied")
    (project / "results.tsv").write_text("caller output")
    plan = compiled(script)

    frozen, frozen_flow = freeze_sources(plan, workspace, fingerprints=approved(plan, flow), flow=flow)
    frozen_script = Path(frozen["steps"][0]["script"])
    assert Path(plan["steps"][0]["script"]) == script
    assert frozen_flow.read_bytes() == flow.read_bytes()
    assert frozen_flow.parent / "measure.py" == frozen_script
    assert set(frozen_flow.parent.iterdir()) == {frozen_flow, frozen_script}

    flow.write_text("changed")
    script.write_text("raise AssertionError('mutable script ran')")
    relative.unlink()
    helper.write_text("raise AssertionError('mutable helper ran')")
    assert "script: measure.py" in frozen_flow.read_text()
    # A worker image may only see the executable bind, with no adjacent files.
    worker_entry = tmp_path / "worker_entry.py"
    worker_entry.write_bytes(frozen_script.read_bytes())
    assert run(worker_entry, tmp_path) == "approved result"


def test_query_local_helper_edits_require_explain_and_change_step_reuse_identity(tmp_path, workspace):
    source = tmp_path / "local" / "queries" / "saved"
    source.mkdir(parents=True)
    script = source / "measure.py"
    script.write_text("import helper\ndef run(ctx, inputs, params):\n    return helper.run(ctx, inputs, params)\n")
    helper = source / "helper.py"
    helper.write_text("""from hicagent.schema import StepOutput
def run(ctx, inputs, params):
    path = ctx.staging / "out"
    path.write_text("first")
    return StepOutput(files={"out": path})
""")
    plan = compiled(script)
    fingerprints = approved(plan)
    first, _ = freeze_sources(plan, workspace, fingerprints=fingerprints)
    assert run(Path(first["steps"][0]["script"]), tmp_path) == "first"

    helper.write_text(helper.read_text().replace("first", "new"))
    with pytest.raises(ConfirmedSourceError, match="imports differ"):
        freeze_sources(plan, workspace, fingerprints=fingerprints)
    assert len(list((workspace / ".confirmed-sources").iterdir())) == 1
    plan = compiled(script)
    second, _ = freeze_sources(plan, workspace, fingerprints=approved(plan))
    assert second["steps"][0]["version"] != first["steps"][0]["version"]
    assert run(Path(second["steps"][0]["script"]), tmp_path) == "new"


def test_rejects_script_edits_after_compile_and_unsupported_imports(tmp_path, monkeypatch):
    script = tmp_path / "measure.py"
    script.write_text("def run(ctx, inputs, params): pass\n")
    plan = compiled(script)
    fingerprints = approved(plan)
    workspace = tmp_path / "workspace"

    script.write_text("def run(ctx, inputs, params): return 2\n")
    with pytest.raises(ConfirmedSourceError, match="compiled plan"):
        freeze_sources(plan, workspace, fingerprints=fingerprints)

    outside = tmp_path / "outside"
    outside.mkdir()
    (outside / "outside_helper.py").write_text("VALUE = 3")
    monkeypatch.syspath_prepend(str(outside))
    for source in ("import outside_helper", "import importlib\nimportlib.import_module('outside_helper')"):
        script.write_text(source)
        with pytest.raises(ConfirmedSourceError):
            source_fingerprints(compiled(script))
    assert not workspace.exists()


def test_flow_yaml_change_is_rejected_even_without_script_steps(tmp_path):
    flow = tmp_path / "flow.yaml"
    flow.write_text("steps: []\n")
    plan = {"steps": [{"id": "measure", "operator": "registered"}]}
    fingerprints = approved(plan, flow)
    flow.write_text("steps: []\nname: changed\n")
    workspace = tmp_path / "workspace"
    with pytest.raises(ConfirmedSourceError, match="flow.yaml"):
        freeze_sources(plan, workspace, fingerprints=fingerprints, flow=flow)
    assert not workspace.exists()
