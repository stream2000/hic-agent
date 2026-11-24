"""RP-2.3-left: the reply of a run carries `coverage`, the parts it did not give whole, as the plan page and the README
already say them; a run that gave every part says nothing."""
from hicagent.api import public_receipt
from hicagent.planner.coverage import PLANNED


def test_a_runs_public_reply_names_the_parts_it_did_not_give_whole_and_a_whole_run_adds_nothing():
    whole = {'part': 'a', 'status': PLANNED, 'result': 'delivered'}
    short = {'part': 'b', 'status': 'not_planned', 'result': None, 'reason': 'no control condition', 'extra': 'x',
             'give': [{'param': 'reference_condition'}]}
    out = public_receipt({'status': 'completed', 'coverage': [whole, short]})
    assert out['coverage'] == [{'part': 'b', 'status': 'not_planned', 'result': None, 'reason': 'no control condition',
                                'give': [{'param': 'reference_condition'}]}]
    assert 'coverage' not in public_receipt({'status': 'completed', 'coverage': [whole]})
    assert 'coverage' not in public_receipt({'status': 'completed'})
