"""Run one recipe job in its registered image, and many in parallel. One job = one image + one script + one job.json.
The script runs as `<interpreter> <recipe> job.json`: images.yaml `interpreter:` (an argv, e.g. [Rscript]) when the
image sets it, else `<python> -u`.

The job folder is named by the content of the job (recipe source, image, inputs' path/size/mtime, params,
references): the same job asked twice in one work folder is answered from the folder (`reused: true` in the ledger),
a changed input or parameter is a new folder. Across work folders, a heavy job may be answered from a read-only
cache (config `cache:`, copied in) or the shared heavy-job store (config `heavy_store:`, read in place, ledger
`heavy_store: {folder, key}`); nothing is written to either.

GPU: when HICRUN_GPU (or `gpu:` in the config file) names a CUDA device (an index such as 0, or a GPU UUID) and a measure's `cost: {gpu: ...}` asks
for one (`optional`, or `{when: <clause or list of clauses>}`, a clause {<param>: <value or list>, without: [<input>]}
matched against the job's parameters and inputs: a job runs on the device when any clause matches), its jobs run with
`--nv` and that device as CUDA_VISIBLE_DEVICES, one job per device at a time on this machine (a lock file per device in
~/.cache/hicrun/locks, the same for every session of the user whatever its TMPDIR), and job.json
says `backend: cuda`. A job that does not match (e.g. loop_calls with caller dots) has no device: no lock, no
backend in its key. The backend is part of the job key (HiCCUPS on the GPU and on the CPU differ
in a few calls at the FDR edge); the device is not."""
import contextvars
import fcntl
import hashlib
import json
import os
import re
import shutil
import subprocess
import time
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from pathlib import Path

from hicrun import catalog, config, ledger

APPTAINER = shutil.which('apptainer') or '/usr/bin/apptainer'
THREADS = ('OPENBLAS_NUM_THREADS', 'OMP_NUM_THREADS', 'MKL_NUM_THREADS', 'NUMEXPR_NUM_THREADS')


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
        inside = next((v for v in ('APPTAINER_CONTAINER', 'SINGULARITY_CONTAINER') if os.environ.get(v)), None)
        if inside:
            # hicrun started inside a container sees the container's file system, not the host's images
            raise FileNotFoundError(f'image {name}: hicrun is running inside a container ({inside}='
                                    f'{os.environ[inside]}), where {path} is not visible; call hicrun outside '
                                    '`apptainer exec` (it starts each job in its own image)')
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


# Heavy steps (an exception, not a rule for other recipes): the key holds a hand-kept version instead of the recipe
# and helper sources, so an edit of a shared helper the step does not use converts nothing again. Bump the version
# whenever the step's output would change for some parameters.
# hic_to_cool: version 2 (assets dcfe4012) balances the converted map with _hic.fit_weights (the set's one ICE retry
# plan) instead of its own genome-wide-then-cis fallback, and converts once: the maps whose ICE did not converge come
# out with other weights.
# loop_calls (genome-wide HiCCUPS, hours per map on the CPU): version 1 = the recipe with its hiccups, dots and
# registered routes. Version 2 (loops round 3): pool full_depth / equal_depth (one condition's maps pooled and called,
# selected_on written), the HiCCUPS cooler route with SCALE for normalization auto, the dots clustering radius at
# least one bin, a layer the caller cannot call refused first. Version 3: the two-layer union records the
# chromosomes its layers read in facts chroms (it recorded those holding a loop), which a measure joining the calls
# with other objects reads (joined_inputs).
# site_pairs (site_pair_contacts: every chromosome of every map read for millions of windows, over 3 hours for one
# default call on two 5 kb maps): version 1 = site_pairs.py of assets 066a433c..ae6364eb (sha256 c5dc70c2...); it
# covers site_pairs.py, _sites.py, _motifs.py and the _loops pileup primitives it imports. Version 2 (assets 4f0c88d8):
# its outputs gained scaled_contacts, the centre pixels' share of the whole map beside center_oe; a version-1 folder
# lacks that column. Version 3: by_distance.tsv (the readings per distance class of the pairs, read across) and the
# on_these_data criterion in the facts. Version 4: site_sets, by_relation.tsv, by_rank.tsv, chromosome-block intervals
# in the group tables, pairs.tsv rank, domain_relation none, the plain-mean columns dropped. Version 5 (assets 959967e6):
# with neighbour_ranks the distance-class sentence leaves on_these_data, and the rank sentence names track_peaks.
# Version 6 (loops round 4): site_sets_combine each reads every set on its own (by_site_set.tsv, by_site_set_rank.tsv,
# sets/<name>/), its first on_these_data line sets the sets side by side, and the rank sentence names that mode.
# Version 7: site sets shared | each | any, motif_class auto, the cis total from the expected. Version 8:
# center_over_donut below 4 kb bins on the library's ring (w 7, p 4) or a given donut_size, facts.donut with the
# ring in kb and where it is from, and the chromosomes the joined inputs share. Version 9: a given
# donut_size reaches the worker processes (version 8 read the default ring), chroms_left_out in the summary.
HEAVY = {'hic_to_cool.py': 2, 'loop_calls.py': 3, 'site_pairs.py': 9}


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
        return device if clause_matches(want.get('when') or {}, params, inputs) else None
    return device if want else None


