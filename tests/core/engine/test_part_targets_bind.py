"""Binding of resolved targets, stage 2.3b-d (planner/part_targets.bind_targets, called first in bind): a target becomes the
value of the parameter whose vocabulary concept `takes` its type and which an asked measure has, written as an ordinary
value (origin rule:part_targets, `changed_from` when it replaced a default) so every rule and `when:` that reads it sees it.
The caller's own value wins, a scalar form takes one value, a set goes to the one slot that accepts its type, and a
positional table scopes a target when nothing binds it. Toy library; outcomes only (values, origins, statuses, steps)."""
import pytest
import yaml

from hicagent import contract
from hicagent.compiler import compile_query
from hicagent.planner import coverage
from tests.core.engine.test_coverage_keys import registry, toy_query
from tests.helpers.engine import env, operator  # noqa: F401

CHROMS = {'chrA': 1_000_000, 'chrB': 500_000}


def concept(library, name, kind, takes, unit=None):
    folder = library.root / 'vocabulary' / 'concepts'
    folder.mkdir(parents=True, exist_ok=True)
    (folder / f'{name}.yaml').write_text(yaml.safe_dump({'name': name, 'type': kind, 'means': name, **({'unit': unit} if unit else {}),
                                                         'takes': takes}))


@pytest.fixture
def toy(env, monkeypatch):
    monkeypatch.setattr(contract, 'dataset_chroms', lambda dataset, samples=None: dict(CHROMS))
    library, dataset = env[0], env[1]
    dataset.conditions['Other'] = {'aliases': ['o']}
    concept(library, 'places', 'list[string]', {'region': 'regions', 'domain': 'regions'}, 'region')
    concept(library, 'window', 'string', {'region': 'region'}, 'region')
    concept(library, 'viewpoint', 'string', {'element': 'point'})
    concept(library, 'viewpoint_region', 'string', {'element': {'span': {'flank': 1000}}})
    concept(library, 'between', 'list[condition]', {'contrast': 'conditions'})
    slot = {'level': 'runtime_slot'}
    registry(library, counter={'parameters': {'places': slot, 'window': slot}}, profile={'parameters': {'viewpoint': slot, 'viewpoint_region': slot}},
             compare={'parameters': {'between': slot}}, plain={'parameters': {'bin_size': slot}},
             positional={'parameters': {}, 'delivers': [{'table': 'positional/t.tsv', 'columns': ['chrom', 'start', 'end', 'value']}]})
    return env


def build(env, measures=('counter', 'profile', 'compare', 'plain', 'positional'), **extra):
    library = env[0]
    parameters = {'places': {'type': 'list[string]', 'default': []}, 'window': {'type': 'string', 'default': ''},
                  'viewpoint': {'type': 'string', 'default': ''}, 'viewpoint_region': {'type': 'string', 'default': ''},
                  'between': {'type': 'list[condition]', 'default': []}, **extra}
    return toy_query(library, [(m, None) for m in measures], parameters)


def plan(env, parts, query=None, **params):
    library, dataset, store, _ = env
    return compile_query(library, dataset, store, query or build(env), params={'measures': [], **params}, parts=parts)


def targets(result):
    return {row['index']: row for row in result['how']['targets']}


def row_of(result, name):
    return next(r for r in result['how']['params'] if r['name'] == name)


def test_a_region_target_becomes_the_value_of_a_parameter_that_takes_it_and_is_recorded_as_a_rule(toy):
    result = plan(toy, [{'part': 'the first Mb of chrA', 'measures': ['counter'], 'target': {'type': 'region', 'region': 'chrA:0-1,000'}}])
    assert not result['errors'], result['errors']
    assert result['params']['places'] == ['chrA:0-1000'] and result['params']['window'] == 'chrA:0-1000'
    row = row_of(result, 'places')
    assert row['origin'] == 'rule:part_targets' and row['inputs']['part'] == 'the first Mb of chrA'
    assert row['inputs']['resolved'] == {'intervals': ['chrA:0-1000']}
    [t] = targets(result).values()
    assert t['status'] == 'bound' and {(b['measure'], b['param']) for b in t['bound']} == {('counter', 'places'), ('counter', 'window')}
    [cov] = coverage.rows_of(dict(result, query=build(toy)), [{'part': 'the first Mb of chrA', 'measures': ['counter'], 'target': {
        'type': 'region', 'region': 'chrA:0-1,000'}}])
    assert cov['status'] == 'planned' and cov['targets'][0]['status'] == 'bound'


def test_a_value_a_target_replaced_keeps_what_it_replaced(toy):
    query = build(toy)
    query['parameters']['places']['default'] = ['chrB:0-10']
    result = plan(toy, [{'part': 'x', 'measures': ['counter'], 'target': {'type': 'region', 'region': 'chrA:0-100'}}], query)
    assert result['params']['places'] == ['chrA:0-100']
    assert row_of(result, 'places')['changed_from'] == {'value': ['chrB:0-10'], 'origin': 'template', 'by': 'rule:part_targets'}


