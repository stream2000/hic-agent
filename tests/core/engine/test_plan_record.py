"""The plan record (stage 2.2-a): each how.params row says where its value came from (`origin`), what the rule that derived
it read (`inputs`), the citation of a measure's value (`source`), the values it was chosen over (`alternatives`) and what a
rule replaced (`changed_from`); the old keys (`from`, `rule`, `rule_value`) stay. A .hic normalization vector a default
chose, that the registry's list for the file does not name, is said in words with the vector's name."""
import re

from hicagent.contract import Contract, unlisted_vectors, vector_rows
from hicagent.planner.state import Plan
from hicagent.schema import sha256_file
from tests.helpers.engine import toy_workspace
from tests.helpers.hic_file import write_hic

ORIGIN = re.compile(r'^(caller|template|measure(:.+)?|dataset:.+|rule:.+|preset:.+)$')


def rows_of(plan):
    return {row['name']: row for row in plan['how']['params']}


def test_every_parameter_row_has_an_origin_and_a_derived_value_says_what_it_read(tmp_path):
    ws = toy_workspace(tmp_path)
    plan = ws.compose(['compartment_strength', 'loop_strength'], plan_only=True, params={'bin_size': 50000})
    rows = rows_of(plan)
    assert rows and all(ORIGIN.match(row['origin']) for row in rows.values())
    assert all('from' in row for row in rows.values())                      # the old word stays beside the new one
    # a family slot the common bin_size set; the compartment grid it left alone names that size as the alternative
    assert rows['loop_bin_size']['origin'] == 'rule:common_bin_size'
    assert rows['loop_bin_size']['inputs']['params'] == {'bin_size': 50000}
    assert rows['compartment_bin_size']['origin'].startswith('rule:')
    assert [alt['value'] for alt in rows['compartment_bin_size']['alternatives']] == [50000]
    # a registry convention, a rule over the registry (reads the parameters it names), and a measure's own value
    assert rows['reference_condition']['origin'].startswith('dataset:')
    assert rows['conditions']['origin'] == 'rule:dataset.other_conditions'
    assert rows['conditions']['inputs']['params']['reference_condition'] == rows['reference_condition']['value']
    measured = [row for row in rows.values() if row['origin'].startswith('measure:')]
    assert measured and all(row['from'] == 'measure' for row in measured)
    assert any('source' in row for row in measured)                         # the citation of the measure's value


def test_a_value_the_caller_pinned_where_a_rule_gives_another_names_the_rule_value_as_an_alternative(tmp_path):
    ws = toy_workspace(tmp_path)
    free = rows_of(ws.compose(['compartment_strength'], plan_only=True))['chroms']
    assert free['origin'].startswith('rule:') and 'alternatives' not in free
    pinned = ws.compose(['compartment_strength'], plan_only=True, params={'chroms': ['chrA']})
    row = rows_of(pinned)['chroms']
    assert row['origin'] == 'caller' and row['from'] == 'caller' and row['value'] == ['chrA']
    assert [alt['value'] for alt in row['alternatives']] == [free['value']] and row['rule_value'] == free['value']
    assert row['alternatives'][0]['origin'].startswith('rule:')


def test_the_switch_a_named_measure_turns_on_and_the_measures_the_call_asked_say_it_is_the_asked_switch_rule(tmp_path):
    # 2.4-g: the composer no longer writes origin markers into the parameter specs; the planner reads `asked_switch` /
    # `declared_choice` off the `default_from` the composer gave beside the literal
    ws = toy_workspace(tmp_path)
    rows = rows_of(ws.compose(['library_batches'], plan_only=True, params={'bin_size': 50000}))
    assert rows['batch_check']['origin'] == 'rule:asked_switch' and rows['batch_check']['value'] == ['enabled']
    assert rows['batch_check']['inputs'] == {'objects': ['library_batches']}
    assert rows['measures']['origin'] == 'rule:asked_switch' and rows['measures']['value'] == ['library_batches']
    assert not any(row['origin'].startswith('composer:') for row in rows.values())


