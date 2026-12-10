"""The container engine that runs the jobs: Apptainer, Docker or Podman.

Which one: `engine:` in the config file or HICRUN_ENGINE (apptainer, docker or podman) when set, else the first of
Apptainer, Docker, Podman found on PATH that answers (Docker must reach its daemon: `docker info`). `detect()` says
which one is used, its version and path, and why each other one is not.

Every engine runs a job the same way: the recipe's folder, the inputs and the references are bound read-only at the
same path inside, the job folder read-write, the working directory is the job's tmp folder, the environment is the
given variables only, and a GPU job sees the device asked for. Differences that remain:
  apptainer  runs as the user (always); `--containall --no-home`; shares the host network (an unprivileged
             Apptainer cannot take it away); `--nv` for a GPU job. The image is a SIF file.
  docker     the caller's UID/GID, or 0:0 mapped to the caller by rootless Docker; `--network none`;
             `--gpus all` with CUDA_VISIBLE_DEVICES for GPU jobs; the image's entrypoint is cleared.
  podman     as docker, but rootless podman maps the user with `--userns keep-id` instead of `--user`, and a GPU
             job gets the device through CDI (`--device nvidia.com/gpu=all`).
"""
import os
import shutil
import subprocess
from functools import lru_cache
from pathlib import Path

from hicrun import config

ENGINES = ('apptainer', 'docker', 'podman')
INSTALL = {
    'apptainer': 'install Apptainer without root: curl -s https://raw.githubusercontent.com/apptainer/apptainer/main/'
                 'tools/install-unprivileged.sh | bash -s - ~/.local/apptainer (then put ~/.local/apptainer/bin on PATH)',
    'docker': 'install Docker (https://docs.docker.com/engine/install/) and add yourself to the docker group',
    'podman': 'install Podman (https://podman.io/docs/installation); it runs rootless',
}


class EngineError(RuntimeError):
    """No usable container engine, or the one asked for is not usable."""


def asked():
    """The engine the configuration asks for ('' = choose): HICRUN_ENGINE, else `engine:` of the config file."""
    value = os.environ.get('HICRUN_ENGINE') or config.config().get('engine') or ''
    value = str(value).strip().lower()
    if value and value not in ENGINES:
        raise EngineError(f'engine {value!r} (HICRUN_ENGINE or engine: in the config file) is not one of '
                          f'{", ".join(ENGINES)}')
    return value


def _probe(name):
    """(path, version, reason, rootless) for the engine at its current endpoint."""
    path = shutil.which(name)
    if not path:
        return None, None, f'{name} is not on PATH', False
    try:
        if name == 'docker':
            # the client alone is not enough: the daemon must answer this user
            fmt = '{{.ServerVersion}}{{range .SecurityOptions}} {{.}}{{end}}'
            got = subprocess.run([path, 'info', '--format', fmt], capture_output=True, text=True, timeout=20)
            if got.returncode:
                first = (got.stderr.strip().splitlines() or ['no answer'])[-1]
                return None, None, f'docker is on PATH but its daemon does not answer: {first}', False
            version, _, options = got.stdout.strip().partition(' ')
            return path, version, '', 'name=rootless' in options.split()
        got = subprocess.run([path, '--version'], capture_output=True, text=True, timeout=20)
    except (OSError, subprocess.TimeoutExpired) as exc:
        return None, None, f'{name} does not run: {exc}', False
    if got.returncode:
        return None, None, f'{name} --version failed: {got.stderr.strip()[:200]}', False
    return path, got.stdout.strip().split()[-1] if got.stdout.strip() else '', '', False


CODEX_SANDBOX_HINT = ('hic is running inside Codex\'s sandbox, where a job\'s container cannot start: approve running '
                      'this hic command outside the sandbox, or start Codex with --sandbox danger-full-access')


def in_codex_sandbox(proc=Path('/proc')):
    """True inside Codex's Linux sandbox: a pid namespace of its own whose first process is codex-linux-sandbox (12-10:
    seen in `codex` 0.172's default sandbox, where Codex sets no variable of its own that says so; an Apptainer job
    started there fails with `FATAL: socket communication error ... operation not permitted`)."""
    try:
        return (proc / '1' / 'cmdline').read_bytes().split(b'\0')[0].endswith(b'codex-linux-sandbox')
    except OSError:
        return False


