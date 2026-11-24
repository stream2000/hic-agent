"""A job's memory need follows what it reads, an operator without a declaration is not counted as 0, and a job that
cannot fit the run's limit is named on the plan page before anything runs (hicagent.memory; coverage wave run-memory:
Q11, Q09, Q05 and Q03 were killed at a 16 GiB cap while the scheduler counted most of their jobs as 0 GB).
The tests fix the memory budget and control job completions through the runner."""
import os
from types import SimpleNamespace

import pytest

from hicagent import executor, memory
from hicagent.library.load import Operator
from hicagent.workspace.store import Store
from tests.helpers.engine import toy_workspace
from tests.helpers.executor import HeldJobs

# Used by test_memory_q12_shape to measure operator execution overlap.
TIMED = '''
import time
from hicagent.schema import StepOutput
def run(ctx, inputs, params):
    start = time.time()
    time.sleep(1.0)   # long enough that two admitted jobs overlap even when a second worker starts late
    path = ctx.staging / "out.txt"
    path.write_text(str(start))
    return StepOutput(files={"out": path}, facts={"out": {}}, stats={"start": start, "stop": time.time()})
'''


COPY = '''
from hicagent.schema import StepOutput
def run(ctx, inputs, params):
    path = ctx.staging / "out.txt"
    path.write_text(inputs["items"][0].path.read_text())
    return StepOutput(files={"out": path}, facts={"out": {}})
'''


@pytest.fixture
def fixed_host(monkeypatch, disk_dir):
    """A 4 GB limit; nothing else resident (the test process and idle workers are not what is tested)."""
    monkeypatch.setenv('HICAGENT_SCRATCH', str(disk_dir / 'scratch'))
    # Two jobs can run together under the default cap when both fit in memory.
    monkeypatch.setenv('HICAGENT_MAX_PROCS', '4')
    monkeypatch.delenv('HICAGENT_MAX_JOBS', raising=False)
    monkeypatch.setenv('HICAGENT_MEMORY_ADMISSION', '1')
    monkeypatch.setattr(executor, 'memory_limit', lambda: (4, 'test'))
    monkeypatch.setattr(executor, '_own_rss_gb', lambda: 0.0)
    monkeypatch.setattr(memory, 'measured_gb', lambda row: None)
    return disk_dir


def run_two(tmp_path, monkeypatch, spec, chrom_length, jobs=2):
    """Two jobs (or `jobs`) of one operator, each reading one matrix whose largest chromosome is `chrom_length` bp at
    10 kb."""
    path = tmp_path / 'operator.py'
    path.write_text(COPY)
    library = SimpleNamespace(root=tmp_path, version='library-1', references={}, checks={},
                              types={'toy': {'prefix': 'toy', 'storage': 'text'}},
                              operators={'boxed': Operator(spec, executor._load_run(path), 'v-boxed')})
    store = Store(tmp_path / 'workspace')
    ids = []
    for i in range(jobs):
        data = tmp_path / f'input{i}.txt'
        data.write_text(str(i))
        facts = {'binning': {'value': {'bin_size': 10_000}, 'source': 'data'},
                 'reference': {'value': {'assembly': 'toy', 'chroms': [['c1', chrom_length], ['c2', 1_000_000]]},
                               'source': 'data'}}
        ids.append(store.register({'object_id': f'input-{i}', 'type': 'toy', 'content': {
            'hash': executor._file_hash(data), 'files': [], 'external': {'path': str(data)}}, 'facts': facts,
            'unknown': {}, 'label': {'origin': 'dataset', 'checks': None}, 'provenance': {}}))
    step = {'id': 'boxed', 'operator': 'boxed', 'in': {'items': 'initial'}, 'params': {}, 'for_each': 'initial',
            'version': 'v-boxed', 'code': 'c-boxed', 'runtime': 'r-boxed', 'spec': {'inputs': {'items': {'type': 'toy'}}, 'outputs': {'out': {'type': 'toy'}},
                                           'reads_facts': {}}}
    plan = {'query': {'name': 'test', 'status': 'reviewed', 'version': 'q'}, 'params': {}, 'param_sources': {},
            'inputs': {'initial': ids}, 'steps': [step], 'outputs': {'result': {'from': 'boxed', 'type': 'toy'}},
            'checks': [], 'errors': [], 'needs': [],
            'how': {'samples': {}, 'params': [], 'steps': {'total': 1, 'skipped_by_provided': 0}}}
    run_id, _ = store.new_run()
    with monkeypatch.context() as patch:
        runner = HeldJobs(patch, executor)
        receipt = executor.execute(library, store, plan, {'run_id': run_id})
    assert receipt['status'] == 'completed', receipt['errors']
    return receipt, runner.peak


