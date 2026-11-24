"""The pages say the coverage (stage 2.3-i): the plan page has one `Coverage:` line right after its head (no list prefix, so
the page's first listed item is unchanged), the explain first screen lists the parts that fall short, and the run's
README names them under Not answered. Outcomes only: the parts and statuses appear; never the wording of a reason."""
from hicagent.mcp_server import lifecycle_wire, wire
from hicagent.planner import coverage
from tests.core.engine.test_not_produced import QUESTION, flow
from tests.helpers.engine import toy_workspace

ROWS = [{'part': 'strength', 'measures': ['strength'], 'status': 'planned', 'reason': None, 'give': None, 'by_measure': {}},
        {'part': 'where it changes', 'measures': ['change'], 'status': 'not_planned', 'reason': 'switch off (plots)',
         'give': [{'param': 'plots', 'value': '["enabled"]'}], 'by_measure': {}}]


def test_the_line_names_every_part_with_its_status_and_a_reason_only_for_a_part_that_falls_short():
    line = coverage.coverage_line(ROWS)
    assert line.startswith('Coverage: ') and not line.startswith('- ') and '\n' not in line
    assert 'strength → planned' in line and 'where it changes → not_planned' in line and 'switch off (plots)' in line
    assert coverage.coverage_line([]) is None and coverage.coverage_line(None) is None
    assert [r['part'] for r in coverage.short_rows(ROWS)] == ['where it changes']
    # a part that was planned but failed at run time falls short too
    assert [r['part'] for r in coverage.short_rows([dict(ROWS[0], result='failed')])] == ['strength']
    [row] = coverage.readme_lines(ROWS)
    assert row.startswith('- where it changes: not_planned') and 'plots' in row


def test_the_plan_page_the_first_screen_and_the_readme_carry_the_parts(tmp_path):
    ws = toy_workspace(tmp_path)
    call = dict(flow=str(flow(tmp_path)), question=QUESTION)
    plan = ws.run(**call, plan_only=True)
    text = wire(plan).content[0].text
    lines = text.split('\n')
    assert lines[0].startswith('Plan compiled') and lines[1].startswith('Coverage: ')
    assert plan['coverage'][0]['part'] in lines[1] and plan['coverage'][0]['status'] in lines[1]
    page = lifecycle_wire(ws.explain(**call)).structured_content
    assert {r['part'] for r in page['coverage']} == {r['part'] for r in plan['coverage'] if r['status'] != 'planned'}
    ran = ws.run(**call)
    readme = (tmp_path / ran['delivery_folder'] / 'README.md').read_text()
    assert '## Not answered' in readme and plan['coverage'][0]['part'] in readme
