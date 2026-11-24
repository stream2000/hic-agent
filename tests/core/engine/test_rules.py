"""Named rules (stage 2.2-b): a parameter's default is `default_from: <rule>[:<arg>…]`, looked up in planner/rules.py. The
rule is handed only the parameters it declares it reads, the plan record says which rule gave the value and what it read,
and a rule that reads a parameter its template resolves later is reported (it would read an unset value)."""
from types import SimpleNamespace

import pytest

from hicagent.library.load import load
from hicagent.planner import rules
from hicagent.planner.bind import resolution_of
from tests.helpers.engine import toy_workspace
from tests.helpers.library import SET

EXAMPLES = {'literal': 'literal:a:b', 'param': 'param:p', 'param_or': 'param_or:p:dataset.time_unit',
            'dataset.registered_features': 'dataset.registered_features:tad'}


def example(name):
    return {'default_from': EXAMPLES.get(name, name)}


def test_the_default_from_string_is_the_rule_name_then_its_arguments_and_a_literal_keeps_its_colons():
    assert rules.parse('dataset.library_qc') == ('dataset.library_qc', [])
    assert rules.parse('dataset.registered_features:loop') == ('dataset.registered_features', ['loop'])
    assert rules.parse('literal:a:b') == ('literal', ['a:b'])
    assert rules.parse('param_or:chroms:assembly.autosomes') == ('param_or', ['chroms', 'assembly.autosomes'])
    assert rules.parse('no.such.rule:x') == ('no.such.rule', [])      # not registered: the planner takes the chain's branch


def test_the_asked_switch_rule_names_the_measures_a_literal_the_composer_wrote_stands_for_and_a_declared_slot_names_its_measure():
    from hicagent.planner.bind import _default_row
    on = {'default': ['enabled'], 'asked_by': ['a', 'b']}
    assert _default_row('p', on, 'query', None) == {'origin': 'rule:asked_switch', 'inputs': {'objects': ['a', 'b']}}
    assert _default_row('measures', {'default': ['a'], 'asked_by': []}, 'query', None) == {'origin': 'rule:asked_switch'}
    assert _default_row('p', {'default': 3, 'declared_by': ['a', 'b']}, 'query', None) == {
        'origin': 'measure:a', 'inputs': {'objects': ['a', 'b']}}
    assert _default_row('p', {'default': 3}, 'query', None) == {'origin': 'template'}
    assert rules.RULES['asked_switch']['fn'](['a'], {'spec': on}) == dict(value=['enabled'], source='query', objects=['a'])
    assert rules.entry('asked_switch') is None       # applied by the bind stage to the composer's literal, not by a default_from
    assert rules.chosen_by('rule:asked_switch', composed=True) == 'default' and rules.chosen_by('preset:fast') == 'verify'


def test_a_rule_reads_the_parameters_named_in_its_arguments_and_those_of_the_rule_it_falls_back_to():
    assert rules.reads_for({'default_from': 'param:size'}) == {'size'}
    assert rules.reads_for({'default_from': 'param_or:chroms:dataset.single_samples'}) == {'chroms', *rules.SELECTION}
    assert rules.reads_for({'default_from': 'literal:x'}) == set()


def test_a_read_of_a_parameter_declared_later_is_named_and_one_the_template_does_not_declare_is_not():
    order = {'a': {}, 'b': {}, 'c': {}}
    assert rules.unread_before(order, 'a', {'b', 'c', 'caller_only'}) == ['b', 'c']
    assert rules.unread_before(order, 'c', {'a', 'b'}) == []
    assert rules.unread_before(order, 'a', {'local'}, {'local': 'c'}) == ['local']      # a fragment's name for c


def test_the_shipped_templates_resolve_every_read_before_its_use():
    # The order is built from the rules' declared reads (a read of the caller's own value is declared `called` and counts as none),
    # so no template's rule reads a parameter its template resolves later.
    found = set()
    library = load(SET)
    for name, template in library.queries.items():
        declarations = template.get('parameters') or {}
        order = resolution_of(declarations, {}, library)
        assert sorted(order) == sorted(declarations)
        for parameter, spec in declarations.items():
            if isinstance(spec, dict) and spec.get('default_from'):
                found |= {(parameter, rules.parse(spec['default_from'], library)[0], read)
                          for read in rules.unread_before(order, parameter, rules.reads_for(spec, library))}
    assert found == set()


