"""Mock library and store for executor tests: a toy operator that copies, waits, fails or faults on request."""


from concurrent.futures import Future
from contextlib import nullcontext
from copy import deepcopy
import importlib.util
import json
import os
from pathlib import Path
import sys
import time
from types import SimpleNamespace

import pytest
from hicagent.library.load import Operator
from hicagent.step import run_step


SOURCE = Path(__file__).parents[2] / "src/hicagent/executor.py"
module_spec = importlib.util.spec_from_file_location("executor_v2_under_test", SOURCE)
executor = importlib.util.module_from_spec(module_spec)
sys.modules[module_spec.name] = executor
module_spec.loader.exec_module(executor)


class HeldJobs:
    """Keep every submitted job active until the scheduler asks for a completion."""

    def __init__(self, monkeypatch, engine):
        self.running = {}
        self.starts = []
        monkeypatch.setattr(engine, "make_runner", lambda *args, **kwargs: nullcontext(self))
        monkeypatch.setattr(engine, "wait", self.finish_one)

    def submit(self, job):
        future = Future()
        self.starts.append((job, tuple(self.running.values())))
        self.running[future] = job
        return future

    def finish_one(self, futures, **kwargs):
        # Finish the oldest job first so a queued descendant can use the freed cores.
        future = next(iter(self.running))
        result = run_step(self.running.pop(future))
        future.set_result(result.timed(time.monotonic()))
        return {future}, set(futures) - {future}

    @property
    def peak(self):
        return max(1 + len(active) for _, active in self.starts)


class Store:
    """Implement only the newly agreed Store interface, using actual disk files."""
    def __init__(self, root):
        self.root = root
        self.reuses = {}
        self.identities = {}
        self.updates = []

    def get(self, oid):
        return self.identities[oid]

    def resolve(self, oid):
        from hicagent.schema import StepInput
        identity = self.get(oid)
        external = identity["content"].get("external")
        path = (Path(external["path"]) if external else
                self.root / "objects" / oid / identity["content"]["files"][0]["path"])
        return StepInput(oid, identity["type"], path,
                         external.get("internal") if external else None,
                         {k: v["value"] for k, v in identity["facts"].items()})

    def register(self, identity, staged_dir=None):
        oid = identity["object_id"]
        directory = self.root / "objects" / oid
        directory.mkdir(parents=True)
        if staged_dir:
            staged_dir.rename(directory / "data")
        # Identity is the last write: nothing is registered before data arrives.
        executor._write(directory / "identity.json", identity)
        self.identities[oid] = deepcopy(identity)
        return oid

    def reuse(self, key):
        return self.reuses.get(key)

    def record_reuse(self, key, ids, run_id):
        self.reuses[key] = {"objects": ids, "run_id": run_id}

    def write_receipt(self, receipt):
        self.updates.append(deepcopy(receipt))
        executor._write(self.root / "runs" / receipt["run_id"] / "receipt.json", receipt)

    def read_receipt(self, run_id):
        return json.loads((self.root / "runs" / run_id / "receipt.json").read_text())

    def new_run(self):
        run_id = f"run-{len(list((self.root / 'runs').glob('*'))) if (self.root / 'runs').exists() else 0}"
        directory = self.root / "runs" / run_id
        (directory / "staging").mkdir(parents=True)
        return run_id, directory


OPERATOR = '''\
import json
import os
import time
from pathlib import Path
from hicagent.schema import StepOutput

def run(ctx, inputs, params):
    if params.get("signal"):
        Path(params["signal"]).touch()
    if params.get("wait_for"):
        deadline = time.monotonic() + 10
        while not Path(params["wait_for"]).exists():
            if time.monotonic() > deadline:
                raise TimeoutError("ready descendant was not scheduled")
            time.sleep(.01)
    time.sleep(params.get("delay", 0))
    objects = [obj for group in inputs.values() for obj in group]
    if params.get("fail") or any(obj.facts.get("sample") == params.get("fail_sample", "") for obj in objects):
        raise ValueError("deliberate operator failure")
    if params.get("input_file"):
        class InputFileError(ValueError):
            input_file = True
        raise InputFileError("matrix.mtx is corrupt: a NUL byte at line 3")
    if params.get("missing_input"):
        raise FileNotFoundError(2, "No such file or directory", str(objects[0].path))
    if params.get("fault") or any(obj.facts.get("sample") == params.get("fault_sample", "") for obj in objects):
        # a fact the operator expects on its input and the input does not carry: the code's fault, not the caller's
        raise KeyError("reference")
    if any(obj.facts.get("sample") == params.get("unavailable_sample", "") for obj in objects):
        class DataUnavailable(Exception):
            data_unavailable = True
        raise DataUnavailable("too shallow to balance")
    text = "|".join(obj.path.read_text() for obj in objects) + str(params.get("value", ""))
    path = ctx.staging / "result.txt"
    path.write_text(text)
    (ctx.staging / "nested").mkdir()
    (ctx.staging / "nested" / "sidecar.txt").write_text(params.get("sidecar", "sidecar"))
    stats = {"n": len(objects), "pid": os.getpid(), "nproc": ctx.nproc}
    (ctx.staging / "summary.json").write_text(json.dumps(dict(stats, detailed=list(range(100)))))
    names = params.get("outputs", ["out"])
    return StepOutput(files={name: path for name in names}, facts={name: {} for name in names}, stats=stats)
'''


