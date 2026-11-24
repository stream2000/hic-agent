"""The decay_curve peak mode: the global maximum is an executable choice that accepts the window endpoint."""

import pandas as pd
import pytest

from hicagent.mcp_server import plan_page
from tests.helpers.engine import toy_workspace
from tests.helpers.library import operator_module


def test_global_peak_is_an_executable_choice_and_accepts_the_window_endpoint(tmp_path):
    ws = toy_workspace(tmp_path)
    receipt = ws.compose(['decay_curve'], params={'peak_mode': 'global', 'peak_range': [100000, 400000]},
                         plan_only=True)
    assert receipt['status'] == 'completed', receipt.get('errors')
    assert 'peak_mode=global' in plan_page(receipt)
    expanded = ws.store.read_receipt(receipt['run_id'])['expanded']
    steps = [step for step in expanded if step['operator'] == 'decay_derivative_peak']
    assert steps and all(step['params']['peak_mode'] == 'global' and
                         step['params']['peak_range'] == [100000, 400000] for step in steps)

    op = operator_module('decay_derivative_peak')
    derivative = pd.DataFrame({'distance_bp': [50000, 100000, 200000, 300000, 400000, 500000],
                               'slope': [0.3, 0.2, -1.2, -0.4, -1.2, 0.4]})
    assert op.local_maximum(derivative, 100000, 400000)[0] == pytest.approx(282842.7, rel=1e-7)
    assert op.global_maximum(derivative, 100000, 400000) == (100000, 0.2, 4, '')
