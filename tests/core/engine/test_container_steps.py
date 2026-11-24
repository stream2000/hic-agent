"""C-EXEC-6: container steps run their registered command in the image, and the Juicer `.hic` route of `compartment_call`
is wired and refuses what it cannot do. The image is a stand-in (a fake apptainer, or a replacement of `ContainerRun.run`
that writes what the three commands write); what is tested is the wiring: how commands are filled in and mounted, what
enters the version, what the executor hands an operator, how a .hic is selected, what is refused or unavailable and why."""
import gzip
import shutil
import socket
from pathlib import Path
from types import SimpleNamespace

import cooler
import numpy as np
import pandas as pd
import pytest
import yaml

from hicagent import executor
from hicagent.container import ContainerRun, _expand
from hicagent.dataset import Dataset
from hicagent.library import load
from hicagent.library.load import Library, Operator
from hicagent.schema import StepContext, StepInput, sha256_file
from hicagent.workspace.store import Store


ROOT = Path(__file__).resolve().parents[3]
from tests.helpers.library import SET  # the library tree: core + lab + the test set
SYNTH1 = ROOT / 'tests/asset-sets/synth/references/synth1'
BIN = 100000
INTERNAL = f'/resolutions/{BIN}'
CHROM_LENGTH = 20000000
CALLS = []


# ---- how commands are filled in, mounted and refused ----------------------------------------------------------------

def test_a_command_in_the_image_gets_only_what_it_reads_one_blas_thread_spliced_fields_and_the_declared_heap():
    template = ['tool', '{chroms}', '-r', '{resolution}', 'out={out}']
    assert _expand(template, {'chroms': ['-c', 'chr18'], 'resolution': 25000, 'out': '/o'}) == [
        'tool', '-c', 'chr18', '-r', '25000', 'out=/o']
    assert _expand(template, {'chroms': [], 'resolution': 25000, 'out': '/o'}) == ['tool', '-r', '25000', 'out=/o']
    run = ContainerRun('/img/x.sif', 1, {'go': ['tool', '{hic}']}).bind('/ws/staging', '/local/tmp')
    argv = run.argv('go', {'hic': '/data/a.hic'}, read=['/data/a.hic', '/data/a.hic'])
    assert argv[0].endswith('apptainer') and argv[1:6] == ['exec', '--containall', '--no-home', '--no-mount', 'bind-paths']
    assert argv[6:12] == ['-B', '/data/a.hic:/data/a.hic:ro', '-B', '/ws/staging', '-B', '/local/tmp']   # read-only, once
    given = dict(item.split('=') for item in argv[argv.index('--env') + 1].split(','))
    assert given == {'OPENBLAS_NUM_THREADS': '1', 'OMP_NUM_THREADS': '1', 'MKL_NUM_THREADS': '1', 'NUMEXPR_NUM_THREADS': '1'}
    assert argv.index('--env') < argv.index('/img/x.sif') and argv[-2:] == ['tool', '/data/a.hic']
    java = ContainerRun('/img/x.sif', 1, {'go': ['java', '-Xmx{java_heap_mb}m', '-jar', 'tool.jar']},
                        {'peak_gb': 14, 'java_heap_gb': 12}).bind('/s', '/t')
    assert java.argv('go', {})[-3:] == ['-Xmx12288m', '-jar', 'tool.jar'] and java.peak_gb == 14


def boxed_library(tmp_path, source, image, operators=('boxed',)):
    path = tmp_path / 'operator.py'
    path.write_text(source)
    run = executor._load_run(path)
    return SimpleNamespace(root=tmp_path, version='library-1', references={}, checks={},
                           types={'toy': {'prefix': 'toy', 'storage': 'text'}},
                           operators={name: Operator({}, run, 'v-' + name, container=image if name == 'boxed' else None)
                                      for name in operators})


def run_boxed(tmp_path, library, jobs=1, each=None):
    store = Store(tmp_path / 'workspace')
    ids = []
    for i in range(jobs):
        data = tmp_path / f'input{i}.txt'
        data.write_text(str(i))
        ids.append(store.register({'object_id': f'input-{i}', 'type': 'toy', 'content': {
            'hash': executor._file_hash(data), 'files': [], 'external': {'path': str(data)}}, 'facts': {},
            'unknown': {}, 'label': {'origin': 'dataset', 'checks': None}, 'provenance': {}}))
    steps = [{'id': name, 'operator': name, 'in': {'items': 'initial'}, 'params': {}, 'for_each': 'initial' if each else None,
              'version': 'v-' + name, 'code': 'c-' + name, 'runtime': 'r', 'spec': {'inputs': {'items': {'type': 'toy'}}, 'outputs': {'out': {'type': 'toy'}}, 'reads_facts': {}}}
             for name in library.operators]
    plan = {'query': {'name': 'test', 'status': 'reviewed', 'version': 'q'}, 'params': {}, 'param_sources': {},
            'inputs': {'initial': ids}, 'steps': steps, 'outputs': {'result': {'from': steps[-1]['id'], 'type': 'toy'}},
            'checks': [], 'errors': [], 'needs': [],
            'how': {'samples': {}, 'params': [], 'steps': {'total': len(steps), 'skipped_by_provided': 0}}}
    run_id, _ = store.new_run()
    return store, executor.execute(library, store, plan, {'run_id': run_id})


