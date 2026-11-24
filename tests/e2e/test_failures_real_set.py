"""A fault in one measure of the real composed set (synthetic registry) leaves the other measures delivered; nothing
delivered is failed. The test uses the shipped library and runs the unaffected measure through delivery.
The light core tests of the same rule are in tests/core/engine/test_failures.py."""
from concurrent.futures import Future
import time

import pytest

from hicagent.runners import LocalRunner
from hicagent.step import StepResult
from tests.helpers.engine import toy_workspace


@pytest.fixture
def ws(tmp_path, monkeypatch):
    monkeypatch.setenv('HICAGENT_MAX_PROCS', '4')
    monkeypatch.setenv('HICAGENT_SCRATCH', str(tmp_path / 'scratch'))
    monkeypatch.chdir(tmp_path)
    submit = LocalRunner.submit

    def submit_with_scc_fault(runner, job):
        if job.source.name != 'replicate_similarity.py':
            return submit(runner, job)
        # Reproduce the worker's report of a missing reference fact at dispatch.
        future = Future()
        failure = StepResult(None, "KeyError: 'reference'", 0.0, {'fault': 'KeyError'})
        future.set_result(failure.timed(time.monotonic()))
        return future

    monkeypatch.setattr(LocalRunner, 'submit', submit_with_scc_fault)
    return toy_workspace(tmp_path)


def test_one_measure_failing_by_a_fault_leaves_the_other_measures_delivered_and_a_call_that_finishes(ws):
    params = {'chroms': ['chrA']}
    result = ws.compose(['decay_slope', 'replicate_scc'], params=params)
    assert result['status'] == 'partial', result.get('hint')
    failed = result['failed_steps']
    assert len(failed) >= 1 and all('replicate_scc' in f['measures'] and 'decay_slope' not in f['measures'] for f in failed)
    assert result['without'] == 'compose(measures=["decay_slope"], params={"chroms": ["chrA"]})'
    assert any(item.get('measure') == 'decay_slope' for item in result['delivers'])
    assert not any(item.get('measure') == 'replicate_scc' for item in result['delivers'])
    left = {x for f in failed for x in f['left_out']}
    assert not any(u['step'] in left for u in result.get('unavailable') or [])           # none of them among the data's limits
    assert result['delivery_folder'] and not result.get('saved_asset')                    # delivered, not saved as a template
    assert ws.detail(run_id=result['run_id'], section='cards', measure='decay_slope')
    again = ws.compose(['decay_slope'], params=params)
    assert again['status'] == 'completed' and not again.get('failed_steps'), again


def test_nothing_delivered_is_failed_not_partial(ws):
    result = ws.compose(['replicate_scc'], params={'chroms': ['chrA']})
    assert result['status'] == 'failed' and result['failed_steps'] and not result.get('without')
    assert not any(item.get('measure') == 'replicate_scc' for item in result.get('delivers') or [])
