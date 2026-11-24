"""Select a runner and manage a bounded pool scoped to a single DAG run.

Config keys: `runner` is "image" (default: steps run in the registered worker image), "host" (steps run in this
Python environment, a supported option for machines without the image) or "module:factory". `runner_options` is
passed to the plugin factory. Its optional `memory_limit_gb` (GiB) gives the budget on the plugin's execution host
when memory admission is enabled. `execution_environment` supplies the default registration before the asset set declares one.
The image installed at a local path is described by the JSON sidecar scripts/runtime/build-assets-image.sh writes
beside it, or by `execution_images[name]`; either replaces the registered digest, size and interpreter
(hicagent.library.load.installed_image).
"""
from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from dataclasses import asdict
from functools import lru_cache
from importlib import import_module
import hashlib
import json
import math
import os
from pathlib import Path
import re
import subprocess
import sys
from threading import Lock
import time

from hicagent.container import APPTAINER, THREAD_LIMITS, ContainerRun, check_bindable, image_unavailable
from hicagent.library.load import installed_image
from hicagent import script_entry
from hicagent.step import StepResult, now, receive, send


def configured_memory_limit(options):
    """Read the optional execution-host budget shared by the scheduler and plugin."""
    if "memory_limit_gb" not in options:
        return None
    limit = options["memory_limit_gb"]
    if type(limit) not in (int, float) or not 0 < limit < math.inf:
        raise ValueError("runner_options.memory_limit_gb must be a positive finite number")
    return limit


DEFAULT_ENVIRONMENT = "hicagent-assets"
WORKER_PYTHON = "/opt/hicagent-assets/bin/python"
WORKER_CODE = "/opt/hicagent-runtime"


DIGESTS = "image-digests.json"   # under the host's scratch root


@lru_cache(maxsize=32)
def _file_digest(path, device, inode, size, mtime_ns, ctime_ns, digests=None):
    """sha256 of a local image, kept per process and, in the JSON file `digests`, across processes on this host: a
    20 GB tool image costs 1-2 min to hash. The key is the file's stat; a change of any field (a rewritten or replaced
    file changes its ctime) hashes the file again."""
    key = json.dumps([path, device, inode, size, mtime_ns, ctime_ns])
    known = {}
    if digests is not None:
        try:
            known = json.loads(Path(digests).read_text())
        except (OSError, ValueError):
            known = {}
        if isinstance(known, dict) and isinstance(known.get(key), str):
            return known[key]
    with Path(path).open("rb") as stream:
        digest = hashlib.file_digest(stream, "sha256").hexdigest()
    if digests is not None:
        known = known if isinstance(known, dict) else {}
        known[key] = digest
        Path(digests).parent.mkdir(parents=True, exist_ok=True)
        temporary = Path(f"{digests}.{os.getpid()}.tmp")
        temporary.write_text(json.dumps(known))
        os.replace(temporary, digests)   # a lost concurrent entry is only hashed again
    return digest


def _check_image(path, record, digests=None):
    if "://" in path:
        match = re.search(r"@sha256:([a-f0-9]{64})$", path)
        if not match:
            raise ValueError(f"Python worker image must use a pinned OCI digest: {path}")
        return match[1], None, "oci"
    file = Path(path)
    stat = file.stat()
    expected = str(record.get("sha256", "")).removeprefix("sha256:")
    if not re.fullmatch(r"[a-f0-9]{64}", expected):
        raise ValueError(f"Python worker image has no registered SHA-256: {file}")
    if record.get("size") is not None and stat.st_size != record["size"]:
        raise ValueError(f"Python worker image has size {stat.st_size}, expected {record['size']}: {file}")
    digest = _file_digest(path, stat.st_dev, stat.st_ino, stat.st_size, stat.st_mtime_ns, stat.st_ctime_ns,
                          None if digests is None else str(digests))
    if digest != expected:
        raise ValueError(f"Python worker image SHA-256 is {digest}, expected {expected}: {file}")
    return digest, stat.st_size, "sif"


def worker_image(config, library, environment):
    """(name, path, record) of the image a Python step of `environment` runs in. The record is the registered one with
    the installed image's fields (hicagent.library.load.Library); an environment the asset set does not register is
    `<images>/<name>.sif` with its sidecar. A local image that is not installed is refused here, at plan time."""
    name = (environment or getattr(library, "manifest", {}).get("execution_environment")
            or config.get("execution_environment", DEFAULT_ENVIRONMENT))
    if name in library.images:
        path, record = library.images[name]["path"], library.image_records[name]
    else:
        path = config.image_path(name, {"path": f"{name}.sif"})
        record = installed_image(config, name, path) or {}
    explicit = name in config.values.get("container_images", {})
    digest = record.get("sha256") or (path.rsplit("@", 1)[-1] if "@sha256:" in path else None)
    if missing := image_unavailable(name, path, digest, explicit):
        raise ValueError(f"no image for environment {name}: {missing}; or build it with "
                         f"scripts/runtime/build-assets-image.sh {path} (Apptainer + conda-pack), or set runner: host "
                         "(HICAGENT_RUNNER=host) to run steps in this Python environment")
    return name, path, record


