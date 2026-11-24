"""S1/S2/S3/S8 of the compile-only sweep: a one-condition dataset resolves reference_condition to its only condition; a
required parameter's line says what it is; a measure's own error line folds the step-level errors of the same measure.

The sweep: every implemented measure of the core set composed plan_only on a one-condition toy dataset with no declared
control; no page asks for reference_condition. One test per measure, so the runners share them."""
import pytest

from hicagent.compiler import measure_registry, required_text
from hicagent.library import load
from hicagent.mcp_server import needs_page
from tests.helpers.engine import one_sample, toy_workspace
from tests.helpers.library import SET

MEASURES = sorted(name for name, entry in measure_registry(load(SET)).items()
                  if entry.get('kind', 'measure') == 'measure' and entry.get('status') != 'not_implemented')


def one_condition(raw):
    one_sample(raw)
    raw['defaults'].pop('reference_condition', None)


@pytest.fixture(scope='module')
def ws(tmp_path_factory):
    return toy_workspace(tmp_path_factory.mktemp('one-condition'), one_condition)


@pytest.mark.parametrize('measure', MEASURES)
def test_no_page_of_a_one_condition_dataset_asks_for_the_reference_condition(ws, measure):
    result = ws.compose([measure], plan_only=True)
    page = needs_page(result) if result['status'] == 'needs_input' else ''
    asking = [line for line in page.splitlines()
              if 'reference_condition' in line and not line.startswith('A script step reads the same inputs')]
    assert not asking, asking


def rows_with(value, key, wanted):
    """Every dict inside `value` whose `key` is `wanted`."""
    if isinstance(value, dict):
        yield from ([value] if value.get(key) == wanted else [])
        for v in value.values():
            yield from rows_with(v, key, wanted)
    elif isinstance(value, list):
        for v in value:
            yield from rows_with(v, key, wanted)


def test_the_only_condition_is_the_reference_with_its_own_origin(ws):
    result = ws.compose(['boundary_count_change'], plan_only=True)
    rows = list(rows_with(result, 'origin', 'dataset:only_condition'))
    assert rows, 'no parameter row has the origin dataset:only_condition'


def test_a_measure_error_line_is_the_only_line_of_that_measure(ws):
    result = ws.compose(['matrix_pearson_correlation'], plan_only=True)
    page = needs_page(result)
    mine = [line for line in page.splitlines() if line.startswith('- ')]
    assert len(mine) == 1, page
    assert any(e.get('folded_into') for e in result.get('errors') or []) or not any(
        e['where'].startswith('steps.') for e in result.get('errors') or []), result.get('errors')


def test_the_required_line_says_what_the_parameter_is_and_the_options():
    story = {'means': 'the sets of binding sites to read', 'set_type': 'interval_set', 'options': ['a', 'b']}
    assert required_text('site_sets', story) == (
        'site_sets: the sets of binding sites to read; not given, and this dataset has no rule for it. '
        'Options here: a, b; ask the user where one is present; otherwise choose and say which and why.')


def test_the_required_line_without_options_says_the_way_out():
    story = {'means': None, 'set_type': 'interval_set', 'options': []}
    assert required_text('site_sets', story) == (
        'site_sets: not given, and this dataset has no rule for it. This dataset registers no interval_set; '
        'declare one with external_sets (describe(names=["external_sets"])) or leave this measure out.')
