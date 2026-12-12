"""Compute images and reference tables, fetched the first time a job needs them.

Images. Each entry of the asset set's images.yaml says where its image comes from (`source:`):
  docker: <registry>/<repo>@sha256:<digest>   a public image: Docker and Podman pull it, Apptainer converts it to a SIF;
  url: <https URL of the SIF>                 an image the project builds and serves: downloaded (resumable) and
                                              checked against the registered sha256;
  oci_url, oci_sha256, oci_image, oci_size    an archive Docker and Podman download, verify and load;
  build: <Dockerfile in the asset set>        a local Docker or Podman build when the source has no archive.
Two identities. A job key holds what the image computes (key_image): the registered sha256 for every way of running
the image as registered (the SIF, a pull by the pinned `docker` digest, the OCI archive of the same file system),
whatever the engine; only a local build (other bytes) is keyed apart, as `build:<sha256 of the build files>`. The
ledger and job.json record what actually ran (identity): the `docker` manifest digest, the registered SIF sha256, the
loaded OCI image's configuration digest (`oci_image`), or `build:<...>`; recorded_key maps such a record back to its
key value. The archive checksum verifies transport bytes. The OCI configuration pins the layers and stays the same
when the archive is repacked.

A lighter substitute. An image may declare `same_results_as: {image: <name>, measures: [...]}`: the measures whose
outputs were shown equal in content in both images. With the setting prefer_light_images on (config.py), a job of a
listed measure whose image is <name> runs in the declaring image instead (substitute). Its key is that image's own:
a substitute's cache is not the named image's.

Docker and Podman. A `docker` source runs by its pinned reference. A loaded archive runs by the ID the engine gives
it: the classic Docker store and Podman name it by its configuration digest (`oci_image`); the containerd image store
(Docker Engine 29 and Docker Desktop by default) by the digest of the manifest it writes when it loads the archive, which
images.yaml cannot know. After loading a checked archive, hic asks the engine for the ID of each image the load names
and keeps the IDs that are not the configuration digest in <images root>/.<name>.oci-loaded.json; an image counts as
present when the engine has the configuration digest or one of those IDs. The identity recorded stays `oci_image`.

Apptainer keeps SIF files under the images root (config `images:`): the registered file name (`local:`). A file there
is checked by size and SHA-256, cached per file identity. For an Apptainer conversion, the pull receipt
names the pinned Docker digest and the SHA-256 of the resulting SIF. Each SIF fetch puts there gets the receipt `<local>.origin.json` (identity, source, size): `hic clean`
removes only those. Docker and Podman keep images in their own store.

References. ensure_references(assembly) prepares <references root>/<assembly>/ for the assemblies of REFERENCE_SOURCES
from UCSC: genome.fa (+ .fai, main chromosomes), chrom.tsv, arms.tsv and reference.yaml; ensure_gc(assembly, bin) adds
the GC table of one bin size, computed in a registered image by _gc_table.py (bioframe.frac_gc, mapped_only).
"""
import errno
import fcntl
import gzip
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
import threading
import urllib.error
import urllib.parse
import urllib.request
from contextlib import contextmanager
from pathlib import Path

from hicrun import catalog, config, engine


class FetchError(FileNotFoundError):
    """An image or reference that could not be made ready; the message says what to do."""


def record(name):
    if name not in catalog.images():
        raise FetchError(f'no image {name!r} in images.yaml (registered: {", ".join(catalog.images())})')
    return catalog.images()[name]


def source_text(rec):
    """The source used by the current engine."""
    src = rec.get('source') or {}
    if src.get('docker'):
        return f'docker {src["docker"]}'
    if src.get('oci_url') and _oci():
        return f'archive {src["oci_url"]}'
    if src.get('build') and (_oci() or not src.get('url')):
        return f'build {src["build"]}'
    return f'url {src["url"]}' if src.get('url') else 'none (copy the registered file)'


def build_digest(rec):
    """sha256 over the Dockerfile and the asset files it COPYs (relative path and bytes, in order)."""
    root, dockerfile = config.assets(), config.assets() / rec['source']['build']
    files = [dockerfile] + [root / w for line in dockerfile.read_text().splitlines() for w in line.split()[1:-1]
                            if line.split()[:1] == ['COPY'] and '--from' not in line and not w.startswith('--')]
    h = hashlib.sha256()
    for path in files:
        h.update(str(path.relative_to(root)).encode() + b'\0' + path.read_bytes() + b'\0')
    return h.hexdigest()


def _oci():
    """True when the current engine runs OCI images (docker, podman) rather than SIF files."""
    return engine.detect()['engine'] in ('docker', 'podman')


def registered_digests(rec):
    """The identities under which the registered content of an images.yaml record runs: its SIF sha256, its pinned
    `docker` manifest digest, its OCI configuration ID. A local build is not among them."""
    src = rec.get('source') or {}
    found = [rec.get('sha256')]
    if src.get('docker'):
        found.append(src['docker'].rsplit('@', 1)[1])
    if src.get('oci_image'):
        found.append(src['oci_image'])
    return [d for d in found if d]


def runs_registered(name):
    """False only when the current engine runs a local build of the image (a Docker or Podman engine, a `build:`
    source and no pinned docker digest or archive): other bytes than the registered ones."""
    src = record(name).get('source') or {}
    return not (_oci() and not src.get('docker') and not src.get('oci_url') and src.get('build'))


def key_image(name):
    """The image value of a job key: what the image computes, not how it got here (see the module text)."""
    return record(name)['sha256'] if runs_registered(name) else identity(name)


def recorded_key(digest):
    """The image value of the key of a job recorded as having run in `digest` (job.json, the ledger's image_digest; an
    older record's image_sha256): the registered sha256 of the image it is a digest of, else the digest itself (a
    local build)."""
    for rec in catalog.images().values():
        if digest and digest in registered_digests(rec):
            return rec['sha256']
    return digest


def substitute(measure, name):
    """(image a job of `measure` runs in, the image it stands in for or None). With prefer_light_images on, the image
    whose same_results_as names `name` and lists `measure` (measure None: any such image, for work that computes no
    result, such as reading a file's header); else `name` itself."""
    if config.prefer_light_images():
        for other, rec in catalog.images().items():
            same = rec.get('same_results_as') or {}
            if same.get('image') == name and (measure is None or measure in (same.get('measures') or ())):
                return other, name
    return name, None