def cuda_device(config, enabled):
    """Return the single CUDA device assigned by the launcher for a declared image script."""
    if enabled and config.get("runner", "image") == "image" and not config.get("cuda_fallback"):
        device = config.get("cuda_device")
        if device is not None:
            device = str(device)
            if not re.fullmatch(r"(?:[0-9]+|GPU-[0-9a-fA-F]{8}(?:-[0-9a-fA-F]{4}){3}-[0-9a-fA-F]{12})", device):
                raise ValueError("cuda_device (HICAGENT_CUDA_DEVICE) must be one GPU index or a full NVIDIA GPU UUID")
            return device


def environment(config, library, step):
    if config.get("runner", "image") == "host":
        return {"mode": "host"}
    spec = step["spec"]
    prefers_cuda = spec.get("execution", {}).get("cuda")
    device = cuda_device(config, prefers_cuda)
    name, path, record = worker_image(config, library, spec.get("environment"))
    digest, size, transport = _check_image(path, record, Path(config.scratch) / DIGESTS)
    actual = {"mode": "image", "image": name, "path": path, "sha256": digest,
              "size": size, "transport": transport, "executable": record.get("python", WORKER_PYTHON)}
    if device is not None:
        actual.update(cuda_identity(config), cuda_device=device)
        if libs := config.get("cuda_userspace_libs"):
            actual["cuda_userspace_libs"] = str(Path(libs).expanduser() / "lib")
            actual["cuda_device_index"] = int(config.get("cuda_device_index"))
    elif prefers_cuda and (reason := config.get("cuda_fallback")):
        actual["cuda_fallback"] = reason
    return actual


def cuda_identity(config):
    identity = {"accelerator": "cuda"}
    if arch := config.get("cuda_arch"):
        identity["cuda_arch"] = str(arch)
    return identity


def verify_compiled_environment(step, actual):
    """Do not publish a result under a key compiled for a different worker."""
    expected = step.get("execution")
    if expected is None:  # compatibility for manually assembled executor plans
        return
    matches = all(expected.get(key) == actual.get(key) for key in ("mode", "accelerator", "cuda_arch"))
    if matches and actual["mode"] == "image":
        image = expected.get("environment") or {}
        if actual["transport"] == "oci":
            matches = image.get("oci") == "sha256:" + actual["sha256"]
        else:
            matches = (str(image.get("sha256", "")).removeprefix("sha256:") == actual["sha256"]
                       and ("size" not in image or image["size"] == actual["size"]))
        matches = matches and (expected.get("python") or WORKER_PYTHON) == actual["executable"]
    if not matches:
        raise ValueError("Execution environment changed after compilation; explain again before running.")


def reference_paths(references):
    for reference in references.values():
        for key in ("fasta", "fai", "arms", "chromsizes"):
            path = reference.get(key)
            if isinstance(path, (Path, str)):
                yield Path(path)
        for kind in ("gc", "at", "cpg_oe"):
            yield from (Path(path) for path in reference.get(kind, {}).values())
        yield from recorded_paths(reference.get("registered_files", []))


def recorded_paths(value):
    """Registered payload records may accompany a primary input or a parameter."""
    if isinstance(value, dict):
        if isinstance(path := value.get("path"), (str, Path)):
            yield Path(path)
        for item in value.values():
            yield from recorded_paths(item)
    elif isinstance(value, (tuple, list)):
        for item in value:
            yield from recorded_paths(item)


def initial_paths(store, library, object_ids):
    """What a run's first steps read: the input objects, the files their facts record and their assemblies' references."""
    objects = [store.resolve(oid) for oid in object_ids]
    paths = {obj.path for obj in objects} | {path for obj in objects for path in recorded_paths(obj.facts)}
    assemblies = {obj.facts.get("reference", {}).get("assembly") for obj in objects}
    paths.update(reference_paths({name: library.references[name] for name in assemblies if name in library.references}))
    return paths


def check_runner_paths(config, *paths, inputs=None):
    """Once per run, before any step: the image runner binds scratch, these folders and files, and the inputs
    (store, library, object ids) into the worker. A path Apptainer cannot bind is refused here."""
    if config.get("runner", "image") == "image":
        check_bindable(config.scratch, *paths, *(initial_paths(*inputs) if inputs else ()))


def _covers(mounts, required):
    return all(any(path.is_relative_to(root) for root in mounts) for path in required)