SEEN = '''
from hicagent.schema import StepOutput
def run(ctx, inputs, params):
    path = ctx.staging / "out.txt"
    seen = None if ctx.container is None else [ctx.container.image, ctx.container.staging, ctx.container.tmp]
    path.write_text(repr(seen))
    return StepOutput(files={"out": path}, facts={"out": {}}, stats={"seen": seen, "staging": str(ctx.staging), "tmp": str(ctx.tmp)})
'''


def test_the_executor_hands_the_bound_image_only_to_operators_registered_with_one(tmp_path, monkeypatch):
    monkeypatch.setenv('HICAGENT_SCRATCH', str(tmp_path / 'scratch'))
    monkeypatch.setenv('HICAGENT_MAX_PROCS', '1')
    library = boxed_library(tmp_path, SEEN, ContainerRun('/images/x.sif', 1, {'go': ['tool']}), ('plain', 'boxed'))
    store, receipt = run_boxed(tmp_path, library)
    assert receipt['status'] == 'completed', receipt['errors']
    stats = {row['id']: store.get(row['outputs'][0])['provenance']['stats'] for row in receipt['steps']}
    assert stats['plain']['seen'] is None
    assert stats['boxed']['seen'] == ['/images/x.sif', stats['boxed']['staging'], stats['boxed']['tmp']]


TIMED = '''
import time
from hicagent.schema import StepOutput
def run(ctx, inputs, params):
    start = time.time()
    time.sleep(0.3)
    path = ctx.staging / "out.txt"
    path.write_text(str(start))
    return StepOutput(files={"out": path}, facts={"out": {}}, stats={"start": start, "stop": time.time()})
'''


def test_a_container_step_that_cannot_run_as_registered_is_refused_before_a_job_starts(disk_dir, monkeypatch):
    tmp_path = disk_dir
    image = tmp_path / 'image.sif'
    image.write_bytes(b'1234')
    with pytest.raises(RuntimeError) as shm:           # a folder under /dev/shm cannot be bound
        ContainerRun(str(image), 4, {'go': ['tool']}).bind('/dev/shm/x/staging', str(tmp_path)).run('go', {})
    assert '/dev/shm' in str(shm.value)
    with pytest.raises(RuntimeError) as other:         # an image file other than the registered one
        ContainerRun(str(image), 5, {'go': ['tool']}).bind(tmp_path / 's', tmp_path / 't').run('go', {})
    assert 'not the registered 5' in str(other.value)
    launched = []                                     # no image file on this host: said with the host, image and digest
    with pytest.raises(RuntimeError) as gone:
        ContainerRun(str(tmp_path / 'gone.sif'), 4, {'go': ['tool']}, registration='tool-1', digest='d' * 64).bind(
            tmp_path / 's', tmp_path / 't').run('go', {}, launch=launched.append)
    assert launched == [] and all(part in str(gone.value) for part in (
        'image tool-1', 'd' * 64, f'host {socket.gethostname().split(".")[0]}', str(tmp_path / 'gone.sif')))
    monkeypatch.setenv('HICAGENT_SCRATCH', str(tmp_path / 'scratch'))
    monkeypatch.setenv('HICAGENT_MAX_PROCS', '2')
    monkeypatch.setenv('HICAGENT_MEMORY_ADMISSION', '1')
    monkeypatch.setattr(executor, 'memory_limit', lambda: (4, 'test'))   # a step declaring more memory than the limit
    library = boxed_library(tmp_path, TIMED, ContainerRun('/images/x.sif', 1, {'go': ['tool']}, {'peak_gb': 8}))
    _, receipt = run_boxed(tmp_path, library, jobs=2, each=True)
    assert receipt['status'] == 'failed' and receipt['steps'] == []
    assert receipt['errors'][0]['peak_gb'] == 8 and receipt['memory_limit'] == {'gb': 4, 'source': 'test'}