def substitute_text(name, stands_for):
    """How a page says that a substitute ran (the result card, hic methods)."""
    return (f'ran in {name}, registered as giving the same outputs as {stands_for} (prefer_light_images: false runs '
            f'{stands_for} itself)')


def identity(name):
    """What ran: the identity of the image `name` under the current engine, as job.json and the ledger record it
    (provenance; the job key holds key_image). See the module text."""
    rec = record(name)
    src = rec.get('source') or {}
    if src.get('docker'):
        return src['docker'].rsplit('@', 1)[1]
    if _oci():
        if src.get('oci_url'):
            image = src.get('oci_image', '')
            if not re.fullmatch(r'sha256:[0-9a-f]{64}', image):
                raise FetchError(f'image {name}: images.yaml needs oci_image as sha256:<image ID>')
            return image
        if src.get('build'):
            return f'build:{build_digest(rec)}'
    return rec['sha256']


def _sif_digest(path, expected, identity):
    """Hash once per file version, including in read-only image folders. Serialize concurrent first uses."""
    root = Path(os.environ.get('XDG_CACHE_HOME') or Path.home() / '.cache') / 'hicrun' / 'sif'
    key = hashlib.sha256(os.fsencode(path.resolve())).hexdigest()
    receipt = root / f'{key}.json'
    try:
        root.mkdir(parents=True, exist_ok=True)
        lock = (root / f'{key}.lock').open('a')
    except OSError:
        # A read-only home costs another hash, never a size-only check.
        return bool(expected) and file_digest(path, 'sha256') == expected

    def stamp():
        stat = path.stat()
        return [stat.st_dev, stat.st_ino, stat.st_size, stat.st_mtime_ns, stat.st_ctime_ns]

    with lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        try:
            old = json.loads(receipt.read_text())
            if not isinstance(old, dict):
                old = {}
        except (OSError, ValueError):
            old = {}
        version = stamp()
        digest = old.get('sha256') if old.get('stamp') == version else None
        if not digest:
            digest = file_digest(path, 'sha256')
            if stamp() != version:
                return False
        # An older Docker conversion has only a pinned source and size. Establish its local digest once.
        legacy = expected is None
        if legacy:
            expected = old.get('sha256') if old.get('identity') == identity else digest
        if digest != expected:
            return False
        if old.get('stamp') != version or old.get('identity') != identity:
            try:
                with tempfile.NamedTemporaryFile('w', dir=root, delete=False) as tmp:
                    json.dump({'stamp': version, 'sha256': digest, 'identity': identity}, tmp)
                os.replace(tmp.name, receipt)
            except OSError:
                return not legacy
        return True


def image_status(name):
    """{name, engine, present, path, source, size, identity, note}: whether the image is ready for the current engine
    (path: the SIF file, or the engine's image reference), where it comes from and its size in bytes (the download for
    the selected source when known). Fetches nothing."""
    rec, found = record(name), engine.detect()
    src = rec.get('source') or {}
    out = {'name': name, 'engine': found['engine'], 'present': False, 'source': source_text(rec),
           'size': src.get('size') or rec.get('size'), 'identity': identity(name), 'note': ''}
    if _oci():
        if src.get('docker'):
            out['path'] = src['docker']
        elif src.get('oci_url'):
            out['size'] = src.get('oci_size')
            ref = _oci_reference(name, found['path'], out['identity'])
            out['path'], out['present'] = ref or out['identity'].removeprefix('sha256:'), bool(ref)
            return out
        else:
            out['path'] = f'hicagent/{name}:{out["identity"][6:18]}'
        out['present'] = subprocess.run([found['path'], 'image', 'inspect', out['path']],
                                        capture_output=True).returncode == 0
        return out
    path = config.images() / rec['local']
    out['path'] = str(path)
    if path.is_file():
        try:
            origin = json.loads(Path(f'{path}.origin.json').read_text())
        except (OSError, ValueError):
            origin = {}
        size = path.stat().st_size
        converted = (src.get('docker') and origin.get('docker') == src['docker']
                     and origin.get('identity') == out['identity'] and origin.get('size') == size)
        if not converted and size != rec.get('size'):
            out['note'] = (f'{path} is not the registered image (size {size}, registered {rec.get("size")}): move it '
                           f'away, then hic setup images {name}')
        else:
            expected = origin.get('sha256') if converted else (rec.get('sha256') or '')
            try:
                out['present'] = _sif_digest(path, expected, out['identity'])
            except OSError as exc:
                out['note'] = f'cannot check {path}: {exc}'
            if not out['present'] and not out['note']:
                out['note'] = f'{path} failed SHA-256 verification: move it away, then hic setup images {name}'
    return out


def _loaded_ids(name):
    return config.images() / f'.{name}.oci-loaded.json'


def _engine_id(exe, ref):
    """The engine's ID of image `ref` as 64 hex digits (Docker says sha256:<hex>, Podman <hex>), or None."""
    got = subprocess.run([exe, 'image', 'inspect', '--format', '{{.Id}}', ref], capture_output=True, text=True)
    found = got.stdout.strip().removeprefix('sha256:')
    return found if got.returncode == 0 and re.fullmatch(r'[0-9a-f]{64}', found) else None


def _oci_reference(name, exe, image):
    """The ID (64 hex digits) that runs the loaded archive of image `name`, whose registered configuration digest is
    `image`, or None when the engine does not have it (see the module text: the classic store and Podman have it under
    `image`, the containerd store under an ID hic recorded when it loaded the checked archive)."""
    try:
        known = json.loads(_loaded_ids(name).read_text())
    except (OSError, ValueError):
        known = {}
    recorded = known.get('ids', []) if known.get('oci_image') == image else []
    for candidate in [image, *recorded]:
        wanted = candidate.removeprefix('sha256:')
        if _engine_id(exe, wanted) == wanted:
            return wanted
    return None


