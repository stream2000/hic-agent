"""Run one recipe job in its registered image, and many in parallel. One job = one image + one script + one job.json.
The script runs as `<interpreter> <recipe> job.json`: images.yaml `interpreter:` (an argv, e.g. [Rscript]) when the
image sets it, else `<python> -u`.

The job folder is named by the content of the job (recipe source, image, inputs' path/size/mtime, params,
references): the same job asked twice in one work folder is answered from the folder (`reused: true` in the ledger),
a changed input or parameter is a new folder. Nothing is shared between work folders.

Progress: while a `run_many` call still has jobs running after PROGRESS_SECONDS (60 s; HICRUN_PROGRESS_SECONDS, 0 = off),
it prints one line per interval to stderr: jobs done and running, and for the longest-running jobs their minutes and the
last line of their log (or that they wait for the same job in another process). Calls that finish sooner print nothing.
Progress is not part of a job: it changes no key, folder or result. `hic wait` (wait below) reads the job folders of
the work folder (result.json, the held .lock, job.json, log.txt) and returns when one changes, for calls running in
another process.

GPU: when HICRUN_GPU (or `gpu:` in the config file) names a CUDA device (an index such as 0, or a GPU UUID) and a measure's `cost: {gpu: ...}` asks
for one (`optional`, or `{when: <clause or list of clauses>}`, a clause {<param>: <value or list>, without: [<input>]}
matched against the job's parameters and inputs: a job runs on the device when any clause matches), its jobs run with
`--nv` and that device as CUDA_VISIBLE_DEVICES, one job per device at a time on this machine (a lock file per device in
~/.cache/hicrun/locks, the same for every session of the user whatever its TMPDIR; the old engine's rule), and job.json
says `backend: cuda`. A job that does not match (e.g. loop_calls reading registered calls) has no device: no lock, no
backend in its key. The backend is part of the job key (the old reuse key had it; HiCCUPS on the GPU and on the CPU differ
in a few calls at the FDR edge); the device is not."""
import contextvars
import fcntl
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from pathlib import Path

from hicrun import catalog, config, ledger

APPTAINER = shutil.which('apptainer') or '/usr/bin/apptainer'
THREADS = ('OPENBLAS_NUM_THREADS', 'OMP_NUM_THREADS', 'MKL_NUM_THREADS', 'NUMEXPR_NUM_THREADS')
PROGRESS_SECONDS = 60
_PROGRESS = contextvars.ContextVar('hicrun_progress', default=None)


@dataclass
class JobResult:
    label: str
    folder: Path
    tables: dict
    files: dict
    facts: dict
    notes: list
    seconds: float
    reused: bool
    error: str = ''
    ledger_id: str = ''
    extra: dict = field(default_factory=dict)

    def table(self, name):
        return Path(self.tables[name])


def _file_identity(value):
    path = str(value).split('::', 1)[0]
    try:
        st = os.stat(path)
        return [path, st.st_size, st.st_mtime_ns]
    except OSError:
        return [path, None, None]


def _paths_in(value):
    if isinstance(value, dict):
        for v in value.values():
            yield from _paths_in(v)
    elif isinstance(value, (list, tuple)):
        for v in value:
            yield from _paths_in(v)
    elif isinstance(value, (str, Path)) and str(value).startswith('/'):
        path = str(value).split('::', 1)[0]
        if os.path.exists(path):
            yield path


def image_of(name):
    record = catalog.images()[name]
    path = config.images() / record['local']
    if not path.is_file():
        raise FileNotFoundError(f'image {name} is not at {path} (images root {config.images()}); its registered sha256 '
                                f'is {record["sha256"]}')
    if record.get('size') and path.stat().st_size != record['size']:
        raise ValueError(f'image {path} has size {path.stat().st_size}, not the registered {record["size"]}')
    return path, record


def interpreter(record):
    """The argv that runs a recipe in an image: images.yaml `interpreter:` (a list, e.g. [Rscript] for an R-only
    image) when the image sets it, else [<python>, -u]. The recipe path and job.json follow it."""
    given = record.get('interpreter')
    if given:
        return [str(x) for x in (given if isinstance(given, list) else [given])]
    return [record['python'], '-u']