def test_jobs_run_side_by_side_on_small_inputs_and_one_after_the_other_when_their_inputs_scale_up(fixed_host, monkeypatch):
    # 1 GB plus 1 GB per 1000 bins of the largest chromosome read: 1 Mb at 10 kb is 1.1 GB a job, two fit in 4 GB;
    # 20 Mb is 3 GB a job, so the second waits for the first (the same operator, the same declaration)
    spec = {'memory': {'gb': 1.0, 'per_chrom_bin_gb': 1.0e-3, 'basis': 'test'}}
    (fixed_host / 'small').mkdir()
    small, small_peak = run_two(fixed_host / 'small', monkeypatch, spec, 1_000_000)
    (fixed_host / 'large').mkdir()
    large, large_peak = run_two(fixed_host / 'large', monkeypatch, spec, 20_000_000)
    assert (small_peak, large_peak) == (2, 1)
    assert {row['memory_gb'] for row in small['steps']} == {1.1}
    assert {row['memory_gb'] for row in large['steps']} == {3.0}


def test_the_jobs_memory_admits_share_all_the_free_cores(fixed_host, monkeypatch):
    # Q02 (coverage wave): sixteen queued conversions were given one core each, memory then admitted two of them, and
    # those two kept one core each (`cooler balance -p 1` for 40-95 min) while the other cores idled. 1.5 GB a job in
    # 4 GB admits two at a time; with 8 cores each admitted job gets 4, never the 1-2 of a share among all six queued.
    monkeypatch.setenv('HICAGENT_MAX_PROCS', '8')
    receipt, _ = run_two(fixed_host, monkeypatch, {'memory': {'peak_gb': 1.5, 'basis': 'test'}}, 1_000_000, jobs=6)
    assert [row['nproc'] for row in receipt['steps']] == [4] * 6


def test_an_operator_without_a_declaration_is_counted_by_the_default_not_as_zero(fixed_host, monkeypatch):
    # before: no declaration counted 0 GB and every job started at once
    monkeypatch.setattr(memory, 'UNDECLARED', {'gb': 3.0, 'per_chrom_bin_gb': 0.0, 'basis': 'test default'})
    receipt, peak = run_two(fixed_host, monkeypatch, {}, 1_000_000)
    assert peak == 1
    assert [(row['memory_gb'], row['memory_source']) for row in receipt['steps']] == [(3.0, 'default')] * 2


def test_a_finished_job_sets_what_the_operators_later_jobs_are_counted_as():
    learned = memory.Learned()
    step = {'operator': 'boxed', 'params': {}}
    small, large = {'matrices': 1, 'chrom_bins': 1000}, {'matrices': 1, 'chrom_bins': 4000}
    assert memory.job_gb(None, step, large, learned)[1] == 'default'
    learned.observe(step, small, 2.0)   # measured 2 GB on 1000 bins: 4000 bins is counted as 8 GB with headroom
    assert memory.job_gb(None, step, large, learned) == (8.0 * memory.HEADROOM, 'measured')
    declared = SimpleNamespace(spec={'memory': {'gb': 1.0, 'basis': 'too low'}}, container=None)
    assert memory.job_gb(declared, step, large, learned)[1] == 'measured'    # a low declaration is raised


def test_a_declaration_that_gives_only_a_java_heap_is_counted_by_the_default_not_as_zero():
    # Q04 and Q07 (coverage wave): reference_drf and the custardpy insulation declared only java_heap_gb, were counted
    # 0 GB, and 15 jobs of 2.4-2.8 GB each were started in 16 GiB
    heap_only = SimpleNamespace(spec={}, container=SimpleNamespace(memory={'java_heap_gb': 4, 'basis': 'heap'}))
    one_matrix = {'matrices': 1, 'chrom_bins': 9959}
    assert memory.job_gb(heap_only, {'operator': 'x', 'params': {}}, one_matrix) == \
        (memory.from_declaration(memory.UNDECLARED, one_matrix), 'default')
    assert memory.job_gb(heap_only, {'operator': 'x', 'params': {}}, one_matrix)[0] >= 3.0


def test_a_dense_chromosome_declaration_grows_with_the_square_of_its_bins_and_the_maps_held():
    # four dense float64 copies per map of the largest chromosome: 27 maps at 2578 bins (chr20 at 25 kb) is about
    # 5.8 GB, as measured for reference_drf_custardpy; genome-wide (chr1, 9959 bins) it is about 80 GB
    dense = {'gb': 0.5, 'dense_copies': 4, 'basis': 'test'}
    assert 5.5 < memory.from_declaration(dense, {'matrices': 27, 'chrom_bins': 2578}) < 6.2
    assert memory.from_declaration(dense, {'matrices': 27, 'chrom_bins': 9959}) > 75
    assert memory.from_declaration(dict(dense, matrices_at_once=1), {'matrices': 27, 'chrom_bins': 9959}) < 3.5