def _record_loaded(name, exe, image, said):
    """After `<engine> load` of the checked archive of `name`: keep the ID of each image the load names ('Loaded
    image: <ref>' in its output `said`) when it is not the configuration digest `image` (the containerd store)."""
    ids = set()
    for ref in re.findall(r'^Loaded image(?: ID)?: (\S+)', said, re.M):
        found = _engine_id(exe, ref)
        if found and found != image.removeprefix('sha256:'):
            ids.add(f'sha256:{found}')
    if ids:
        try:
            known = json.loads(_loaded_ids(name).read_text())
        except (OSError, ValueError):
            known = {}
        if known.get('oci_image') == image:
            ids |= set(known.get('ids', []))
        _loaded_ids(name).write_text(json.dumps({'oci_image': image, 'ids': sorted(ids)}) + '\n')


def _say(text, progress=True):
    if progress:
        print(f'hicrun: {text}', file=sys.stderr, flush=True)


def _gb(n):
    if n is None:
        return 'size unknown'
    if n >= 1e8:
        return f'{n / 1e9:.1f} GB'
    if n >= 1e6:
        return f'{n / 1e6:.1f} MB'
    return f'{n / 1e3:.1f} kB' if n >= 1e3 else f'{n} B'


LARGE_DOWNLOAD = 2_000_000_000
_active_fetches = set()
_waiters = {}
_fetch_guard = threading.Lock()


@contextmanager
def _fetch_lock(path, label, progress):
    """Yield the lock, or None to a waiter that must use the first fetch's outcome."""
    path = path.resolve()
    with path.open('a') as lock:
        with _fetch_guard:
            same_process = path in _active_fetches
            try:
                fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
                owns = True
                _active_fetches.add(path)
            except BlockingIOError:
                owns = False
                count = _waiters.get(path, 0)
                _waiters[path] = count + 1
                if not same_process and not count:
                    _say(f'{label}: waiting for the fetch another process started', progress)
        if not owns:
            try:
                fcntl.flock(lock, fcntl.LOCK_EX)
                yield None
            finally:
                with _fetch_guard:
                    fcntl.flock(lock, fcntl.LOCK_UN)
                    _waiters[path] -= 1
                    if not _waiters[path]:
                        del _waiters[path]
            return
        try:
            yield lock
        finally:
            with _fetch_guard:
                lock.close()
                _active_fetches.remove(path)


def _space(where, total, needed, setting, progress):
    try:
        free = shutil.disk_usage(where).free
    except OSError:
        free = None
    room = f'{_gb(free)} free' if free is not None else 'free space unknown'
    transfer = f'{_gb(total)} download' if total else 'download size unknown'
    _say(f'{transfer}, {room} at {where} ({_gb(needed)} needed)', progress)
    if free is not None and free < needed:
        raise FetchError(f'{where} has {room} and needs {_gb(needed)}. {setting}')


_MOVE_IMAGES = 'Set images: in the hicrun config or HICRUN_IMAGES to a folder with more room.'


def _oci_store(kind, exe):
    if kind == 'docker':
        host = os.getenv('DOCKER_HOST')
        if not host:
            got = subprocess.run([exe, 'context', 'inspect', '--format', '{{.Endpoints.docker.Host}}'],
                                 capture_output=True, text=True, timeout=20)
            host = got.stdout.strip()
        if not host.startswith('unix://'):
            return None
        fmt = '{{.DockerRootDir}}'
    else:
        if os.getenv('CONTAINER_HOST') or os.getenv('CONTAINER_CONNECTION'):
            return None
        fmt = '{{.Store.GraphRoot}}'
    got = subprocess.run([exe, 'info', '--format', fmt], capture_output=True, text=True, timeout=20)
    path = Path(got.stdout.strip())
    return path if got.returncode == 0 and path.is_absolute() else None


def _oci_space(kind, exe, size, archive=None, progress=True):
    if not size or size < LARGE_DOWNLOAD:
        return
    try:
        store = _oci_store(kind, exe)
    except (OSError, subprocess.TimeoutExpired):
        store = None
    # Allow for compressed layers, unpacked layers and the native import's working copy.
    needed = 4 * size
    if store is None:
        _say(f'{_gb(size)} download, free space unknown in the {kind} image store', progress)
        return
    if archive:
        try:
            if archive.parent.stat().st_dev == store.stat().st_dev:
                needed += size
        except OSError:
            pass
    _space(store, size, needed, f'Free space in the {kind} image store. {_MOVE_IMAGES}', progress)


def ensure_image(name, progress=True):
    """The image `name` ready for the current engine: the SIF Path (apptainer) or the image reference (docker,
    podman). Downloaded, loaded, pulled or built the first time, with a line saying what and how big; FetchError when the file
    there is not the registered one or the image cannot be fetched."""
    kind, exe = engine.current()
    status = image_status(name)
    if not status['present']:
        if status['note']:
            raise FetchError(f'image {name}: {status["note"]}')
        if kind == 'apptainer' and os.environ.get('APPTAINER_CONTAINER'):
            raise FetchError(f'image {name}: hicrun is running inside a container, where {status["path"]} is not '
                             'visible; call hicrun outside `apptainer exec` (it starts each job in its own image)')
        config.images().mkdir(parents=True, exist_ok=True)
        with (config.images() / '.clean.lock').open('a') as maintenance:
            fcntl.flock(maintenance, fcntl.LOCK_SH)
            with _fetch_lock(config.images() / f'.{name}.lock', f'image {name}', progress) as lock:
                status = image_status(name)
                if not status['present']:
                    if lock is None:
                        raise FetchError(f'image {name}: the earlier fetch did not finish. Retry with hic setup images {name}')
                    if status['note']:
                        raise FetchError(f'image {name}: {status["note"]}')
                    _fetch(name, record(name), kind, exe, status, progress, (lock.fileno(), maintenance.fileno()))
        status = image_status(name)
        if not status['present']:
            raise FetchError(f'image {name}: fetched, but {kind} does not show it ({status["note"] or status["path"]}). '
                             f'hic doctor checks the engine; hic setup images {name} fetches it again')
    return Path(status['path']) if kind == 'apptainer' else status['path']