def clause_matches(clauses, params, inputs=None):
    """A clause {param: value or [values], without: [input names]} (or a list of them, any will do) matches when every
    parameter has one of its values and none of the `without` inputs is bound (cost gpu when; inputs_when)."""
    clauses = clauses if isinstance(clauses, list) else [clauses]
    bound = set(inputs or {})
    return any(all((not (set(v) & bound)) if k == 'without' else params.get(k) in (v if isinstance(v, list) else [v])
                   for k, v in clause.items()) for clause in clauses)


def job_key(recipe, image_name, inputs, params, references, backend=None, nuclear_chromosomes=None,
            map_normalization=None, input_chroms=None, input_groups=None, contig_base=None):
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
    if contig_base:
        identity['contig_base'] = contig_base
    if map_normalization not in (None, ''):
        # the same: only a sample whose registration says how its stored values are normalized
        identity['map_normalization'] = str(map_normalization)
    if input_chroms:
        # the same: only a job of a measure that joins inputs (joined_inputs) made by calls that record their chromosomes
        identity['input_chroms'] = input_chroms
    if input_groups:
        # the same: only a job given a {name: table} input whose names are registered samples (their conditions)
        identity['input_groups'] = input_groups
    return hashlib.sha256(json.dumps(identity, sort_keys=True, default=str).encode()).hexdigest()[:16], identity


def _earlier_heavy(measure, recipe, identity, inputs, params, references, image_name):
    """A finished folder of the same heavy job under an older key, or None. Same inputs, parameters and references
    (job.json), and its result written after the input files last changed. A folder that records heavy_version and the
    image digest (job.json of every later folder) must match both and the input file identities. An older folder records
    neither; it counts as version 1 only when its recipe's _UNVERSIONED_V1 rule says the current code writes the same output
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
                j.get('contig_base') != identity.get('contig_base') or \
                j.get('map_normalization') != identity.get('map_normalization'):
            continue
        if 'heavy_version' in j:
            ok = (j['heavy_version'] == identity['heavy_version'] and j.get('image_sha256') == identity['image']
                  and sorted(map(list, j.get('files') or [])) == sorted(map(list, identity['files'])))
        else:
            ok = HEAVY[recipe.name] == 1 and _unversioned_image(old, image_name, res) and \
                _UNVERSIONED_V1[recipe.name](json.loads(res.read_text()), params)
        if ok:
            found.append((res.stat().st_mtime, old))
    return max(found)[1] if found else None


def _unversioned_image(folder, image_name, result):
    """An older folder's log starts with the apptainer argv: it must name the current image file, older than the result."""
    try:
        path = config.images() / catalog.images()[image_name]['local']
        first = (folder / 'log.txt').open(errors='replace').readline()
        return str(path) in first.split() and path.stat().st_mtime < result.stat().st_mtime
    except (OSError, KeyError):
        return False


def _loop_calls_v1(result, params):
    """Folders written before heavy_version: version 1 when they were called on the CPU by the HiCCUPS or dots route
    of the current recipe (its facts name the caller, the backend and the deduplication rule; earlier drafts did not)."""
    facts = result.get('facts') or {}
    return (facts.get('caller') in ('HiCCUPS', 'cooltools dots') and 'deduplication' in facts
            and (facts.get('caller') == 'cooltools dots' or facts.get('backend') == 'cpu'))