def test_jobs_start_only_while_their_declared_memory_fits_together(disk_dir, monkeypatch):
    tmp_path = disk_dir
    monkeypatch.setenv('HICAGENT_SCRATCH', str(tmp_path / 'scratch'))
    monkeypatch.setenv('HICAGENT_MAX_PROCS', '4')
    monkeypatch.setenv('HICAGENT_MEMORY_ADMISSION', '1')
    monkeypatch.setattr(executor, 'memory_limit', lambda: (4, 'test'))
    image = ContainerRun('/images/x.sif', 1, {'go': ['tool']}, {'peak_gb': 3})
    store, receipt = run_boxed(tmp_path, boxed_library(tmp_path, TIMED, image), jobs=2, each=True)
    assert receipt['status'] == 'completed', receipt['errors']
    assert [row['memory_gb'] for row in receipt['steps']] == [3, 3]
    spans = sorted((s['start'], s['stop']) for s in (store.get(row['outputs'][0])['provenance']['stats'] for row in receipt['steps']))
    assert spans[0][1] <= spans[1][0]      # two job slots, but 3 + 3 GB > 4 GB
    monkeypatch.setattr(executor, 'memory_limit', lambda: (8, 'test'))
    (tmp_path / 'wide').mkdir()
    _, together = run_boxed(tmp_path / 'wide', boxed_library(tmp_path / 'wide', TIMED, image), jobs=2, each=True)
    assert together['status'] == 'completed'


FAILING = '''
from hicagent.schema import StepOutput
def run(ctx, inputs, params):
    ctx.container.run('go', {})
    return StepOutput(files={}, facts={}, stats={})
'''


def fake_apptainer(tmp_path, monkeypatch, script):
    fake = tmp_path / 'apptainer'
    fake.write_text('#!/bin/sh\n' + script)
    fake.chmod(0o755)
    monkeypatch.setattr('hicagent.container.APPTAINER', str(fake))
    image = tmp_path / 'x.sif'
    image.write_bytes(b'12345')
    return image


def test_a_failed_container_command_puts_the_end_of_its_log_in_the_receipt(disk_dir, monkeypatch):
    tmp_path = disk_dir
    """The job's tmp (and the log in it) is deleted with the job, so the receipt's error is all that is left."""
    monkeypatch.setenv('HICAGENT_SCRATCH', str(tmp_path / 'scratch'))
    monkeypatch.setenv('HICAGENT_MAX_PROCS', '1')
    image = fake_apptainer(tmp_path, monkeypatch, 'for i in $(seq 1 30); do echo "line $i"; done\necho "FATAL: could not open image" >&2\nexit 255\n')
    library = boxed_library(tmp_path, FAILING, ContainerRun(str(image), 5, {'go': ['tool']}))
    _, receipt = run_boxed(tmp_path, library)
    assert receipt['status'] != 'completed'
    what = receipt['errors'][0]['what']
    assert 'exited with code 255' in what
    assert what.split(' | log tail:\n', 1)[1].splitlines() == [f'line {i}' for i in range(12, 31)] + ['FATAL: could not open image']


# ---- what enters the version -----------------------------------------------------------------------------------------

def image_set(target, image_sha='a' * 64, image_path='/images/one.sif'):
    root = target / 'set'
    shutil.copytree(SET, root, ignore=shutil.ignore_patterns('__pycache__', 'deferred'))
    record = root / 'references/images/custardpy-3.6.1.yaml'
    images = yaml.safe_load(record.read_text())
    images.update(sha256=image_sha, path=image_path)
    record.write_text(yaml.safe_dump(images, allow_unicode=True))
    return Library(root)


def test_the_image_enters_the_version_by_content_and_a_memory_declaration_does_not(tmp_path):
    first = image_set(tmp_path / 'a')
    moved = image_set(tmp_path / 'b', image_path='/elsewhere/one.sif')
    other = image_set(tmp_path / 'c', image_sha='b' * 64)
    # every operator, or method of one, that runs in the CustardPy image
    of = lambda lib: {(n, m): o for n, op in lib.operators.items() for m, o in (op.methods or {None: op}).items()}
    names = [k for k, op in of(first).items() if op.container is not None and op.container.registration.startswith('custardpy')]
    # compartment_call has methods (by-use batch 3); its container is shared, so each method's version holds the image
    assert {('compartment_call', 'custardpy_juicer'), ('reference_drf_custardpy', None), ('insulation', 'custardpy_image')} <= set(names)
    for name in names:
        assert of(first)[name].version == of(moved)[name].version        # moving the image keeps reuse
        assert of(first)[name].container.image != of(moved)[name].container.image
    assert all(of(first)[n].version != of(other)[n].version for n in names)   # another image is recomputed
    assert first.operators['insulation'].version == other.operators['insulation'].version   # its cooltools method runs no image
    assert first.operators['call_loops'].container is None        # a Python operator has no image term
    path = tmp_path / 'a/set/operators/reference_drf_custardpy.yaml'
    spec = yaml.safe_load(path.read_text())
    spec['operators']['reference_drf_custardpy']['container']['memory'].update(peak_gb=99, java_heap_gb=90)
    path.write_text(yaml.safe_dump(spec, allow_unicode=True))
    declared = Library(tmp_path / 'a/set')
    assert declared.operators['reference_drf_custardpy'].container.memory['java_heap_gb'] == 90
    assert declared.operators['reference_drf_custardpy'].version == first.operators['reference_drf_custardpy'].version


