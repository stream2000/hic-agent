"""Version 1 of the per-job JSON protocol. Workers read payload files directly."""
from __future__ import annotations

from concurrent.futures import CancelledError, Future
from dataclasses import asdict, dataclass
from datetime import datetime, timezone
import hashlib
import importlib.util
import json
import os
from itertools import count
from pathlib import Path
from queue import Queue
import resource
import socket
import sys
import tempfile
from threading import Lock, Thread
import time
import traceback
from types import ModuleType

from hicagent.container import ContainerRun
from hicagent.failure import is_fault
from hicagent.schema import StepContext, StepInput, StepOutput


def _encode(value):
    # Keep Paths, tuples and integer reference resolution keys across JSON.
    if isinstance(value, Path):
        return {"$": "path", "value": str(value)}
    if isinstance(value, tuple):
        return {"$": "tuple", "value": [_encode(item) for item in value]}
    if isinstance(value, list):
        return [_encode(item) for item in value]
    if isinstance(value, dict):
        if "$" in value or any(not isinstance(key, str) for key in value):
            return {"$": "mapping", "value": [[_encode(key), _encode(item)] for key, item in value.items()]}
        return {key: _encode(item) for key, item in value.items()}
    return value


def _decode(value):
    if "$" not in value:
        return value
    kind, data = value["$"], value["value"]
    if kind == "path":
        return Path(data)
    if kind == "tuple":
        return tuple(data)
    if kind == "mapping":
        return dict(data)
    raise ValueError(f"Unknown step JSON type: {kind}")


def _json_scalar(value):
    # Import NumPy only when the standard encoder encounters an unfamiliar type.
    try:
        import numpy as np
    except ModuleNotFoundError as exc:
        if exc.name != "numpy":
            raise
    else:
        if isinstance(value, np.generic):
            scalar = value.item()
            if scalar is None or type(scalar) in (bool, int, float, str):
                return scalar
    raise TypeError(f"Object of type {type(value).__name__} is not supported by step JSON")


def send(stream, kind, **data):
    stream.write(json.dumps({"v": 1, "kind": kind, **_encode(data)}, default=_json_scalar, allow_nan=False) + "\n")
    stream.flush()


def receive(stream):
    line = stream.readline()
    if not line:
        raise EOFError("step worker closed its connection")
    frame = json.loads(line, object_hook=_decode)
    if frame.pop("v") != 1:
        raise ValueError("unsupported step worker protocol version")
    return frame


@dataclass(frozen=True)
class StepSpec:
    source: Path
    symbol: str
    package: str | None
    source_sha256: str
    asset_root: Path | None
    context: dict
    inputs: dict
    params: dict
    environment: dict
    interpreter: list | None = None   # set: a script entry (hicagent.script_entry), not a Python function

    @classmethod
    def create(cls, source, symbol, package, asset_root, context, inputs, params, environment, interpreter=None):
        job_context = asdict(context)
        if job_context.get("job_cores") is None:
            job_context.pop("job_cores", None)
        return cls(source, symbol, package, hashlib.sha256(source.read_bytes()).hexdigest(), asset_root,
                   job_context, {slot: [dict(asdict(obj), path=obj.path.absolute()) for obj in items]
                                     for slot, items in inputs.items()},
                   params, environment, interpreter)


@dataclass(frozen=True)
class StepResult:
    output: dict | None
    error: dict | str | None
    seconds: float
    trace: dict

    def timed(self, stopped):
        output = StepOutput(**self.output) if self.output is not None else None
        return output, self.error, stopped - self.seconds, stopped, self.trace


def _load_run(path, symbol="run", package=None, source_sha256=None):
    name = (package + "._h" if package else "hicagent_step_") + hashlib.sha256(str(path).encode()).hexdigest()[:16]
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    source = Path(path).read_bytes()
    if source_sha256 and hashlib.sha256(source).hexdigest() != source_sha256:
        raise ValueError(f"Step source changed after dispatch: {path}")
    # Ignore timestamp-based bytecode, including same-size edits within one second.
    exec(compile(source, str(path), "exec"), module.__dict__)
    return getattr(module, symbol)


def _set_package(name, path):
    if name not in sys.modules:
        module = ModuleType(name)
        module.__path__, module.__package__ = [str(path)], name
        sys.modules[name] = module