# only the heavy recipes still at version 1: a recipe past it never reuses an unversioned folder
_UNVERSIONED_V1 = {'loop_calls.py': _loop_calls_v1}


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


def _from_store(measure, recipe, key):
    """The finished folder of this heavy job in the shared store (config.heavy_store()), or None: <store>/<measure>/
    <label>-<key>/ with its result.json, under any label. The key holds the input files' identities (path, size,
    mtime_ns), the parameters, the references, the image digest and heavy_version, so the same key is the same job. The
    folder is read in place; nothing is written to the store."""
    store = config.heavy_store()
    if store is None or recipe.name not in HEAVY:
        return None
    found = sorted(p.parent for p in (store / measure).glob(f'*-{key}/result.json'))
    return found[0] if found else None


def _stored_result(folder):
    """result.json of a store folder, its paths moved from the folder the job ran in (job.json out_dir's parent) to
    where the store holds it."""
    result = json.loads((folder / 'result.json').read_text())
    ran = str(Path(json.loads((folder / 'job.json').read_text())['out_dir']).parent)

    def moved(value):
        if isinstance(value, str) and (value == ran or value.startswith(ran + '/')):
            return str(folder) + value[len(ran):]
        if isinstance(value, dict):
            return {k: moved(v) for k, v in value.items()}
        if isinstance(value, list):
            return [moved(v) for v in value]
        return value
    return moved(result)


class PlanOnly(SystemExit):
    """Raised in a plan-only session (config.plan_only()) where a job would have to run: `jobs` lists each such job
    (measure, label, key, the folder it would have, its parameters and inputs). It is a SystemExit with code 0, so no
    `except Exception` takes it; the agent's own call records it and prints a page (api), then the process ends."""

    def __init__(self, jobs):
        super().__init__(0)
        self.jobs = jobs


def _job_folder(measure, label, recipe_name, inputs, params, references, image_name='custardpy-3.6.1',
                nuclear_chromosomes=None, map_normalization=None, input_chroms=None, input_groups=None,
                contig_base=None):
    """(recipe, device, key, identity, folder) of a job: what run_job runs and where."""
    recipe = config.assets() / 'recipes' / recipe_name
    device = gpu_device(measure, params, inputs)
    key, identity = job_key(recipe, image_name, inputs, params, references, backend='cuda' if device else None,
                            nuclear_chromosomes=nuclear_chromosomes, map_normalization=map_normalization,
                            input_chroms=input_chroms, input_groups=input_groups, contig_base=contig_base)
    return recipe, device, key, identity, config.work() / 'jobs' / measure / f'{label}-{key}'


def _short(value):
    """An input as the plan records it: paths and numbers as they are, a table of rows by its length."""
    if isinstance(value, dict):
        return {k: _short(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)) and len(value) > 20:
        return f'<{len(value)} items>'
    if isinstance(value, (list, tuple)):
        return [_short(v) for v in value]
    return value if isinstance(value, (str, int, float, bool, type(None))) else str(value)


def _planned(measure, label, recipe, key, identity, folder, inputs, params, references, image_name):
    """None when the job would be reused (finished in the work folder, in the cache, an earlier heavy folder or the
    shared store), else
    the record of a job that would have to run. Reads only; nothing is written."""
    cache = config.cache()
    if (folder / 'result.json').exists() or (
            cache is not None and recipe.name in HEAVY and (cache / measure / folder.name / 'result.json').is_file()):
        return None
    if _earlier_heavy(measure, recipe, identity, inputs, params, references, image_name) or \
            _from_store(measure, recipe, key):
        return None
    return {'measure': measure, 'label': label, 'key': key, 'folder': str(folder), 'recipe': recipe.name,
            'image': image_name, 'params': _short(params), 'inputs': _short(inputs)}


def reused(measure, label, recipe_name, inputs, params, references, image_name='custardpy-3.6.1',
           nuclear_chromosomes=None, map_normalization=None, contig_base=None):
    """True when run_job would reuse this job rather than run it: finished in the work folder, in the cache, an earlier
    heavy folder or the shared store. Reads only; nothing is written."""
    recipe, _, key, identity, folder = _job_folder(measure, label, recipe_name, inputs, params, references, image_name,
                                                   nuclear_chromosomes, map_normalization, contig_base=contig_base)
    return _planned(measure, label, recipe, key, identity, folder, inputs, params, references, image_name) is None