@lru_cache(maxsize=None)
def detect():
    """{engine, version, path, rootless, chosen_by, others}: the engine used (None when none is usable), how it was chosen
    ('config' when HICRUN_ENGINE or `engine:` names it, else 'auto'), and {name: reason} for each one not used.
    Cached for the process."""
    return _detect()


def _detect():
    want = asked()
    out = {'engine': None, 'version': None, 'path': None, 'rootless': False,
           'chosen_by': 'config' if want else 'auto', 'others': {}}
    for name in ([want] if want else []) + [e for e in ENGINES if e != want]:
        if out['engine']:
            out['others'][name] = 'not needed: ' + out['engine'] + (' was asked for' if want else ' comes first')
            continue
        path, version, reason, rootless = _probe(name)
        if path:
            out.update(engine=name, version=version, path=path, rootless=rootless)
        else:
            out['others'][name] = reason
            if want == name:
                break       # the engine asked for is not usable: say so rather than run on another one
    if want and out['engine'] != want:
        out['engine'] = out['version'] = out['path'] = None
    return out


def current():
    """(name, path) of the engine that runs the jobs; EngineError naming how to get one when none is usable."""
    found = detect()
    if found['engine']:
        return found['engine'], found['path']
    want = asked()
    if want:
        raise EngineError(f'the engine asked for ({want}, by HICRUN_ENGINE or engine: in the config file) is not '
                          f'usable: {found["others"].get(want)}; {INSTALL[want]}, or set engine: to another one')
    reasons = '; '.join(f'{k}: {v}' for k, v in found['others'].items())
    raise EngineError(f'no container engine to run the jobs ({reasons}). Any one will do: {INSTALL["apptainer"]}; '
                      f'or {INSTALL["docker"]}; or {INSTALL["podman"]}')


def run_argv(image, command, *, read=(), write=(), env=None, workdir=None, gpu=None, network=False, engine=None):
    """The argv that runs `command` (a list) in `image` (a SIF path for apptainer, an image reference for docker and
    podman): `read` paths bound read-only and `write` paths read-write at the same path inside, `env` the
    environment ({name: value}), `workdir` the working directory, `gpu` a CUDA device (index or UUID) or None,
    `network` False for none (docker, podman). `engine` is (name, path), default current()."""
    name, path = engine or current()
    env = dict(env or {})
    if gpu not in (None, ''):
        env['CUDA_VISIBLE_DEVICES'] = str(gpu)
    if name == 'apptainer':
        argv = [path, 'exec', *(['--nv'] if gpu not in (None, '') else []), '--containall', '--no-home']
        if workdir:
            argv += ['--pwd', str(workdir)]
        for p in read:
            argv += ['-B', f'{p}:{p}:ro']
        for p in write:
            argv += ['-B', f'{p}:{p}']
        if env:
            argv += ['--env', ','.join(f'{k}={v}' for k, v in env.items())]
        return argv + [str(image), *map(str, command)]
    argv = [path, 'run', '--rm', '--init', '--entrypoint', '']
    if name == 'podman':
        argv += ['--userns', 'keep-id']
    else:
        rootless = engine is None and detect().get('rootless')
        argv += ['--user', '0:0' if rootless else f'{os.getuid()}:{os.getgid()}']
    if not network:
        argv += ['--network', 'none']
    if gpu not in (None, ''):
        argv += ['--device', 'nvidia.com/gpu=all'] if name == 'podman' else ['--gpus', 'all']
    if workdir:
        argv += ['--workdir', str(workdir)]
    for p in read:
        argv += ['-v', f'{p}:{p}:ro']
    for p in write:
        argv += ['-v', f'{p}:{p}']
    # a user the image does not know has no home: give the job a writable one
    if workdir and 'HOME' not in env:
        env['HOME'] = str(workdir)
    for k, v in env.items():
        argv += ['-e', f'{k}={v}']
    return argv + [str(image), *map(str, command)]