def test_plan_set_writes_the_value_the_old_word_and_the_record_in_one_place_and_a_replacement_says_what_it_replaced():
    plan = Plan()
    plan.update(values={}, sources={}, record={})
    plan.set('p', ['enabled'], 'data', 'rule:x', inputs={'params': {'q': 1}})
    assert plan.values == {'p': ['enabled']} and plan.sources == {'p': 'data'}
    assert plan.record['p'] == {'from': 'data', 'origin': 'rule:x', 'inputs': {'params': {'q': 1}}}
    plan.set('p', [], 'single_sample', 'rule:y', changed_from=plan.replaced('p', ['enabled'], 'rule:y'))
    assert plan.values['p'] == [] and plan.sources['p'] == 'single_sample'
    assert plan.record['p'] == {'from': 'single_sample', 'origin': 'rule:y', 'changed_from': {
        'value': ['enabled'], 'origin': 'rule:x', 'by': 'rule:y', 'inputs': {'params': {'q': 1}}}}


def test_how_switched_on_by_is_read_from_the_record_also_when_a_later_rule_replaced_the_value():
    from hicagent.planner.report import enabled_by
    record = {'a': {'from': 'caller', 'origin': 'rule:enabled_by', 'inputs': {'params': {'x': 1}}},
              'b': {'from': 'caller', 'origin': 'rule:enabled_by', 'inputs': {'objects': ['pc1_samples']}},
              'c': {'from': 'single_sample', 'origin': 'rule:y', 'changed_from': {'value': ['enabled'], 'by': 'rule:y',
                    'origin': 'rule:enabled_by', 'inputs': {'params': {'z': 2}}}},
              'd': {'from': 'caller', 'origin': 'caller'}}
    assert enabled_by(record) == {'a': 'x', 'b': 'pc1_samples', 'c': 'z'}


# ---- the .hic vector choice (overseer 11-22, S1c-vectors-footer) ---------------------------------------------------------

def hic_workspace(tmp_path, footer, registry):
    def register(raw):
        control = raw['samples']['C1']['files']
        sizes = control['mcool']['resolutions'][50000]['chromsizes']
        path = write_hic(tmp_path / 'c1.hic', chroms=list(sizes.items()), resolutions=[50000], vectors={50000: footer})
        control['hic'] = dict(path=str(path), sha256=sha256_file(path), size=path.stat().st_size,
                              mtime_ns=path.stat().st_mtime_ns, resolutions=[50000], normalizations=registry, chromsizes=sizes)
    return toy_workspace(tmp_path, register)


def test_a_default_vector_the_registry_does_not_list_is_recorded_per_sample_and_resolution_and_said_in_words(tmp_path):
    ws = hic_workspace(tmp_path, footer=['KR', 'SCALE'], registry=['KR'])
    plan = ws.compose(['loop_strength'], plan_only=True, params={'bin_size': 50000})
    row = rows_of(plan)['hic_normalization']
    assert row['value'] == 'SCALE' and row['origin'] == 'rule:dataset.hic_vector'
    assert {'hic.footer_vectors', 'registry.normalizations'} <= set(row['inputs']['facts'])
    assert row['inputs']['vectors'] == [dict(sample='C1', resolution=50000, footer=['KR', 'SCALE'], registry=['KR'],
                                             chosen='SCALE')]
    (said,) = plan['how']['hic_vectors']
    assert said['vector'] == 'SCALE' and said['samples'] == ['C1'] and 'SCALE' in said['hint']
    # the registry lists it: nothing to say
    (tmp_path / 'listed').mkdir()
    listed = hic_workspace(tmp_path / 'listed', footer=['KR', 'SCALE'], registry=['KR', 'SCALE'])
    plan = listed.compose(['loop_strength'], plan_only=True, params={'bin_size': 50000})
    assert rows_of(plan)['hic_normalization']['inputs']['vectors'][0]['chosen'] == 'SCALE'
    assert 'hic_vectors' not in plan['how']


