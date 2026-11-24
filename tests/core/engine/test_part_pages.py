"""The pages say the typed targets (stage 2.3b-j): the plan page's Coverage line carries `[<type>: <status>]` per part and says
when the rows are per measure because no parts were given; a measure's describe page lists the target types its parameters take
and the types it answers; the `run` and `compose` tool descriptions say what `target` is. Outcomes: the types, statuses and
names appear; never the wording of a reason."""
import asyncio

from hicagent.mcp_server import plan_page
from hicagent.planner import coverage
from tests.helpers.engine import mcp_server, toy_workspace

ROWS = [{'part': 'the domain', 'measures': ['region_contact_counts'], 'status': 'planned', 'reason': None, 'give': None,
         'by_measure': {}, 'targets': [{'type': 'domain', 'status': 'bound', 'reason': None, 'give': None}]},
        {'part': 'plain', 'measures': ['decay_slope'], 'status': 'planned', 'reason': None, 'give': None, 'by_measure': {}}]


def test_the_line_gives_each_target_its_type_and_status_and_a_part_without_one_nothing():
    line = coverage.coverage_line(ROWS)
    assert 'the domain → planned [domain: bound]' in line
    assert line.endswith('plain → planned') and line.count('[') == 1
    assert coverage.coverage_line(ROWS, given=False).startswith('Coverage: per measure (no parts given):')
    assert coverage.coverage_line(ROWS).startswith('Coverage: ') and not coverage.coverage_line(ROWS).startswith('Coverage: per')


def test_the_plan_page_says_per_measure_without_parts_and_the_target_status_with_them(tmp_path):
    ws = toy_workspace(tmp_path)
    plain = ws.compose(['region_contact_counts'], params={'contact_regions': ['chrA:0-20000']}, plan_only=True)
    assert plan_page(plain).splitlines()[1].startswith('Coverage: per measure (no parts given):')
    parts = [{'part': 'the window', 'measures': ['region_contact_counts'], 'target': {'type': 'region', 'region': 'chrA:0-20000'}}]
    named = ws.compose(['region_contact_counts'], plan_only=True, parts=parts)
    line = plan_page(named).splitlines()[1]
    assert line.startswith('Coverage: the window') and '[region: bound]' in line and 'no parts given' not in line


def test_a_measure_page_lists_the_target_types_it_takes_and_answers(tmp_path):
    ws = toy_workspace(tmp_path)
    page = ws.describe('region_contact_counts')
    assert page['takes_targets']['region'] == ['contact_regions'] and set(page['takes_targets']['domain']) == {'contact_regions', 'domain_windows'}
    assert page['answers_targets'] == {'types': ['region', 'domain'], 'cost': 'moderate'}
    other = ws.describe('decay_slope')
    assert 'answers_targets' not in other and 'region' not in other.get('takes_targets', {})


def test_the_run_and_compose_descriptions_name_the_target_and_its_types(tmp_path):
    server, _ = mcp_server(tmp_path)
    tools = {t.name: t.description for t in asyncio.run(server.list_tools())}
    for name in ('run', 'compose'):
        assert 'target' in tools[name] and 'region' in tools[name] or name == 'compose' and 'parts as for run' in tools[name]
    assert all(kind in tools['run'] for kind in ('region', 'domain', 'element', 'contrast', 'series', 'features'))