def hic_registry(tmp_path, with_hic):
    files = {}
    for name in ('Control_1', 'Control_2'):
        cool, hic = tmp_path / f'{name}.mcool', tmp_path / f'{name}.hic'
        cool.write_bytes(b'cool')
        hic.write_bytes(b'hic bytes; never read to build identities')
        record = {'mcool': {'path': str(cool), 'sha256': 'a' * 64, 'size': 4, 'mtime_ns': cool.stat().st_mtime_ns,
                            'resolutions': {25000: {'chromsizes': {'chr1': 100000}}}}}
        if name in with_hic:
            record['hic'] = {'path': str(hic), 'sha256': 'c' * 64, 'size': hic.stat().st_size, 'mtime_ns': hic.stat().st_mtime_ns,
                             'resolutions': [5000, 25000], 'normalizations': ['NONE', 'SCALE'], 'chromsizes': {'chr1': 100000}}
        files[name] = record
    (tmp_path / 'toy.yaml').write_text(yaml.safe_dump({'assembly': 'hg38', 'samples': {
        n: {'condition': 'Control', 'replicate': i + 1, 'files': f} for i, (n, f) in enumerate(files.items())}}))
    return Dataset('toy', tmp_path)


def test_selecting_hic_gives_the_registered_hic_by_content_and_refuses_a_selection_with_none(tmp_path):
    dataset = hic_registry(tmp_path, {'Control_1'})
    store = Store(tmp_path / 'workspace')
    ids = dataset.select({'select': {'conditions': ['Control'], 'file': 'hic'}}, {}, store)
    assert len(ids) == 1 and ids[0].startswith('hic-')           # the samples that have one
    identity = store.get(ids[0])
    assert identity['type'] == 'hic_file' and identity['facts']['sample']['value'] == 'Control_1'
    assert identity['facts']['normalizations']['value'] == ['NONE', 'SCALE']
    assert store.resolve(ids[0]).path == tmp_path / 'Control_1.hic' and dataset.file_errors(ids, store) == []
    matrices = dataset.select({'select': {'conditions': ['Control'], 'bin_size': 25000}}, {}, store)   # without `file`: matrices
    assert [store.get(i)['type'] for i in matrices] == ['matrix', 'matrix']
    a, b = tmp_path / 'a', tmp_path / 'b'                          # the id is by content, not by path
    a.mkdir(), b.mkdir()
    pick = {'select': {'samples': ['Control_1'], 'file': 'hic'}}
    assert hic_registry(a, {'Control_1'}).select(pick, {}, Store(a / 'ws')) == hic_registry(b, {'Control_1'}).select(pick, {}, Store(b / 'ws'))
    with pytest.raises(ValueError) as none:
        dataset.select({'select': {'samples': ['Control_2'], 'file': 'hic'}}, {}, Store(tmp_path / 'workspace'))
    assert "['Control_1']" in str(none.value)                       # it names the samples that have one


# ---- the Juicer route of compartment_call (the stand-in image) -----------------------------------------------------------

@pytest.fixture(scope='module')
def lib():
    return load(SET)


def toy_map(path):
    """chrA of synth1 at 100 kb: a strong difference between the two arms and a weaker pattern following GC."""
    gc = pd.read_parquet(SYNTH1 / 'gc.100000.parquet')
    gc = gc[gc.chrom == 'chrA'].sort_values('start').reset_index(drop=True)
    n = len(gc)
    g = ((gc.GC - gc.GC.mean()) / gc.GC.std()).clip(-2, 2).to_numpy()
    h = np.where(gc.start.to_numpy() < 8000000, 1.0, -1.0)
    i, j = np.triu_indices(n)
    counts = np.rint(300 / (1 + (j - i)) * (1 + 0.6 * h[i] * h[j]) * (1 + 0.4 * g[i] * g[j])).astype(int)
    keep = counts > 0
    bins = gc[['chrom', 'start', 'end']].assign(weight=1.0)
    uri = f'{path}::{INTERNAL}'
    cooler.create_cooler(uri, bins, pd.DataFrame({'bin1_id': i[keep], 'bin2_id': j[keep], 'count': counts[keep]}), ordered=True)
    with cooler.Cooler(uri).open('r+') as handle:
        handle['bins/weight'].attrs['ignore_diags'] = 2
    return path


