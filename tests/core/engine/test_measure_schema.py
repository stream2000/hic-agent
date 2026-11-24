"""D95: a measure's meaning and parameters have one source, enforced by the engine (measure-schema/DESIGN.md).

On a private copy of the asset repository: a measure off the legacy list must declare its parameters or the library
does not load; a variant may not touch a locked parameter; a strict measure refuses changes to locked parameters,
accepts a locked value equal to its own, records conventional changes,
and takes a registered variant's values with the variant named in its recipe id; the receipt gives every parameter
its level. The shipped legacy measures keep today's behaviour (test_composing covers the preset path)."""
import os

import pytest
import yaml

from tests.helpers.engine import toy_workspace
from tests.helpers.library import copy_repository

MEASURE = 'compartment_strength'
E1 = '[e1_recipe=cooltools_e1]'   # the id part of the E1 recipe (cooltools on the toy coolers)

PARAMETERS = {
    'bin_size': {'level': 'runtime_slot', 'default_from': 'dataset.bin_size',
                 'source': {'library': 'the analysis resolution follows the data'}},
    'view': {'level': 'runtime_slot', 'default': 'arms', 'source': {'library': 'arms or whole chromosomes'}},
    'saddle_groups': {'level': 'profile_overridable', 'default': 50,
                      'source': {'tool': 'cooltools', 'version': '0.7.0', 'where': 'saddle digitize n_bins'},
                      'alternatives': [{'value': 38, 'source': {'tool': 'CustardPy', 'version': '3.5.1'}}]},
    'corner_bins': {'level': 'locked', 'default': 10, 'source': {'paper': 'schwarzer2017', 'where': 'methods, 20%'}},
    'compartment_axis': {'level': 'runtime_slot', 'default': 'e1_unless_off_axis', 'source': {'library': 'E1 unless off-axis'}},
    'orientation_track': {'level': 'runtime_slot', 'default': 'gc', 'source': {'library': 'GC by default'}},
    'compartment_method': {'level': 'profile_overridable', 'default': 'cooltools',
                           'source': {'tool': 'cooltools', 'version': '0.7.0', 'where': 'eigs_cis'}},
    'saddle.qrange': {'level': 'locked', 'default': [0, 1],
                      'source': {'tool': 'cooltools', 'version': '0.7.0', 'where': 'saddle qrange'}},
}


def strict(repo, measure=MEASURE, parameters=PARAMETERS, keep_listed=False, **fields):
    """Migrate one shipped measure of the copy to the schema: parameters, family, golden; off the legacy list."""
    if measure == MEASURE:
        # The synthetic schema replaces the production contract the Gu variant extends.
        (repo / 'sets/core/variants/gu_saddle_deciles.yaml').unlink(missing_ok=True)
    path = repo / f'sets/core/measures/{measure}.yaml'
    m = yaml.safe_load(path.read_text())
    for key in ('open', 'fixed_params'):
        m.pop(key, None)
    m.update(parameters=parameters, family=measure, golden=['compartment_strength/nora2017'], **fields)
    path.write_text(yaml.safe_dump(m, sort_keys=False))
    manifest_path = repo / 'sets/core/assetset.yaml'
    manifest = yaml.safe_load(manifest_path.read_text())
    listed = measure in manifest['legacy_measures']    # the shipped compartment group is strict since by-use batch 3
    if listed and not keep_listed:
        manifest['legacy_measures'].remove(measure)
    elif keep_listed and not listed:
        manifest['legacy_measures'].append(measure)
    manifest_path.write_text(yaml.safe_dump(manifest, sort_keys=False))


@pytest.fixture(scope='module')
def ws(tmp_path_factory):
    tmp = tmp_path_factory.mktemp('schema')
    repo = copy_repository(tmp / 'assets')
    strict(repo)
    before = os.getcwd()
    ws = toy_workspace(tmp, assets_dir=repo)
    yield ws
    os.chdir(before)


def errors_of(plan):
    return {e['where']: e for e in plan.get('errors') or []}


def test_a_call_can_override_a_variant_and_restate_its_value(ws):
    measure = f'{MEASURE}@custardpy_defaults'
    changed = ws.compose([measure], plan_only=True, params={'saddle_groups': 40})
    assert changed['status'] == 'completed', changed.get('errors')
    param = next(r for r in changed['how']['params'] if r['name'] == 'saddle_groups')
    assert param['default'] == 38 and param['value'] == 40 and not param['standard']
    recipe = next(r for r in changed['how']['measure_recipes'] if r['measure'] == MEASURE)
    assert recipe['id'] == f'{measure}[e1_recipe=cooltools_e1,saddle_groups=40]'
    assert recipe['changed'] == ['saddle_groups']

    restated = ws.compose([measure], plan_only=True, params={'saddle_groups': 38})
    recipe = next(r for r in restated['how']['measure_recipes'] if r['measure'] == MEASURE)
    assert recipe['id'] == measure + E1 and recipe['changed'] == []


def test_call_and_preset_use_the_same_recipe_for_region_membership(tmp_path):
    ws = toy_workspace(tmp_path)
    name = 'region_contact_counts'
    variant = 'region_contact_any_overlap'
    region = {'contact_regions': ['chrA:0-200000']}
    preset = ws.compose([name], plan_only=True, params=region, preset=variant)
    direct = ws.compose([name], plan_only=True, params={**region, 'region_membership': 'any_overlap'})
    for plan in (preset, direct):
        assert plan['status'] == 'completed', (plan.get('errors'), plan.get('needs'))
    preset_recipe, direct_recipe = [next(row for row in p['how']['measure_recipes'] if row['measure'] == name)
                                    for p in (preset, direct)]
    assert preset_recipe['id'] == direct_recipe['id'] == f'{name}@{variant}'
    assert preset_recipe['changed'] == [] and direct_recipe['changed'] == ['region_membership']


def test_a_measure_can_change_its_conventional_operator_parameter(tmp_path):
    ws = toy_workspace(tmp_path)
    measure = 'directionality_index'
    key = 'directionality_index.weight'
    reason = 'Use the cooler balancing column.'
    plan = ws.compose([measure], plan_only=True, params={key: {'value': 'weight', 'reason': reason}})
    assert plan['status'] == 'completed', (plan.get('errors'), plan.get('needs'))
    row = next(r for r in plan['how']['params'] if r['name'] == key)
    recipe = next(r for r in plan['how']['measure_recipes'] if r['measure'] == measure)
    assert row['default'] == 'NONE' and row['value'] == 'weight' and row['standard'] and row['reason'] == reason
    assert recipe['changed'] == [key] and f'{key}="weight"' in recipe['id']


def test_a_retired_value_is_refused_with_the_rule_now_not_mapped(ws):
    plan = ws.compose(['compartment_sign'], plan_only=True, params={'compartment_method': 'auto'})
    # the retired value is no longer a method of the operator either, so the step reports it unknown too: the retired
    # refusal (with the rule) is the one that must be there
    error = next(e for e in plan['errors'] if e['where'] == 'params.compartment_method' and 'retired' in e['what'])
    assert error['what'] == 'compartment_method=auto is retired'
    assert 'e1_recipe=cooltools_e1' in error['hint'] and 'e1_recipe=juicer_pc1' in error['hint']