def error_text(exc, origin=None):
    text = f"{type(exc).__name__}: {exc}".replace("\n", " ")[:240]
    frames = traceback.extract_tb(exc.__traceback__) if origin else []
    own = [frame for frame in frames if frame.filename == str(origin)]
    located = own[-1:]
    if frames and (not own or frames[-1] is not own[-1]):
        located.append(frames[-1])
    if located:
        text += " | at " + "; raised in ".join(
            f"{frame.filename}:{frame.lineno}: {(frame.line or '').strip()}" for frame in located)
    if getattr(exc, "log_tail", None):
        text += " | log tail:\n" + exc.log_tail
    return text


def now():
    return datetime.now(timezone.utc).isoformat()


def _reset_peak():
    """Start this process's peak resident size afresh (Linux: 5 into clear_refs resets VmHWM), so the peak a job
    reports is its own and not the largest of the jobs this reused worker ran before. False where it cannot."""
    try:
        with open("/proc/self/clear_refs", "w") as handle:
            handle.write("5")
        return True
    except OSError:
        return False


def _peak_kb():
    """This process's peak resident size in kB since the last _reset_peak (VmHWM), else since it started."""
    try:
        with open("/proc/self/status") as handle:
            return next(int(line.split()[1]) for line in handle if line.startswith("VmHWM:"))
    except (OSError, StopIteration, ValueError):
        return resource.getrusage(resource.RUSAGE_SELF).ru_maxrss


def run_step(job, command=None):
    if job.interpreter is not None:
        if job.environment["mode"] != "host":
            # a Python worker runs in the default image, not the script's own: never run it there
            return StepResult(None, "a script entry runs directly in its own image (hicagent.script_entry.run), not "
                              "in a Python step worker", 0.0, {"environment": job.environment, "finished_at": now()})
        from hicagent.script_entry import run
        return run(job)
    started, wall = time.monotonic(), now()
    output = error = fault = None
    in_operator = operator_error = input_file = False
    own_peak = _reset_peak()
    children_before = resource.getrusage(resource.RUSAGE_CHILDREN).ru_maxrss
    try:
        if job.asset_root:
            # Scripts can import the chosen asset set as `assets` even in a new Python process.
            _set_package("assets", job.asset_root)
            _set_package("assets.operators", job.asset_root / "operators")
        if job.package:
            if job.package.endswith(".operators"):
                _set_package(job.package.removesuffix(".operators"), job.source.parent.parent)
            _set_package(job.package, job.source.parent)
        context = dict(job.context)
        if container := context.get("container"):
            context["container"] = ContainerRun(**container)
            if command:
                context["container"] = context["container"].with_transport(command)
        inputs = {slot: [StepInput(**obj) for obj in items] for slot, items in job.inputs.items()}
        run = _load_run(job.source, job.symbol, job.package, job.source_sha256)
        context = StepContext(**context)
        in_operator = True
        result = run(context, inputs, job.params)
        in_operator = False
        output = {"files": {slot: Path(path) for slot, path in result.files.items()},
                  "facts": result.facts, "stats": result.stats}
    except FileNotFoundError as exc:
        operator_error = in_operator
        error = {"errno": exc.errno, "strerror": exc.strerror, "filename": exc.filename}
    except Exception as exc:
        error = ({"unavailable": str(exc), **({"skipped_chroms": exc.skipped_chroms} if getattr(exc, "skipped_chroms", None) else {})}
                 if getattr(exc, "data_unavailable", False)
                 else error_text(exc, job.source))
        fault = type(exc).__name__ if is_fault(exc) else None
        operator_error = in_operator and not isinstance(exc, (CancelledError, MemoryError))
        input_file = operator_error and bool(getattr(exc, "input_file", False))
    trace = {"started_at": wall, "finished_at": now(), "host": socket.gethostname(),
             # this job's own peak (the worker is reused; see _reset_peak), and its pool children's when they set a new
             # maximum (a child's peak counts here only once it exceeds every earlier child's of this worker)
             "peak_rss_kb": _peak_kb(), **({} if own_peak else {"peak_rss_scope": "worker"}),
             **({"children_peak_rss_kb": children}
                if (children := resource.getrusage(resource.RUSAGE_CHILDREN).ru_maxrss) > children_before else {}),
             "worker_pid": os.getpid(), "python": ".".join(map(str, sys.version_info[:3])),
             "environment": job.environment}
    if operator_error:
        trace["operator_error"] = True
    if fault:
        trace["fault"] = fault
    if input_file:
        trace["input_file"] = True      # the exception says the failure is about a file the step was given
    return StepResult(output, error, time.monotonic() - started, trace)