def test_a_plan_compiled_with_the_check_on_reports_no_read_before_use_and_gives_the_same_values(tmp_path, monkeypatch):
    ws = toy_workspace(tmp_path)
    measures = ['compartment_strength', 'loop_strength']
    plain = ws.compose(measures, plan_only=True, params={'bin_size': 50000})
    monkeypatch.setattr(rules, 'CHECK_READS', True)
    monkeypatch.setattr(rules, 'VIOLATIONS', [])
    checked = ws.compose(measures, plan_only=True, params={'bin_size': 50000})
    assert rules.VIOLATIONS == []
    assert [(r['name'], r['value']) for r in checked['how']['params']] == [(r['name'], r['value']) for r in plain['how']['params']]


def rule_declaring(**reads):
    return SimpleNamespace(rules={'r': dict(kind='default', by='default_from', reads=reads, says='', source='', split=None,
                                            param_args=(), fn=lambda args, given: dict(value=None, source='query'))})


def test_a_parameter_resolves_behind_those_its_default_reads_and_the_rest_keep_their_declared_order():
    library = SimpleNamespace(rules={})
    declarations = {'a': {'default_from': 'param:c'}, 'b': {}, 'c': {}, 'd': {'default_from': 'param:a'}, 'e': {}}
    assert list(resolution_of(declarations, {}, library)) == ['c', 'a', 'b', 'd', 'e']
    # a fragment's own name for a parameter is read under the name its composition gave it
    assert list(resolution_of({'a': {'default_from': 'param:x'}, 'b': {}, 'y': {}}, {'a': {'x': 'y'}}, library)) == ['y', 'a', 'b']


def test_a_read_of_the_callers_own_value_does_not_move_the_parameter_or_count_as_a_read_before_use():
    library = rule_declaring(params=['early'], called=['later'])
    declarations = {'early': {}, 'p': {'default_from': 'r'}, 'later': {}}
    assert rules.reads_for(declarations['p'], library) == {'early'}
    assert rules.called_for(declarations['p'], library) == {'later'}
    assert rules.all_reads_for(declarations['p'], library) == {'early', 'later'}
    assert list(resolution_of(declarations, {}, library)) == ['early', 'p', 'later']
    assert rules.unread_before(resolution_of(declarations, {}, library), 'p', rules.reads_for(declarations['p'], library)) == []
    # the same read declared as an ordinary one moves the parameter behind it
    ordinary = rule_declaring(params=['early', 'later'])
    assert list(resolution_of(declarations, {}, ordinary)) == ['early', 'later', 'p']


def test_two_parameters_that_read_each_other_keep_their_declared_order_and_each_resolves_once():
    library = rule_declaring(params=['q'])
    declarations = {'p': {'default_from': 'r'}, 'q': {'default_from': 'r'}}
    assert list(resolution_of(declarations, {}, library)) == ['q', 'p']
    assert sorted(resolution_of(declarations, {}, rule_declaring(params=['p', 'q']))) == ['p', 'q']


def test_the_conditions_of_a_factor_comparison_resolve_before_their_order_though_each_reads_the_other(library):
    # conditions reads the caller's condition_order and groups (called); condition_order's default reads the conditions
    declarations = load(SET).queries['treatment-factor-comparison']['parameters']
    order = list(resolution_of(declarations, {}, library))
    assert order.index('conditions') < order.index('condition_order')
    assert {'condition_order', 'groups'} <= rules.called_for(declarations['conditions'], library)
    assert 'conditions' in rules.reads_for(declarations['condition_order'], library)


def test_a_rule_is_given_only_the_parameters_it_declares_and_its_row_names_them(tmp_path):
    ws = toy_workspace(tmp_path)
    plan = ws.compose(['compartment_strength'], plan_only=True)
    row = {r['name']: r for r in plan['how']['params']}['conditions']
    assert row['origin'] == 'rule:dataset.other_conditions'
    assert set(row['inputs']['params']) <= set(rules.RULES['dataset.other_conditions']['reads']['params'])
    assert row['inputs']['facts'] == ['registry.conditions']


# ---- the rules of the asset set (stage 2.2-c): plain data in, plain data out, the standard library only --------------------

@pytest.fixture(scope='module')
def library():
    return load(SET)


def test_the_rule_files_of_the_asset_set_import_only_the_standard_library(library):
    import ast
    import sys
    directory = library.root / library.manifest['rules']
    files = sorted(directory.glob('*.py'))
    assert files and {r['file'] for r in library.rules.values()} <= {f.name for f in files}
    for file in files:
        imported = set()
        for node in ast.walk(ast.parse(file.read_text())):
            if isinstance(node, ast.Import):
                imported |= {alias.name.split('.')[0] for alias in node.names}
            elif isinstance(node, ast.ImportFrom):
                assert node.level == 0, f'{file.name}: a relative import'
                imported.add((node.module or '').split('.')[0])
        assert imported <= set(sys.stdlib_module_names), f'{file.name} imports {sorted(imported - set(sys.stdlib_module_names))}'