def _helpers(recipe):
    """The set's `_*.py` helpers the recipe imports, transitively (only these enter the job key).
    A recipe in another language (e.g. an .R file run by `interpreter:`) imports no Python helpers."""
    import ast
    if recipe.suffix != '.py':
        return []
    seen, todo = {}, [recipe]
    while todo:
        tree = ast.parse(todo.pop().read_text())
        for node in ast.walk(tree):
            names = [a.name for a in node.names] if isinstance(node, ast.Import) else \
                [node.module] if isinstance(node, ast.ImportFrom) and node.module else []
            for name in names:
                path = recipe.parent / f'{name.split(".")[0]}.py'
                if name.startswith('_') and path.is_file() and path.name not in seen:
                    seen[path.name] = path
                    todo.append(path)
    return [seen[k] for k in sorted(seen)]


# Heavy steps (user decision 11-27, an exception, not a rule for other recipes): the key holds a hand-kept version
# instead of the recipe and helper sources, so an edit of a shared helper the step does not use converts nothing again.
# Bump the version whenever the step's output would change for some parameters.
# loop_calls (genome-wide HiCCUPS, hours per map on the CPU) since 11-27: version 1 = the recipe as of assets t3/light-runtime
# after the loop-calls fix round (hiccups, dots and registered routes).
# site_pairs (site_pair_contacts: every chromosome of every map read for millions of windows, over 3 hours for one
# default call on two 5 kb maps) since 11-27: version 1 = site_pairs.py of assets 066a433c..ae6364eb (sha256 c5dc70c2...);
# it covers site_pairs.py, _sites.py, _motifs.py and the _loops pileup primitives it imports (REQUESTS-domains R8).
HEAVY = {'hic_to_cool.py': 1, 'loop_calls.py': 1, 'site_pairs.py': 1}


def gpu_device(measure, params, inputs=None):
    """The CUDA device a job of `measure` runs on, or None: HICRUN_GPU when the measure's cost asks for a device
    (`gpu: optional`, or `gpu: {when: clause or [clauses]}`: a clause {param: value or [values], without: [input names]}
    matches when every parameter has one of its values and none of the `without` inputs is bound; any clause will do)."""
    device = config.gpu()
    if not device:
        return None
    try:
        kind, record = catalog.get(measure)
    except KeyError:
        return None
    want = (record.get('cost') or {}).get('gpu') if kind == 'measure' else None
    if isinstance(want, dict):
        clauses = want.get('when') or {}
        clauses = clauses if isinstance(clauses, list) else [clauses]
        bound = set(inputs or {})
        ok = any(all((not (set(v) & bound)) if k == 'without' else params.get(k) in (v if isinstance(v, list) else [v])
                     for k, v in clause.items()) for clause in clauses)
        return device if ok else None
    return device if want else None


def job_key(recipe, image_name, inputs, params, references, backend=None, nuclear_chromosomes=None,
            map_normalization=None):
    code = ({'heavy_version': HEAVY[recipe.name]} if recipe.name in HEAVY else
            {'recipe': hashlib.sha256(recipe.read_bytes()).hexdigest(),
             'helpers': {p.name: hashlib.sha256(p.read_bytes()).hexdigest() for p in _helpers(recipe)}})
    if backend:
        code['backend'] = backend
    if catalog.images()[image_name].get('interpreter'):
        # only an image that sets one: the keys of every other image stay as they were
        code['interpreter'] = interpreter(catalog.images()[image_name])
    identity = {**code,
                'image': catalog.images()[image_name]['sha256'],
                'inputs': json.loads(json.dumps(inputs, default=str)),
                'files': sorted(_file_identity(p) for p in set(_paths_in(inputs)) | set(_paths_in(references))),
                'params': params, 'references': {k: str(v) for k, v in references.items()}}
    if nuclear_chromosomes:
        # only a dataset that declares them (registration or reference.yaml): every other key stays as it was
        identity['nuclear_chromosomes'] = [str(c) for c in nuclear_chromosomes]
    if map_normalization not in (None, ''):
        # the same: only a sample whose registration says how its stored values are normalized
        identity['map_normalization'] = str(map_normalization)
    return hashlib.sha256(json.dumps(identity, sort_keys=True, default=str).encode()).hexdigest()[:16], identity


