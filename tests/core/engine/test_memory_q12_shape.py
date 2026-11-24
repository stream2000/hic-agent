"""Admission keeps a coverage-wave Q12-shaped job set inside its 48 GiB limit with the asset set's own declaration.

Q12 r2 (core 6703a54f, euphonium, 48 GiB) was killed by the kernel while 15 set_retention jobs on random positions ran
at once: each was counted by the undeclared 3.0 GB and needed about 13 GB (measured on Q12's 14 samples, 100 draws,
tolerances 1, 2 and 5 bins: owners/memory-sweep/leaf-setret/results.jsonl). Here 15 toy jobs carry set_retention's
registered `memory:` and the units of those jobs (each binds the reference set and 14 samples' calls: 15 tables with
binning, of a 9959-bin largest chromosome), with the engine and the cgroup's other memory holding what Q12's run held.
The jobs that the executor lets run side by side, each at the measured peak, must fit the limit."""
from types import SimpleNamespace

import pytest
import yaml

from hicagent import executor, memory, runners
from hicagent.library.load import Operator
from hicagent.workspace.store import Store
from tests.core.engine.test_job_memory import TIMED
from tests.helpers.library_tree import REPO

LIMIT = 48.0
HELD = 0.7 + 2.5          # the engine's own resident memory and the cgroup's tmpfs files when Q12 r2's jobs started
MEASURED_GB = 13.05       # one set_retention job of Q12's shape (leaf-setret, draw100)
JOBS, TABLES, CHROM_BP, BIN = 15, 15, 248_956_422, 25_000


def run_q12_shape(tmp_path, spec):
    path = tmp_path / 'operator.py'
    path.write_text(TIMED)
    library = SimpleNamespace(root=tmp_path, version='library-1', references={}, checks={},
                              types={'toy': {'prefix': 'toy', 'storage': 'text'}},
                              operators={'retention': Operator(spec, executor._load_run(path), 'v-retention')})
    store = Store(tmp_path / 'workspace')

    def register(oid, facts):
        data = tmp_path / f'{oid}.txt'
        data.write_text(oid)
        return store.register({'object_id': oid, 'type': 'toy', 'content': {
            'hash': executor._file_hash(data), 'files': [], 'external': {'path': str(data)}}, 'facts': facts,
            'unknown': {}, 'label': {'origin': 'dataset', 'checks': None}, 'provenance': {}})

    binned = {'binning': {'value': {'bin_size': BIN}, 'source': 'data'},
              'reference': {'value': {'assembly': 'toy', 'chroms': [['c1', CHROM_BP], ['c2', 1_000_000]]},
                            'source': 'data'}}
    draws = [register(f'draws-{i}', {}) for i in range(JOBS)]          # one job per random draw set
    tables = [register(f'calls-{i}', binned) for i in range(TABLES)]  # bound to every job
    step = {'id': 'retention', 'operator': 'retention', 'in': {'items': 'draws', 'calls': 'calls'}, 'params': {},
            'for_each': 'draws', 'version': 'v-retention', 'code': 'c-retention', 'runtime': 'r-retention',
            'spec': {'inputs': {'items': {'type': 'toy'}, 'calls': {'type': 'toy'}},
                     'outputs': {'out': {'type': 'toy'}}, 'reads_facts': {}}}
    plan = {'query': {'name': 'test', 'status': 'reviewed', 'version': 'q'}, 'params': {}, 'param_sources': {},
            'inputs': {'draws': draws, 'calls': tables}, 'steps': [step],
            'outputs': {'result': {'from': 'retention', 'type': 'toy'}}, 'checks': [], 'errors': [], 'needs': [],
            'how': {'samples': {}, 'params': [], 'steps': {'total': 1, 'skipped_by_provided': 0}}}
    run_id, _ = store.new_run()
    receipt = executor.execute(library, store, plan, {'run_id': run_id})
    assert receipt['status'] == 'completed', receipt['errors']
    spans = [store.get(row['outputs'][0])['provenance']['stats'] for row in receipt['steps']]
    most = max(sum(1 for other in spans if other['start'] < span['stop'] and other['stop'] > span['start'])
               for span in spans)
    return receipt, most


@pytest.fixture
def q12_host(monkeypatch, disk_dir):
    monkeypatch.setenv('HICAGENT_SCRATCH', str(disk_dir / 'scratch'))
    monkeypatch.setenv('HICAGENT_MAX_PROCS', '16')
    monkeypatch.setenv('HICAGENT_MEMORY_ADMISSION', '1')
    monkeypatch.setattr(executor, 'memory_limit', lambda: (LIMIT, 'cgroup test'))
    monkeypatch.setattr(executor, '_own_rss_gb', lambda: 0.7)
    monkeypatch.setattr(memory, 'outside_gb', lambda: 2.5)
    monkeypatch.setattr(runners.LocalRunner, 'idle_rss_gb', lambda self: 0.0)
    monkeypatch.setattr(memory, 'measured_gb', lambda row: None)   # the toy jobs' own peaks teach nothing
    return disk_dir


def test_admission_with_set_retentions_declaration_keeps_a_q12_shaped_job_set_under_48_gb(q12_host):
    registered = yaml.safe_load((REPO / 'sets/core/operators/set_retention.yaml').read_text())
    declared = registered['operators']['set_retention']['memory']
    (q12_host / 'declared').mkdir()
    receipt, together = run_q12_shape(q12_host / 'declared', {'memory': declared})
    assert {row['memory_units']['matrices'] for row in receipt['steps']} == {TABLES}
    assert {row['memory_source'] for row in receipt['steps']} == {'declared'}
    assert together >= 2                                   # not one at a time either
    assert together * MEASURED_GB + HELD <= LIMIT
    # before: no declaration, each job counted by the undeclared 3.0 GB, and nearly all fifteen started at once
    (q12_host / 'undeclared').mkdir()
    _, before = run_q12_shape(q12_host / 'undeclared', {})
    assert before * MEASURED_GB + HELD > LIMIT