def _fetch(name, rec, kind, exe, status, progress, locks):
    src, where, size = rec.get('source') or {}, status['path'], status['size']
    if kind != 'apptainer' and src.get('docker'):
        _say(f'image {name} is not here yet: pulling {src["docker"]} ({_gb(status["size"])}) with {kind}, once', progress)
        _oci_space(kind, exe, size, progress=progress)
        argv = [exe, 'pull', src['docker']]
        if size and progress:      # one progress line, not the engine's per-layer lines
            _native_pull(argv, size, locks, f'image {name}')
        else:
            _run(argv, f'{kind} pull', locks=locks)
    elif kind != 'apptainer' and src.get('oci_url'):
        checksum = src.get('oci_sha256', '')
        if not re.fullmatch(r'[0-9a-f]{64}', checksum):
            raise FetchError(f'image {name}: images.yaml needs the archive checksum oci_sha256')
        archive = config.images() / f'.{name}.{checksum}.oci.tar.gz'
        _say(f'image {name} is not here yet: downloading the archive ({_gb(status["size"])}) '
             f'and loading it with {kind}, once', progress)
        _oci_space(kind, exe, size, archive, progress)
        download(src['oci_url'], archive, checksum, progress, size=size, setting=_MOVE_IMAGES, label=f'image {name}')
        try:
            said = _run([exe, 'load', '--input', str(archive)], f'{kind} load', locks=locks, capture=True)
        finally:
            archive.unlink(missing_ok=True)
        _record_loaded(name, exe, identity(name), said)
    elif kind != 'apptainer' and src.get('build'):
        _say(f'image {name} is not here yet: building it from {src["build"]} with {kind} as {where}, once', progress)
        _run([exe, 'build', '-f', str(config.assets() / src['build']), '-t', where, str(config.assets())],
             f'{kind} build', locks=locks)
    elif kind == 'apptainer' and src.get('url'):
        _say(f'image {name} is not here yet: downloading {src["url"]} ({_gb(rec.get("size"))}) into {where}, once',
             progress)
        download(src['url'], Path(where), rec['sha256'], progress, size=size, setting=_MOVE_IMAGES, label=f'image {name}')
        Path(f'{where}.origin.json').write_text(json.dumps({'identity': identity(name), 'url': src['url'],
                                                            'size': Path(where).stat().st_size}) + '\n')
    elif kind == 'apptainer' and src.get('docker'):
        _say(f'image {name} is not here yet: pulling {src["docker"]} ({_gb(status["size"])} to download) and '
             f'converting it to {where} with apptainer, once', progress)
        # The layers go to a cache of this image under the images folder, not ~/.apptainer/cache: a pull stopped
        # halfway resumes from them, and once the SIF is made they are removed (they held a second copy of the image,
        # 1.3 GB for a 0.7 GB SIF, where neither hic nor the user looked for it).
        part, tmp = Path(f'{where}.part'), config.images() / '.tmp'
        cache = tmp / f'{name}.cache'
        if size and size >= LARGE_DOWNLOAD:
            _space(tmp.parent, size, max(5 * size, size + 2 * rec['size']), _MOVE_IMAGES, progress)
        cache.mkdir(parents=True, exist_ok=True)
        _run([exe, 'pull', '--force', str(part), f'docker://{src["docker"]}'], 'apptainer pull',
             env={**os.environ, 'APPTAINER_TMPDIR': str(tmp), 'APPTAINER_CACHEDIR': str(cache)}, locks=locks,
             transfer=(cache, size) if progress and size and size >= LARGE_DOWNLOAD else None)
        Path(f'{where}.origin.json').write_text(json.dumps({'identity': identity(name), 'docker': src['docker'],
                                                            'sha256': file_digest(part, 'sha256'),
                                                            'size': part.stat().st_size}) + '\n')
        part.rename(where)
        shutil.rmtree(cache, ignore_errors=True)
    else:
        raise FetchError(f'image {name} is not at {where} and images.yaml gives no source it can be fetched from with '
                         f'{kind}; copy the registered file (sha256 {rec.get("sha256")}) there')


_LAYER_PROGRESS = re.compile(
    r'([0-9a-f]{12,64}): Downloading.*?([\d.]+)\s*([KMGT]?i?B)\s*/\s*[\d.]+\s*[KMGT]?i?B', re.I)
_LAYER_STATUS = re.compile(r'^[0-9a-f]{12,64}: ')
_ANSI = re.compile(r'\x1b\[[\d;?]*[A-Za-z]')