def test_a_locked_parameter_is_refused_unless_the_call_gives_its_own_value(ws):
    refused = ws.compose([MEASURE], plan_only=True, params={'corner_bins': 5})
    error = errors_of(refused)['params.corner_bins']
    assert 'locked' in error['what']
    assert 'A call cannot change it.' in error['hint'] and 'Drop corner_bins from params' in error['hint']
    same = ws.compose([MEASURE], plan_only=True, params={'corner_bins': 10})
    assert 'params.corner_bins' not in errors_of(same), same.get('errors')


def test_a_locked_operator_parameter_cannot_be_overridden_by_a_dotted_path(ws):
    # the step paths a caller may write come back on an unknown path, as an agent sees them
    hint = errors_of(ws.compose([MEASURE], plan_only=True, params={'nope.qrange': [0, 1]}))['params.nope.qrange']['hint']
    saddle = next(p for p in hint.split('available: ')[1].rstrip('.').split(', ') if p.split('.')[-1] == 'saddle')
    refused = ws.compose([MEASURE], plan_only=True, params={f'{saddle}.qrange': [0.025, 0.975]})
    assert any('locked by the measure' in e['what'] for e in refused['errors']), refused['errors']


def test_a_runtime_slot_stays_open_and_the_receipt_gives_levels_and_the_recipe(ws):
    plan = ws.compose([MEASURE], plan_only=True, params={'view': 'chrom'})
    assert plan['status'] == 'completed', plan.get('errors')
    rows = {r['name']: r for r in plan['how']['params']}
    assert rows['view']['level'] == 'runtime_slot' and rows['view']['value'] == 'chrom'
    assert rows['saddle_groups']['level'] == 'profile_overridable' and rows['saddle_groups']['from'] == 'measure'
    assert rows['corner_bins']['level'] == 'locked'
    recipe = next(r for r in plan['how']['measure_recipes'] if r['measure'] == MEASURE)
    assert recipe['id'] == MEASURE + E1 and recipe['parameters'] == 'declared' and recipe['locked'] == {'saddle.qrange': [0, 1]}


def test_a_variant_sets_a_profile_parameter_and_names_the_recipe(ws):
    plan = ws.compose([MEASURE], plan_only=True, preset='lab pipeline')
    assert plan['status'] == 'completed', plan.get('errors')
    assert {r['name']: r for r in plan['how']['params']}['saddle_groups']['value'] == 38
    recipe = next(r for r in plan['how']['measure_recipes'] if r['measure'] == MEASURE)
    assert recipe['id'] == f'{MEASURE}@custardpy_defaults{E1}' and recipe['profile'] == 'custardpy_defaults'


def test_a_variant_named_after_the_measure_is_that_variant_and_an_unknown_one_is_refused_with_the_registered_ones(ws):
    # coverage wave call-hints (1): <measure>@<variant> fell to the wording match and silently gave the base measure
    named = ws.compose([f'{MEASURE}@custardpy_defaults'], plan_only=True)
    assert named['status'] == 'completed', named.get('errors')
    recipe = next(r for r in named['how']['measure_recipes'] if r['measure'] == MEASURE)
    assert recipe['id'] == f'{MEASURE}@custardpy_defaults{E1}' and recipe['profile'] == 'custardpy_defaults'
    typo = ws.compose([f'{MEASURE}@custardpy_default'], plan_only=True)
    assert typo['status'] == 'needs_input' and not typo.get('how')
    assert typo['composed']['measures'] == [f'{MEASURE}@custardpy_default']
    error = errors_of(typo)[f'measures.{MEASURE}@custardpy_default']
    assert error['what'] == 'unknown variant' and error['got'] == 'custardpy_default'
    assert error['hint'].split('nearest first): ')[1].startswith('custardpy_defaults')
    assert errors_of(ws.compose(['no_such_measure@custardpy_defaults'], plan_only=True))[
        'measures.no_such_measure@custardpy_defaults']['what'] == 'unknown measure'


def test_a_legacy_measure_keeps_todays_open_parameters_and_says_it_is_legacy(ws):
    # a measure still on the shipped legacy list (the list only shrinks: the by-use batches migrate group by group)
    legacy = ws.library().manifest.get('legacy_measures') or []
    name = next((m for m in ('replicate_scc', 'domain_strength', 'library_batches') if m in legacy), None)
    if name is None:
        pytest.skip('no legacy measure left that the toy dataset composes')
    plan = ws.compose([name], plan_only=True)
    assert plan['status'] == 'completed', plan.get('errors')
    recipe = next(r for r in plan['how']['measure_recipes'] if r['measure'] == name)
    assert recipe['parameters'] == 'legacy'


def load_copy(tmp_path, change):
    repo = copy_repository(tmp_path / 'assets')
    change(repo)
    with pytest.raises(ValueError) as raised:   # MeasureSchemaError, passed on by the registration's validation
        toy_workspace(tmp_path, assets_dir=repo).library()
    return str(raised.value)


@pytest.mark.parametrize(('update', 'message'), [
    ({'table': 'some_other_measure/results.tsv'}, 'is not declared in this measure\'s delivers'),
    ({'by': ['missing_group']}, "columns ['missing_group'] are not declared"),
    ({'differs': {'column': 'missing_index', 'not': 1}}, "columns ['missing_index'] are not declared"),
    ({'differs': {'columns': ['chosen_index', 'missing_index']}}, "columns ['missing_index'] are not declared"),
    ({'differs': {'column': 'chosen_index', 'greater_than': 1}}, 'differs takes'),
])
def test_an_already_computed_alternative_can_only_compare_its_delivered_columns(tmp_path, update, message):
    def change(repo):
        path = repo / 'sets/core/measures/compartment_sign.yaml'
        measure = yaml.safe_load(path.read_text())
        alternatives = measure['parameters']['compartment_axis']['alternatives']
        alternatives[0]['already_computed'].update(update)
        path.write_text(yaml.safe_dump(measure, sort_keys=False))

    error = load_copy(tmp_path, change)
    assert 'parameters.compartment_axis.alternatives[0].already_computed' in error
    assert message in error


def test_a_new_measure_without_parameters_does_not_load(tmp_path):
    def change(repo):
        # a measure off the legacy list without a parameters map (MEASURE is strict in the shipped set)
        strict(repo)
        path = repo / f'sets/core/measures/{MEASURE}.yaml'
        m = yaml.safe_load(path.read_text())
        for key in ('parameters', 'family', 'golden'):
            m.pop(key, None)
        path.write_text(yaml.safe_dump(m, sort_keys=False))
    assert f'measures/{MEASURE}: a new measure declares its parameters' in load_copy(tmp_path, change)


def test_a_strict_measure_must_declare_what_its_fragment_reads_and_give_sources(tmp_path):
    parameters = {k: v for k, v in PARAMETERS.items() if k != 'view'}
    parameters['corner_bins'] = {'level': 'profile_overridable', 'default': 10, 'source': {'library': 'our choice'}}
    parameters['saddle.qrange'] = {'level': 'locked', 'default': [0, 1], 'source': {'library': 'our choice'}}
    message = load_copy(tmp_path, lambda repo: strict(repo, parameters=parameters))
    assert 'reads $view, which it does not declare' in message
    assert 'parameters.corner_bins: a profile_overridable parameter is a convention with an outside origin' in message
    assert 'parameters.saddle.qrange: a locked library choice names, beside it, the paper or tool' in message


def test_template_parameter_overrides_cannot_set_a_convention(tmp_path):
    from hicagent.measure_schema import _concepts, registry, template_problems
    from tests.helpers.library_tree import library_tree

    root = library_tree()
    query = tmp_path / 'queries' / 'test-template' / 'query.yaml'
    query.parent.mkdir(parents=True)
    query.write_text(yaml.safe_dump({'measures': [{'measure': 'boundary_retention'}],
                                     'parameter_overrides': {'threshold': 'Otsu'}}))
    problems = template_problems(tmp_path, registry(root), _concepts(root))
    assert any('parameter_overrides.threshold' in problem and 'profile_overridable' in problem for problem in problems)