def serve(reader, writer):
    """Read replies in one thread so a step's reference commands can overlap."""
    lock = Lock()
    steps, ids = Queue(), count()
    pending = {}
    disconnected = None

    def read_frames():
        nonlocal disconnected
        try:
            while True:
                frame = receive(reader)
                if frame["kind"] == "step":
                    steps.put(StepSpec(**frame["job"]))
                elif frame["kind"] == "command_result":
                    with lock:
                        pending.pop(frame["id"]).set_result(frame)
                else:
                    raise ValueError(f"Unexpected step worker request {frame['kind']!r}")
        except Exception as exc:
            with lock:
                disconnected = exc
                for future in pending.values():
                    future.set_exception(exc)
                pending.clear()
            steps.put(None)

    def command(**request):
        with lock:
            if disconnected is not None:
                raise disconnected
            request_id = next(ids)
            pending[request_id] = future = Future()
            send(writer, "command", id=request_id, **request)
        reply = future.result()
        if reply.get("peak_rss_kb") is not None:
            command_peaks.append(reply["peak_rss_kb"])
        if reply.get("error"):
            error = RuntimeError(reply["error"])
            error.log_tail = reply.get("log_tail")
            raise error
        return Path(reply["log"]), reply["argv"]

    send(writer, "ready")
    Thread(target=read_frames, daemon=True).start()
    command_peaks = []
    while (job := steps.get()) is not None:
        command_peaks.clear()
        result = run_step(job, command)
        if command_peaks:
            # the image commands this job ran (outside this process): the largest one's peak
            result.trace["command_peak_rss_kb"] = max(command_peaks)
        with lock:
            try:
                send(writer, "result", **asdict(result))
            except (TypeError, ValueError) as exc:
                send(writer, "result", output=None, error=f"Step result could not be encoded: {error_text(exc)}",
                     seconds=result.seconds, trace=result.trace)
    if not isinstance(disconnected, EOFError):
        raise disconnected


def _forget_inherited_forkserver():
    # After os.fork() the child still holds this worker's forkserver bookkeeping: the forkserver's pid, which is
    # not the child's own child, and the write end of its liveness pipe. The next pool the child starts through
    # the forkserver (cooler/cooltools inside an operator's fork-context pool) calls
    # waitpid(<that pid>) to see whether the server is alive and gets ChildProcessError (ECHILD).
    # Forget the server so the child starts its own. The lock may have been held by another thread of the
    # parent at fork time, so it is replaced too.
    import threading

    for name in ("multiprocessing", "multiprocess"):
        server = getattr(sys.modules.get(f"{name}.forkserver"), "_forkserver", None)
        if server is None:
            continue
        server._lock = threading.Lock()
        if server._forkserver_alive_fd is not None:
            os.close(server._forkserver_alive_fd)
        server._forkserver_address = server._forkserver_alive_fd = server._forkserver_pid = None


def _configure_process_pools():
    # This worker owns a protocol reader thread and reuses scientific libraries.
    # Start children from a clean interpreter, including cooltools' dill-based pools.
    import multiprocessing

    # Linux permits up to 107 bytes in a pathname Unix socket. Python 3.12
    # adds 32 bytes for /pymp-XXXXXXXX/listener-XXXXXXXX under the temp root.
    method = "spawn" if len(os.fsencode(tempfile.gettempdir())) > 75 else "forkserver"
    multiprocessing.set_forkserver_preload([])
    multiprocessing.set_start_method(method)
    os.register_at_fork(after_in_child=_forget_inherited_forkserver)
    try:
        import multiprocess
    except ModuleNotFoundError as exc:
        if exc.name != "multiprocess":
            raise
    else:
        multiprocess.set_forkserver_preload([])
        multiprocess.set_start_method(method)


def main():
    # Multiprocessing children close sys.stdin during bootstrap. If a legacy
    # operator explicitly forks, closing the protocol's TextIO would try to
    # take the lock held by the vanished reader thread.
    with (
        os.fdopen(os.dup(0), "r", encoding="utf-8") as reader,
        os.fdopen(os.dup(1), "w", encoding="utf-8") as writer,
        open(os.devnull, "rb") as null_input,
    ):
        os.dup2(null_input.fileno(), 0)
        # Keep operator and native output out of the framing stream.
        os.dup2(2, 1)
        _configure_process_pools()
        serve(reader, writer)


if __name__ == "__main__":
    main()