def _earlier_heavy(measure, recipe, identity, inputs, params, references, image_name):
    """A finished folder of the same heavy job under an older key, or None. Same inputs, parameters and references
    (job.json), and its result written after the input files last changed. A folder that records heavy_version and the
    image digest (job.json since 11-27) must match both and the input file identities. An older folder records
    neither; it counts as version 1 only when its recipe's _LEGACY_V1 rule says the current code writes the same output
    for it, and its log names the current image file, older than the result."""
    if recipe.name not in HEAVY:
        return None
    want = json.loads(json.dumps([inputs, params, {k: str(v) for k, v in references.items()}], default=str))
    paths = set(_paths_in(inputs)) | set(_paths_in(references))
    newest = max((os.stat(p).st_mtime for p in paths), default=0)
    found = []
    for old in (config.work() / 'jobs' / measure).glob('*/'):
        job, res = old / 'job.json', old / 'result.json'
        if not (job.is_file() and res.is_file()) or res.stat().st_mtime <= newest:
            continue
        try:
            j = json.loads(job.read_text())
        except ValueError:
            continue
        if [j.get('inputs'), j.get('params'), j.get('references', {})] != want:
            continue
        if j.get('backend') != identity.get('backend') or \
                j.get('nuclear_chromosomes') != identity.get('nuclear_chromosomes') or \
                j.get('map_normalization') != identity.get('map_normalization'):
            continue
        if 'heavy_version' in j:
            ok = (j['heavy_version'] == identity['heavy_version'] and j.get('image_sha256') == identity['image']
                  and sorted(map(list, j.get('files') or [])) == sorted(map(list, identity['files'])))
        else:
            ok = HEAVY[recipe.name] == 1 and _legacy_image(old, image_name, res) and \
                _LEGACY_V1[recipe.name](json.loads(res.read_text()), params, old)
        if ok:
            found.append((res.stat().st_mtime, old))
    return max(found)[1] if found else None


def _legacy_image(folder, image_name, result):
    """An older folder's log starts with the apptainer argv: it must name the current image file, older than the result."""
    try:
        path = config.images() / catalog.images()[image_name]['local']
        first = (folder / 'log.txt').open(errors='replace').readline()
        return str(path) in first.split() and path.stat().st_mtime < result.stat().st_mtime
    except (OSError, KeyError):
        return False


def _hic_to_cool_v1(result, params, folder=None):
    """Folders written before heavy_version: version 1 when the current hic_to_cool makes the same cooler. Juicer and raw
    modes have no ICE (the conversion and the carried columns are unchanged since the recipe began). ICE: only a
    genome-wide fit kept as is, whose weight column records max_iters (written by the current fallback rules,
    assets 9587eec8 on); its weights are bit-identical on the current uncompressed working copy. A cis-only fallback is not reused:
    it is now fitted on a cis-pixel copy, whose chunks differ, so its weights can differ in the last digits."""
    facts = result.get('facts') or {}
    if 'carried' not in facts:
        return False
    if params.get('normalization') in ('juicer', 'raw'):
        return True
    weight = facts.get('weight') or {}
    return (params.get('normalization') == 'ICE' and weight.get('max_iters') is not None and weight.get('cis_only') is False
            and 'genome_wide_balance' not in facts)


def _loop_calls_v1(result, params, folder=None):
    """Folders written before heavy_version: version 1 when they were called on the CPU by the HiCCUPS or dots route
    of the current recipe (its facts name the caller, the backend and the deduplication rule; earlier drafts did not)."""
    facts = result.get('facts') or {}
    return (facts.get('caller') in ('HiCCUPS', 'cooltools dots') and 'deduplication' in facts
            and (facts.get('caller') == 'cooltools dots' or facts.get('backend') == 'cpu'))


# Folders of site_pairs.py version 1 written before it was a heavy step. Its facts are the same in earlier drafts, so
# they prove nothing; the folder name does: the old key hashed the recipe and helper sources, and each key here was
# reproduced from site_pairs.py version 1 and committed helper versions (decompile-plan
# migration/golden/site_pair_contacts/heavy_v1/prove.py, prove.log).
_SITE_PAIRS_V1_KEYS = frozenset({'f5bc2598b9ffdf87'})


def _site_pairs_v1(result, params, folder=None):
    """Folders written before heavy_version: version 1 only when the folder's key is one reproduced from site_pairs.py
    version 1 (_SITE_PAIRS_V1_KEYS)."""
    return folder is not None and Path(folder).name.rsplit('-', 1)[-1] in _SITE_PAIRS_V1_KEYS


_LEGACY_V1 = {'hic_to_cool.py': _hic_to_cool_v1, 'loop_calls.py': _loop_calls_v1, 'site_pairs.py': _site_pairs_v1}