def test_a_variant_may_not_override_a_locked_parameter(tmp_path):
    def change(repo):
        strict(repo)
        path = repo / 'sets/core/variants/custardpy_defaults.yaml'
        doc = yaml.safe_load(path.read_text())
        doc['extends'].append({'group': 'compartment-family', 'measures': [MEASURE], 'overrides': {'corner_bins': {
            'default': 5, 'source': {'tool': 'CustardPy', 'version': '3.5.1'}}}})
        path.write_text(yaml.safe_dump(doc, sort_keys=False))
    assert f'corner_bins is locked in {MEASURE}' in load_copy(tmp_path, change)


def edit_variant(repo, change):
    path = repo / 'sets/core/variants/custardpy_defaults.yaml'
    doc = yaml.safe_load(path.read_text())
    change(doc)
    path.write_text(yaml.safe_dump(doc, sort_keys=False))


SOURCE = {'tool': 'CustardPy', 'version': '3.5.1', 'where': 'a toy value'}


def test_a_variant_block_with_measures_and_no_group_does_not_load_and_names_the_group(tmp_path):
    def change(repo):
        strict(repo)
        edit_variant(repo, lambda doc: doc['extends'].append(
            {'measures': [MEASURE], 'overrides': {'saddle_groups': {'default': 20, 'source': SOURCE}}}))
    message = load_copy(tmp_path, change)
    assert 'measures: without group: applies nothing' in message and 'add `group: compartment-family`' in message


def test_a_listed_measure_outside_the_blocks_group_does_not_load(tmp_path):
    def change(repo):
        strict(repo)
        edit_variant(repo, lambda doc: doc['extends'].append(
            {'group': 'loop-family', 'measures': [MEASURE], 'overrides': {'loop_bin_size': {'default': 5000, 'source': SOURCE}}}))
    assert f'measures {MEASURE} are not members of group: loop-family' in load_copy(tmp_path, change)


@pytest.fixture(scope='module')
def reach(tmp_path_factory):
    """compartment_strength (listed by the variant block) and compartment_contact_classes (not listed) are both strict
    members of compartment-family with the profile_overridable saddle_groups the block overrides."""
    tmp = tmp_path_factory.mktemp('reach')
    repo = copy_repository(tmp / 'assets')
    strict(repo)
    other = repo / 'sets/core/measures/compartment_contact_classes.yaml'
    m = yaml.safe_load(other.read_text())
    m['parameters']['saddle_groups'] = PARAMETERS['saddle_groups']
    other.write_text(yaml.safe_dump(m, sort_keys=False))

    def only_with(doc):
        next(b for b in doc['extends'] if b.get('group') == 'compartment-family')['measures'] = [MEASURE]
    edit_variant(repo, only_with)
    before = os.getcwd()
    ws = toy_workspace(tmp, assets_dir=repo)
    yield ws
    os.chdir(before)


def recipe_ids(plan, *measures):
    return {r['measure']: r['id'] for r in plan['how']['measure_recipes'] if r['measure'] in measures}


def test_a_blocks_value_reaches_every_named_group_member_and_each_id_names_the_variant(reach):
    plan = reach.compose([MEASURE, 'compartment_contact_classes'], plan_only=True, preset='lab pipeline')
    assert plan['status'] == 'completed', plan.get('errors')
    assert {r['name']: r for r in plan['how']['params']}['saddle_groups']['value'] == 38
    assert recipe_ids(plan, MEASURE, 'compartment_contact_classes') == {MEASURE: f'{MEASURE}@custardpy_defaults{E1}',
                                'compartment_contact_classes': f'compartment_contact_classes@custardpy_defaults{E1}'}


def test_a_block_limited_to_measures_not_named_applies_nothing_and_changes_no_id(reach):
    plan = reach.compose(['compartment_contact_classes'], plan_only=True, preset='lab pipeline')
    assert plan['status'] == 'completed', plan.get('errors')
    assert {r['name']: r for r in plan['how']['params']}['saddle_groups']['value'] != 38
    assert recipe_ids(plan, 'compartment_contact_classes') == {'compartment_contact_classes': 'compartment_contact_classes' + E1}


def test_a_migrated_measure_left_on_the_legacy_list_does_not_load(tmp_path):
    assert 'take it off assetset.yaml legacy_measures' in load_copy(tmp_path, lambda repo: strict(repo, keep_listed=True))


def test_a_variant_overriding_a_groups_scale_name_applies_to_its_strict_members():
    """custardpy_defaults sets `loop_bin_size`, the template name of the loop group's resolution; every loop measure is
    strict and declares `bin_size`, so the override must resolve to that entry (not read as misspelt)."""
    from hicagent import measure_schema as ms
    from tests.helpers.library import shipped
    root = shipped().root
    assert [p for p in ms.variant_problems(root, ms.registry(root), set()) if 'loop_bin_size' in p] == []


def test_every_migrated_shipped_measure_declares_the_default_its_template_runs():
    """While a fragment group still has a legacy member, a strict member's declared default is the group's (DESIGN
    §13.3); a group whose members are all strict gets its defaults from them (the test below)."""
    from hicagent.planner.compose import Composer
    from hicagent.measure_schema import default_mismatches
    from tests.helpers.library import shipped
    lib = shipped()
    assert default_mismatches(lib, Composer(lib).compose) == []


# ---- multiple_of: a length that must be a whole number of bins is refused at compile, not rounded ----

LENGTHS = 'insulation_profile'      # declares window and profile_flank `multiple_of: bin_size`


@pytest.fixture(scope='module')
def lengths(tmp_path_factory):
    tmp = tmp_path_factory.mktemp('lengths')
    before = os.getcwd()
    yield toy_workspace(tmp, assets_dir=copy_repository(tmp / 'assets'))
    os.chdir(before)


def lengths_plan(ws, **params):
    return ws.compose([LENGTHS], plan_only=True, params={'bin_size': 50000, **params})


def test_whole_bins_pass_for_a_scalar_and_a_list(lengths):
    plan = lengths_plan(lengths, profile_flank=1000000, windows=[200000, 500000])
    assert plan['status'] == 'completed', plan.get('errors')


def test_a_list_concept_is_one_parameter_under_its_name_and_its_list_name(lengths):
    # the measure page writes window, the composed flow's block variable is windows (coverage wave Q02, Q05)
    by_list = lengths_plan(lengths, windows=[500000])
    by_name = lengths_plan(lengths, window=500000)
    assert by_name['status'] == by_list['status'] == 'completed', by_name.get('errors')
    rows = {r['name']: r for r in by_name['how']['params']}
    assert rows['windows']['value'] == [500000]
    assert {r['name']: r for r in by_list['how']['params']}['windows']['value'] == [500000]
    refused = lengths_plan(lengths, window=520000)          # checked as the list parameter it stands for
    assert any(w.startswith('params.window') for w in errors_of(refused))


