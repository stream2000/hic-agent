"""plan_only on the toy workspace (F3): the chromosome-pair and cis/trans measures compile with the new steps, and the plan
names them (no matrix is read)."""
import pytest

from tests.helpers.engine import toy_workspace


@pytest.mark.parametrize('measure, operator', [('chromosome_pair_enrichment', 'chromosome_pair_blocks'),
                                                ('cis_trans_probability', 'cis_trans_plateau')])
def test_the_measure_compiles_with_its_new_step(tmp_path, measure, operator):
    ws = toy_workspace(tmp_path)
    plan = ws.compose([measure], params={'chroms': ['chrA', 'chrB']}, plan_only=True)
    assert plan['status'] == 'completed', plan['errors']
    receipt = ws.store.read_receipt(plan['run_id'])
    assert operator in [step['operator'] for step in receipt['expanded']]
