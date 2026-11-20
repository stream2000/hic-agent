"""D110: a choice a published or standard analysis makes is open at call time unless it is shown to be wrong.
B4: diffHic's guide gives min_mean_count=5 only as an example, so differential_contacts takes a call's own value."""
from tests.helpers.engine import toy_workspace


def errors_at(plan, where):
    return [e for e in plan.get('errors') or [] if e['where'] == where]


def test_differential_contacts_takes_a_call_s_own_count_threshold(tmp_path):
    ws = toy_workspace(tmp_path)
    plan = ws.compose(['differential_contacts'], plan_only=True, params={'min_mean_count': 10})
    assert not errors_at(plan, 'params.min_mean_count'), errors_at(plan, 'params.min_mean_count')
    rows = {r['name']: r for r in (plan.get('how') or {}).get('params') or []}
    if rows:   # the toy dataset plans it: the value taken is the call's, at the runtime_slot level
        assert rows['min_mean_count']['value'] == 10 and rows['min_mean_count']['level'] == 'runtime_slot'
