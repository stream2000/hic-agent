"""Run an operator's registered commands inside its registered image (apptainer).

An operator whose registration has `container: {image, commands}` gets `ctx.container`; its Python
code prepares inputs, calls `ctx.container.run(<command name>, fields, read=[...])` and reads the
outputs back. Only the files listed in `read` (read-only, at their own paths), the job's staging
directory and its temporary directory are mounted; the machine's default bind paths are not
(`--no-mount bind-paths`, which is also what lets this run inside the tested agent's apptainer sandbox,
with separate mounts for the operator inputs).

`container.memory` says what one job needs: `peak_gb` (measured peak, what the executor checks against the machine's
or unit's limit and schedules by) and, for Java tools, `java_heap_gb`, given to the commands as the field
`{java_heap_mb}` (-Xmx). Neither enters the operator's version: the heap changes whether a run fits, not its output.
"""
import os
from dataclasses import dataclass, field, replace
from pathlib import Path
import shutil
import socket
import subprocess

APPTAINER = shutil.which('apptainer') or 'apptainer'


def _expand(template, fields):
    argv = []
    for item in template:
        name = item[1:-1] if item.startswith('{') and item.endswith('}') and item.count('{') == 1 else None
        if name is not None and isinstance(fields.get(name), (list, tuple)):
            argv.extend(str(x) for x in fields[name])
        else:
            argv.append(item.format(**fields))
    return argv


def check_bindable(*paths):
    """Refuse a folder Apptainer cannot bind: --containall supplies a minimal /dev without the bind destinations under /dev/shm."""
    for path in paths:
        if Path(os.path.realpath(path)).is_relative_to('/dev/shm'):   # a symlink into /dev/shm fails the same way
            raise RuntimeError(f'{path} is under /dev/shm: a container step cannot bind a folder there; put the workspace and '
                               'scratch on another tmpfs (for example /run/user/<uid>) or a disk (HICAGENT_SCRATCH, workspace root)')


def image_unavailable(name, path, digest, explicit=False):
    """Why image `name` cannot run on this host, or None: a local SIF that is not there, or a registry path nobody chose
    (`explicit`: config `container_images` names it). One message with the host, the image and its registered digest:
    the worker image is refused at explain (hicagent.runners.worker_image), a tool image right before apptainer would
    start it (ContainerRun.run; a method that declares an image may not start it, as compartment_call on a cooler), so a
    missing image fails at once and is never pulled from a registry (euphonium 11-21: an unset images root pulled
    docker://rnakato/custardpy for 30 minutes)."""
    host = socket.gethostname().split('.')[0]
    what = f'image {name} (registered digest {digest or "none"})'
    if '://' in str(path):
        if explicit:
            return None
        return (f'{what} has no local build on host {host}: its registration names only {path}, and a run does not '
                'pull from a registry; register a `local:` SIF, or name the URL in the config\'s container_images')
    if not Path(path).is_file():
        return (f'{what} is not on host {host}: no file {path}; copy the registered SIF there and check its sha256 '
                '(the images root is HICAGENT_IMAGES, the config\'s images:, else ~/.local/share/hicagent/images)')
    return None


THREAD_LIMITS = ('OPENBLAS_NUM_THREADS', 'OMP_NUM_THREADS', 'MKL_NUM_THREADS', 'NUMEXPR_NUM_THREADS')


@dataclass(frozen=True)
class ContainerRun:
    image: str          # local SIF path or Apptainer image URI
    size: int | None    # registered size for a local image
    commands: dict      # command name -> argument template (list)
    memory: dict = None  # {peak_gb, java_heap_gb?, basis} from the registration, or None
    staging: str = ''
    tmp: str = ''
    registration: str | None = None
    digest: str | None = None   # the registered content digest of the image (sha256 or oci), said in provenance and in what an operator records
    _transport: object = field(default=None, repr=False, compare=False)

    def bind(self, staging, tmp):
        return replace(self, staging=str(staging), tmp=str(tmp))

    def with_transport(self, transport):
        return replace(self, _transport=transport)

    def provenance(self):
        transport = "oci" if "://" in self.image else "sif"
        return {"image": self.registration, "path": self.image, "transport": transport,
                **({"digest": self.digest} if self.digest else {})}

    @property
    def peak_gb(self):
        return (self.memory or {}).get('peak_gb')

    def argv(self, name, fields, read=()):
        binds = []
        for path in dict.fromkeys(str(Path(p)) for p in read):
            binds += ['-B', f'{path}:{path}:ro']
        binds += ['-B', self.staging, '-B', self.tmp]
        if (self.memory or {}).get('java_heap_gb'):
            fields = dict(fields, java_heap_mb=int(self.memory['java_heap_gb'] * 1024))
        # --containall keeps the host environment out, so numpy/scikit-learn in the image start one BLAS/OpenMP thread per
        # core of the host in every process. Pin them to one thread because the executor schedules concurrent jobs.
        return [APPTAINER, 'exec', '--containall', '--no-home', '--no-mount', 'bind-paths', *binds,
                '--env', ','.join(f'{name}=1' for name in THREAD_LIMITS),
                '--pwd', self.tmp, self.image, *_expand(self.commands[name], fields)]

    def run(self, name, fields, read=(), log_name=None, *, launch=None):
        """Run command `name`. Its stdout and stderr go to tmp/container/<log_name or name>.log, not into staging (every
        staged file is part of the output's content hash); calls running side by side give each its own log_name.
        Returns the log path and the command as run inside the image."""
        if self._transport is not None:
            return self._transport(name=name, fields=fields, read=read, log_name=log_name)
        check_bindable(self.staging, self.tmp)
        if '://' not in self.image and (missing := image_unavailable(self.registration, self.image, self.digest)):
            raise RuntimeError(missing)
        if self.size is not None:
            size = Path(self.image).stat().st_size
            if size != self.size:
                raise RuntimeError(f'image {self.image} has size {size}, not the registered {self.size}: a changed image needs its references/images/<name>.yaml changed too')
        argv = self.argv(name, fields, read)
        log = Path(self.tmp) / 'container' / f'{log_name or name}.log'
        log.parent.mkdir(parents=True, exist_ok=True)
        with open(log, 'w') as out:
            out.write(' '.join(argv) + '\n')
            out.flush()
            code = (launch or subprocess.run)(argv, stdout=out, stderr=subprocess.STDOUT).returncode
        if code:
            raise self.error(f'command {name} in the image exited with code {code}', log)
        return log, argv[argv.index(self.image) + 1:]

    def error(self, message, log):
        """A step's error about a command run here: `message` plus the end of the command's log as `log_tail`, which the
        executor puts after the located message (hicagent.executor._error), so the 240-character cut leaves it whole."""
        error = RuntimeError(message)
        error.log_tail = self.tail(log)
        return error

    @staticmethod
    def tail(log, lines=20):
        """The last lines of a command's output, for the step's error (the log is deleted with the job's tmp). The
        log's first line is the command itself (apptainer exec ...), which is left out."""
        return '\n'.join(Path(log).read_text(errors='replace').splitlines()[1:][-lines:])