def test_an_element_target_binds_a_viewpoint_point_and_a_window_spanning_its_partners(toy):
    result = plan(toy, [{'part': 'DXZ4 and FIRRE', 'measures': ['profile'], 'target': {
        'type': 'element', 'region': 'chrA:10,000-14,000', 'partners': [{'region': 'chrA:90,000-91,000'}, {'region': 'chrB:0-10'}]}}])
    assert result['params']['viewpoint'] == 'chrA:12000'
    assert result['params']['viewpoint_region'] == 'chrA:9000-92000'      # the partners on chrA ± the 1000 flank; chrB's is no window's
    [t] = targets(result).values()
    assert t['status'] == 'bound' and 'chrB:0-10' in t['note']


def test_a_contrast_binds_the_pair_and_one_side_the_control_binds_nothing(toy):
    result = plan(toy, [{'part': 'KD vs Other', 'measures': ['compare'], 'target': {'type': 'contrast', 'conditions': ['KD', 'o']}},
                        {'part': 'against control', 'measures': ['compare'], 'target': {'type': 'contrast', 'conditions': ['Control', 'KD']}}])
    assert result['params']['between'] == ['KD', 'Other']
    assert {t['status'] for t in targets(result).values()} == {'bound', 'against_reference'}


def test_the_callers_value_is_never_overwritten_and_the_target_says_so(toy):
    result = plan(toy, [{'part': 'x', 'measures': ['counter'], 'target': {'type': 'region', 'region': 'chrA:0-100'}}],
                  places=['chrB:5-9'], window='chrB:1-2')
    assert result['params']['places'] == ['chrB:5-9'] and row_of(result, 'places')['origin'] == 'caller'
    [t] = targets(result).values()
    assert t['status'] == 'given_by_call' and t['bound'] == []


def test_a_second_target_for_a_scalar_form_is_not_taken_but_a_list_form_takes_both(toy):
    result = plan(toy, [{'part': 'a', 'measures': ['counter'], 'target': {'type': 'region', 'region': 'chrA:0-100'}},
                        {'part': 'b', 'measures': ['counter'], 'target': {'type': 'domain', 'region': 'chrB:0-50'}}])
    assert result['params']['places'] == ['chrA:0-100', 'chrB:0-50'] and result['params']['window'] == 'chrA:0-100'
    first, second = (targets(result)[i] for i in (0, 1))
    assert first['status'] == 'bound'
    assert second['status'] == 'bound' and [b['param'] for b in second['bound']] == ['places']   # `window` has no domain form
    third = plan(toy, [{'part': 'a', 'measures': ['counter'], 'target': {'type': 'region', 'region': 'chrA:0-100'}},
                       {'part': 'b', 'measures': ['counter'], 'target': {'type': 'region', 'region': 'chrB:0-50'}}])
    assert third['params']['window'] == 'chrA:0-100'                     # the first target keeps the one value
    assert third['params']['places'] == ['chrA:0-100', 'chrB:0-50']      # the list form takes both
    assert targets(third)[1]['bound'] and any(b['param'] == 'places' for b in targets(third)[1]['bound'])


def test_a_target_no_asked_measure_takes_is_not_taken_and_gives_the_measure_that_would(toy):
    library = toy[0]
    registry(library, answerer={'parameters': {'places': {'level': 'runtime_slot'}}, 'answers': ['region']})
    result = plan(toy, [{'part': 'a contrast', 'measures': ['plain'], 'target': {'type': 'contrast', 'conditions': ['KD', 'o']}}],
                  build(toy, measures=('plain',)))
    [t] = targets(result).values()
    assert t['status'] == 'not_taken' and 'no asked measure takes a contrast target' in t['reason']
    again = plan(toy, [{'part': 'a place', 'measures': ['plain'], 'target': {'type': 'region', 'region': 'chrA:0-100'}}],
                 build(toy, measures=('plain', 'answerer')), measures=['plain'])
    [t] = targets(again).values()
    assert t['status'] == 'not_taken' and t['give'] == [{'measure': 'answerer'}]
    assert again['params']['places'] == []                                # nothing was bound


def test_a_positional_table_scopes_a_region_target_when_no_parameter_takes_it(toy):
    result = plan(toy, [{'part': 'what is at chrA:100-900?', 'measures': ['positional'],
                         'target': {'type': 'region', 'region': 'chrA:100-900'}}], build(toy, measures=('positional', 'plain')))
    [t] = targets(result).values()
    assert t['status'] == 'scoped' and t['scoped'] == [{'measure': 'positional', 'table': 'positional/t.tsv'}]
    assert not t['bound']


def test_a_step_that_reads_the_bound_value_is_planned_because_of_it(toy):
    library = toy[0]
    query = build(toy, measures=('counter', 'plain'))
    query['measures'] = [{'measure': 'counter', 'when': 'places'}, {'measure': 'plain'}]
    query['outputs']['counter_table']['when'] = '$places'
    plain = plan(toy, [], query)
    bound = plan(toy, [{'part': 'x', 'measures': ['counter'], 'target': {'type': 'region', 'region': 'chrA:0-100'}}], query)
    assert 'counter_table' not in plain['outputs'] and 'counter_table' in bound['outputs']
    assert 'counter_table' in plain['not_produced'] and 'counter_table' not in bound['not_produced']
