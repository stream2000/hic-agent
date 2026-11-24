"""What a run gives back is written into the plan's coverage once, when it ends (stage 2.3-h): each part's `result`, and
the call without the failed measures. Plans run on the mock executor (tests/helpers/executor.py)."""
from hicagent import executor
from hicagent.planner import coverage
from tests.core.engine.test_failures import fault_plan
from tests.helpers.executor import compiled, setup, step  # noqa: F401


def planned_rows(plan):
    """The plan-time coverage of fault_plan's measures, from a ledger that says every output is produced."""
    ledger = coverage.Ledger()
    for name in plan['outputs']:
        ledger.add('output', 'produced', measure={'bad': 'loop_count_change', 'good': 'decay_ratio'}[name], output=name, step=name)
    return coverage.coverage_rows(ledger, plan['query'], plan['params']), ledger.rows


def run(setup, plan, rows):
    library, store = setup
    run_id, _ = store.new_run()
    coverage_rows, ledger = rows
    return executor.execute(library, store, plan, {'run_id': run_id, 'coverage': coverage_rows, 'coverage_ledger': ledger})


def test_a_fault_in_one_measure_leaves_that_part_failed_the_other_delivered_and_the_call_without_it(setup):
    plan = fault_plan()
    rows = planned_rows(plan)
    assert {r['status'] for r in rows[0]} == {'planned'} and all('result' not in r for r in rows[0])
    result = run(setup, plan, rows)
    parts = {r['part']: r for r in result['coverage']}
    assert result['status'] == 'partial'
    assert parts['loop_count_change']['result'] == 'failed' and parts['decay_ratio']['result'] == 'delivered'
    assert parts['loop_count_change']['by_measure']['loop_count_change']['result'] == 'failed'
    assert result['without'] == result['failed_steps'][0]['without'] and 'decay_ratio' in result['without']
    assert [p['status'] for p in result['coverage']] == ['planned', 'planned']       # the plan-time status is not rewritten


def test_a_completed_run_delivers_every_planned_part_and_a_part_nothing_of_which_was_planned_has_no_result(setup):
    up = step('upstream', params={'value': 'u'})
    plan = compiled([up])
    plan['outputs'] = {'result': {'from': 'upstream', 'type': 'toy'}}
    plan['query'] = dict(plan['query'], measure_outputs={'made': ['result'], 'switched_off': ['gone']},
                          outputs={'result': {}, 'gone': {}})
    ledger = coverage.Ledger()
    ledger.add('output', 'produced', measure='made', output='result', step='upstream')
    ledger.add('output', 'switch_off', measure='switched_off', output='gone', switches=['plots'])
    rows = coverage.coverage_rows(ledger, plan['query'], plan['params']), ledger.rows
    result = run(setup, plan, rows)
    parts = {r['part']: r for r in result['coverage']}
    assert result['status'] == 'completed' and 'without' not in result
    assert parts['made']['result'] == 'delivered' and parts['switched_off']['result'] is None
    assert parts['switched_off']['status'] == 'not_planned'


def test_a_step_the_data_cannot_give_leaves_its_measure_unavailable_and_the_rest_delivered(setup):
    depth = step('depth', params={'unavailable_sample': 'B'}, each=True)
    full = step('full', params={'value': 'f'})
    plan = compiled([depth, full], ['input-a', 'input-b'])
    plan['outputs'] = {'deep': {'from': 'depth', 'type': 'toy'}, 'plain': {'from': 'full', 'type': 'toy'}}
    plan['query'] = dict(plan['query'], measure_outputs={'deep_m': ['deep'], 'plain_m': ['plain']})
    ledger = coverage.Ledger()
    for measure, name, sid in (('deep_m', 'deep', 'depth'), ('plain_m', 'plain', 'full')):
        ledger.add('output', 'produced', measure=measure, output=name, step=sid)
    rows = coverage.coverage_rows(ledger, plan['query'], plan['params']), ledger.rows
    result = run(setup, plan, rows)
    parts = {r['part']: r['result'] for r in result['coverage']}
    assert parts == {'deep_m': 'unavailable', 'plain_m': 'delivered'}