class Progress:
    """The one progress line of a transfer: `<label>: 45% of 1.0 GB, 12.3 MB/s, about 40 s left`. On a terminal it is
    rewritten in place (at most once a second) and ended by done(); elsewhere (a log file, an agent's shell) it is
    printed once at each tenth. The rate counts the bytes of this run only (a resumed download starts at `have`)."""

    def __init__(self, label, total, have=0, show=True):
        self.label, self.total, self.show = label, total, show and bool(total)
        self.start = self.last = time.monotonic()
        self.mark, self.tenth, self.drawn = have, (have * 10 // total if total else 0), False
        self.tty = sys.stderr.isatty()

    def update(self, have):
        if not self.show:
            return
        now = time.monotonic()
        tenth = min(have * 10 // self.total, 10)
        if self.tty:
            if now - self.last < 1 and have < self.total:
                return
        elif tenth <= self.tenth:
            return
        self.tenth, self.last = tenth, now
        rate = (have - self.mark) / (now - self.start) if now > self.start else 0
        text = f'  {self.label}: {min(100, have * 100 // self.total)}% of {_gb(self.total)}'
        if rate > 0:
            text += f', {rate / 1e6:.1f} MB/s'
            if have < self.total:
                left = max(1, round((self.total - have) / rate))
                text += f', about {left} s left' if left < 120 else f', about {round(left / 60)} min left'
        if self.tty:
            print(f'\rhicrun: {text}\033[K', end='', file=sys.stderr, flush=True)
            self.drawn = True
        else:
            _say(text)

    def done(self):
        """End the line on a terminal (before any other output, and at the end)."""
        if self.drawn:
            print(file=sys.stderr, flush=True)
            self.drawn = False


def _native_pull(argv, total, locks, label='image pull'):
    # Docker emits byte counts only when stdout is a terminal. Podman can still report native layer status.
    master, terminal = os.openpty()
    have = {}
    shown = Progress(label, total)
    try:
        with subprocess.Popen(argv, stdout=terminal, pass_fds=locks) as child:
            os.close(terminal)
            terminal = None
            with os.fdopen(master, 'r', errors='replace', newline=None) as stream:
                master = None
                try:
                    for line in stream:
                        line = _ANSI.sub('', line).strip()     # Docker moves the cursor between layer lines
                        if layer := _LAYER_PROGRESS.search(line):
                            amount, unit = layer[2], layer[3].upper()
                            power = ' KMGT'.find(unit[0]) if unit != 'B' else 0
                            have[layer[1]] = float(amount) * (1024 if 'I' in unit else 1000) ** power
                            shown.update(min(int(sum(have.values())), total))
                        elif line and not _LAYER_STATUS.match(line):    # per-layer states are what the line sums
                            shown.done()
                            _say(f'  {line}')
                except OSError as exc:
                    if exc.errno != errno.EIO:
                        raise
            code = child.wait()
    finally:
        shown.done()
        for fd in (master, terminal):
            if fd is not None:
                os.close(fd)
    if code:
        raise FetchError(f'container pull failed (exit {code}): {" ".join(argv)}. {_ENGINE_HINT}')


def _cached_bytes(cache):
    total = 0
    for path in cache.glob('cache/blob/blobs/sha256/*'):
        try:
            total += path.stat().st_size
        except FileNotFoundError:
            pass   # the native pull renamed a completed layer between listing and stat
    return total


_ENGINE_HINT = 'hic doctor checks the engine and its settings'


def _run(argv, what, env=None, locks=(), transfer=None, capture=False):
    """Run an engine command; with capture its output (stdout and stderr) is returned instead of shown."""
    said = ''
    if capture:
        got = subprocess.run(argv, env=env, pass_fds=locks, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                             text=True, errors='replace')
        code, said = got.returncode, got.stdout
    elif transfer is None:
        code = subprocess.run(argv, env=env, pass_fds=locks).returncode
    else:
        cache, total = transfer
        shown = Progress(what, total, _cached_bytes(cache))
        with subprocess.Popen(argv, env=env, pass_fds=locks) as child:
            while True:
                try:
                    code = child.wait(timeout=3)
                    break
                except subprocess.TimeoutExpired:
                    shown.update(min(_cached_bytes(cache), total))
        shown.done()
    if code:
        tail = ' '.join(said.strip().splitlines()[-3:])
        raise FetchError(f'{what} failed (exit {code}): {" ".join(map(str, argv))}' + (f': {tail}' if tail else '')
                         + f'. {_ENGINE_HINT}')
    return said


class _Redirects(urllib.request.HTTPRedirectHandler):
    """Follows 308 as well (OSF answers with it; urllib before Python 3.11 does not follow it)."""
    def http_error_308(self, req, fp, code, msg, headers):
        return self.http_error_302(req, fp, code, msg, headers)

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        if code == 308:
            code = 307
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def public_url(value):
    """An HTTP(S) source address that can be shared in a replay bundle."""
    parsed = urllib.parse.urlsplit(value)
    if (parsed.scheme not in {'http', 'https'} or not parsed.hostname or parsed.username or parsed.password
            or any(c.isspace() for c in value) or any(
                re.search(r'token|signature|secret|passw|credential|api[_-]?key|^sig$', key, re.I)
                for key, _ in urllib.parse.parse_qsl(parsed.query))):
        raise ValueError('give a public HTTP(S) URL without credentials')
    return value


def file_digest(path, algorithm):
    with path.open('rb') as handle:
        return stream_digest(handle, algorithm)


def stream_digest(handle, algorithm):
    h = hashlib.new(algorithm)
    while block := handle.read(1 << 22):
        h.update(block)
    return h.hexdigest()


def download(url, dest, sha256=None, progress=True, *, size=None, md5=None, overhead=0,
             setting='Choose a larger destination.', label=None):
    """Resume through dest.part and check the transfer size and supplied checksum before promoting the file. The
    progress line names `label` (default the file name)."""
    part = dest.with_name(dest.name + '.part')
    have = part.stat().st_size if part.exists() else 0
    if (size or 0) + overhead >= LARGE_DOWNLOAD:
        _space(dest.parent, size, max(0, (size or 0) - have) + overhead, setting, progress)
    request = urllib.request.Request(url, headers={'Range': f'bytes={have}-'} if have else {})
    algorithm, expected = ('sha256', sha256) if sha256 else ('md5', md5)
    try:
        response = urllib.request.build_opener(_Redirects).open(request, timeout=_timeout())
    except urllib.error.HTTPError as exc:
        if exc.code != 416 or not have:
            raise
        with exc:
            match = re.fullmatch(r'bytes \*/(\d+)', exc.headers.get('Content-Range', ''))
        full_size = size if size is not None else (int(match[1]) if match else None)
        valid_size = full_size is None or have == full_size
        if valid_size and (file_digest(part, algorithm) == expected if expected else full_size is not None):
            part.replace(dest)
            return dest
        part.unlink()
        raise FetchError(f'{url}: discarded an invalid partial download. Retry the download.') from exc
    with response as answer:
        content_length = answer.headers.get('Content-Length')
        response_size = int(content_length) if content_length is not None else None
        total = ((have if answer.status == 206 else 0) + response_size
                 if response_size is not None else size)
        if total and total + overhead >= LARGE_DOWNLOAD and (total != size or have and answer.status != 206):
            _space(dest.parent, total, total - have + overhead, setting, progress)
        if answer.status != 206:
            have = 0
        shown = Progress(label or dest.name, total, have, progress)
        try:
            with open(part, 'ab' if have else 'wb') as out:
                while block := answer.read(1 << 22):
                    have += out.write(block)
                    shown.update(have)
        finally:
            shown.done()
    if total is not None and have != total:
        if have > total:
            part.unlink()
        raise FetchError(f'{url}: received {have} bytes, expected {total}')
    if size is not None and have != size:
        part.unlink()
        raise FetchError(f'{url}: received {have} bytes, expected {size}; the download was removed')
    if expected:
        actual = file_digest(part, algorithm)
        if actual != expected:
            part.unlink()
            raise FetchError(f'{url}: {algorithm} {actual}, not the registered {expected}; the download was removed')
    part.rename(dest)
    return dest


# Copies of public upstream files on the project portal, tried first because the upstream servers are slow at times (the
# example maps from OSF, the mm10 genome from UCSC: 4 minutes apart between two clean-home runs, 12-08). The bytes are
# the upstream's, checked by the md5 given here; an unreachable or wrong copy falls back to the upstream URL. A copy's
# own URL, given as it is (the example maps of docs/your-data.md), falls back the same way.
PORTAL_DATA = 'https://hicagent.japaneast.cloudapp.azure.com/data'
UCSC = 'https://hgdownload.soe.ucsc.edu/goldenPath'
MIRRORS = {   # upstream url: (copy on the portal, md5)
    f'{UCSC}/mm10/bigZips/mm10.fa.gz': (f'{PORTAL_DATA}/ucsc/mm10/mm10.fa.gz', 'db005b65828db31735f384e4c5787be5'),
    f'{UCSC}/mm10/database/gap.txt.gz': (f'{PORTAL_DATA}/ucsc/mm10/gap.txt.gz', '83194c1efe4d65e89c919bf06e0f7900'),
    'https://osf.io/u75pd/download': (f'{PORTAL_DATA}/demo/dRAD21_UT.mm10.mapq_30.mcool',
                                      '2ff91a7def1a9dd3e1f9b62d89d579a7'),
    'https://osf.io/5xaut/download': (f'{PORTAL_DATA}/demo/dRAD21_IAA.mm10.mapq_30.mcool',
                                      '40087388c443aae19110fdf099738c06'),
}


def download_mirrored(url, dest, progress=True, *, md5=None, **kwargs):
    """download(url, dest, ...) from its copy on the portal (MIRRORS) when there is one, else, or when the copy fails,
    from the upstream. A copy is checked by md5 (the caller's, or the one MIRRORS pins); `url` may be the upstream or
    the copy itself."""
    upstream = next((up for up, (copy, _) in MIRRORS.items() if copy == url), url)
    copy, pinned = MIRRORS.get(upstream, (None, None))
    if copy and (md5 or pinned):
        try:
            return download(copy, dest, progress=progress, md5=md5 or pinned, **kwargs)
        except (FetchError, OSError) as exc:
            _say(f'{copy} failed ({exc}); downloading from {upstream} instead', progress)
    return download(upstream, dest, progress=progress, md5=md5 or (pinned if upstream != url else None), **kwargs)


def read_mirrored(url):
    """The bytes at url, from its copy on the portal first (MIRRORS; md5-checked when one is pinned)."""
    copy, pinned = MIRRORS.get(url, (None, None))
    for source in ([copy] if copy else []) + [url]:
        try:
            with urllib.request.urlopen(source, timeout=_timeout()) as answer:
                body = answer.read()
        except OSError:
            if source == url:
                raise
            continue
        if source == url or not pinned or hashlib.md5(body).hexdigest() == pinned:
            return body
    raise FetchError(f'{url}: unreachable')   # not reached: the upstream raises or returns


def setup_images(names=None, dry_run=False, progress=True):
    """`hic setup images`: make the named images (all when none) ready, or with dry_run list them (state, size,
    source) and fetch nothing. Returns the listing."""
    rows = [image_status(n) for n in (names or catalog.images())]
    todo = [r for r in rows if not r['present']]
    found = engine.detect()
    lines = [f'engine: {found["engine"] or "none (hic doctor)"} {found["version"] or ""}'.rstrip()
             + (f'; images root {config.images()}' if found['engine'] in (None, 'apptainer') else '')]
    lines += [f'  {r["name"]:<32} {"present" if r["present"] else "to fetch":<9} {_gb(r["size"]):>8}  {r["source"]}'
              + (f'  [{r["note"]}]' if r['note'] else '') for r in rows]
    lines.append(f'{len(todo)} to fetch, {_gb(sum(r["size"] or 0 for r in todo))} in all' if todo else 'all present')
    text = '\n'.join(lines) + '\n'
    if dry_run or not todo:
        return text
    print(text, end='', flush=True)
    for r in todo:
        ensure_image(r['name'], progress)
    return f'{len(rows)} images ready\n'


# ------------------------------------------------------------------------------------------------------ references

# the assemblies prepared on first use: the UCSC genome FASTA and the centromere intervals the arms are cut at,
# (species, url, kind, pad): 'models' = the span of a chromosome's UCSC centromere model rows, 'gap' = the centromere
# rows of the UCSC gap table, widened by pad bases per side. hg38 is the model span widened by 1 Mb (the centromere
# table the registered hg38 arms.tsv was cut at; equal on all 24 chromosomes); hg19 the gap rows as given (its
# registered arms.tsv). The mouse assemblies follow hg19's rule.
REFERENCE_SOURCES = {
    'hg38': ('Homo sapiens', f'{UCSC}/hg38/database/centromeres.txt.gz', 'models', 1_000_000),
    'hg19': ('Homo sapiens', f'{UCSC}/hg19/database/gap.txt.gz', 'gap', 0),
    'mm10': ('Mus musculus', f'{UCSC}/mm10/database/gap.txt.gz', 'gap', 0),
    'mm39': ('Mus musculus', f'{UCSC}/mm39/database/gap.txt.gz', 'gap', 0),
}
MADE_BY = 'hicrun.fetch.ensure_references'
REFERENCE_TABLES = ('genome.fa.fai', 'chrom.tsv', 'arms.tsv', 'reference.yaml')
FASTA_SPACE = {'hg38': 3_400_000_000, 'hg19': 3_400_000_000, 'mm10': 2_900_000_000, 'mm39': 2_900_000_000}
_MAIN = re.compile(r'^chr([0-9]+|X|Y|M)$')     # kept: chr1..chrN, chrX, chrY, chrM (no alt, random, Un, fix)
GC_IMAGE = 'hicagent-assets'     # bioframe 0.8.0, as the image the registered tables were made in


def references_status(assembly):
    """{assembly, root, files, missing, gc}: what <references root>/<assembly>/ holds of what ensure_references makes,
    and the bin sizes of its GC tables."""
    root = config.references() / str(assembly)
    have = sorted(p.name for p in root.glob('*')) if root.is_dir() else []
    return {'assembly': str(assembly), 'root': str(root), 'files': have,
            'missing': [w for w in REFERENCE_TABLES
                        if w not in have],
            'gc': sorted(int(p.split('.')[1]) for p in have if re.fullmatch(r'gc\.\d+\.parquet', p))}


def centromere_intervals(lines, kind):
    """{chrom: (start, end)} from UCSC rows: 'models' (centromeres.txt: bin, chrom, start, end, name; the span of a
    chromosome's rows) or 'gap' (gap.txt: its rows of type centromere)."""
    found = {}
    for f in (line.split('\t') for line in lines):
        if kind == 'models' or (len(f) > 7 and f[7] == 'centromere'):
            lo, hi = found.get(f[1], (int(f[2]), int(f[3])))
            found[f[1]] = (min(lo, int(f[2])), max(hi, int(f[3])))
    return found


def arms(sizes, intervals, pad=0):
    """Rows (chrom, start, end, name) of the arms: left ('<chrom>_p') and right ('<chrom>_q') of each chromosome's
    centromere interval widened by pad per side, the interval excluded. A chromosome with no interval (chrM) has no
    row, as in the registered arms tables."""
    rows = []
    for chrom, length in sizes.items():
        if chrom in intervals:
            start, end = max(0, intervals[chrom][0] - pad), min(length, intervals[chrom][1] + pad)
            rows += ([(chrom, 0, start, f'{chrom}_p')] if start > 0 else []) + \
                ([(chrom, end, length, f'{chrom}_q')] if end < length else [])
    return rows


def managed_reference(root):
    """Identify hicrun-generated reference folders, including downloads still in progress."""
    import yaml

    marker = root / 'reference.yaml'
    if not marker.is_file():
        return False
    try:
        record = yaml.safe_load(marker.read_text())
    except yaml.YAMLError:
        return False
    assembly = record.get(root.name) if isinstance(record, dict) else None
    return isinstance(assembly, dict) and assembly.get('made_by') == MADE_BY


def _start_reference(root, receipt):
    # Publish the folder and its ownership receipt together.
    root.parent.mkdir(parents=True, exist_ok=True)
    with (root.parent / f'.{root.name}.lock').open('a') as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        if not root.exists() and not root.is_symlink():
            with tempfile.TemporaryDirectory(prefix=f'.{root.name}-', dir=root.parent) as scratch:
                staged = Path(scratch) / root.name
                staged.mkdir()
                (staged / 'reference.yaml').write_text(receipt)
                staged.rename(root)


def _timeout():
    """Seconds a download waits for the server (the download_timeout setting, hic settings; default 120)."""
    from hicrun import settings
    return settings.get('download_timeout')


def _fasta_md5(url):
    directory, name = url.rsplit('/', 1)
    with urllib.request.urlopen(directory + '/md5sum.txt', timeout=_timeout()) as answer:
        for line in answer.read().decode().splitlines():
            parts = line.split()
            if len(parts) == 2 and parts[1].lstrip('*') == name and re.fullmatch(r'[0-9a-f]{32}', parts[0]):
                return parts[0]
    raise FetchError(f'{url}: no checksum in the upstream md5sum.txt')


def ensure_references(assembly, progress=True, *, require_fasta=False):
    """Prepare a managed UCSC reference folder while leaving manually managed folders read-only."""
    import yaml

    assembly, root = str(assembly), config.references() / str(assembly)

    def ready():
        return not references_status(assembly)['missing'] and (not require_fasta or (root / 'genome.fa').is_file())

    if managed_reference(root) and ready():
        return root
    if assembly not in REFERENCE_SOURCES:
        raise FetchError(f'no references for assembly {assembly} at {root}, and hicrun prepares only '
                         f'{", ".join(REFERENCE_SOURCES)}: register genome_fasta (with .fai), or put genome.fa, '
                         'genome.fa.fai and arms.tsv there')
    species, cen_url, kind, pad = REFERENCE_SOURCES[assembly]
    fasta_url = f'{UCSC}/{assembly}/bigZips/{assembly}.fa.gz'
    receipt = {'species': species, 'coordinate_system': '0-based half-open', 'made_by': MADE_BY,
               'fasta': fasta_url, 'arms': f'{cen_url} ({kind}), widened by {pad} bp per side'}
    if not root.exists():
        _start_reference(root, yaml.safe_dump({assembly: receipt}, sort_keys=False))
    if not managed_reference(root):
        missing = set(references_status(assembly)['missing']) | {'hicrun-owned reference.yaml'}
        missing.discard('reference.yaml')
        if not (root / 'genome.fa').is_file():
            missing.add('genome.fa')
        raise FetchError(f'references at {root} are manually managed. Missing {", ".join(sorted(missing))}. '
                         'Use a separate references root to prepare UCSC references.')
    with _fetch_lock(root / '.lock', f'references for {assembly}', progress) as lock:
        if ready():
            return root
        if lock is None:
            raise FetchError(f'references for {assembly}: the earlier fetch did not finish. '
                             f'Retry with hic setup references {assembly}')
        fasta = root / 'genome.fa'
        if not fasta.is_file() or not Path(f'{fasta}.fai').is_file():
            _say(f'references for {assembly} are not here yet: making them in {root}, once', progress)
            raw = root / '.source.fa.gz'
            expected = MIRRORS.get(fasta_url, (None, None))[1] or _fasta_md5(fasta_url)
            setting = 'Set references: in the hicrun config or HICRUN_REFERENCES to a folder with more room.'
            if raw.is_file() and file_digest(raw, 'md5') != expected:
                raw.unlink()
            if raw.is_file():
                _space(root, raw.stat().st_size, FASTA_SPACE[assembly], setting, progress)
            else:
                download_mirrored(fasta_url, raw, md5=expected, progress=progress, overhead=FASTA_SPACE[assembly],
                                  setting=setting)
            _say(f'unpacking the main chromosomes into {fasta.name} (a minute or two, no progress lines)', progress)
            try:
                _main_fasta(raw, fasta)
            except (OSError, EOFError):
                raw.unlink()
                raise
            raw.unlink()
        if not references_status(assembly)['missing']:
            return root
        sizes = {f[0]: int(f[1]) for f in (line.split('\t') for line in Path(f'{fasta}.fai').read_text().splitlines())}
        (root / 'chrom.tsv').write_text('chrom\tstart\tend\tname\n' + ''.join(f'{c}\t0\t{n}\t{c}\n'
                                                                            for c, n in sizes.items()))
        rows = arms(sizes, centromere_intervals(gzip.decompress(read_mirrored(cen_url)).decode().splitlines(), kind),
                    pad)
        receipt.update(made=time.strftime('%Y-%m-%dT%H:%M:%S%z'),
                       nuclear_chromosomes=[c for c in sizes if c != 'chrM'])
        marker_part = root / 'reference.yaml.part'
        marker_part.write_text(yaml.safe_dump({assembly: receipt}, sort_keys=False))
        marker_part.replace(root / 'reference.yaml')
        arms_part = root / 'arms.tsv.part'
        arms_part.write_text('chrom\tstart\tend\tname\n' + ''.join('\t'.join(map(str, r)) + '\n' for r in rows))
        arms_part.replace(root / 'arms.tsv')
    return root


def _main_fasta(source, fasta):
    """The main chromosomes of a gzipped FASTA, lines as given, and its .fai (name, length, offset, bases, bytes) in the
    order chr1..chrN, chrX, chrY, chrM (UCSC's file is in text order: chr1, chr10, ...); the bins, chrom.tsv and arms
    follow the .fai, as in the registered tables."""
    index, keep, offset = [], False, 0
    with gzip.open(source, 'rb') as src, open(f'{fasta}.part', 'wb') as out:
        for line in src:
            if line.startswith(b'>'):
                name = line[1:].split()[0].decode()
                keep = bool(_MAIN.match(name))
                if keep:
                    offset += out.write(f'>{name}\n'.encode())
                    index.append([name, 0, offset, None, None])
            elif keep:
                entry = index[-1]
                if entry[3] is None:
                    entry[3:] = [len(line.rstrip(b'\n')), len(line)]
                entry[1] += len(line.rstrip(b'\n'))
                offset += out.write(line)
    Path(f'{fasta}.part').rename(fasta)
    rank = {'X': 1000, 'Y': 1001, 'M': 1002}
    index.sort(key=lambda e: rank.get(e[0][3:]) or int(e[0][3:]))
    Path(f'{fasta}.fai').write_text(''.join('\t'.join(map(str, e)) + '\n' for e in index))


def ensure_gc(assembly, resolution, progress=True, *, root=None):
    """<root>/<assembly>/gc.<bin>.parquet (with bins.<bin>.parquet), computed on first use from genome.fa
    in GC_IMAGE by _gc_table.py. Returns its path."""
    given_root = root is not None
    root = Path(root) if given_root else ensure_references(assembly, progress)
    resolution = int(resolution)
    out = root / f'gc.{resolution}.parquet'
    while not out.is_file():
        if not given_root:
            ensure_references(assembly, progress, require_fasta=True)
        elif not (root / 'genome.fa').is_file():
            raise FetchError(f'no genome.fa in {root} to compute the GC table of {assembly} at {resolution} bp')
        with (root / '.lock').open('a') as lock:
            fcntl.flock(lock, fcntl.LOCK_EX)
            if out.is_file() or not (root / 'genome.fa').is_file():
                continue
            _say(f'computing the GC table of {assembly} at {resolution} bp in {GC_IMAGE}, once', progress)
            # the helper goes as an argument, not a bind of this install: under Docker from a container (the
            # Dockerfile's form) the host daemon would look for the launcher's private path on the host
            script = Path(__file__).with_name('_gc_table.py').read_text()
            argv = engine.run_argv(ensure_image(GC_IMAGE, progress),
                                   [record(GC_IMAGE)['python'], '-u', '-c', script, root / 'genome.fa', resolution,
                                    root], write=[root], workdir=root,
                                   env={'OPENBLAS_NUM_THREADS': 1, 'NUMBA_CACHE_DIR': '/tmp/numba',
                                        'MPLCONFIGDIR': '/tmp/mpl', 'PYTHONDONTWRITEBYTECODE': 1})
            got = subprocess.run(argv, capture_output=True, text=True)
            if got.returncode or not out.is_file():
                raise FetchError(f'the GC table of {assembly} at {resolution} bp could not be computed (exit '
                                 f'{got.returncode}): {got.stderr.strip()[-1500:]}')
    return out


def prepare_references(assembly, kinds, resolution=None, progress=True):
    """What a call needs of the references root, made before it binds the tables (measure_inputs.references): an assembly of
    REFERENCE_SOURCES with no folder yet is prepared. Use a fallback assembly in place unless a requested GC
    table is missing: if the fallback folder was made by hicrun, has genome.fa (+ .fai) and is writable, compute the
    missing GC table there; otherwise prepare the assembly and table together in the primary root and note that the
    fallback folder is no longer read for that assembly. A manually managed primary folder is left as it is. Nothing
    in a plan-only session. Returns notes for the call."""
    assembly, root = str(assembly or ''), config.references() / str(assembly or '')
    if assembly not in REFERENCE_SOURCES or config.plan_only() or not {'gc', 'arms'} & set(kinds):
        return []
    selected = config.reference_folder(assembly)
    gc = f'gc.{int(resolution)}.parquet' if 'gc' in kinds and resolution else None
    if selected != root and (not gc or (selected / gc).is_file()):
        return []
    if (selected != root and gc and managed_reference(selected)
            and (selected / 'genome.fa').is_file() and (selected / 'genome.fa.fai').is_file()
            and ('arms' not in kinds or (selected / 'arms.tsv').is_file())
            and os.access(selected, os.W_OK)):
        ensure_gc(assembly, resolution, progress, root=selected)
        return [f'the GC table of {assembly} at {int(resolution)} bp was computed from '
                f'{selected / "genome.fa"} in {selected}']
    notes = []
    shadowed = selected if selected != root and selected.exists() else None
    made = managed_reference(root)
    if not root.exists() or made and references_status(assembly)['missing']:
        ensure_references(assembly, progress)
        note = f'references for {assembly} were prepared from UCSC in {root} (its reference.yaml says from what)'
        if shadowed is not None:
            note += f'; {shadowed} is no longer read for {assembly}'
        notes.append(note)
        made = True
    if made and gc and not (root / gc).is_file():
        ensure_gc(assembly, resolution, progress)
        notes.append(f'the GC table of {assembly} at {int(resolution)} bp was computed in {root}')
    return notes
