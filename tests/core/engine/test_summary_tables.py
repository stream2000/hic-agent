"""The tables a summary step reads that no output of its measure's own fragments holds (S3-6): the plan keeps the outputs of a step
that writes a table an asked measure delivers (compiler.table_outputs), and the measure's summary step reads those it names, so its rows
are not empty for want of the table (the summary of the loop counts, loop_pair_retention/summary.tsv; that of the insulation change,
compare_positions/summary.tsv). A template run (no measure asked, nothing pruned) reads the same tables: the wiring is one rule
(planner/prune.read_tables) for both paths. A measure's own tables and those of another measure's fragments are not touched."""
import shutil
from pathlib import Path

import pytest

from hicagent.compiler import input_refs
from tests.helpers.engine import toy_workspace
from tests.helpers.library import REPO

CASES = [('loop_count_per_sample', 'loop_pair_retention', 'calls.pairs.summary'),
         ('boundary_insulation_change', 'compare_positions', 'strength.compare.summary')]
TEMPLATE = {'loop_count_per_sample': 'time-course-endpoints', 'boundary_insulation_change': 'structure-change-recovery'}


@pytest.fixture(scope='module')
def ws(tmp_path_factory):
    tmp = tmp_path_factory.mktemp('tables')
    repo = Path(shutil.copytree(REPO, tmp / 'assets', ignore=shutil.ignore_patterns('deferred', '__pycache__', '.git')))
    return toy_workspace(tmp, assets_dir=repo)


@pytest.mark.parametrize('measure,operator,ending', CASES)
def test_the_summary_step_reads_the_table_a_step_beside_the_measures_fragments_writes(ws, measure, operator, ending):
    plan = ws.compose([measure], plan_only=True, params={'chroms': ['chrA']})
    assert plan['status'] == 'completed', plan.get('errors')
    steps = {s['id']: s for s in ws.store.read_receipt(plan['run_id'])['expanded']}
    summary = steps[measure + '_summary']
    refs = [r for item in summary['in']['tables'] for r in input_refs(item)]
    assert any(r.endswith(ending) for r in refs), refs
    # the step that makes it is one of the plan, and the summary runs after it
    made = [r.rpartition('.')[0] for r in refs if r.endswith(ending)]
    assert all(steps[m]['operator'] == operator for m in made)
    order = list(steps)
    assert all(order.index(m) < order.index(summary['id']) for m in made)


@pytest.mark.parametrize('measure,operator,ending', CASES)
def test_a_template_run_wires_the_same_plan_time_table_though_no_measure_is_asked_and_nothing_is_pruned(ws, measure, operator, ending):
    """The generated template is not pruned (`measures: []` is every measure of it), so no call names the measure and `table_outputs`
    keeps nothing: the summary step of the measure reads the table the plan writes all the same."""
    plan = ws.run(TEMPLATE[measure], params={'chroms': ['chrA'], 'measures': []}, plan_only=True)
    steps = {s['id']: s for s in ws.store.read_receipt(plan['run_id'])['expanded']}
    summary = steps[measure + '_summary']
    refs = [r for item in summary['in']['tables'] for r in input_refs(item)]
    assert any(r.endswith(ending) for r in refs), refs
    made = [r.rpartition('.')[0] for r in refs if r.endswith(ending)]
    assert all(steps[m]['operator'] == operator for m in made)
    order = list(steps)
    assert all(order.index(m) < order.index(summary['id']) for m in made)
    assert len(refs) == len(set(refs))
