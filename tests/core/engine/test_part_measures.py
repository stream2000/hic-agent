"""Part measures, stage 2.3b-e (planner/compose/select.part_measures): a part adds the registered measures it names that the
request lacks, and for a typed target none of its measures takes or scopes, the measures declaring `answers: [<type>]` whose
cost is cheap or moderate (a dearer one is left for the coverage give). A part that only names measures the call already asks
for adds nothing. The origin is on the `measures` row of the plan. Outcomes only: which measures, which origin."""
import pytest

from hicagent import composing
from tests.helpers.engine import render_module, toy_workspace

REGION = {'type': 'region', 'region': 'chrA:0-1000'}


def select(measures, parts, change=None):
    composer = render_module()
    registry = composer.registry()
    for name, fields in (change or {}).items():
        registry[name] = {**registry[name], **fields}
    request = composing.request_of(measures, parts=parts)
    return composer.measure_selection(request, registry)


def entries(out):
    return [e['measure'] for e in out['entries']]


def test_a_part_naming_an_unasked_registered_measure_adds_it_and_one_naming_only_asked_measures_adds_nothing():
    asked = ['loop_count_per_sample']
    plain = select(asked, None)
    inert = select(asked, [{'part': 'how many loops?', 'measures': ['loop_count_per_sample']}])
    assert entries(inert) == entries(plain) and 'part_measures' not in inert and inert['head'] == plain['head']
    more = select(asked, [{'part': 'and the decay?', 'measures': ['decay_curve']}])
    assert 'decay_curve' in entries(more) and more['part_measures'] == [{'part': 'and the decay?', 'type': None, 'added': ['decay_curve']}]
    assert more['head']['parameter_overrides']['measures']['part_measures'] == more['part_measures']
    # a name the registry lacks is coverage information, not an error and not an addition
    missing = select(asked, [{'part': 'x', 'measures': ['no_such_measure']}])
    assert entries(missing) == entries(plain) and not missing['problems']


def test_a_target_nothing_takes_adds_the_measure_that_answers_it_up_to_moderate_cost():
    asked = ['loop_count_per_sample']
    part = [{'part': 'what is at the start of chrA?', 'measures': ['loop_count_per_sample'], 'target': REGION}]
    # the library's own answering measure is set aside, so the test names the only one that answers a region
    alone = {'region_contact_counts': {'answers': []}}
    for cost in ('cheap', 'moderate'):
        out = select(asked, part, {**alone, 'decay_curve': {'answers': ['region'], 'cost': cost}})
        assert 'decay_curve' in entries(out) and out['part_measures'] == [
            {'part': 'what is at the start of chrA?', 'type': 'region', 'added': ['decay_curve']}]
    dear = select(asked, part, {**alone, 'decay_curve': {'answers': ['region'], 'cost': 'expensive'}})
    assert 'decay_curve' not in entries(dear) and 'part_measures' not in dear
    undeclared = select(asked, part, {**alone, 'decay_curve': {'answers': ['region']}})
    assert 'decay_curve' not in entries(undeclared)
    # the library declares region_contact_counts as the measure that answers a region and a domain
    shipped = select(asked, part)
    assert shipped['part_measures'] == [{'part': 'what is at the start of chrA?', 'type': 'region', 'added': ['region_contact_counts']}]


def test_a_part_whose_own_measure_takes_or_scopes_the_target_adds_nothing():
    taking = [{'part': 'x', 'measures': ['region_contact_counts'], 'target': REGION}]       # contact_regions takes a region
    out = select(['region_contact_counts'], taking, {'decay_curve': {'answers': ['region'], 'cost': 'cheap'}})
    assert 'decay_curve' not in entries(out) and 'part_measures' not in out
    scoped = select(['boundary_count_change'], [{'part': 'x', 'measures': ['boundary_count_change'], 'target': REGION}],
                    {'decay_curve': {'answers': ['region'], 'cost': 'cheap'}})
    # a measure with a positional table (chrom, start, end) scopes the target, so nothing is added for it
    positional = any({'chrom', 'start', 'end'} <= set(d.get('columns') or []) for d in render_module().registry()['boundary_count_change']['delivers'])
    assert ('decay_curve' not in entries(scoped)) == positional


def test_a_composed_plan_records_part_measures_as_the_origin_of_the_measures_list(tmp_path):
    ws = toy_workspace(tmp_path)
    params = {'chroms': ['chrA'], 'registered_sample_loops': []}
    plain = ws.compose(['loop_count_per_sample'], params=params, plan_only=True)
    more = ws.compose(['loop_count_per_sample'], params=params, plan_only=True,
                      parts=[{'part': 'and what the loops keep', 'measures': ['loop_retention']}])
    assert more['status'] == 'completed', more.get('errors')
    row = next(r for r in more['how']['params'] if r['name'] == 'measures')
    assert row['origin'] == 'rule:part_measures' and row['inputs']['added'] == ['loop_retention']
    assert 'loop_retention' in row['value'] and 'loop_retention' not in next(r for r in plain['how']['params'] if r['name'] == 'measures')['value']
    assert any(p['part'] == 'and what the loops keep' and p['status'] != 'not_planned' for p in more['coverage'])


def test_a_part_whose_target_the_call_could_not_resolve_adds_no_answering_measure_and_the_rest_of_the_plan_stays(tmp_path):
    ws = toy_workspace(tmp_path)
    params = {'chroms': ['chrA'], 'registered_sample_loops': []}
    plain = ws.compose(['loop_count_per_sample'], params=params, plan_only=True)
    # an element no table of the dataset names: nothing to bind, so no measure is added for it
    lost = ws.compose(['loop_count_per_sample'], params=params, plan_only=True,
                      parts=[{'part': 'the element', 'target': {'type': 'element', 'name': 'NOPE'}}])
    assert lost['status'] == plain['status'] == 'completed'
    ids = lambda r: [s['operator'] for s in ws.store.read_receipt(r['run_id'])['expanded']]
    assert ids(lost) == ids(plain)
    [row] = lost['how']['targets']
    assert row['status'] == 'unresolved' and row['give'] == [{'param': 'region', 'value': 'chrom:start-end'}]
    # the same part with coordinates resolves, so the answering measure is added
    found = ws.compose(['loop_count_per_sample'], params=params, plan_only=True,
                       parts=[{'part': 'the element', 'target': {'type': 'element', 'name': 'NOPE', 'region': 'chrA:0-1000'}}])
    assert 'virtual_4c_profile' in next(r for r in found['how']['params'] if r['name'] == 'measures')['value']


def test_a_part_flagged_unresolved_still_adds_the_measures_it_names():
    out = select(['loop_count_per_sample'], [{'part': 'x', 'measures': ['decay_curve'], 'target': REGION, 'unresolved': True}])
    assert 'decay_curve' in entries(out) and 'region_contact_counts' not in entries(out)