def matrix_input(path, sample='S1', condition='Control'):
    return StepInput(f'matrix-{sample}', 'matrix', path, INTERNAL, {
        'sample': sample, 'condition': condition, 'reference': {'assembly': 'synth1', 'chroms': [['chrA', CHROM_LENGTH]], 'lengths': 'exact'},
        'binning': {'bin_size': BIN}, 'weights': {'weight': {'ignore_diags': 2}}})


def gc_of_chra():
    gc = pd.read_parquet(SYNTH1 / f'gc.{BIN}.parquet')
    return gc[gc.chrom == 'chrA'].sort_values('start').reset_index(drop=True).GC.to_numpy()


def fake_run(self, name, fields, read=(), log_name=None):
    """What the three commands of the image write, for chrA of synth1: a dump, a dense matrix, h1d's bedGraph. The PC1 it
    writes is the standardised GC with the sign reversed (h1d's sign is arbitrary until set) and two bins empty."""
    CALLS.append((name, dict(fields), [str(p) for p in read]))
    log = Path(self.tmp) / 'container' / f'{log_name or name}.log'
    log.parent.mkdir(parents=True, exist_ok=True)
    log.write_text(f'fake {name}\n')
    if name == 'dump':
        # chrA: contacts on 6 bins (h1d's PCA takes 5 components); any other chromosome: one contact, a sparse map
        lines = [f'{i * 100000}\t{(i + 1) * 100000}\t5.0\n' for i in range(5)] if fields['chrom'] == 'chrA' else ['0\t0\t5.0\n']
        Path(fields['dump']).write_text(''.join(lines))
    elif name == 'dense':
        assert Path(fields['dump']).exists() and Path(fields['genometable']).exists()
        Path(fields['matrix']).write_bytes(b'dense')
    elif name == 'pc1':
        assert Path(fields['matrix']).exists()
        gc = gc_of_chra()
        length = dict(line.split('\t') for line in Path(fields['genometable']).read_text().splitlines())[fields['chrom']]
        resolution = int(fields['resolution'])
        n = int(int(length) / resolution) + 1
        e1 = np.full(n, np.nan)
        e1[:len(gc)] = -(gc - np.nanmean(gc)) / np.nanstd(gc)
        e1[:2] = np.nan
        starts = np.arange(n) * resolution
        pd.DataFrame({'c': fields['chrom'], 's': starts, 'e': starts + resolution, 'v': e1.round(6)}).to_csv(
            f"{fields['prefix']}.bedGraph", sep='\t', header=False, index=False)
    return log, ['fake', name]


@pytest.fixture
def stand_in_image(monkeypatch):
    CALLS.clear()
    monkeypatch.setattr(ContainerRun, 'run', fake_run)


def hic_input(sample='S1', resolutions=(BIN,), normalizations=('NONE', 'SCALE'), chroms=(('chrA', CHROM_LENGTH),)):
    return StepInput(f'hic-{sample}', 'hic_file', Path(f'/data/{sample}.hic'), None, {
        'sample': sample, 'condition': 'Control', 'reference': {'assembly': 'synth1', 'chroms': [list(c) for c in chroms], 'lengths': 'exact'},
        'resolutions': list(resolutions), 'normalizations': list(normalizations)})


def call(lib, tmp, name, inputs, **params):
    operator = lib.operators['compartment_call']
    values = {k: v['default'] for k, v in operator.spec['params'].items() if 'default' in v} | {'view': 'chrom', 'chroms': ['chrA']} | params
    references = {'synth1': {'gc': {BIN: SYNTH1 / 'gc.100000.parquet'}, 'arms': SYNTH1 / 'arms.tsv'}}
    ctx = StepContext(tmp / name, tmp, 1, references, container=operator.container.bind(tmp / name, tmp))
    ctx.staging.mkdir(parents=True)
    return ctx, operator.run(ctx, inputs, values)


def juicer(lib, tmp, name='j', hic=None, matrix=True, **params):
    if matrix and not (tmp / 'toy.mcool').exists():
        toy_map(tmp / 'toy.mcool')
    inputs = {'hic': [hic or hic_input()], **({'matrix': [matrix_input(tmp / 'toy.mcool')]} if matrix else {})}
    return call(lib, tmp, name, inputs, method='custardpy_juicer', **params)


