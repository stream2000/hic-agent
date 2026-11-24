"""F1 item 1 (Q01 If r1 idx 18, r2 idx 16): a failure about a file the step was given names the routes the caller has, not
only the fact. Decided from structured information, never from the message: the exception the operator raised is marked
`input_file`, or the file a step could not open is one of its inputs. The relay carries NO_NEW_FILES and the route line."""
import re

from hicagent.api import public_receipt
from hicagent.compiler import INPUT_FILE_ROUTES, NO_NEW_FILES
from hicagent.mcp_server import wire
from tests.helpers.executor import compiled, execute, step
from tests.helpers.library_tree import REPO

ROUTES = ('What you can do: read the readable part with your own step (the script page shows how), run without this sample '
          'and say so in the answer, or report the part as not done with this reason.')


def page_of(setup, params):
    receipt = execute(setup, compiled([step("first", params=params)]))
    return receipt, wire(public_receipt(receipt)).content[0].text


def test_the_route_line_is_the_text_the_lead_wrote():
    assert INPUT_FILE_ROUTES == ROUTES


def test_an_operator_failure_marked_input_file_carries_no_new_files_and_the_routes(setup):
    receipt, page = page_of(setup, {"input_file": True})
    [error] = receipt["errors"]
    assert error["input_file"] is True
    assert error["hint"] == NO_NEW_FILES + "\n" + ROUTES
    assert "a NUL byte at line 3" in page and NO_NEW_FILES in page and page.index(NO_NEW_FILES) < page.index(ROUTES)


def test_a_missing_input_file_of_the_step_carries_the_routes(setup):
    receipt, page = page_of(setup, {"missing_input": True})
    assert receipt["errors"][0]["input_file"] is True and ROUTES in page


def test_a_failure_about_something_else_does_not(setup):
    for params in ({"fail": True}, {"fault": True}):
        receipt, page = page_of(setup, params)
        assert not receipt["errors"][0].get("input_file") and ROUTES not in page and NO_NEW_FILES not in page


def test_a_partial_run_names_the_routes_under_the_failed_quantity(setup):
    plan = compiled([step("bad", params={"input_file": True}), step("good", params={"value": "x"})])
    plan["outputs"] = {"good": {"from": "good", "type": "toy"}, "bad": {"from": "bad", "type": "toy"}}
    receipt = execute(setup, plan)
    assert receipt["status"] == "partial"
    assert ROUTES in receipt["failed_steps"][0]["error"]
    assert ROUTES in wire(public_receipt(receipt)).content[0].text if receipt.get("deliverables") else True


def test_no_operator_of_the_core_set_tells_the_caller_to_supply_replace_or_download_a_file():
    """Class: the route is the engine's to say (the relay above), and nobody supplies a new file in a session."""
    pattern = re.compile(r'replace the|re-?download|provide a new|supply a', re.I)
    core = REPO / 'sets' / 'core'
    found = [f'{path.relative_to(core)}:{n}: {line.strip()[:100]}'
             for path in sorted(core.rglob('*')) if path.suffix in ('.py', '.yaml') and 'tests' not in path.parts
             for n, line in enumerate(path.read_text().splitlines(), 1) if pattern.search(line)]
    assert found == []