def job_paths(job):
    for items in job.inputs.values():
        for obj in items:
            yield obj["path"].absolute()
            yield from recorded_paths(obj["facts"])
    yield from recorded_paths(job.params)
    yield job.source
    # A registered script entry can read its declared bundle sources beside the entrypoint.
    if (job.package or (job.interpreter and job.asset_root)) and (
            not job.asset_root or not job.source.is_relative_to(job.asset_root)):
        yield job.source.parent
    yield from (p.absolute() for p in reference_paths(job.context["references"]) if p.exists())


def _argv(environment, read, write):
    if environment["mode"] == "host":
        return [sys.executable, "-B", "-u", "-m", "hicagent.step"]
    code = Path(__file__).resolve().parents[1]
    args = [APPTAINER, "exec", "--containall", "--no-home", "--no-mount", "hostfs,bind-paths,cwd"]
    args += ["-B", f"{code}:{WORKER_CODE}:ro"]
    for mode, paths in (("ro", sorted(read)), ("rw", sorted(write))):
        for path in paths:
            args += ["-B", f"{path}:{path}:{mode}"]
    variables = [f"PYTHONPATH={WORKER_CODE}", "NUMBA_CACHE_DIR=/tmp/numba", "MPLCONFIGDIR=/tmp/matplotlib"]
    variables.extend(f"{name}=1" for name in THREAD_LIMITS)
    return [*args, "--pwd", "/tmp", "--env", ",".join(variables), environment["path"],
            environment["executable"], "-B", "-s", "-P", "-u", "-m", "hicagent.step"]


def run_measured(argv, **kwargs):
    """subprocess.run for a command whose memory is measured: the CompletedProcess also carries `peak_rss_kb`, the
    largest resident size of the command and the descendants it waited for (wait4's ru_maxrss)."""
    process = subprocess.Popen(argv, **kwargs)
    try:
        _, status, usage = os.wait4(process.pid, 0)
    except BaseException:
        process.kill()
        process.wait()
        raise
    process.returncode = os.waitstatus_to_exitcode(status)
    done = subprocess.CompletedProcess(argv, process.returncode)
    done.peak_rss_kb = usage.ru_maxrss
    return done


def _launch_env():
    # Apptainer accepts environment-specified bind paths in addition to its CLI
    # flags. Restrict worker visibility to the paths requested by the runner.
    bind_vars = {"BIND", "BINDPATH", "MOUNT"}
    return {name: value for name, value in os.environ.items()
            if not name.startswith(("APPTAINERENV_", "SINGULARITYENV_"))
            and not any(name == f"{prefix}_{key}" for prefix in ("APPTAINER", "SINGULARITY") for key in bind_vars)}


def _transport_error(exc, environment, started, log_tail=""):
    end = time.monotonic()
    error = f"Step worker failed: {exc}"
    if log_tail:
        error += " | log tail:\n" + log_tail
    return StepResult(None, error, end - started, {"environment": environment, "finished_at": now()}).timed(end)


class _Worker:
    def __init__(self, environment, read, write, log, popen, launch):
        self.environment, self.read, self.log_path = environment, read, log
        self.launch = launch
        self.write_lock = Lock()
        self.started = time.monotonic()
        self.ready = False
        self.log = log.open("wb")
        try:
            self.process = popen(_argv(environment, read, write), stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                 stderr=self.log, text=True, encoding="utf-8",
                                 env=None if environment["mode"] == "host" else _launch_env())
        except BaseException:
            self.log.close()
            raise

    def close(self):
        try:
            self.process.stdin.close()
        except BrokenPipeError:
            pass
        try:
            self.process.wait(timeout=5)
        except subprocess.TimeoutExpired:
            self.process.kill()
            self.process.wait()
        finally:
            self.process.stdout.close()
            self.log.close()

    def tail(self):
        with self.log_path.open("rb") as stream:
            stream.seek(-min(8192, self.log_path.stat().st_size), os.SEEK_END)
            return "\n".join(stream.read().decode(errors="replace").splitlines()[-20:])

    def run(self, job):
        startup = None
        if not self.ready:
            if receive(self.process.stdout)["kind"] != "ready":
                raise ValueError("expected worker readiness")
            startup = time.monotonic() - self.started
            self.ready = True
        send(self.process.stdin, "step", job=asdict(job))
        with ThreadPoolExecutor(max_workers=job.context["nproc"]) as commands:
            while True:
                frame = receive(self.process.stdout)
                kind = frame.pop("kind")
                if kind == "result":
                    frame["trace"]["worker_id"] = self.log_path.stem
                    if startup is not None:
                        frame["trace"]["worker_start_seconds"] = startup
                    return StepResult(**frame).timed(time.monotonic())
                if kind != "command":
                    raise ValueError(f"unexpected worker response {kind!r}")
                commands.submit(self.command, job.context["container"], frame)

    def launch_command(self, argv, **kwargs):
        return self.launch(argv, env=_launch_env(), **kwargs)

    def command(self, registration, request):
        request_id = request.pop("id")
        try:
            if registration is None:
                raise ValueError("operator has no reference command image")
            name = request.get("log_name") or request["name"]
            if Path(name).name != name or name in ("", ".", ".."):
                raise ValueError(f"Invalid reference command log name {name!r}")
            peaks = []

            def launch(argv, **kwargs):
                done = self.launch_command(argv, **kwargs)
                peaks.append(getattr(done, "peak_rss_kb", None))
                return done

            log, argv = ContainerRun(**registration).run(**request, launch=launch)
            reply = {"log": str(log), "argv": argv, "peak_rss_kb": next((p for p in peaks if p is not None), None)}
        except Exception as exc:
            reply = {"error": str(exc), "log_tail": getattr(exc, "log_tail", None)}
        with self.write_lock:
            send(self.process.stdin, "command_result", id=request_id, **reply)