def test_the_vector_table_gives_what_the_footer_and_the_registry_say_and_vectors_at_follows_it(tmp_path):
    path = write_hic(tmp_path / 'f.hic', chroms=[('chr1', 100000)], resolutions=[5000, 25000],
                     vectors={5000: ['KR'], 25000: ['KR', 'SCALE']})
    held = Contract(sample='S', format='hic', resolutions=[5000, 25000], declared_normalizations=['VC'],
                    file={'path': str(path)})
    table = held.vector_table([5000, 25000])
    assert table['footer'] == {5000: ['KR'], 25000: ['KR', 'SCALE']} and table['registry'] == ['VC']
    assert table['held'] == ['KR'] == held.vectors_at([5000, 25000])
    assert held.vector_table(25000)['held'] == ['KR', 'SCALE'] == held.vectors_at(25000)
    assert held.vector_table()['held'] == ['VC'] and held.vector_table()['footer'] is None       # no resolution named
    assert held.vector_table(1000)['held'] == ['VC'] and held.vector_table(1000)['footer'] is None  # not a listed one
    rows = vector_rows({'S': held.vector_table([5000, 25000])}, 'KR')
    assert [r['resolution'] for r in rows] == [5000, 25000]
    assert len(unlisted_vectors(rows)) == 2                                  # KR is in the footer, not in the registry's ['VC']


# ---- 2.2-h: the options a measure declares for a parameter are on every row of it ---------------------------------------

def declared_rows(tmp_path, params=None):
    ws = toy_workspace(tmp_path)
    plan = ws.compose(['compartment_strength'], plan_only=True, params=params or {})
    return {row['name']: row for row in plan['how']['params']}


def test_a_row_lists_the_options_its_measure_declares_with_their_source_changed_or_not(tmp_path):
    rows = declared_rows(tmp_path)
    axis = rows['compartment_axis']
    assert axis['value'] == 'e1_unless_off_axis' and axis['from'] != 'caller'
    assert [(a['value'], a['origin'], a['why']) for a in axis['alternatives']] == [
        ('E1', 'measure:reference_pc1', 'declared alternative'), ('gc', 'measure:reference_pc1', 'declared alternative')]
    assert axis['alternatives'][0]['source']['tool'] == 'cooltools'
    (tmp_path / 'b').mkdir()
    pinned = declared_rows(tmp_path / 'b', {'compartment_axis': 'E1'})['compartment_axis']
    assert pinned['value'] == 'E1' and [a['value'] for a in pinned['alternatives']] == ['gc']     # the options it has but the one it holds


def test_a_value_the_caller_restated_keeps_origin_caller_and_says_which_default_it_equals(tmp_path):
    rows = declared_rows(tmp_path, {'orientation_track': 'gc'})
    row = rows['orientation_track']
    assert (row['origin'], row['equals_default']) == ('caller', 'measure:reference_pc1')
    assert [a['value'] for a in row['alternatives']] == ['gene_density']
    assert 'equals_default' not in rows['compartment_axis']


# ---- 2.4-h: a declared choice lists the other values its group declares -------------------------------------------------

def test_a_declared_choice_lists_the_values_the_groups_other_members_declare_once_and_a_default_row_keeps_its_own_list(tmp_path):
    ws = toy_workspace(tmp_path)
    chosen = rows_of(ws.compose(['compartment_strength_product'], plan_only=True))['compartment_axis']
    # compartment_strength_product declares E1 for the axis where the family's members default to e1_unless_off_axis: its row is that
    # measure's choice and lists e1_unless_off_axis, declared by another member, once (and gc, which the product declares itself)
    assert chosen['value'] == 'E1' and chosen['origin'] == 'measure:compartment_strength_product'
    assert [(a['value'], a['why']) for a in chosen['alternatives']] == [('e1_unless_off_axis', 'declared choice'), ('gc', 'declared alternative')]
    other = chosen['alternatives'][0]
    assert other['origin'].startswith('measure:') and other['origin'] != chosen['origin'] and other['source']
    # the family default row (no declared choice) is unchanged: it lists what its measure declares as alternatives
    (tmp_path / 'b').mkdir()
    default = declared_rows(tmp_path / 'b')['compartment_axis']
    assert [(a['value'], a['why']) for a in default['alternatives']] == [('E1', 'declared alternative'), ('gc', 'declared alternative')]