def run_job(measure, label, recipe_name, inputs, params, references, cores=1, image_name='custardpy-3.6.1',
            context=None, nuclear_chromosomes=None, map_normalization=None, sources=None, input_chroms=None,
            input_groups=None, contig_base=None):
    """nuclear_chromosomes: the dataset's nuclear chromosomes (Dataset.nuclear_chromosomes); map_normalization: how the
    sample's stored values are normalized (Sample.map_normalization, e.g. NONE). Each is passed to the recipe as the job
    field of that name, and is in the job key only when given. sources: {input: {measure, label}} of the inputs bound
    from a library result (api._source), the job field `sources`; not in the key, because the bound path already
    names the job folder that wrote the table. input_chroms: {input: {entry: {chroms, read}}} of the inputs a measure
    joins (api._joined_chroms), the job field of that name and in the key (two tables alike can come from calls that
    read different chromosomes). input_groups: {input: {name: condition}} of a {name: table} input whose names are
    registered samples (api: each keeps its condition, as a result of that sample gives it), the job field of that name
    and in the key. contig_base: the dataset's mapping of phased contigs to assembly chromosomes, passed to the
    recipe and included in the key only when given."""
    recipe, device, key, identity, folder = _job_folder(measure, label, recipe_name, inputs, params, references,
                                                        image_name, nuclear_chromosomes, map_normalization,
                                                        input_chroms, input_groups, contig_base)
    if config.plan_only():
        planned = _planned(measure, label, recipe, key, identity, folder, inputs, params, references, image_name)
        if planned:
            raise PlanOnly([planned])
    folder.mkdir(parents=True, exist_ok=True)
    # one job folder per content: a second call of the same job (another process or thread) waits for the first and
    # reuses its result instead of writing into the same folder
    with open(folder / '.lock', 'w') as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            fcntl.flock(lock, fcntl.LOCK_EX)
        try:
            return _run_job_locked(measure, label, recipe, key, identity, folder, inputs, params, references, cores,
                                   image_name, context, recipe_name, device, sources)
        finally:
            fcntl.flock(lock, fcntl.LOCK_UN)