class LocalRunner:
    """Pool of worker processes. Idle slots are reused by environment and compatible mounts.

    Plugins may supply a subprocess-compatible transport for both worker
    sessions and their separately registered reference commands.
    """

    def __init__(self, *, max_workers, read, write, scratch, popen=subprocess.Popen, launch=run_measured):
        self.max_workers = max_workers
        # Bind the named path even when its source is a symlink: Apptainer uses the resolved source, and asset code
        # keeps using its original path.
        self.read, self.write = {p.absolute() for p in read}, {p.absolute() for p in write}
        self.scratch = scratch
        self.popen, self.launch = popen, launch
        self.pool = ThreadPoolExecutor(max_workers=max_workers)
        self.lock = Lock()
        self.idle = []
        self.sequence = 0

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.pool.shutdown()
        for worker in self.idle:
            worker.close()

    def submit(self, job):
        return self.pool.submit(self._run, job)

    def idle_rss_gb(self):
        """What the idle workers keep resident (each worker's process tree: apptainer, its image mount, the Python
        worker), in GB: it counts against the run's memory limit while they wait for a job."""
        from hicagent.memory import tree_rss_kb
        with self.lock:
            pids = [worker.process.pid for worker in self.idle if worker.process.poll() is None]
        return sum(tree_rss_kb(pid) for pid in pids) / 2 ** 20

    def release_idle(self):
        """Close the idle workers, so a job that needs their memory can start (a new worker starts for it)."""
        with self.lock:
            idle, self.idle = self.idle, []
        for worker in idle:
            worker.close()

    def _acquire(self, job):
        required = {p.absolute() for p in job_paths(job)} if job.environment["mode"] == "image" else set()
        with self.lock:
            for index in range(len(self.idle) - 1, -1, -1):
                worker = self.idle[index]
                if (worker.process.poll() is None and worker.environment == job.environment
                        and _covers(worker.read | self.write, required)):
                    return self.idle.pop(index)
            # At most max_workers tasks (including this one) can hold slots.
            # Replace an incompatible idle process before opening a new slot.
            if self.idle:
                self.idle.pop(0).close()
            self.sequence += 1
            log = self.scratch / f"worker-{self.sequence}.log"
        extra = {path for path in required if not _covers(self.read | self.write, [path]) and path.exists()}
        return _Worker(job.environment, self.read | extra, self.write, log, self.popen, self.launch)

    def _run(self, job):
        started = time.monotonic()
        if job.interpreter is not None:   # a script entry: one process in the operator's own image, no worker
            required = {p.absolute() for p in job_paths(job) if p.exists()} if job.environment["mode"] == "image" else set()
            return script_entry.run(job, self.read | required, self.write, self.launch,
                                    env=None if job.environment["mode"] == "host" else _launch_env()).timed(time.monotonic())
        worker = None
        try:
            worker = self._acquire(job)
            result = worker.run(job)
        except Exception as exc:
            tail = ""
            if worker:
                worker.close()
                tail = worker.tail()
            if worker and worker.process.returncode:
                exc = RuntimeError(f"{exc} (exit code {worker.process.returncode})")
            return _transport_error(exc, job.environment, started, tail)
        with self.lock:
            self.idle.append(worker)
        return result


def make_runner(config, *, max_workers, read, write, scratch):
    selection = config.get("runner", "image")
    if selection in {"image", "host"}:
        factory = LocalRunner
    else:
        module, separator, factory_name = selection.partition(":")
        if not separator or not module or not factory_name:
            raise ValueError("runner must be 'image', 'host', or 'module:factory'")
        factory = getattr(import_module(module), factory_name)
    return factory(max_workers=max_workers, read=read, write=write, scratch=scratch,
                   **config.get("runner_options", {}))