def _from_cache(measure, recipe, folder):
    """A heavy job that misses in the work folder is copied from the read-only cache (config.cache()) when the same
    folder (<measure>/<label>-<key>/) is finished there, then reused as usual. File times are kept: a later job that
    reads one of its files holds the file's mtime_ns in its key. result.json is copied last, so a partial copy is never
    taken for a finished job. Nothing else of the cache is read, so only the jobs asked for appear in the work folder."""
    cache = config.cache()
    if cache is None or recipe.name not in HEAVY:
        return False
    source = cache / measure / folder.name
    if not (source / 'result.json').is_file():
        return False
    shutil.copytree(source, folder, copy_function=shutil.copy2, dirs_exist_ok=True,
                    ignore=lambda d, names: ['result.json'] if Path(d) == source else [])
    shutil.copy2(source / 'result.json', folder / 'result.json')
    return True


def run_job(measure, label, recipe_name, inputs, params, references, cores=1, image_name='custardpy-3.6.1',
            context=None, nuclear_chromosomes=None, map_normalization=None):
    """nuclear_chromosomes: the dataset's nuclear chromosomes (Dataset.nuclear_chromosomes); map_normalization: how the
    sample's stored values are normalized (Sample.map_normalization, e.g. NONE). Each is passed to the recipe as the job
    field of that name, and is in the job key only when given."""
    recipe = config.assets() / 'recipes' / recipe_name
    device = gpu_device(measure, params, inputs)
    key, identity = job_key(recipe, image_name, inputs, params, references, backend='cuda' if device else None,
                            nuclear_chromosomes=nuclear_chromosomes, map_normalization=map_normalization)
    folder = config.work() / 'jobs' / measure / f'{label}-{key}'
    folder.mkdir(parents=True, exist_ok=True)
    progress = _PROGRESS.get()
    token = object()
    # one job folder per content: a second call of the same job (another process or thread) waits for the first and
    # reuses its result instead of writing into the same folder
    with open(folder / '.lock', 'w') as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            if progress:
                progress.begin(token, measure, label, folder, waiting=True)
            fcntl.flock(lock, fcntl.LOCK_EX)
        if progress:
            progress.begin(token, measure, label, folder)
        try:
            return _run_job_locked(measure, label, recipe, key, identity, folder, inputs, params, references, cores,
                                   image_name, context, recipe_name, device)
        finally:
            if progress:
                progress.end(token)
            fcntl.flock(lock, fcntl.LOCK_UN)


