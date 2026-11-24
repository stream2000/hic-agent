"""The automatic library batch check uses its usual layer when the plan already has it."""
import pytest

from hicagent.api import plan_identity
from hicagent.compiler import compile_query
from hicagent.composing import generate, request_of
from hicagent.conversion import OPERATOR
from hicagent.dataset import Dataset
from hicagent.schema import sha256_file
from hicagent.workspace.store import Store
from tests.helpers.engine import toy_registry
from tests.helpers.library import shipped

ASKED_SIZE = 50_000
QC_SIZE = 100_000
QC_OPERATORS = {'matrix_qc', 'library_batch_check'}


@pytest.fixture
def workspace_for_maps(tmp_path):
    def workspace(kind):
        def change(raw):
            raw['defaults']['bin_size'] = QC_SIZE
            for name, sample in raw['samples'].items():
                if kind == 'cooler':
                    continue
                cooler = sample['files'].pop('mcool')
                path = tmp_path / f'{name}.hic'
                path.write_bytes(f'{name}: synthetic registration for plan-only compile'.encode())
                sample['files']['hic'] = {
                    'path': str(path), 'sha256': sha256_file(path), 'size': path.stat().st_size,
                    'mtime_ns': path.stat().st_mtime_ns, 'resolutions': list(cooler['resolutions']),
                    'chromsizes': cooler['resolutions'][QC_SIZE]['chromsizes'], 'normalizations': ['NONE'],
                }

        return Dataset('toy', toy_registry(tmp_path, change)), Store(tmp_path / 'workspace')

    return workspace


def decay_plan(ws, **params):
    library = shipped()
    generated = generate(library, request_of(['decay_slope']))
    assert not generated['problems']
    dataset, store = ws
    plan = compile_query(library, dataset, store, generated['flow'], {'decay_bin_size': ASKED_SIZE, **params})
    assert not (plan['errors'] or plan['needs']), plan['errors'] or plan['needs']
    return plan


def converted_sizes(ws, plan):
    _, store = ws
    return [store.get(oid)['facts']['binning']['value']['bin_size']
            for step in plan['steps'] if step['operator'] == OPERATOR
            for oid in plan['inputs'][step['for_each']]]


def test_batch_qc_only_converts_its_own_layer_when_explicitly_requested(workspace_for_maps):
    ws = workspace_for_maps('hic')
    default = decay_plan(ws)
    assert converted_sizes(ws, default) == [ASKED_SIZE] * 4
    assert QC_OPERATORS.isdisjoint(s['operator'] for s in default['steps'])
    assert 'batches' in default['not_produced']

    enabled = decay_plan(ws, batch_check=['enabled'])
    explicit_size = decay_plan(ws, qc_bin_size=QC_SIZE)
    assert sorted(converted_sizes(ws, enabled)) == [ASKED_SIZE] * 4 + [QC_SIZE] * 4
    assert QC_OPERATORS <= {s['operator'] for s in enabled['steps']}
    assert plan_identity(enabled) == plan_identity(explicit_size)

    shared = decay_plan(ws, decay_bin_size=QC_SIZE)
    assert converted_sizes(ws, shared) == [QC_SIZE] * 4
    assert QC_OPERATORS <= {s['operator'] for s in shared['steps']}

    scc = decay_plan(ws, label_check=['enabled'])
    assert QC_OPERATORS <= {s['operator'] for s in scc['steps']}
    assert sorted(converted_sizes(ws, scc)) == [ASKED_SIZE] * 4 + [QC_SIZE] * 4


def test_batch_qc_runs_by_default_when_its_cooler_layer_is_registered(workspace_for_maps):
    ws = workspace_for_maps('cooler')
    plan = decay_plan(ws)
    assert not converted_sizes(ws, plan)
    assert QC_OPERATORS <= {s['operator'] for s in plan['steps']}
