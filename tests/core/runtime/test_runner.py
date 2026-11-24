"""The runner exchanges jobs, results and reference commands across a process boundary."""
from hashlib import sha256
import os
import subprocess
import sys
from types import SimpleNamespace

import pytest

from hicagent import container, runners, script_entry
from hicagent.execution_identity import step_execution_identity
from hicagent.executor import declared_cores
from hicagent.library.load import check_execution
from hicagent.schema import StepContext, StepInput
from hicagent.step import StepSpec
from hicagent_config import Config


def test_environment_inherits_a_registered_image_and_never_falls_back(tmp_path, monkeypatch):
    first, second = (tmp_path / name for name in ("default.sif", "special.sif"))
    first.write_bytes(b"default")
    second.write_bytes(b"special")
    def image(path):
        return {"path": str(path), "sha256": sha256(path.read_bytes()).hexdigest(), "size": path.stat().st_size}

    library = SimpleNamespace(manifest={"execution_environment": "default"},
                              images={"default": image(first), "special": image(second)})
    library.image_records = library.images
    (tmp_path / "config.yaml").write_text("{}")
    monkeypatch.setenv("HICAGENT_CONFIG", str(tmp_path / "config.yaml"))
    monkeypatch.delenv("HICAGENT_RUNNER", raising=False)
    config = Config()

    inherited = runners.environment(config, library, {"spec": {}})
    explicit = runners.environment(config, library, {"spec": {"environment": "special"}})
    assert inherited["sha256"] == library.images["default"]["sha256"]
    assert explicit["sha256"] == library.images["special"]["sha256"]

    before = second.stat()
    second.write_bytes(b"spEcial")
    # Some filesystems give immediate same-size writes identical timestamps.
    # Make this replacement observable to the stat-keyed image digest cache.
    os.utime(second, ns=(before.st_atime_ns, before.st_mtime_ns + 1_000_000_000))
    with pytest.raises(ValueError, match="SHA-256"):
        runners.environment(config, library, {"spec": {"environment": "special"}})
    monkeypatch.setenv("HICAGENT_RUNNER", "host")
    assert runners.environment(config, library, {"spec": {"environment": "special"}})["mode"] == "host"