def _run_job_locked(measure, label, recipe, key, identity, folder, inputs, params, references, cores, image_name,
                    context, recipe_name, device=None):
    result_path = folder / 'result.json'
    started = time.time()
    if not result_path.exists():
        _from_cache(measure, recipe, folder)
    earlier = None if result_path.exists() else _earlier_heavy(measure, recipe, identity, inputs, params, references,
                                                               image_name)
    if result_path.exists() or earlier:
        source = earlier or folder
        result = json.loads((source / 'result.json').read_text())
        entry = ledger.append(kind='job', measure=measure, label=label, key=key, folder=str(source), reused=True,
                              **({'reused_earlier_folder': True} if earlier else {}),
                              params=params, inputs=inputs, context=context or {})
        return JobResult(label, source, result['tables'], result.get('files', {}), result['facts'], result['notes'],
                         0.0, True, ledger_id=entry['id'])
    tmp = folder / 'tmp'
    tmp.mkdir(parents=True, exist_ok=True)
    job = {'format': 1, 'measure': measure, 'label': label, 'inputs': inputs, 'params': params,
           'references': {k: str(v) for k, v in references.items()}, 'nproc': cores, 'out_dir': str(folder / 'out'),
           'tmp': str(tmp), 'result': str(folder / 'result.partial.json'),
           'image_sha256': identity['image'], 'files': identity['files'],
           **({'heavy_version': identity['heavy_version']} if 'heavy_version' in identity else {}),
           **{f: identity[f] for f in ('nuclear_chromosomes', 'map_normalization') if f in identity},
           **({'backend': 'cuda', 'gpu': device} if device else {})}
    (folder / 'job.json').write_text(json.dumps(job, indent=1, default=str))
    image, record = image_of(image_name)
    read = sorted({str(recipe.parent)} | set(_paths_in(inputs)) | set(_paths_in(references)))
    # a FASTA is read through its index (pyfaidx): bind the index beside it, or the reader tries to write one
    read += sorted({f'{x}{ext}' for x in read if x.endswith(('.fa', '.fasta', '.fa.gz', '.fasta.gz', '.fna'))
                    for ext in ('.fai', '.gzi') if Path(f'{x}{ext}').exists()})
    argv = [APPTAINER, 'exec', *(['--nv'] if device else []), '--containall', '--no-home', '--pwd', str(tmp)]
    for path in read:
        if not Path(path).resolve().is_relative_to(folder.resolve()):
            argv += ['-B', f'{path}:{path}:ro']
    argv += ['-B', f'{folder}:{folder}', '--env',
             ','.join([f'{t}={cores}' for t in THREADS] + [f'PYTHONPATH={recipe.parent}', f'MPLCONFIGDIR={tmp}/mpl',
                                                           'NUMBA_CACHE_DIR=/tmp/numba', 'PYTHONDONTWRITEBYTECODE=1']
                      + ([f'CUDA_VISIBLE_DEVICES={device}'] if device else [])),
             str(image), *interpreter(record), str(recipe), str(folder / 'job.json')]
    log = folder / 'log.txt'
    env = {k: v for k, v in os.environ.items() if not k.startswith(('APPTAINER_BIND', 'SINGULARITY_BIND'))}
    with log.open('w') as handle:
        handle.write(' '.join(argv) + '\n')      # the first line stays the argv (_legacy_image reads it)
        handle.flush()
        with _device_lock(device, handle):
            code = subprocess.run(argv, stdout=handle, stderr=subprocess.STDOUT, env=env).returncode
    seconds = round(time.time() - started, 1)
    partial = folder / 'result.partial.json'
    if code or not partial.exists():
        tail = '\n'.join(log.read_text(errors='replace').splitlines()[-25:])
        entry = ledger.append(kind='job', measure=measure, label=label, key=key, folder=str(folder), error=True,
                              exit=code, error_kind=error_kind(code, tail), error_text=tail[-4000:],
                              params=params, inputs=inputs, seconds=seconds, context=context or {})
        return JobResult(label, folder, {}, {}, {}, [], seconds, False,
                         error=f'{measure} {label} failed (exit {code}); log {log}:\n{tail}', ledger_id=entry['id'])
    partial.rename(result_path)
    result = json.loads(result_path.read_text())
    out = {name: str(path) for name, path in result['tables'].items()}
    entry = ledger.append(kind='job', measure=measure, label=label, key=key, folder=str(folder), reused=False,
                          params=params, inputs=inputs, seconds=seconds, image=image_name,
                          image_sha256=record['sha256'], recipe=recipe_name,
                          recipe_sha256=identity.get('recipe') or hashlib.sha256(recipe.read_bytes()).hexdigest(),
                          **({'heavy_version': identity['heavy_version']} if 'heavy_version' in identity else {}),
                          **({'backend': 'cuda', 'gpu': device} if device else {}),
                          outputs={n: _sha(p) for n, p in out.items()}, context=context or {})
    return JobResult(label, folder, out, result.get('files', {}), result['facts'], result['notes'], seconds, False,
                     ledger_id=entry['id'])


def lock_dir():
    """Where the device locks live: one fixed per-user folder (~/.cache/hicrun/locks), so every hicrun session of the
    user on this machine sees the same lock whatever its TMPDIR; the file name carries the host, for a home shared
    between machines (each machine has its own devices)."""
    path = Path.home() / '.cache' / 'hicrun' / 'locks'
    path.mkdir(parents=True, exist_ok=True)
    return path