def test_a_declaration_for_one_matrix_format_applies_only_to_jobs_that_read_that_format():
    # compartment_call: custardpy's PC1 on a .hic (four chromosomes at once in the image) against cooltools on a cooler
    pc1 = SimpleNamespace(spec={}, container=SimpleNamespace(memory={
        'java_heap_gb': 4, 'by_format': {'juicer_hic': {'gb': 0.4, 'dense_copies': 12.5, 'matrices_at_once': 1}}}))
    step = {'operator': 'compartment_call', 'params': {}}
    hic = {'matrices': 1, 'chrom_bins': 9959, 'formats': ['juicer_hic']}
    gb, source = memory.job_gb(pc1, step, hic)
    assert source == 'declared' and 9 < gb < 10
    cooler = dict(hic, formats=['cooler'])
    assert memory.job_gb(pc1, step, cooler) == (memory.from_declaration(memory.UNDECLARED, cooler), 'default')


def test_memory_charged_to_the_run_outside_its_jobs_admits_fewer_of_them(fixed_host, monkeypatch):
    # cornet's labrun work directory is a tmpfs: what the run writes there (staged and converted maps) is charged to
    # the unit and cannot be reclaimed, as are an agent session's processes in the same unit. 1.1 GB a job in 4 GB:
    # two side by side with nothing outside, one at a time with 2.5 GB outside.
    spec = {'memory': {'gb': 1.1, 'basis': 'test'}}
    monkeypatch.setattr(executor, 'memory_limit', lambda: (4, 'cgroup test'))
    monkeypatch.setattr(memory, 'outside_gb', lambda: 0.0)
    (fixed_host / 'none').mkdir()
    _, empty_peak = run_two(fixed_host / 'none', monkeypatch, spec, 1_000_000)
    monkeypatch.setattr(memory, 'outside_gb', lambda: 2.5)
    (fixed_host / 'outside').mkdir()
    receipt, charged_peak = run_two(fixed_host / 'outside', monkeypatch, spec, 1_000_000)
    assert (empty_peak, charged_peak) == (2, 1)
    assert {row['memory_beside_gb'] for row in receipt['steps']} == {2.5}


def test_outside_memory_is_the_tmpfs_files_and_the_processes_not_in_the_engines_tree(tmp_path):
    cgroup = tmp_path / 'unit'
    (cgroup / 'inner').mkdir(parents=True)
    (cgroup / 'memory.stat').write_text('anon 100\nfile 5000000000\nshmem 1073741824\n')
    (cgroup / 'cgroup.procs').write_text(f'{os.getpid()}\n')
    (cgroup / 'inner' / 'cgroup.procs').write_text('')
    # the engine's own process is not outside; the tmpfs files (shmem) are; page cache (file) is reclaimable
    assert memory.outside_gb(cgroup) == pytest.approx(1.0)
    (cgroup / 'inner' / 'cgroup.procs').write_text(f'{os.getppid()}\n')   # a process outside this one's tree
    assert memory.outside_gb(cgroup) > 1.0


@pytest.fixture(scope='module')
def ws(tmp_path_factory):
    tmp = tmp_path_factory.mktemp('job-memory')
    before = os.getcwd()
    yield toy_workspace(tmp)
    os.chdir(before)


def test_a_job_over_the_limit_is_named_on_the_plan_page_before_anything_runs(ws, monkeypatch):
    from hicagent.mcp_server import plan_page
    monkeypatch.setenv('HICAGENT_MEMORY_ADMISSION', '1')
    plan = ws.compose(['compartment_strength'], params={'compartment_bin_size': 100000}, plan_only=True)
    assert plan['status'] == 'completed', plan['errors']
    assert plan['memory_plan']['over_limit'] == []
    largest = plan['memory_plan']['largest']
    assert largest and largest['gb'] > 0
    limit = largest['gb'] / 2                  # the largest job, at least, is now over the limit
    monkeypatch.setattr(executor, 'memory_limit', lambda: (limit, 'test'))
    tight = ws.compose(['compartment_strength'], params={'compartment_bin_size': 100000}, plan_only=True)
    over = tight['memory_plan']['over_limit']
    assert largest['step'] in {row['step'] for row in over} and all(row['gb'] > limit for row in over)
    page = plan_page(tight)
    assert all(any(row['step'] in line and f"{row['gb']:g} GB" in line and f"{limit:g} GB" in line
                   for line in page.splitlines()) for row in over)