def _run_job_locked(measure, label, recipe, key, identity, folder, inputs, params, references, cores, image_name,
                    context, recipe_name, device=None, sources=None):
    result_path = folder / 'result.json'
    started = time.time()
    if not result_path.exists():
        _from_cache(measure, recipe, folder)
    earlier = None if result_path.exists() else _earlier_heavy(measure, recipe, identity, inputs, params, references,
                                                               image_name)
    stored = None if result_path.exists() or earlier else _from_store(measure, recipe, key)
    if result_path.exists() or earlier or stored:
        source = earlier or stored or folder
        result = _stored_result(stored) if stored else json.loads((source / 'result.json').read_text())
        entry = ledger.append(kind='job', measure=measure, label=label, key=key, folder=str(source), reused=True,
                              **({'reused_earlier_folder': True} if earlier else {}),
                              **({'heavy_store': {'folder': str(stored), 'key': key}} if stored else {}),
                              params=params, inputs=inputs, context=context or {})
        return JobResult(label, source, result['tables'], result.get('files', {}), result['facts'], result['notes'],
                         0.0, True, ledger_id=entry['id'], extra={'heavy_store': str(stored)} if stored else {})
    tmp = folder / 'tmp'
    tmp.mkdir(parents=True, exist_ok=True)
    job = {'format': 1, 'measure': measure, 'label': label, 'inputs': inputs, 'params': params,
           'references': {k: str(v) for k, v in references.items()}, 'nproc': cores, 'out_dir': str(folder / 'out'),
           'tmp': str(tmp), 'result': str(folder / 'result.partial.json'),
           'image_sha256': identity['image'], 'files': identity['files'],
           **({'heavy_version': identity['heavy_version']} if 'heavy_version' in identity else {}),
           **{f: identity[f] for f in ('nuclear_chromosomes', 'map_normalization', 'input_chroms', 'input_groups',
                                       'contig_base')
              if f in identity},
           **({'sources': sources} if sources else {}),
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
        handle.write(' '.join(argv) + '\n')      # the first line stays the argv (_unversioned_image reads it)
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
        # the first line holds the reason: a failed-jobs problem and the other readers of a job error show that line
        return JobResult(label, folder, {}, {}, {}, [], seconds, False,
                         error=f'{measure} {label} failed (exit {code}): {error_line(tail, log)} (log {log})\n{tail}',
                         ledger_id=entry['id'])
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
    device. While it waits, the job's log says so."""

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


# long enough for a recipe's refusal with every way out it names (the last of them is often the one that works);
# a runaway line (a value printed whole) is still cut
ERROR_LINE = 1200


def error_line(tail, log):
    """The reason of a failed job, from the last lines of its log: the last exception or apptainer FATAL line, its
    spaces collapsed, cut at ERROR_LINE characters (the whole line stays in the log), or 'no error line in <log>'.
    Before, a failed-jobs problem printed 'log <log>:' and an empty reason while the ValueError was in the log."""
    lines = [' '.join(x.split()) for x in tail.splitlines() if x.strip()]
    found = next((x for x in reversed(lines) if _EXCEPTION.match(x) or x.startswith('FATAL: ')), None)
    if found is None:
        return f'no error line in {log}'
    return found if len(found) <= ERROR_LINE else found[:ERROR_LINE] + ' ... (cut; the whole line is in the log)'


def error_kind(code, tail):
    """The kind of a failed job, from its exit code and the last lines of its log (first rule that matches):
    stopped  stopped from outside before it finished: killed or interrupted (exit 124, 130, 137, 143 or a negative
             signal code; KeyboardInterrupt, TimeoutError, 'timed out', 'Killed' in the log). hicrun sets no time
             limit on a job, so this is a kill from outside (the caller, the out-of-memory killer, a tool's own
             timeout), not a limit of hicrun's;
    image    the image could not run the recipe: an apptainer FATAL line, a missing module or shared library;
    data     an input could not be read (an OSError: file missing, locked or unreadable), or the code checked an input
             and refused it: the last frame of the traceback is a `raise` statement (the recipe's or a tool's check);
    library  any other Python exception: the recipe or a tool it calls broke on its input (a recipe bug or misuse);
    other    no traceback at all (for example the recipe exited 0 without writing its result)."""
    if code in (124, 130, 137, 143) or (code is not None and code < 0) or _STOPPED.search(tail):
        return 'stopped'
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


def _planned_jobs(jobs):
    """The record (_planned) of each job of a batch that would run rather than be reused. Reads only."""
    planned = []
    for job in jobs:
        args = {k: job[k] for k in ('measure', 'label', 'recipe_name', 'inputs', 'params', 'references')}
        extra = {k: job[k] for k in ('image_name', 'nuclear_chromosomes', 'map_normalization', 'input_chroms',
                                       'input_groups', 'contig_base') if k in job}
        recipe, _, key, identity, folder = _job_folder(**args, **extra)
        found = _planned(job['measure'], job['label'], recipe, key, identity, folder, job['inputs'], job['params'],
                         job['references'], extra.get('image_name', 'custardpy-3.6.1'))
        if found:
            planned.append(found)
    return planned


def would_run(jobs):
    """The jobs of a batch that would run rather than be reused (api's starting line counts them). Reads only."""
    return _planned_jobs(jobs)


def run_many(jobs, cores_per_job=1, total_cores=None):
    """Run jobs (dicts of run_job arguments) in parallel within the session's cores; results in the same order."""
    total = total_cores or config.cores()
    cores_per_job = max(1, min(int(cores_per_job or 1), total))     # a job never asks for more than the session has
    workers = max(1, total // max(1, cores_per_job))
    if config.plan_only():
        # every job of the batch is checked here, so the record lists the whole batch, not the first job a worker met
        planned = _planned_jobs(jobs)
        if planned:
            raise PlanOnly(planned)
    with ThreadPoolExecutor(max_workers=min(workers, max(1, len(jobs)))) as pool:
        # each job runs in a copy of the caller's context, so its ledger entry names the query that asked for it
        futures = [pool.submit(contextvars.copy_context().run, run_job, cores=cores_per_job, **job) for job in jobs]
        return [f.result() for f in futures]