def test_the_juicer_route_runs_the_three_commands_on_the_hic_and_gives_the_cooltools_tracks_shape_and_gc_sign(lib, tmp_path, stand_in_image):
    toy_map(tmp_path / 'toy.mcool')
    _, cool = call(lib, tmp_path, 'cool', {'matrix': [matrix_input(tmp_path / 'toy.mcool')]})
    ctx, out = juicer(lib, tmp_path, normalization='SCALE')
    assert [c[0] for c in CALLS] == ['dump', 'dense', 'pc1']                      # in order, for the one chromosome
    dump = CALLS[0][1]
    assert dump['hic'] == Path('/data/S1.hic') and dump['normalization'] == 'SCALE' and dump['resolution'] == BIN and dump['chrom'] == 'chrA'
    assert CALLS[0][2][0] == '/data/S1.hic' and len(CALLS[0][2]) == 2              # the .hic, and h1d's wrapper (below)
    wrapper = Path(CALLS[0][2][1])
    assert wrapper.name == 'h1d_expect_once.py' and wrapper.is_file() and all(c[2][1] == str(wrapper) and c[1]['h1d_expect_once'] == wrapper for c in CALLS)
    assert lib.operators['compartment_call'].spec['container']['commands']['pc1'][:3] == ['/opt/micromamba/bin/python', '{h1d_expect_once}', 'one']
    left = {p.name for p in (ctx.tmp / 'pc1' / 'chrA').iterdir()}
    assert 'dump.txt' not in left and 'observed.matrix.gz' not in left            # a whole chromosome is gigabytes: deleted once read
    assert (ctx.tmp / 'genometable.txt').read_text() == f'chrA\t{CHROM_LENGTH}\n'  # the .hic's own chromosome sizes
    track, reference = pd.read_parquet(out.files['track']), pd.read_parquet(cool.files['track'])
    assert list(track.columns) == list(reference.columns) == ['chrom', 'start', 'end', 'E1', 'E2', 'E3']
    pd.testing.assert_frame_equal(track[['chrom', 'start', 'end']], reference[['chrom', 'start', 'end']])
    assert track.E2.isna().all() and track.E3.isna().all() and track.E1.isna().sum() == 2   # h1d writes only PC1; its empty bins stay
    facts = out.facts['track']
    assert np.corrcoef(track.E1[2:], gc_of_chra()[2:])[0, 1] > 0.99 and facts['gc_correlation']['chrA']['E1'] > 0.99   # h1d wrote -GC: reversed
    assert facts['axis'] == 'E1' and facts['axis_candidates'] == 1
    assert facts['method'] == 'custardpy_juicer' and facts['source_hic'] == 'hic-S1' and facts['source_matrix'] == 'matrix-S1'
    assert facts['custardpy_juicer']['normalization'] == 'SCALE' and facts['custardpy_juicer']['resolution'] == BIN
    assert set(facts['custardpy_juicer']['commands']) == {'dump', 'dense', 'pc1'}
    assert set(cool.facts['track']) - {'random_seed', 'e1_withheld', 'axis_choice'} <= set(facts)  # every fact a consumer reads from a cooltools track (axis_choice: the per-rank record of a multi-vector pick; one Juicer PC1 has none, and compartment_orientation maps it back)


def test_the_juicer_route_refuses_what_it_cannot_do_before_any_command_runs_and_never_computes_another_way(lib, tmp_path, stand_in_image):
    hic = hic_input(resolutions=(BIN, 50000))
    juicer(lib, tmp_path, 'finer', hic=hic, resolution=BIN)
    assert CALLS[0][1]['resolution'] == BIN                                        # a resolution given wins
    CALLS.clear()
    with pytest.raises(ValueError, match='needs a resolution'):
        juicer(lib, tmp_path, 'none', matrix=False)
    for name, params in (('res', dict(resolution=25000)), ('norm', dict(normalization='KR')), ('arms', dict(view='arms')),
                         ('backend', dict(backend='custardpy_product')), ('chrom', dict(chroms=['chrZ']))):
        with pytest.raises(ValueError):
            juicer(lib, tmp_path, name, **params)
    with pytest.raises(ValueError):
        call(lib, tmp_path, 'unknown', {'matrix': [matrix_input(tmp_path / 'toy.mcool')]}, method='juicer')
    assert CALLS == []                                                             # all refused before any command ran
    with pytest.raises(Exception) as caught:                                       # a sample with a cooler only
        call(lib, tmp_path, 'nohic', {'matrix': [matrix_input(tmp_path / 'toy.mcool')]}, method='custardpy_juicer')
    assert getattr(caught.value, 'data_unavailable', False)                        # a limit of the data, not a fault
    with pytest.raises(ValueError):                                                # and cooltools without a cooler
        call(lib, tmp_path, 'nomatrix', {'hic': [hic_input()]}, method='cooltools')
    assert CALLS == []

    def failing(kind):
        def run(self, name, fields, read=(), log_name=None):
            log, command = fake_run(self, name, fields, read, log_name)
            if kind == 'empty' and name == 'dump':
                Path(fields['dump']).write_text('')
            if kind == 'heap' and name == 'dense':
                log.write_text('Exception in thread "main" java.lang.OutOfMemoryError: Java heap space\n')
            if kind == 'short' and name == 'pc1':
                frame = pd.read_csv(f"{fields['prefix']}.bedGraph", sep='\t', header=None)
                frame.iloc[:-5].to_csv(f"{fields['prefix']}.bedGraph", sep='\t', header=False, index=False)
            return log, command
        return run
    for kind in ('heap', 'short'):                                                 # a failed command is an error, never a track
        with pytest.MonkeyPatch.context() as patch:
            patch.setattr(ContainerRun, 'run', failing(kind))
            with pytest.raises((RuntimeError, ValueError)):
                juicer(lib, tmp_path, 'bad-' + kind)
    with pytest.MonkeyPatch.context() as patch:                                    # no contacts on any chromosome: unavailable
        patch.setattr(ContainerRun, 'run', failing('empty'))
        with pytest.raises(Exception) as caught:
            juicer(lib, tmp_path, 'bad-empty')
        assert getattr(caught.value, 'data_unavailable', False) and 'chrA' in str(caught.value)