def given(**inputs):
    return dict(params=inputs.pop('params', {}), inputs=inputs, called=False, name='chroms')


def test_autosomes_are_the_assembly_tables_numbered_chromosomes_spelled_as_the_matrices_spell_them(library):
    fn = library.rules['assembly.autosomes']['fn']
    table = dict(chroms=['chr1', 'chr2', 'chrX', 'chrUn_x'], chromsizes_lengths={'chr1': 10, 'chr2': 8})
    out = fn([], given(matrix_chroms={'1': 10, '2': 8, 'X': 5}, reference=table, assembly='a', reference_tables=['a']))
    assert out['value'] == ['1', '2'] and out['source'] == 'assembly'
    out = fn([], given(matrix_chroms={'1': 10, 'X': 5, 'Un_x': 1}, reference=None, assembly='b', reference_tables=['a']))
    assert out['value'] == ['1'] and out['source'] == 'data'
    out = fn([], given(matrix_chroms={'X': 5}, reference=None, assembly='b', reference_tables=['a', 'c']))
    assert 'value' not in out and out['refuse']['what'] == 'no autosomes to default to' and 'tables: a, c' in out['refuse']['hint']


def test_the_chromosomes_except_those_named_are_the_primary_ones_and_fall_back_to_autosomes_when_no_matrix_lists_any(library):
    fn = library.rules['dataset.matrix_chroms_except']['fn']
    table = dict(chroms=['chr1', 'chrX', 'chrY', 'chrM'])
    out = fn(['chrY,chrM'], given(matrix_chroms={'1': 1, 'X': 1, 'Y': 1, 'MT': 1, 'GL1.1': 1}, reference=table))
    assert out['value'] == ['1', 'X']
    out = fn(['chrY'], given(matrix_chroms={'chr1': 1, 'chrY': 1, 'chrUn_g': 1}, reference=None))
    assert out['value'] == ['chr1']
    assert fn(['chrY'], given(matrix_chroms={}, reference=table)) == {'defer': 'assembly.autosomes'}


def test_the_compartment_view_is_arms_where_the_assembly_has_an_arm_table_and_a_recipe_that_allows_one_view_gives_it(library):
    fn = library.rules['assembly.view']['fn']
    assert fn([], given(reference={'arms': '/x'}))['value'] == 'arms'
    assert fn([], given(reference={}))['value'] == 'chrom' and fn([], given(reference=None))['value'] == 'chrom'
    args = ['method', 'juicer=chrom,other=arms']
    assert fn(args, given(params={'method': 'juicer'}, reference={'arms': '/x'})) == dict(value='chrom', source='query')
    assert fn(args, given(params={'method': 'cooltools'}, reference={'arms': '/x'}))['value'] == 'arms'
    assert rules.reads_for({'default_from': 'assembly.view:method:juicer=chrom'}, library) == {'method'}


def test_with_no_signal_track_outside_the_reference_the_class_baseline_becomes_the_overall_median_and_the_row_says_what_it_replaced(library):
    reference = library.rules['signal_reference_condition']['fn']
    baseline = library.rules['signal_class_baseline']['fn']
    same = given(params={}, signal_conditions=['Ctl', 'Ctl'])
    assert reference([], dict(same, params={}, called=False))['value'] == 'Ctl'
    assert reference([], dict(same, called=True))['value'] is None
    assert reference([], given(params={}, signal_conditions=['Ctl', 'Trt']))['value'] is None
    params = {'signal_class_baseline': 'reference_class', 'signal_reference_condition': 'Ctl'}
    assert baseline([], dict(same, params=params))['applies'] is True
    assert baseline([], dict(given(params=params, signal_conditions=['Ctl', 'Trt'])))['applies'] is False


# ---- the Hi-C rules of the asset set (stage 2.2-d) ----------------------------------------------------------------------------

def test_the_label_screen_is_off_unless_the_call_gives_it_and_a_given_one_adds_its_measures_to_the_named_ones(library):
    fn = library.rules['label_check']['fn']
    inputs = dict(label_measures=['a', 'b'], groups={'C': ['c1', 'c2'], 'T': ['t1'], 'U': []})
    off = fn([], dict(params={'measures': ['m']}, inputs=inputs, called=False, name=None))
    assert off['set'] == [] and off['measures'] is None and off['result'] == dict(
        on=False, given=None, conditions={'C': 2, 'T': 1}, added=[])
    on = fn([], dict(params={'label_check': ['enabled'], 'measures': ['m', 'a']}, inputs=inputs, called=True, name=None))
    assert on['set'] is None and on['measures'] == ['m', 'a', 'b'] and on['result']['added'] == ['b']
    emptied = fn([], dict(params={'label_check': [], 'measures': ['m']}, inputs=inputs, called=True, name=None))
    assert emptied['set'] is None and emptied['measures'] is None and emptied['result']['given'] == []


