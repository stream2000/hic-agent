---
title: Runners
status: current
source: "src/hicagent/runners.py, src/hicagent/executor.py, src/hicagent/step.py, src/hicagent/script_entry.py"
---

# Runners

The executor schedules jobs when their inputs are ready. A runner is a context manager for one run. Its
`submit(job)` returns a future whose result is a `StepResult`. The executor owns the workspace database and
publishes results. The runner receives input and asset paths for reading and separate staging and scratch
paths for writing. `src/hicagent/executor.py` and `src/hicagent/step.py` define this contract.

The built-in runner starts Python worker processes in the registered image (`runner: image`) or in the
host environment (`runner: host`). It reuses idle workers when the environment and path access match.
Script entries run as separate commands. Workers exchange JSON messages over dedicated streams and use
forkserver for process pools, falling back to spawn for long temporary paths. Supported NumPy scalars are
encoded as their corresponding JSON scalar types. Unsupported objects and nonfinite numbers fail encoding.
See `src/hicagent/runners.py`, `src/hicagent/script_entry.py` and `src/hicagent/step.py`.

For a script entry that declares `execution: {cuda: true}`, the built-in image runner uses the single CUDA device
assigned by the launcher in `HICAGENT_CUDA_DEVICE` (an NVIDIA GPU UUID or device index). The runner passes
`--nv` and `CUDA_VISIBLE_DEVICES` to Apptainer, adds `accelerator: cuda` to the job document and records
the backend and device in the receipt. The CUDA backend is part of the reuse key. The scheduler admits one
CUDA job per run, with up to four cores. CPU jobs can use the remaining allocation. With no device assignment,
the script receives the usual CPU job and uses its declared core policy.

A launcher can supply `HICAGENT_CUDA_ARCH` to key results by compute capability. If it sets
`HICAGENT_CUDA_USERSPACE_LIBS` and `HICAGENT_CUDA_DEVICE_INDEX`, the runner binds the assigned device and
matching NVIDIA driver libraries explicitly and sets `LD_LIBRARY_PATH` in the container.

For a custom runner, `runner: module:factory` loads an importable factory. The engine supplies
`max_workers`, `read`, `write`, `scratch` and the entries of `runner_options`. The factory receives
`runner_options.memory_limit_gb` if set. This positive finite GiB value reports the budget on the execution host. The scheduler enforces it when
`HICAGENT_MEMORY_ADMISSION=1`. See `src/hicagent/runners.py` and `src/hicagent/executor.py`.

To replace a local SIF, write a fresh file and rename it into place, or select a file named by digest.
Update the installed image record to match. The runner checks the file against its registered size and
digest and caches digests by file stat identity. See `src/hicagent/runners.py`.