class _device_lock:
    """One job per CUDA device at a time on this machine (a lock file per device in lock_dir()); no-op without a
    device. While it waits, the job's log says so (the progress line shows it)."""

    def __init__(self, device, log):
        self.device, self.log, self.handle = device, log, None

    def __enter__(self):
        if self.device:
            name = re.sub(r'[^A-Za-z0-9_.-]', '_', str(self.device))
            host = re.sub(r'[^A-Za-z0-9_.-]', '_', os.uname().nodename)
            self.handle = open(lock_dir() / f'gpu-{host}-{name}.lock', 'w')
            try:
                fcntl.flock(self.handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError:
                self.log.write(f'waiting for CUDA device {self.device} (another job holds it)\n')
                self.log.flush()
                fcntl.flock(self.handle, fcntl.LOCK_EX)
        return self

    def __exit__(self, *exc):
        if self.handle:
            fcntl.flock(self.handle, fcntl.LOCK_UN)
            self.handle.close()


_STOPPED = re.compile(r'KeyboardInterrupt|\bTimeoutError\b|timed out|Terminated|\bKilled\b')
_IMAGE = re.compile(r'^FATAL: |ModuleNotFoundError|ImportError|error while loading shared libraries|exec format error',
                    re.M)
_FILE = re.compile(r'^(FileNotFoundError|PermissionError|BlockingIOError|IsADirectoryError|NotADirectoryError|'
                   r'OSError)\b|Unable to open file|Unable to synchronously open', re.M)
_EXCEPTION = re.compile(r'^[A-Za-z_][\w.]*(Error|Exception)\b')


def error_kind(code, tail):
    """The kind of a failed job, from its exit code and the last lines of its log (first rule that matches):
    timeout  stopped from outside before it finished: killed or interrupted (exit 124, 130, 137, 143 or a negative
             signal code; KeyboardInterrupt, TimeoutError, 'timed out', 'Killed' in the log);
    image    the image could not run the recipe: an apptainer FATAL line, a missing module or shared library;
    data     an input could not be read (an OSError: file missing, locked or unreadable), or the code checked an input
             and refused it: the last frame of the traceback is a `raise` statement (the recipe's or a tool's check);
    library  any other Python exception: the recipe or a tool it calls broke on its input (a recipe bug or misuse);
    other    no traceback at all (for example the recipe exited 0 without writing its result)."""
    if code in (124, 130, 137, 143) or (code is not None and code < 0) or _STOPPED.search(tail):
        return 'timeout'
    if _IMAGE.search(tail):
        return 'image'
    if _FILE.search(tail):
        return 'data'
    lines = [x for x in tail.splitlines() if x.strip()]
    exc = next((i for i in range(len(lines) - 1, -1, -1) if _EXCEPTION.match(lines[i])), None)
    if exc is None:
        return 'other'
    frame = [x.strip() for x in lines[:exc] if not x.startswith('  File ')]
    return 'data' if frame and frame[-1].startswith('raise ') else 'library'


def _sha(path):
    h = hashlib.sha256()
    with open(path, 'rb') as handle:
        for block in iter(lambda: handle.read(1 << 20), b''):
            h.update(block)
    return h.hexdigest()


def run_many(jobs, cores_per_job=1, total_cores=None):
    """Run jobs (dicts of run_job arguments) in parallel within the session's cores; results in the same order."""
    total = total_cores or config.cores()
    cores_per_job = max(1, min(int(cores_per_job or 1), total))     # a job never asks for more than the session has
    workers = max(1, total // max(1, cores_per_job))
    progress = _Progress(len(jobs))
    reset = _PROGRESS.set(progress)
    try:
        with progress, ThreadPoolExecutor(max_workers=min(workers, max(1, len(jobs)))) as pool:
            # each job runs in a copy of the caller's context, so its ledger entry names the query that asked for it
            futures = [pool.submit(contextvars.copy_context().run, run_job, cores=cores_per_job, **job) for job in jobs]
            return [f.result() for f in futures]
    finally:
        _PROGRESS.reset(reset)


def _progress_seconds():
    try:
        return float(os.environ.get('HICRUN_PROGRESS_SECONDS', PROGRESS_SECONDS))
    except ValueError:
        return float(PROGRESS_SECONDS)


def _last_log_line(log, width=140):
    """The last line a recipe printed (warnings and traceback continuation lines skipped), shortened to `width`."""
    try:
        with open(log, 'rb') as handle:
            handle.seek(0, os.SEEK_END)
            handle.seek(max(0, handle.tell() - 8192))
            lines = handle.read().decode(errors='replace').splitlines()
    except OSError:
        return ''
    for line in reversed(lines[1:] if len(lines) > 1 else []):
        text = line.strip()
        if text and not line[:1].isspace() and 'Warning' not in text and not text.startswith(('warnings.warn', '/usr/bin/apptainer')):
            return text if len(text) <= width else text[:width - 1] + '…'
    return ''


class _Progress:
    """Prints one stderr line per interval while jobs of one run_many call are running (see the module docstring)."""

    def __init__(self, total, every=None):
        self.total = total
        self.every = _progress_seconds() if every is None else every
        self.lock = threading.Lock()
        self.running = {}
        self.done = 0
        self.stop = threading.Event()
        self.thread = None

    def __enter__(self):
        if self.every > 0:
            self.thread = threading.Thread(target=self._loop, name='hicrun-progress', daemon=True)
            self.thread.start()
        return self

    def __exit__(self, *exc):
        self.stop.set()
        if self.thread:
            self.thread.join(timeout=5)
        return False

    def begin(self, token, measure, label, folder, waiting=False):
        with self.lock:
            start = self.running.get(token, {}).get('start', time.time())
            self.running[token] = {'measure': measure, 'label': label, 'log': Path(folder) / 'log.txt', 'start': start,
                                   'waiting': waiting}

    def end(self, token):
        with self.lock:
            if self.running.pop(token, None) is not None:
                self.done += 1

    def _loop(self):
        first = True
        while not self.stop.wait(self.every):
            line = self.line()
            if line:
                if first:
                    line += ' (from another shell, `hic wait` returns when the call ends)'
                    first = False
                print(line, file=sys.stderr, flush=True)

    def line(self, shown=3):
        with self.lock:
            running = sorted(self.running.values(), key=lambda j: j['start'])
            done = self.done
        if not running:
            return ''
        now = time.time()
        measures = sorted({j['measure'] for j in running})
        parts = []
        for job in running[:shown]:
            what = ('waiting for the same job in another process' if job['waiting'] else
                    _last_log_line(job['log']) or 'started')
            name = job['label'] if len(measures) == 1 else f"{job['measure']} {job['label']}"
            parts.append(f"{name} {(now - job['start']) / 60:.1f} min: {what}")
        more = f'; {len(running) - shown} more running' if len(running) > shown else ''
        return (f"hicrun {', '.join(measures)}: {done} of {self.total} jobs done, {len(running)} running. "
                + ' | '.join(parts) + more)


# ------------------------------------------------------------------------------------- hic wait: read-only job states
WAIT_SECONDS = 540        # default and cap of `hic wait`: under the 600 s limit common to agent shell tools
WAIT_IDLE_SECONDS = 60    # `hic wait` returns when no job has run this long and no call ended
WAIT_SHOWN = 10


def _lock_held(folder):
    """True while a run_job holds the folder's lock (a shared non-blocking flock that writes nothing)."""
    try:
        with open(folder / '.lock') as handle:
            try:
                fcntl.flock(handle, fcntl.LOCK_SH | fcntl.LOCK_NB)
            except BlockingIOError:
                return True
            fcntl.flock(handle, fcntl.LOCK_UN)
    except OSError:
        return False
    return False


def job_states(work=None):
    """{folder: (state, since)} for every job folder in <work>/jobs, from what run_job already writes: result.json
    (done), the held .lock (running; job.json marks the start), job.json or log.txt without a result and without the
    lock (failed: the job ended without a result). Folders with none of these are skipped. Reads only."""
    root = Path(work or config.work()) / 'jobs'
    states = {}
    if not root.is_dir():
        return states
    for folder in root.glob('*/*/'):
        result, started, log = folder / 'result.json', folder / 'job.json', folder / 'log.txt'
        if result.exists():
            states[folder] = ('done', result.stat().st_mtime)
        elif _lock_held(folder):
            states[folder] = ('running', (started if started.exists() else folder / '.lock').stat().st_mtime)
        elif log.exists() or started.exists():
            states[folder] = ('failed', (log if log.exists() else started).stat().st_mtime)
    return states


def _typical_seconds(entries):
    """{measure: (median seconds, n)} over computed (not reused, not failed) jobs in the ledger."""
    import statistics
    runs = {}
    for e in entries:
        if e.get('kind') == 'job' and not e.get('reused') and not e.get('error') and e.get('seconds'):
            runs.setdefault(e['measure'], []).append(float(e['seconds']))
    return {m: (statistics.median(v), len(v)) for m, v in runs.items()}


def _minutes(seconds):
    return f'{seconds / 60:.1f} min' if seconds >= 60 else f'{seconds:.0f} s'


def wait_summary(states, changed=(), work=None, now=None, shown=WAIT_SHOWN):
    """The `hic wait` text: one line of counts, then running jobs (elapsed, typical time from the ledger, last log
    line), jobs that changed during the wait, and failed jobs (error kind, log path); at most `shown` job lines."""
    now = now or time.time()
    book = Path(work or config.work()) / 'ledger.jsonl'
    entries = [json.loads(x) for x in book.read_text().splitlines() if x.strip()] if book.exists() else []
    typical = _typical_seconds(entries)
    failures = {}
    for e in entries:
        if e.get('kind') == 'job' and e.get('error'):
            failures[str(Path(e.get('folder', '')))] = e.get('error_kind') or 'error'
    counts = {s: sum(1 for st, _ in states.values() if st == s) for s in ('done', 'running', 'failed')}
    lines = [f"jobs: {counts['done']} done, {counts['running']} running, {counts['failed']} failed"]

    def name(folder):
        return f'{folder.parent.name} {folder.name.rsplit("-", 1)[0]}'

    rows = []
    for folder, (state, since) in sorted(states.items(), key=lambda kv: kv[1][1]):
        if state == 'running':
            measure = folder.parent.name
            usual = (f' (typically {_minutes(typical[measure][0])}, {typical[measure][1]} earlier runs)'
                     if measure in typical else '')
            last = _last_log_line(folder / 'log.txt') or 'started'
            rows.append((0, f'running  {name(folder)}  {_minutes(now - since)}{usual}: {last}'))
    for folder in changed:
        state, since = states.get(folder, ('gone', now))
        if state == 'done':
            rows.append((1, f'done     {name(folder)}  just now'))
    failed = sorted(((f, s) for f, (st, s) in states.items() if st == 'failed'), key=lambda x: -x[1])
    # failures of this batch: during the wait or after the oldest running job started; else the latest three
    starts = [s for st, s in states.values() if st == 'running']
    recent = [(f, s) for f, s in failed if f in changed or (starts and s >= min(starts))]
    recent = recent if starts or changed else failed[:3]
    older = len(failed) - len(recent)
    for folder, since in recent:
        kind = failures.get(str(folder.resolve()), failures.get(str(folder), 'ended without a result'))
        new = ' (during this wait)' if folder in changed else f' ({_minutes(now - since)} ago)'
        rows.append((2, f'failed   {name(folder)}{new}  {kind}  log: {folder / "log.txt"}'))
    rows.sort(key=lambda r: r[0])
    lines += [text for _, text in rows[:shown]]
    if len(rows) > shown:
        lines.append(f'+{len(rows) - shown} more')
    if older:
        lines.append(f'{older} earlier failed job(s) not listed (hic ledger job)')
    return '\n'.join(lines)


def wait(timeout=WAIT_SECONDS, poll=2.0, work=None, out=None, idle=WAIT_IDLE_SECONDS):
    """Block until a call ends (a new run log entry) or a job fails, or until `timeout` seconds (at most
    WAIT_SECONDS); print the summary, and one line naming each new run log entry. A job that finishes or starts does
    not end the wait: inside a query that happens all the time. If no job has run for `idle` seconds and no call
    ended, it returns too (the call is computing on the host, or it stopped). Returns 0 when a call ended, a job
    failed or nothing is running, and 0 too when the time ran out with the call still running (its first line says
    so): a wait that ran out is not a failed command.
    Reads only: nothing goes into job folders, keys, the ledger or the run log."""
    from hicrun import runlog
    out = out or sys.stdout
    timeout = max(0.0, min(float(timeout), WAIT_SECONDS))
    start = time.time()
    before = job_states(work)
    logged = runlog.entries(work)
    if not any(state == 'running' for state, _ in before.values()):
        # name the folder: an agent in another current folder (HICRUN_WORK unset) would otherwise read "nothing"
        print(f'hic wait: nothing is running in {Path(work or config.work())}.', file=out)
        print(wait_summary(before, work=work), file=out)
        if logged:
            print('last ' + runlog.pointer(logged[-1][0], logged[-1][2], work), file=out)
        return 0
    idle_since = None
    while True:
        time.sleep(poll)
        now = job_states(work)
        changed = [f for f in set(before) | set(now) if before.get(f, (None,))[0] != now.get(f, (None,))[0]]
        failed = [f for f in changed if now.get(f, (None,))[0] == 'failed']
        new = runlog.entries(work)[len(logged):]
        running = any(state == 'running' for state, _ in now.values())
        idle_since = None if running else (idle_since or time.time())
        if new or failed or (idle_since and time.time() - idle_since >= idle):
            what = [f'{len(new)} call(s) ended'] if new else []
            what += [f'{len(failed)} job(s) failed'] if failed else []
            print(f'hic wait: {", ".join(what) or f"no job has run for {_minutes(idle)} and no call ended"}'
                  f' after {_minutes(time.time() - start)}.', file=out)
            print(wait_summary(now, changed, work=work), file=out)
            for number, _, name in new:
                print(runlog.pointer(number, name, work), file=out)
            return 0
        if time.time() - start >= timeout:
            print(f'hic wait: no call ended in {_minutes(timeout)}; still running. Run `hic wait` again.', file=out)
            print(wait_summary(now, changed, work=work), file=out)
            return 0