def test_a_default_length_off_the_grid_takes_the_nearest_whole_bins_a_tie_rounds_down(tmp_path):
    """Dixon 2012 (40 kb maps only): boundary_retention's default windows [200000, 500000] at 40 kb; 500 kb is 12.5
    bins, a tie, so it rounds down to 480 kb, and the plan page says so. 530 kb (13.25 bins) takes the nearest, 520 kb;
    a list keeps each value once after rounding; a value the call gives is left to the refusal."""
    from hicagent.planner.compose import Composer
    from hicagent.measure_schema import snap_default_multiples, snapped_lines
    from tests.helpers.library import shipped
    lib = shipped()
    query = Composer(lib).compose({'name': 'x', 'question': 'x', 'measures': ['boundary_retention']})['query']
    def snap(windows, source='measure'):
        values, sources = {'bin_size': 40000, 'windows': windows}, {'bin_size': 'data', 'windows': source}
        return values, sources, snap_default_multiples(lib, query, values, sources)
    values, sources, rows = snap([200000, 500000])
    assert values['windows'] == [200000, 480000] and sources['windows'].startswith('measure')
    assert snapped_lines(rows) == ['Default windows 200000, 500000 → 200000, 480000 (whole bins at bin_size 40000: '
                                   '500000 is 12.5 bins, a tie, rounds down to 480000; give windows to choose another '
                                   'value)']
    values, _, rows = snap([500000, 480000, 530000], source='query')     # the template's default: the same rule
    assert values['windows'] == [480000, 520000]
    assert '530000 is 13.25 bins, nearest whole is 520000' in snapped_lines(rows)[0]
    values, _, rows = snap([500000], source='caller')                    # the caller's value: untouched, refused
    assert values['windows'] == [500000] and rows == []
    values, _, rows = snap([200000, 480000])                              # already whole: nothing changes
    assert values['windows'] == [200000, 480000] and rows == []


def test_a_default_length_snaps_to_bins_when_the_bin_size_carries_its_groups_prefix():
    """A template of several fragment groups names the bin size region-contact-counts_bin_size (Q14: 40 kb and 200 kb maps only):
    the domain call's insulation window of region_contact_counts, 500 kb, is then not whole bins and takes the nearest."""
    from hicagent.planner.compose import Composer
    from hicagent.measure_schema import snap_default_multiples
    from tests.helpers.library import shipped
    lib = shipped()
    query = Composer(lib).compose({'name': 'x', 'question': 'x', 'measures': ['region_contact_counts', 'open_chromatin_index']})['query']
    for size, expect in ((200000, 400000), (40000, 480000)):
        values = {'region-contact-counts_bin_size': size, 'domain_insulation_window': 500000, 'domain_insulation_windows': [500000]}
        sources = {k: 'measure' for k in values}
        sources['region-contact-counts_bin_size'] = 'rule:common_bin_size'
        rows = snap_default_multiples(lib, query, values, sources)
        assert values['domain_insulation_window'] == expect and values['domain_insulation_windows'] == [expect], (size, rows)


def test_a_bare_call_on_the_toy_grid_keeps_whole_default_windows(lengths):
    # 50 kb: the defaults 200 kb and 500 kb are whole bins; the plan rounds nothing and says nothing
    plan = lengths_plan(lengths)
    assert plan['status'] == 'completed', plan.get('errors')
    assert {r['name']: r for r in plan['how']['params']}['windows']['value'] == [200000, 500000]
    assert 'bin_snapped' not in plan['how']


def test_a_length_off_the_bin_grid_is_refused_with_both_nearest_values(lengths):
    plan = lengths_plan(lengths, profile_flank=520000)
    assert plan['status'] != 'completed'
    error = errors_of(plan)['params.profile_flank']
    assert error['hint'] == ('520000 is not a whole number of bins at bin_size 50000 (10.4 bins). The computation needs '
                             'whole bins. The nearest valid values are 500000 and 550000. Give one of them, or choose '
                             'another resolution.')


def test_every_element_of_a_list_is_checked_and_a_length_below_one_bin_has_one_neighbour(lengths):
    plan = lengths_plan(lengths, windows=[200000, 225000], profile_flank=20000)
    errors = errors_of(plan)
    window = next(e for w, e in errors.items() if w.startswith('params.window'))
    assert '225000 is not a whole number of bins' in window['hint'] and '200000 is not' not in window['hint']
    assert 'The nearest valid value is 50000.' in errors['params.profile_flank']['hint']


def test_the_default_flank_and_windows_on_a_40kb_map_round_a_tie_down_and_a_given_flank_is_refused(lengths):
    # core-set D g4 review item 2 found the 500 kb default profile_flank failing on a 40 kb map; the coverage wave
    # (Dixon 2012, 40 kb only) made it a default to round: 12.5 bins is a tie and rounds down to 480 kb
    # the toy maps have no 40 kb resolution, so the plan stops there (inputs.matrices.select); the lengths are not refused
    plan = lengths.compose([LENGTHS], plan_only=True, params={'bin_size': 40000})
    assert not {w for w in errors_of(plan) if w.startswith(('params.profile_flank', 'params.window'))}, errors_of(plan)
    given = lengths.compose([LENGTHS], plan_only=True, params={'bin_size': 40000, 'profile_flank': 500000})
    hint = errors_of(given)['params.profile_flank']['hint']
    assert hint.startswith('500000 is not a whole number of bins at bin_size 40000')
    assert 'The nearest valid values are 480000 and 520000.' in hint


@pytest.mark.parametrize('path', ['full.profile', 'full.profile.boundaries'])   # the include of the fragment, and its step
def test_a_dotted_override_of_a_length_is_checked_like_the_plain_parameter(lengths, path):
    key = f'{path}.profile_flank'
    refused = lengths.compose([LENGTHS], plan_only=True, params={'bin_size': 50000, key: 520000})
    assert refused['status'] != 'completed'
    hint = errors_of(refused)['params.' + key]['hint']
    assert '520000 is not a whole number of bins at bin_size 50000' in hint
    assert 'the nearest valid values are 500000 and 550000' in hint
    ok = lengths.compose([LENGTHS], plan_only=True, params={'bin_size': 50000, key: 550000})
    assert ok['status'] == 'completed', ok.get('errors')


def test_a_strict_group_with_a_legacy_member_does_not_load(tmp_path):
    # the boundary group has no default of its own (its scale gave it up): a member left legacy would break its render
    def change(repo):
        path = repo / 'sets/core/measures/boundary_retention.yaml'
        m = yaml.safe_load(path.read_text())
        for key in ('parameters', 'family', 'golden'):
            m.pop(key, None)
        path.write_text(yaml.safe_dump(m, sort_keys=False))
        manifest_path = repo / 'sets/core/assetset.yaml'
        manifest = yaml.safe_load(manifest_path.read_text())
        manifest['legacy_measures'] = ['boundary_retention']
        manifest_path.write_text(yaml.safe_dump(manifest, sort_keys=False))
    message = load_copy(tmp_path, change)
    assert 'the group boundary-family takes its defaults from its members' in message
    assert 'boundary_retention is legacy' in message


def test_a_multiple_of_naming_no_declared_parameter_does_not_load(tmp_path):
    def change(repo):
        path = repo / f'sets/core/measures/{LENGTHS}.yaml'
        doc = yaml.safe_load(path.read_text())
        doc['parameters']['profile_flank']['multiple_of'] = 'resolution'
        path.write_text(yaml.safe_dump(doc, sort_keys=False))
    assert 'parameters.profile_flank: multiple_of names another parameter of the same measure' in load_copy(tmp_path, change)


