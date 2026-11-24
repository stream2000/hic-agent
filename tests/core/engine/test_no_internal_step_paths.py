"""No page the agent reads names an internal step path (`steps.<step>.…`): an error the planner raises at a step's
parameter is shown by the call parameter that binds it, or, when none does, as a library defect with the way out.

The sweep: every implemented measure of the core set composed plan_only on the toy registry with nothing given; the
needs page (and the crash text, were the engine to raise) never contains `steps.`. One test per measure, so the
runners share them."""
import pytest

from hicagent.compiler import measure_registry
from hicagent.library import load
from hicagent.mcp_server import crash_text, needs_page
from tests.helpers.engine import one_sample, toy_workspace
from tests.helpers.library import SET

MEASURES = sorted(name for name, entry in measure_registry(load(SET)).items() if entry.get('kind', 'measure') == 'measure' and entry.get('status') != 'not_implemented')


@pytest.fixture(scope='module')
def ws(tmp_path_factory):
    return toy_workspace(tmp_path_factory.mktemp('no-step-paths'))


@pytest.mark.parametrize('measure', MEASURES)
def test_no_page_of_a_measure_called_with_nothing_names_an_internal_step_path(ws, measure):
    try:
        result = ws.compose([measure], plan_only=True)
    except Exception as exc:          # a crash page says what the engine raised; it must not name a step path either
        page = crash_text('compose', exc)
    else:
        page = needs_page(result) if result['status'] == 'needs_input' else ''
    assert 'steps.' not in page, [line for line in page.splitlines() if 'steps.' in line]


@pytest.fixture(scope='module')
def one(tmp_path_factory):
    return toy_workspace(tmp_path_factory.mktemp('no-step-paths-one'), one_sample)


@pytest.mark.parametrize('measure', MEASURES)
def test_no_error_where_and_no_page_of_a_measure_on_a_one_sample_dataset_names_an_internal_step_path(one, measure):
    """F1 item 5 (merge sweep): `steps.<id>.in.<slot>` stood in the `where` of 17 calls (anchor_motif_orientation, the matrix
    correlations, replicate_genomedisco ...), "needs at least 2 samples" or "named measure produces nothing"; the receipt says it at
    the measure, and so does every page."""
    from hicagent.api import public_receipt  # noqa: F401
    try:
        result = one.compose([measure], plan_only=True)
    except Exception as exc:
        page = crash_text('compose', exc)
        assert 'steps.' not in page
        return
    wheres = [e.get('where', '') for e in result.get('errors') or []]
    assert not [w for w in wheres if 'steps.' in w], wheres
    page = needs_page(result) if result['status'] == 'needs_input' else ''
    assert 'steps.' not in page, [line for line in page.splitlines() if 'steps.' in line]
