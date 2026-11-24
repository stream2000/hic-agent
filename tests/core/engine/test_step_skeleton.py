"""The script step beside a measure, ready to fill: on the not-runnable page of one measure and on a not_planned part that has
candidates (the first candidate's). The page shows at most 600 characters of the flow and names the file; the file holds the
whole step with `run` stubbed and the inputs listed."""
from pathlib import Path

from hicagent.mcp_server import needs_page, plan_page
from tests.helpers.engine import toy_workspace

PARAMS = {'chroms': ['chrA'], 'registered_sample_loops': []}


def check_file(ws, line, measure):
    assert ' Whole step, ready to fill' in line
    path = Path(line.rsplit(': ', 1)[1])
    assert path == Path(ws.store.root) / 'drafts' / f'{measure}-step.py' and path.is_file()
    text = path.read_text()
    assert 'def run(ctx, inputs, params):' in text and 'TEXT-DRAFT' in text and 'StepOutput' in text
    assert f'"measure":"{measure}"' in text            # the flow call, with the measure's include
    return text


def test_a_not_runnable_measure_page_names_a_whole_step_file_and_shows_at_most_600_characters(tmp_path):
    ws = toy_workspace(tmp_path)
    result = ws.compose(['expression_change_by_compartment_switch'], plan_only=True)
    assert result['status'] == 'needs_input'
    [line] = [l for l in needs_page(result).splitlines() if l.startswith('A script step reads the same inputs: ')]
    shown = line.removeprefix('A script step reads the same inputs: ').rsplit(' Whole step, ready to fill', 1)[0]
    assert len(shown) <= 600
    check_file(ws, line, 'expression_change_by_compartment_switch')


def test_a_not_planned_part_with_candidates_gets_the_first_candidates_step(tmp_path):
    ws = toy_workspace(tmp_path)
    result = ws.compose(['loop_count_per_sample'], params=PARAMS, plan_only=True,
                        parts=[{'part': 'Association with responsive gene expression'}])
    [row] = result['coverage']
    first = row['candidates'][0]['measure']
    assert row['step_skeleton']['measure'] == first
    [line] = [l for l in plan_page(result).splitlines() if l.startswith(f'A script step for {first}, the first candidate: ')]
    check_file(ws, line, first)