def test_cuda_assignment_reaches_only_declared_script_jobs_and_changes_their_identity(tmp_path, monkeypatch):
    image = tmp_path / "custardpy.sif"
    image.write_bytes(b"fake SIF")
    record = {"path": str(image), "sha256": sha256(image.read_bytes()).hexdigest(), "size": image.stat().st_size}
    library = SimpleNamespace(images={"custardpy": record}, image_records={"custardpy": record})
    spec = {"environment": "custardpy", "interpreter": ["python3"], "execution": {"cuda": True}}
    config = Config()
    monkeypatch.setenv("HICAGENT_SCRATCH", str(tmp_path))
    monkeypatch.setenv("HICAGENT_RUNNER", "image")

    cpu = step_execution_identity(config, library, "custardpy", cuda=True)
    monkeypatch.setenv("HICAGENT_CUDA_DEVICE", "1")
    gpu = step_execution_identity(config, library, "custardpy", cuda=True)
    assert gpu == {**cpu, "accelerator": "cuda"}
    assert step_execution_identity(config, library, "custardpy") == cpu

    source = tmp_path / "operator.py"
    source.touch()
    context = StepContext(tmp_path, tmp_path, 1, {})
    for expected, declaration in ((gpu, spec), (cpu, {"environment": "custardpy"})):
        step = {"execution": expected, "spec": declaration, "params": {}}
        environment = runners.environment(config, library, step)
        runners.verify_compiled_environment(step, environment)
        job = StepSpec.create(source, "", None, None, context, {}, {}, environment, ["python3"])
        command = script_entry.argv(job)
        if expected is gpu:
            assert declared_cores(step) == 4
            assert "--nv" in command
            assert "CUDA_VISIBLE_DEVICES=1" in command[command.index("--env") + 1].split(",")
            assert script_entry.job_document(job)["accelerator"] == "cuda"
            assert environment["cuda_device"] == "1"
        else:
            assert declared_cores(step) is None
            assert "--nv" not in command
            assert "accelerator" not in script_entry.job_document(job)
    monkeypatch.delenv("HICAGENT_CUDA_DEVICE")
    with pytest.raises(ValueError, match="explain again"):
        step = {"execution": gpu, "spec": spec}
        runners.verify_compiled_environment(step, runners.environment(config, library, step))
    monkeypatch.setenv("HICAGENT_CUDA_DEVICE", "1")
    monkeypatch.setenv("HICAGENT_CUDA_ARCH", "8.9")
    assert step_execution_identity(config, library, "custardpy", cuda=True) == {**gpu, "cuda_arch": "8.9"}
    monkeypatch.setenv("HICAGENT_CUDA_USERSPACE_LIBS", str(tmp_path))
    monkeypatch.setenv("HICAGENT_CUDA_DEVICE_INDEX", "1")
    environment = runners.environment(config, library, {"spec": spec})
    job = StepSpec.create(source, "", None, None, context, {}, {}, environment, ["python3"])
    command = script_entry.argv(job)
    assert "--nv" not in command
    assert {"/dev/nvidia0", "/dev/nvidia1", "/dev/nvidiactl", "/dev/nvidia-uvm", "/dev/nvidia-uvm-tools",
            f"{tmp_path}/lib:{tmp_path}/lib:ro"} <= set(command)
    assert f"LD_LIBRARY_PATH={tmp_path}/lib" in command[command.index("--env") + 1].split(",")
    monkeypatch.setenv("HICAGENT_CUDA_FALLBACK", "no free device")
    step = {"execution": cpu, "spec": spec}
    environment = runners.environment(config, library, step)
    assert environment["cuda_fallback"] == "no free device"
    runners.verify_compiled_environment(step, environment)


@pytest.mark.parametrize("spec", [
    {"execution": {"cuda": "optional"}, "interpreter": ["python3"]},
    {"execution": {"cuda": True}},
])
def test_cuda_resource_validation_rejects_unhandled_declarations(spec):
    with pytest.raises(ValueError, match=r"\.execution\.cuda"):
        check_execution("example", spec)