def test_the_batch_check_adds_its_measure_only_while_its_switch_is_on_and_measures_were_named(library):
    fn = library.rules['batch_check']['fn']
    inputs = dict(batch_measures=['lb'], batch_default=['enabled'], measures_declared=True)
    run = lambda params, **extra: fn([], dict(params=params, inputs=dict(inputs, **extra), called=False, name=None))['added']
    assert run({'measures': ['m']}) == ['lb']
    assert run({'measures': ['m', 'lb']}) == [] and run({'measures': []}) == [] and run({}) == []
    assert run({'measures': ['m'], 'batch_check': []}) == [] and run({'measures': ['m']}, batch_default=[]) == []
    assert run({'measures': ['m']}, measures_declared=False) == []


def test_per_sample_cooler_hiccups_is_on_only_when_asked_for_the_samples_have_the_raw_layers_in_one_cooler_and_the_view_is_chrom(library):
    fn = library.rules['loops.hiccups_cooler_calls']['fn']
    layer = lambda size: dict(path='/m.mcool', group=f'/resolutions/{size}')
    held = dict(path='/m.mcool', layers={size: layer(size) for size in (5000, 10000, 25000, 40000)})
    inputs = dict(selected_samples=['a', 'b'], mcool_layers={'a': held, 'b': held}, hiccups_resolutions=[5000, 10000, 25000],
                  measure_parameters={'loop_count_per_sample': ['hiccups_cooler_loops'], 'other': []})
    run = lambda params, **extra: fn([], dict(params=dict({'bin_size': 40000, 'measures': ['loop_count_per_sample']}, **params),
                                              inputs=dict(inputs, **extra), called=False, name=None))
    assert run({})['value'] == ['enabled']
    # the reason names the layers, then (release 84749366d) the heap rule: Juicer pre's heap is sized from each input
    assert run({})['why'].startswith('every selected sample has the required raw layers in one .mcool; ')
    assert 'Java heap is sized from each input' in run({})['why']
    assert 'b is in rebalance_samples' in run({'rebalance_samples': ['b']})['why']      # the panel keeps one caller
    assert run({'rebalance_samples': ['b']})['value'] == ['enabled']
    off = run({'view': 'arms'})
    assert off['value'] == [] and 'the loop view is arms, not chrom' in off['why']
    assert run({'measures': ['other']})['value'] == [] and 'Reason' not in run({'measures': ['other']})['why']
    thin = dict(held, layers={s: layer(s) for s in (5000, 10000, 25000)})
    lacking = run({}, mcool_layers={'a': held, 'b': thin})
    assert lacking['value'] == [] and 'b lacks the raw 5 kb, 10 kb, 25 kb, 40 kb layers together' in lacking['why']
    split = dict(held, layers={**held['layers'], 40000: dict(path='/other.mcool', group='/resolutions/40000')})
    assert run({}, mcool_layers={'a': split, 'b': held})['value'] == []                  # one cooler for all the layers
    assert run({}, selected_samples=[], mcool_layers={})['value'] == []


def test_the_depth_rule_file_calls_a_raw_contact_count_what_the_engine_does(library):
    from hicagent import depth_rule
    assert rule_module_of(library, 'depth_seeds').RAW_CIS == depth_rule.RAW_CIS


def rule_module_of(library, rule):
    import sys
    return sys.modules[library.rules[rule]['fn'].__module__]


def test_the_role_rule_lists_the_external_sets_declared_with_that_role_for_the_datasets_assembly():
    sets = {'ref': dict(type='domain_set', declare=dict(role='class_reference', assembly='hgA')),
            'undeclared_assembly': dict(type='domain_set', declare=dict(role='class_reference')),
            'other_assembly': dict(type='domain_set', declare=dict(role='class_reference', assembly='hgB')),
            'other_role': dict(type='domain_set', declare=dict(role='signal', assembly='hgA'))}
    dataset = SimpleNamespace(raw={'assembly': 'hgA'}, external_sets=sets)
    fn = rules.RULES['external_sets.role']['fn']
    assert fn(['class_reference'], dict(dataset=dataset))['value'] == ['ref', 'undeclared_assembly']
    assert fn(['absent'], dict(dataset=dataset))['value'] == []
    assert rules.parse('external_sets.role:class_reference') == ('external_sets.role', ['class_reference'])