def test_a_chromosome_h1d_cannot_make_a_pc1_of_gets_nan_e1_and_its_reason_and_the_others_are_unchanged(lib, tmp_path, stand_in_image):
    # Q15 (coverage wave 11-21): a .hic naming its mitochondrial genome MT (16569 bp: one bin at 100 kb) stopped the whole
    # step, h1d's PCA failing on it ("Expected 2D array, got scalar array"); a chromosome with almost no contacts does the same
    _, alone = juicer(lib, tmp_path, 'alone')
    CALLS.clear()
    hic = hic_input(chroms=(('chrA', CHROM_LENGTH), ('MT', 16569), ('chrS', 2000000)))
    _, out = juicer(lib, tmp_path, 'with-short', hic=hic, chroms=['chrA', 'MT', 'chrS'])
    ran = [(c[0], c[1]['chrom']) for c in CALLS]
    assert not [r for r in ran if r[1] == 'MT']                                    # one bin: nothing run in the image
    assert [r for r in ran if r[1] == 'chrS'] == [('dump', 'chrS')]                # one bin with contacts: no dense, no h1d
    track = pd.read_parquet(out.files['track'])
    assert track.groupby(track.chrom.astype(str), sort=False).size().to_dict() == {'chrA': CHROM_LENGTH // BIN, 'MT': 1, 'chrS': 20}
    assert track.loc[track.chrom != 'chrA', 'E1'].isna().all()
    assert track.loc[track.chrom == 'MT', ['start', 'end']].values.tolist() == [[0, 16569]]
    pd.testing.assert_frame_equal(track[track.chrom == 'chrA'].reset_index(drop=True).astype({'chrom': str}),
                                  pd.read_parquet(alone.files['track']).astype({'chrom': str}))   # the others as before
    facts = out.facts['track']
    assert set(facts['e1_not_computed']) == {'MT', 'chrS'} and all(v['reason'] for v in facts['e1_not_computed'].values())
    assert 'e1_not_computed' not in alone.facts['track']                          # a track without one keeps its facts


def test_the_default_view_leaves_out_y_and_the_mitochondrial_genome_with_or_without_the_chr_prefix(lib, tmp_path, stand_in_image):
    # Q15 (coverage wave 11-21): makeEigen.sh's skip of chrY, chrM and chrMT missed an unprefixed .hic's Y and MT
    views = {}
    for spelling in (('chrY', 'chrM', 'chrMT'), ('Y', 'M', 'MT')):
        CALLS.clear()
        hic = hic_input(chroms=(('chrA', CHROM_LENGTH), (spelling[0], 2000000), (spelling[1], 16569), (spelling[2], 16569)))
        _, out = juicer(lib, tmp_path, 'view-' + spelling[0], hic=hic, chroms=[])
        track = pd.read_parquet(out.files['track'])
        views[spelling[0]] = (sorted(set(track.chrom.astype(str))), sorted({c[1]['chrom'] for c in CALLS}))
    assert views['Y'] == views['chrY'] == (['chrA'], ['chrA'])


def test_method_auto_is_gone_and_a_call_naming_no_method_is_the_cooltools_track_and_starts_no_container(lib, tmp_path, stand_in_image):
    toy_map(tmp_path / 'toy.mcool')
    inputs = {'matrix': [matrix_input(tmp_path / 'toy.mcool')]}
    with pytest.raises(ValueError, match='method must be one of'):
        call(lib, tmp_path, 'auto', inputs, method='auto')
    _, bare = call(lib, tmp_path, 'bare', inputs)
    _, cooltools = call(lib, tmp_path, 'cooltools', inputs, method='cooltools')
    assert sha256_file(bare.files['track']) == sha256_file(cooltools.files['track'])
    assert bare.facts['track'] == cooltools.facts['track']
    assert not {'method', 'source_hic', 'custardpy_juicer'} & set(bare.facts['track'])    # no trace of the method
    _, both = call(lib, tmp_path, 'both', {**inputs, 'hic': [hic_input()]})                # a .hic beside it is not read
    assert sha256_file(both.files['track']) == sha256_file(cooltools.files['track']) and CALLS == []


def dense_input(tmp, sample='S1', normalization='VC_SQRT'):
    """A `matrix` object of format juicer_dense for chrA of synth1 at 100 kb: the registered file of the chromosome."""
    folder = tmp / sample / 'Matrix' / 'intrachromosomal' / str(BIN)
    folder.mkdir(parents=True, exist_ok=True)
    name = f'observed.{normalization}.chrA.matrix.gz'
    n_bins = CHROM_LENGTH // BIN
    starts = np.arange(n_bins) * BIN
    mat = 1 + np.random.default_rng(len(sample)).random((n_bins, n_bins))
    with gzip.open(folder / name, 'wt') as handle:
        pd.DataFrame((mat + mat.T) / 2, index=starts, columns=starts).to_csv(handle, sep='\t')
    return StepInput(f'matrix-{sample}', 'matrix', folder, None, {
        'sample': sample, 'condition': 'Control', 'matrix_format': 'juicer_dense', 'matrix_normalization': normalization,
        'dense_names': {'chrA': name}, 'reference': {'assembly': 'synth1', 'chroms': [['chrA', CHROM_LENGTH]], 'lengths': 'exact'},
        'binning': {'bin_size': BIN}})


def test_a_juicer_dense_matrix_runs_only_h1d_on_the_registered_file_and_cannot_be_renormalized(lib, tmp_path, stand_in_image):
    matrix = dense_input(tmp_path)
    _, out = call(lib, tmp_path, 'dense', {'matrix': [matrix]}, method='custardpy_juicer')   # named: no method is guessed from the file
    assert [c[0] for c in CALLS] == ['pc1']                              # no dump, no dense step: the file is that step's output
    assert CALLS[0][1]['matrix'] == matrix.path / 'observed.VC_SQRT.chrA.matrix.gz' and CALLS[0][2][0] == str(CALLS[0][1]['matrix'])
    assert len(CALLS[0][2]) == 2 and Path(CALLS[0][2][1]).name == 'h1d_expect_once.py'   # the registered file and h1d's wrapper, read-only
    track, facts = pd.read_parquet(out.files['track']), out.facts['track']
    assert list(track.columns) == ['chrom', 'start', 'end', 'E1', 'E2', 'E3'] and len(track) == CHROM_LENGTH // BIN
    assert facts['method'] == 'custardpy_juicer' and facts['source_matrix'] == 'matrix-S1' and 'source_hic' not in facts
    assert facts['custardpy_juicer']['input'] == 'juicer_dense' and facts['custardpy_juicer']['normalization'] == 'VC_SQRT'
    assert facts['gc_correlation']['chrA']['E1'] > .99
    for name, params in (('norm', dict(method='custardpy_juicer', normalization='SCALE')), ('cooltools', dict(method='cooltools')), ('arms', dict(method='custardpy_juicer', view='arms'))):
        with pytest.raises(ValueError):                                  # a dense matrix cannot be renormalized; cooltools needs a cooler
            call(lib, tmp_path, name, {'matrix': [matrix]}, **params)
    call(lib, tmp_path, 'same', {'matrix': [matrix]}, method='custardpy_juicer', normalization='VC_SQRT')       # the registered one asked for is fine
    hic = StepInput('matrix-H1', 'matrix', Path('/data/H1.hic'), None, {   # a matrix registered from a .hic runs the three commands
        'sample': 'H1', 'condition': 'Control', 'matrix_format': 'juicer_hic', 'normalizations': ['NONE', 'SCALE'],
        'reference': {'assembly': 'synth1', 'chroms': [['chrA', CHROM_LENGTH]], 'lengths': 'exact'}, 'binning': {'bin_size': BIN}})
    CALLS.clear()
    _, from_hic = call(lib, tmp_path, 'hic', {'matrix': [hic]}, method='custardpy_juicer')
    assert [c[0] for c in CALLS] == ['dump', 'dense', 'pc1'] and CALLS[0][2][0] == '/data/H1.hic'
    assert from_hic.facts['track']['source_hic'] == 'matrix-H1' and from_hic.facts['track']['custardpy_juicer']['normalization'] == 'SCALE'