def test_worker_reuses_process_and_preserves_payload_and_failures(tmp_path):
    asset_root = tmp_path / "asset-set"
    asset_root.mkdir()
    local_operator = tmp_path / "registered"
    local_operator.mkdir()
    (local_operator / "helper.py").write_text('VALUE = "helper"\n')
    source = local_operator / "operator.py"
    source.write_text('''
from concurrent.futures import ThreadPoolExecutor
from hicagent.schema import StepOutput
from .helper import VALUE

def run(ctx, inputs, params):
    if params.get("fault"):
        raise KeyError("reference")
    if params.get("command_failure"):
        ctx.container.run("failed", {})
    print("operator logs do not affect the response")
    with ThreadPoolExecutor(2) as pool:
        list(pool.map(lambda name: ctx.container.run(name, {}), ("one", "two")))
    obj = inputs["map"][0]
    gc = ctx.references["toy"]["gc"][100]
    path = ctx.staging / "out"
    path.write_text(obj.uri + " " + gc.read_text() + " " + obj.path.read_text() + " " + VALUE)
    return StepOutput(files={"out": path}, stats={"nproc": ctx.nproc})
''')
    matrix, gc = tmp_path / "s.mcool", tmp_path / "gc.txt"
    matrix.write_text("synthetic")
    gc.write_text("reference")
    image = tmp_path / "reference.sif"
    image.touch()
    reference = container.ContainerRun(str(image), 0, {"one": ["one"], "two": ["two"], "failed": ["failed"]})
    obj = StepInput("map-1", "matrix", matrix, "/resolutions/100", {"sample": "toy"})
    environment = {"mode": "image", "path": "stand-in.sif", "executable": sys.executable}

    def popen(_argv, **kwargs):
        # Exercise the actual JSON worker without requiring a container runtime in core tests.
        return subprocess.Popen([sys.executable, "-u", "-m", "hicagent.step"], **kwargs)

    calls = []

    def launch(argv, stdout, **kwargs):
        command = argv[-1]
        calls.append(command)
        stdout.write("reference diagnostic")
        return subprocess.CompletedProcess(argv, 1 if command == "failed" else 0)

    def job(index, **params):
        staging = tmp_path / str(index)
        staging.mkdir()
        ctx = StepContext(staging, staging, 2, {"toy": {"gc": {100: gc}}}, "run",
                          reference.bind(staging, staging))
        return StepSpec.create(source, "run", "_hicset_local", asset_root, ctx, {"map": [obj]}, params, environment)

    with runners.LocalRunner(max_workers=1, read={source, matrix, gc}, write={tmp_path},
                             scratch=tmp_path, popen=popen, launch=launch) as runner:
        output, error, _, _, first = runner.submit(job(1)).result()
        assert error is None
        assert output.files["out"].read_text() == f"{matrix}::/resolutions/100 reference synthetic helper"
        assert output.stats == {"nproc": 2}

        _, error, _, _, second = runner.submit(job(2, fault=True)).result()
        assert second["worker_id"] == first["worker_id"]
        assert second["fault"] == "KeyError"
        assert str(source) in error

        output, error, _, _, _ = runner.submit(job(3, command_failure=True)).result()
        assert output is None
        assert "reference diagnostic" in error

    assert sorted(calls) == ["failed", "one", "two"]


def test_worker_launch_failure_is_a_step_failure_with_diagnostics(tmp_path):
    source = tmp_path / "operator.py"
    source.write_text("raise AssertionError('host fallback')\n")
    context = StepContext(tmp_path, tmp_path, 1, {})
    image = {"mode": "image", "path": "broken.sif", "executable": sys.executable}
    job = StepSpec.create(source, "run", None, None, context, {}, {}, image)

    def popen(_argv, **kwargs):
        return subprocess.Popen([sys.executable, "-c", "import sys; sys.exit('image launch failed')"], **kwargs)

    with runners.LocalRunner(max_workers=1, read={source}, write={tmp_path},
                             scratch=tmp_path, popen=popen) as runner:
        output, error, _, _, trace = runner.submit(job).result()
    assert output is None
    assert "image launch failed" in error
    assert "host fallback" not in error
    assert trace["environment"] == image


def test_a_verified_image_digest_is_reused_across_processes_until_any_stat_field_changes(tmp_path, monkeypatch):
    image, digests = tmp_path / "tool.sif", tmp_path / "scratch" / runners.DIGESTS
    image.write_bytes(b"image-one")
    record = {"sha256": sha256(b"image-one").hexdigest(), "size": image.stat().st_size}
    hashed = []
    real = runners.hashlib.file_digest
    monkeypatch.setattr(runners.hashlib, "file_digest", lambda *a: hashed.append(1) or real(*a))

    def check():
        runners._file_digest.cache_clear()          # a new engine process
        return runners._check_image(str(image), record, digests)

    assert check()[0] == record["sha256"] and check()[0] == record["sha256"]
    assert len(hashed) == 1                           # the second process read the recorded digest
    before = image.stat()
    image.write_bytes(b"image-two")                   # same size, same mtime: the ctime still moves
    os.utime(image, ns=(before.st_atime_ns, before.st_mtime_ns))
    while image.stat().st_ctime_ns == before.st_ctime_ns:   # file times move by clock tick: wait for the next one
        os.utime(image, ns=(before.st_atime_ns, before.st_mtime_ns))
    with pytest.raises(ValueError, match="SHA-256"):
        check()
    assert len(hashed) == 2