def test_a_fully_strict_group_takes_its_shared_defaults_from_its_measures(tmp_path):
    """The decay group is fully strict: its fragments, vocabulary and scale carry no default of its own, and a default a
    fragment says anyway is not read, the members' declarations are (DESIGN §11 One migration)."""
    from hicagent.planner.compose import Composer
    repo = copy_repository(tmp_path / 'assets')
    fragment = repo / 'sets/core/fragments/decay-family/fragment.yaml'
    text = fragment.read_text()
    assert 'slope_ranges: {type: list, basis' in text   # the shipped fragment has no default for it
    fragment.write_text(text.replace('slope_ranges: {type: list, basis', 'slope_ranges: {type: list, default: [[1, 2]], basis', 1))
    lib = toy_workspace(tmp_path, assets_dir=repo).library()
    plan = Composer(lib).compose({'name': 'decay-strict', 'question': 'decay', 'measures': ['decay_slope', 'decay_ratio']})
    params = plan['query']['parameters']
    assert params['slope_ranges']['default'] == [[100000, 1000000], [1000000, 10000000]]
    assert params['ratio_range']['default'] == [100000, 10000000]


def test_decay_measures_choose_the_layer_from_their_own_ranges_and_keep_their_id(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    decay = toy_workspace(tmp_path)
    ranges = {'slope_ranges': [[500000, 2000000]], 'ratio_range': [250000, 2000000]}
    plans = []
    for measures, params, size, source in [
        (['decay_slope'], ranges, 100000, 'data'),
        (['decay_ratio'], ranges, 50000, 'data'),
        (['decay_range_share'], ranges, 100000, 'data'),
        (['decay_slope', 'decay_ratio'], ranges, 50000, 'data'),
        (['decay_slope'], {**ranges, 'decay_bin_size': 50000}, 50000, 'caller'),
    ]:
        plan = decay.compose(measures, plan_only=True, params=params)
        assert plan['status'] == 'completed', plan.get('errors')
        row = next(p for p in plan['how']['params'] if p['name'] in ('bin_size', 'decay_bin_size'))
        assert (row['value'], row['from']) == (size, source)
        plans.append(plan)

    def slope_id(plan):
        return next(r['id'] for r in plan['how']['measure_recipes'] if r['measure'] == 'decay_slope')

    assert slope_id(plans[0]) == slope_id(plans[-1]) == 'decay_slope'


def test_dataset_decay_resolution_wins_over_the_resolved_range(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    decay = toy_workspace(tmp_path, lambda raw: raw['defaults'].update(decay_bin_size=50000))
    plan = decay.compose(['decay_slope'], plan_only=True, params={'slope_ranges': [[500000, 2000000]]})
    assert plan['status'] == 'completed', plan.get('errors')
    row = next(p for p in plan['how']['params'] if p['name'] in ('bin_size', 'decay_bin_size'))
    assert (row['value'], row['from']) == (50000, 'dataset')


# ---- id parts: a resolved input or parameter that chooses the positions enters the canonical id (DESIGN §12 Q1) ----

VIEW_PART = {'scope': {'cases': [{'when': {'view': 'chrom'}, 'kind': 'whole', 'why': 'whole chromosomes asked'},
                                 {'kind': 'arms'}]}}


@pytest.fixture(scope='module')
def parts(tmp_path_factory):
    tmp = tmp_path_factory.mktemp('parts')
    repo = copy_repository(tmp / 'assets')
    strict(repo, id_parts=VIEW_PART)
    before = os.getcwd()
    yield toy_workspace(tmp, assets_dir=repo)
    os.chdir(before)


def test_the_id_carries_the_kind_each_resolved_value_maps_to(parts):
    recipes = {}
    for view in ('arms', 'chrom'):
        plan = parts.compose([MEASURE], plan_only=True, params={'view': view})
        assert plan['status'] == 'completed', plan.get('errors')
        recipes[view] = next(r for r in plan['how']['measure_recipes'] if r['measure'] == MEASURE)
    assert recipes['arms']['id'] == f'{MEASURE}[scope=arms]' and recipes['arms']['id_parts'] == {'scope': 'arms'}
    assert 'why' not in recipes['arms']
    assert recipes['chrom']['id'] == f'{MEASURE}[scope=whole]' and recipes['chrom']['why'] == 'whole chromosomes asked'


def test_an_id_part_must_map_every_value_and_name_what_the_template_reads(tmp_path):
    unmapped = {'scope': {'cases': [{'when': {'view': 'chrom'}, 'kind': 'whole'}, {'when': {'view': 'arms'}, 'kind': 'arms'}]}}
    unknown = {'scope': {'cases': [{'when': {'nope': 'on'}, 'kind': 'whole'}, {'kind': 'arms'}]}}
    shadowed = {'scope': {'cases': [{'when': {'view': 'chrom'}, 'kind': 'whole'},
                                    {'when': {'view': 'chrom', 'nope': 'on'}, 'kind': 'never'}, {'kind': 'arms'}]}}
    for d in 'abc':
        (tmp_path / d).mkdir()
    message = load_copy(tmp_path / 'a', lambda repo: strict(repo, id_parts=unmapped))
    assert 'id_parts.scope.cases[1]: the last case has no when, so every resolved value maps to a kind' in message
    message = load_copy(tmp_path / 'b', lambda repo: strict(repo, id_parts=unknown))
    assert "when.nope is no parameter the measure's template or its fragments read" in message
    message = load_copy(tmp_path / 'c', lambda repo: strict(repo, id_parts=shadowed))
    assert "cases[1]: never matches, cases[0] matches first" in message


def test_an_id_part_switch_the_group_fragment_does_not_pass_down_does_not_load(tmp_path):
    """The domain group's pooled positions read registered_sample_boundaries inside reference-boundary-calls; when
    domain-family does not declare it, the template's value never reaches that fragment and the kind domain_ends is
    unreachable."""
    def change(repo):
        path = repo / 'sets/core/fragments/domain-family/fragment.yaml'
        text = path.read_text()
        line = next(l for l in text.split('\n') if l.startswith('  registered_sample_boundaries:'))
        path.write_text(text.replace(line + '\n', ''))
    # the measure-schema check itself: a full load stops earlier, at render --check, because the lab templates
    # composed from domain-family no longer match their generated text once the fragment changes
    from hicagent.library.sets import assemble_sources
    from hicagent.measure_schema import measure_problems
    repo = copy_repository(tmp_path / 'assets')
    change(repo)
    root = assemble_sources(repo, ['lab'], tmp_path / 'tree')
    problems = measure_problems(root, yaml.safe_load((root / 'assetset.yaml').read_text()), None)
    assert any('when.registered_sample_boundaries is read inside fragments/domain-family but not declared by it' in p
               for p in problems), problems


def registered_calls(tmp_path):
    """`change` for toy_registry: every sample registers boundary calls at each of its resolutions and both default
    windows (files.boundaries, as the lab pipeline's InsulationScore output is registered)."""
    from hicagent.schema.core import sha256_file
    bed = tmp_path / 'calls.bed'
    bed.write_text('chr1\t1000000\t1050000\n')
    def change(raw):
        for sample in raw['samples'].values():
            sizes = sample['files']['mcool']['resolutions']
            sample['files']['boundaries'] = [
                {'path': str(bed), 'resolution': int(size), 'window': window, 'sha256': sha256_file(bed),
                 'size': bed.stat().st_size, 'mtime_ns': bed.stat().st_mtime_ns}
                for size in sizes for window in (200000, 500000)]
    return change


def retention_ids(ws, **params):
    plan = ws.compose(['boundary_retention'], plan_only=True, params=params)
    assert plan['status'] == 'completed', plan.get('errors')
    return {r['id']: r for r in plan['how']['measure_recipes'] if r['measure'] == 'boundary_retention'}


def test_a_shipped_boundary_measure_names_registered_or_called_calls_in_its_id(tmp_path):
    before = os.getcwd()
    (tmp_path / 'with').mkdir()
    (tmp_path / 'without').mkdir()
    try:
        with_calls = retention_ids(toy_workspace(tmp_path / 'with', change=registered_calls(tmp_path)), depth_seeds=[])
        without = retention_ids(toy_workspace(tmp_path / 'without'), depth_seeds=[])
    finally:
        os.chdir(before)
    assert 'boundary_retention[boundary_source=registered,match_tolerance_bins=1,window=200000]' in with_calls
    assert 'boundary_retention[boundary_source=called,match_tolerance_bins=1,window=200000]' in without
    assert all(r['id_parts'] == {'boundary_source': 'registered'} for r in with_calls.values())


def test_when_same_depth_runs_the_shipped_id_says_called_and_why():
    from hicagent.measure_schema import id_part_values
    from tests.helpers.library import REPO
    m = yaml.safe_load((REPO / 'sets/core/measures/boundary_retention.yaml').read_text())
    on = {'registered_sample_boundaries': ['enabled'], 'registered_boundary_source': 'boundaries'}
    assert id_part_values(m, {**on, 'boundary_depth_seeds': []}) == ({'boundary_source': 'registered'}, [])
    kinds, why = id_part_values(m, {**on, 'boundary_depth_seeds': [0, 1, 2]})
    assert kinds == {'boundary_source': 'called'} and why == ['registered calls were present; same depth called '
                                                               'boundaries at full depth']
    ends = id_part_values(m, {**on, 'registered_boundary_source': 'domain_ends', 'boundary_depth_seeds': []})
    assert ends[0] == {'boundary_source': 'domain_ends'}


# ---- applies_with: a parameter that does not apply to the run's kind does not fan out (DESIGN §14.2) ----

def window_applies_with_called(repo):
    """A copy whose boundary_retention, and reference_boundaries (which it adds), say their window applies only to
    boundaries called here."""
    for name in ('boundary_retention', 'reference_boundaries'):
        path = repo / f'sets/core/measures/{name}.yaml'
        m = yaml.safe_load(path.read_text())
        m['parameters']['window']['applies_with'] = {'boundary_source': ['called']}
        path.write_text(yaml.safe_dump(m, sort_keys=False))


def windows_planned(plan):
    """The window block values the plan's steps run in (per_window.v0, per_window.v1, ...)."""
    return {line.split('.')[1] for line in plan['plan'] if line.startswith('per_window.')}


def test_a_swept_parameter_fans_out_only_for_a_kind_it_applies_with(tmp_path):
    before = os.getcwd()
    repo = copy_repository(tmp_path / 'assets')
    window_applies_with_called(repo)
    (tmp_path / 'with').mkdir()
    (tmp_path / 'without').mkdir()
    try:
        plans = {}
        for name, change in (('with', registered_calls(tmp_path)), ('without', None)):
            ws = toy_workspace(tmp_path / name, change=change, assets_dir=repo)
            plans[name] = ws.compose(['boundary_retention'], plan_only=True, params={'depth_seeds': []})
            assert plans[name]['status'] == 'completed', plans[name].get('errors')
    finally:
        os.chdir(before)
    ids = {k: {r['id'] for r in p['how']['measure_recipes'] if r['measure'] == 'boundary_retention'}
           for k, p in plans.items()}
    rows = {k: {r['name']: r for r in p['how']['params']} for k, p in plans.items()}
    # called here: the window applies, so both windows run and each id carries its window
    assert windows_planned(plans['without']) == {'v0', 'v1'}
    assert ids['without'] == {f'boundary_retention[boundary_source=called,match_tolerance_bins=1,window={w}]'
                              for w in (200000, 500000)}
    assert 'applies' not in rows['without']['windows']
    # registered calls: the window does not apply, so one block runs and the id has no window
    assert windows_planned(plans['with']) == {'v0'}
    assert ids['with'] == {'boundary_retention[boundary_source=registered,match_tolerance_bins=1]'}
    assert rows['with']['windows']['applies'] is False
    assert rows['with']['windows']['reason'] == 'window does not apply with boundary_source=registered'


def test_applies_with_must_name_a_declared_id_part_and_a_kind_its_cases_give(tmp_path):
    def with_applies(spec):
        params = {**PARAMETERS, 'view': {**PARAMETERS['view'], 'applies_with': spec}}
        return lambda repo: strict(repo, parameters=params, id_parts=VIEW_PART)
    for d in 'ab':
        (tmp_path / d).mkdir()
    message = load_copy(tmp_path / 'a', with_applies({'source': ['arms']}))
    assert 'parameters.view.applies_with: source is no id part of the measure' in message
    message = load_copy(tmp_path / 'b', with_applies({'scope': ['arms', 'never']}))
    assert "parameters.view.applies_with: no case of id part scope gives the kind 'never'" in message


def external_tads(tmp_path):
    """`change` for toy_registry: one registered external domain set, toy_tads."""
    from hicagent.schema.core import sha256_file
    bed = tmp_path / 'tads.bed'
    bed.write_text('chrA\t0\t250000\nchrA\t250000\t500000\n')
    def change(raw):
        raw.setdefault('external_sets', {})['toy_tads'] = {
            'adapter': 'boundary_table', 'type': 'tad_set',
            'file': {'path': str(bed), 'size': bed.stat().st_size, 'mtime_ns': bed.stat().st_mtime_ns,
                     'sha256': sha256_file(bed)},
            'declare': {'assembly': raw.get('assembly', 'hg38'), 'coordinate_system': '0-based half-open',
                        'condition': 'external annotation', 'cell': 'toy', 'source': 'toy domains',
                        'role': 'external domain set'}}
    return change


def test_the_shipped_rescaled_pileup_runs_once_over_an_external_set_and_per_window_over_called_domains(tmp_path):
    before = os.getcwd()
    try:
        ws = toy_workspace(tmp_path, change=external_tads(tmp_path))
        plans = {k: ws.compose(['domain_rescaled_pileup'], plan_only=True, params=p)
                 for k, p in (('external', {'tad_sets': ['toy_tads']}), ('called', {}))}
    finally:
        os.chdir(before)
    for plan in plans.values():
        assert plan['status'] == 'completed', plan.get('errors')
    pileups = {k: [line for line in p['plan'] if '= domain_pileup(' in line] for k, p in plans.items()}
    ids = {k: [r['id'] for r in p['how']['measure_recipes']] for k, p in plans.items()}
    assert len(pileups['external']) == 1
    assert ids['external'] == ['domain_rescaled_pileup[domain_source=external]']
    assert len(pileups['called']) == 2
    assert ids['called'] == [f'domain_rescaled_pileup[domain_source=called,window={w}]' for w in (200000, 500000)]


RECOVERY_MEASURES = ('decay_slope_recovery', 'loop_recovery', 'insulation_recovery', 'compartment_strength_recovery')


@pytest.mark.parametrize('name', RECOVERY_MEASURES)
def test_naming_a_strict_recovery_measure_turns_its_recovery_switch_on(name):
    """A legacy measure held the switch naming it turns on in `open`; a strict one names it under `switches` (switches
    are never parameters entries), and the composed template gates the measure on it as before."""
    from hicagent.planner.compose import Composer
    from tests.helpers.library import shipped
    composed = Composer(shipped()).compose({'name': 'x', 'question': 'x', 'measures': [name]})
    entry = next(e for e in composed['query']['measures'] if e.get('measure') == name)
    assert entry.get('when') == 'recovery', entry


def test_a_measure_switch_must_be_a_vocabulary_switch_its_fragments_gate_on(tmp_path):
    def change(repo):
        strict(repo)
        path = repo / f'sets/core/measures/{MEASURE}.yaml'
        m = yaml.safe_load(path.read_text())
        m['switches'] = ['bin_size', 'unread_switch']    # a parameter, and a switch nothing reads
        path.write_text(yaml.safe_dump(m, sort_keys=False))
        (repo / 'sets/core/vocabulary/concepts/unread_switch.yaml').write_text(yaml.safe_dump(
            {'name': 'unread_switch', 'type': 'list[string]', 'unit': 'switch', 'means': 'Switch: read by no fragment.',
             'defaults': {'default': []}, 'switch': True}))
    text = load_copy(tmp_path, change)
    assert f'measures/{MEASURE}: switches: bin_size is no vocabulary switch' in text
    assert f"measures/{MEASURE}: switches: unread_switch is no switch the measure's verdict, template or fragments gate on" in text


def test_in_a_mixed_call_the_external_pileup_runs_once_while_the_window_measure_still_sweeps(tmp_path):
    """DESIGN §14.2 answer 1: domain_strength still reads both windows, the external-set pileup is built in the first
    window copy only."""
    before = os.getcwd()
    try:
        ws = toy_workspace(tmp_path, change=external_tads(tmp_path))
        plans = {k: ws.compose(['domain_rescaled_pileup', 'domain_strength'], plan_only=True, params=p)
                 for k, p in (('external', {'tad_sets': ['toy_tads']}), ('called', {}))}
    finally:
        os.chdir(before)
    for plan in plans.values():
        assert plan['status'] == 'completed', plan.get('errors')
    lines = {k: p['plan'] for k, p in plans.items()}
    pileups = {k: [line for line in v if '= domain_pileup(' in line] for k, v in lines.items()}
    strength = {k: {line.split('.')[1] for line in v if '= measure_domains(' in line and line.startswith('per_window.')}
                for k, v in lines.items()}
    ids = {k: sorted(r['id'] for r in p['how']['measure_recipes'] if r['id'].startswith('domain_')) for k, p in plans.items()}
    assert strength['external'] == strength['called'] == {'v0', 'v1'}
    assert len(pileups['called']) == 2 * len(pileups['external'])
    assert all(line.startswith('per_window.v0.') for line in pileups['external'])
    assert ids['external'] == ['domain_rescaled_pileup[domain_source=external]',
                               'domain_strength[boundary_source=called,window=200000]',
                               'domain_strength[boundary_source=called,window=500000]']


def registered_tads(tmp_path):
    """`change` for toy_registry: every sample registers Juicer Arrowhead domain calls (files.features.tad)."""
    from hicagent.schema.core import sha256_file
    bedpe = tmp_path / 'blocks.bedpe'
    bedpe.write_text('#chr1\tx1\tx2\tchr2\ty1\ty2\nchr1\t250000\t750000\tchr1\t250000\t750000\n')
    def change(raw):
        for sample in raw['samples'].values():
            sample['files'].setdefault('features', {})['tad'] = {
                'path': str(bedpe), 'sha256': sha256_file(bedpe), 'size': bedpe.stat().st_size,
                'mtime_ns': bedpe.stat().st_mtime_ns, 'algorithm': 'Juicer Arrowhead'}
    return change


DOMAIN_ENDS = {'registered_sample_boundaries': ['enabled'], 'registered_boundary_source': 'domain_ends'}
POOLED = ('domain_strength', 'domain_score', 'adjacent_domain_contacts', 'domain_rescaled_pileup')


def test_between_domain_positions_default_to_control_and_each_condition_is_explicit(tmp_path):
    ws = toy_workspace(tmp_path)
    plans = {name: ws.compose(measures, plan_only=True, params=params) for name, measures, params in [
        ('default', ['domain_strength', 'adjacent_domain_contacts'], {}),
        ('each', ['domain_strength', 'adjacent_domain_contacts'], {'adjacent_domains_from': ['each_condition']}),
        ('legacy', ['domain_strength', 'adjacent_domain_contacts'], {'domains_from': ['each_condition']}),
        ('intra', ['domain_strength'], {}),
    ]}
    for plan in plans.values():
        assert plan['status'] == 'completed', plan.get('errors')
    for name, plan in plans.items():
        steps = plan['plan']
        adjacent = [line for line in steps if '.adjacent.values = measure_domains(' in line]
        intra = [line for line in steps if '.strength.values = measure_domains(' in line]
        recipes = [r['id'] for r in plan['how']['measure_recipes'] if r['measure'] == 'adjacent_domain_contacts']
        if name == 'default':
            assert adjacent and all('reference.boundaries' in line for line in adjacent)
            assert recipes and not any('called_each_condition' in r for r in recipes)
        elif name in ('each', 'legacy'):
            assert adjacent and all('conditions.boundaries' in line for line in adjacent)
            assert recipes and all('boundary_source=called_each_condition' in r for r in recipes)
        else:
            assert not adjacent
        # adjacent_domains_from leaves the intra-domain readout on the control's domains
        assert intra and (name == 'legacy' or all('reference.boundaries' in line for line in intra))
        assert any('= condition_boundaries(' in line for line in steps) == (name in ('each', 'legacy'))


def test_with_the_registered_domain_ends_the_window_does_not_apply_to_the_pooled_position_measures(tmp_path):
    """The window only chooses the pooled positions when they are called; the domain ends are the same at every window,
    so a call on them runs once, its ids have no window and the measures read a null window (no window_bp column)."""
    before = os.getcwd()
    try:
        ws = toy_workspace(tmp_path, change=registered_tads(tmp_path))
        ends = ws.compose(list(POOLED), plan_only=True, params=DOMAIN_ENDS)
        called = ws.compose(list(POOLED), plan_only=True, params={})
        mixed = ws.compose([*POOLED, 'domain_retention_overlap'], plan_only=True, params=DOMAIN_ENDS)
        count = ws.compose(['registered_tad_count'], plan_only=True)
    finally:
        os.chdir(before)
    # the count of the registered annotations has no window: composed alone there is no window block at all
    assert count['status'] == 'completed', count.get('errors')
    assert [r['id'] for r in count['how']['measure_recipes'] if r['measure'] == 'registered_tad_count'] == [
        'registered_tad_count']
    assert windows_planned(count) == set()
    for plan in (ends, called, mixed):
        assert plan['status'] == 'completed', plan.get('errors')
    ids = {r['measure']: r['id'] for r in ends['how']['measure_recipes'] if r['measure'] in POOLED}
    assert windows_planned(ends) == {'v0'}
    assert ids == {'domain_strength': 'domain_strength[boundary_source=domain_ends]',
                   'domain_score': 'domain_score[boundary_source=domain_ends]',
                   'adjacent_domain_contacts': 'adjacent_domain_contacts[boundary_source=domain_ends]',
                   'domain_rescaled_pileup': 'domain_rescaled_pileup[domain_source=domain_ends]'}
    assert windows_planned(called) == {'v0', 'v1'}
    assert all('window=' in r['id'] for r in called['how']['measure_recipes'] if r['measure'] in POOLED)
    # with a member the window applies to, the sweep runs: score, adjacent and the pileup are built in the first copy
    # only (their own switches), strength (always on, the others read its expected) in every copy, labelled by it
    lines = [line for line in mixed['plan'] if line.startswith('per_window.')]
    copies = {key: {line.split('.')[1] for line in lines if f'.full.{key}.{step}' in line and f'= {op}(' in line}
              for key, step, op in (('strength', 'values', 'measure_domains'), ('score', 'values', 'measure_domains'),
                                    ('adjacent', 'values', 'measure_domains'), ('pileup', 'pileup', 'domain_pileup'))}
    assert copies == {'strength': {'v0', 'v1'}, 'score': {'v0'}, 'adjacent': {'v0'}, 'pileup': {'v0'}}


def test_the_domain_group_reads_the_registered_domain_ends_as_its_pooled_positions_and_says_so_in_the_id():
    from hicagent.measure_schema import id_part_values
    from tests.helpers.library import REPO
    read = {n: yaml.safe_load((REPO / f'sets/core/measures/{n}.yaml').read_text())
            for n in ('domain_strength', 'domain_score', 'adjacent_domain_contacts', 'domain_rescaled_pileup')}
    ends = {'registered_sample_boundaries': ['enabled'], 'registered_boundary_source': 'domain_ends', 'tad_sets': []}
    for name, m in read.items():
        part = 'domain_source' if name == 'domain_rescaled_pileup' else 'boundary_source'
        assert id_part_values(m, ends)[0] == {part: 'domain_ends'}
        assert id_part_values(m, {**ends, 'registered_boundary_source': 'boundaries'})[0] == {part: 'called'}
        assert id_part_values(m, {**ends, 'registered_sample_boundaries': []})[0] == {part: 'called'}
    assert id_part_values(read['domain_rescaled_pileup'], {**ends, 'tad_sets': ['x']})[0] == {'domain_source': 'external'}


def test_descriptive_decay_compiles_one_sample_without_an_assembly_table(tmp_path, monkeypatch):
    from tests.helpers.engine import one_sample

    def pick_one(raw):
        one_sample(raw)
        raw['assembly'] = 'unregistered_assembly'

    monkeypatch.chdir(tmp_path)
    ws = toy_workspace(tmp_path, pick_one)
    plan = ws.compose(['decay_curve'], plan_only=True)
    assert plan['status'] == 'completed', plan.get('errors')
    contrast = ws.compose(['decay_slope'], params={'chroms': ['chrA']}, plan_only=True)
    assert any('at least 2 selected samples' in error['what'] for error in contrast['errors'])


def test_a_call_that_restates_a_fixed_value_is_accepted_and_changes_no_id(ws):
    # agents restate defaults: the value the measure already uses is accepted (a list passes the dotted path in the next test);
    # the plan says it is the measure's value, and the recipe id and the reuse keys are those of the call without it
    bare = ws.compose([MEASURE], plan_only=True)
    same = ws.compose([MEASURE], plan_only=True, params={'saddle_groups': 50, 'compartment_method': 'cooltools',
                                                         'corner_bins': 10})
    assert same['status'] == 'completed', same.get('errors')
    row = {r['name']: r for r in same['how']['params']}['saddle_groups']
    assert row['from'] == 'measure' and 'does not change it' in row['basis']
    recipe = lambda plan: next(r for r in plan['how']['measure_recipes'] if r['measure'] == MEASURE)
    assert recipe(same)['id'] == recipe(bare)['id'] == MEASURE + E1
    # every resolved value and the step counts are those of the bare call, so the steps' reuse keys are too
    values = lambda plan: {r['name']: r['value'] for r in plan['how']['params']}
    assert values(same) == values(bare) and same['how']['steps'] == bare['how']['steps']
    # A conventional change still has to pass the declared type.
    mistyped = ws.compose([MEASURE], plan_only=True, params={'saddle_groups': '50'})
    assert 'params.saddle_groups' in errors_of(mistyped)


def test_a_restated_list_value_of_a_locked_operator_parameter_passes_the_dotted_path(ws):
    hint = errors_of(ws.compose([MEASURE], plan_only=True, params={'nope.qrange': [0, 1]}))['params.nope.qrange']['hint']
    saddle = next(p for p in hint.split('available: ')[1].rstrip('.').split(', ') if p.split('.')[-1] == 'saddle')
    same = ws.compose([MEASURE], plan_only=True, params={f'{saddle}.qrange': [0.0, 1]})
    assert not any('locked by the measure' in e['what'] for e in same.get('errors') or []), same.get('errors')


def test_loop_domains_without_a_loop_set_take_the_control_loop_calls_and_a_named_set_wins(tmp_path):
    """D7 follow-up: the domain-family loop domains read the loop set named in loop_domain_loop_sets; without one, the
    loops the loop family calls by default on the control (reference-loops, deduplicated) and the plan names that step."""
    from hicagent.schema.core import sha256_file
    from tests.helpers.synthetic import dots_grid
    bedpe = tmp_path / 'loops.bedpe'
    bedpe.write_text('chrA\t0\t25000\tchrA\t225000\t250000\n')
    tads = external_tads(tmp_path)
    supported = dots_grid(tmp_path / 'supported.mcool')
    def change(raw):
        supported(raw)
        tads(raw)
        raw['external_sets']['toy_loops'] = {
            'adapter': 'loop_bedpe', 'type': 'loop_set',
            'file': {'path': str(bedpe), 'size': bedpe.stat().st_size, 'mtime_ns': bedpe.stat().st_mtime_ns,
                     'sha256': sha256_file(bedpe)},
            'declare': {'assembly': raw.get('assembly', 'hg38'), 'coordinate_system': '0-based half-open',
                        'condition': 'external annotation', 'cell': 'toy', 'source': 'toy loops', 'role': 'loop set'}}
    before = os.getcwd()
    try:
        ws = toy_workspace(tmp_path, change=change)
        base = {'loop_domain_positions': ['enabled'], 'loop_domain_sets': ['toy_tads']}
        plans = {k: ws.compose(['domain_rescaled_pileup'], plan_only=True, params=p)
                 for k, p in (('called', base), ('named', {**base, 'loop_domain_loop_sets': ['toy_loops']}))}
    finally:
        os.chdir(before)
    for plan in plans.values():
        assert plan['status'] == 'completed', plan.get('errors')
    corner = {k: [line for line in p['plan'] if '= loop_domains(' in line] for k, p in plans.items()}
    assert len(corner['called']) == 1 and 'corner_listed' in corner['called'][0], corner
    assert any('= call_loops(' in line for line in plans['called']['plan'])
    assert len(corner['named']) == 1 and 'corner_listed' not in corner['named'][0]
    assert not any('= call_loops(' in line for line in plans['named']['plan'])


def test_gu_saddle_variant_selects_two_corners_of_ten_deciles(tmp_path):
    before = os.getcwd()
    try:
        ws = toy_workspace(tmp_path)
        base = ws.compose([MEASURE], plan_only=True)
        paper = ws.compose([MEASURE], preset='gu_saddle_deciles', plan_only=True)
    finally:
        os.chdir(before)

    for plan, recipe, groups, corners in (
        (base, MEASURE, 50, 10),
        (paper, f'{MEASURE}@gu_saddle_deciles', 10, 2),
    ):
        assert plan['status'] == 'completed', plan.get('errors')
        assert recipe_ids(plan, MEASURE) == {MEASURE: recipe + E1}
        params = {row['name']: row['value'] for row in plan['how']['params']}
        assert (params['saddle_groups'], params['corner_bins']) == (groups, corners)