@pytest.fixture
def setup(tmp_path, monkeypatch):
    monkeypatch.setenv("HICAGENT_SCRATCH", str(tmp_path / "scratch"))
    monkeypatch.setenv("HICAGENT_MAX_PROCS", "2")
    # Keep two slots for tests that exercise overlapping jobs and early failure.
    monkeypatch.setenv("HICAGENT_MAX_JOBS", "2")
    path = tmp_path / "operator.py"
    path.write_text(OPERATOR)
    run = executor._load_run(path)
    library = SimpleNamespace(root=tmp_path, version="library-1", references={}, checks={},
                              types={"toy": {"prefix": "toy", "storage": "text"}},
                              operators={"copy": Operator(spec={}, run=run, version="source-1")})
    store = Store(tmp_path / "workspace")
    for oid, sample in [("input-a", "A"), ("input-b", "B")]:
        data = tmp_path / (oid + ".txt")
        data.write_text(sample)
        store.identities[oid] = {
            "object_id": oid, "type": "toy", "content": {
                "hash": executor._file_hash(data), "files": [], "external": {"path": str(data)}},
            "facts": {k: {"value": v, "source": "declared"} for k, v in {
                "sample": sample, "condition": "Control", "replicate": 1,
                "reference": {"assembly": "test", "chroms": [["chr1", 1000]], "lengths": "exact"},
                "binning": {"bin_size": 25, "digest": "input-digest"}}.items()},
            "unknown": {}, "label": {"origin": "dataset", "checks": None}, "provenance": {}}
    return library, store


def step(name="first", ref="initial", params=None, each=False):
    return {"id": name, "operator": "copy", "in": {"items": ref}, "params": params or {},
            "for_each": ref if each else None, "version": "source-1", "code": "code-1", "runtime": "runtime-1", "spec": {
                "inputs": {"items": {"type": "toy"}},
                "outputs": {"out": {"type": "toy", "identity": {"reference": "inherit", "binning": "inherit"}}},
                "reads_facts": {"items": ["sample", "condition", "replicate", "reference", "binning"]}}}


def compiled(steps, ids=None):
    return {"query": {"name": "test", "status": "reviewed", "version": "query-1"},
            "params": {}, "param_sources": {}, "inputs": {"initial": ids or ["input-a"]},
            "steps": steps, "outputs": {"result": {"from": steps[-1]["id"], "type": "toy"}},
            "checks": [], "errors": [], "needs": [],
            "how": {"samples": {}, "params": [], "steps": {"total": len(steps), "skipped_by_provided": 0}}}


def execute(setup, plan, **kwargs):
    library, store = setup
    run_id, _ = store.new_run()
    return executor.execute(library, store, plan, {"run_id": run_id}, **kwargs)


def check(setup, monkeypatch, result="pass", unchecked_unit=False):
    library, _ = setup
    library.checks["gate"] = object()
    calls = []

    def judge(library, name, objects, params, store):
        calls.append(objects)
        if result == "raise":
            raise RuntimeError("fact unavailable")
        for ids in objects.values():
            for oid in ids:
                store.get(oid)
        verdicts = [{"unit": "u", "result": result, "measured": 2, "required": "1"}]
        if unchecked_unit:
            verdicts.append({"unit": "unknown", "result": "unchecked"})
        return {"check": name, "result": result, "line": "measured 2; required 1", "hint": "change input",
                "accepted": False, "verdicts": verdicts}

    monkeypatch.setattr(executor, "_run_check", judge)
    return calls, {"check": "gate", "on": ["items"], "params": {}}


