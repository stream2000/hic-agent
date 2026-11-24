"""dataset.matrix_format_choice: a parameter that chooses between values which each read one matrix format natively follows the
format the selected samples are read from at the bin size; a selection that mixes formats mapped to different values is refused
at plan time with a text that names the samples and the fix, unless the mapping names a value for `mixed`. The fixtures use the
mapping the compartment recipe had before N4 (cooltools on a cooler, CustardPy's Juicer PC1 on a .hic, mixed=cooltools); no
shipped recipe uses the rule any more (test_one_recipe_per_format_lint), and its one shipped user picks a weight column
(subcompartment_weight). Synthetic registry and compile fixture."""
from copy import deepcopy
from types import SimpleNamespace

import pytest

from hicagent.compiler import DefaultRefused, compile_query, parameter_default
from hicagent.param_use import rename_default
from hicagent.planner import rules
from tests.helpers.engine import env  # noqa: F401  (the compile-test fixture)
from tests.helpers.engine import shipped_rules

ORIGIN = 'dataset.matrix_format_choice:bin_size:mcool=cooltools,juicer_dense=custardpy_juicer,hic=custardpy_juicer'
LIBRARY = SimpleNamespace(rules=shipped_rules())
SPEC = {'type': 'string', 'default_from': ORIGIN}
MIXED = {'type': 'string', 'default_from': ORIGIN + ',mixed=cooltools'}
COOLER = {'mcool': {'resolutions': {25000: {'chromsizes': {'chr1': 1000000}}, 100000: {'chromsizes': {'chr1': 1000000}}}}}
HIC = {'hic': {'resolutions': [25000, 100000], 'chromsizes': {'chr1': 1000000}}}


def registry(dataset, formats):
    """The fixture's samples with the given files ({sample: files}), on this dataset only."""
    dataset.samples = deepcopy(dataset.samples)
    for sample, files in formats.items():
        dataset.samples[sample]['files'] = files
    return dataset


def default(dataset, context, spec=SPEC):
    return parameter_default(LIBRARY, dataset, 'compartment_method', spec, context)


def test_every_selected_sample_with_a_cooler_gives_the_cooler_recipe(env):
    _, dataset, _, _ = env
    registry(dataset, {'c1': COOLER, 'c2': {**COOLER, **HIC}, 'k1': COOLER})
    # a sample with both formats is read from the cooler (the first of MATRIX_FORMATS that has the bin size)
    assert default(dataset, {'reference_condition': 'Control', 'conditions': ['KD'], 'bin_size': 100000}) == \
        ('cooltools', 'data')


def test_hic_only_samples_give_the_juicer_recipe(env):
    _, dataset, _, _ = env
    registry(dataset, {'c1': HIC, 'c2': HIC, 'k1': HIC})
    assert default(dataset, {'reference_condition': 'Control', 'conditions': ['KD'], 'bin_size': 100000}) == \
        ('custardpy_juicer', 'data')
    # without a resolved bin size the format a sample registers at all decides
    assert default(dataset, {'reference_condition': 'Control', 'conditions': ['KD']})[0] == 'custardpy_juicer'


def test_the_bin_size_decides_which_format_a_sample_is_read_from(env):
    _, dataset, _, _ = env
    registry(dataset, {'c1': {'mcool': {'resolutions': {25000: {}}}, **HIC}, 'c2': HIC, 'k1': HIC})
    context = {'reference_condition': 'Control', 'conditions': ['KD']}
    assert default(dataset, {**context, 'bin_size': 100000})[0] == 'custardpy_juicer'   # c1 has no cooler at 100 kb
    with pytest.raises(DefaultRefused):
        default(dataset, {**context, 'bin_size': 25000})


def test_a_mixed_selection_is_refused_with_the_samples_and_the_fix(env):
    _, dataset, _, _ = env
    registry(dataset, {'c1': COOLER, 'c2': COOLER, 'k1': HIC})
    with pytest.raises(DefaultRefused) as refusal:
        default(dataset, {'reference_condition': 'Control', 'conditions': ['KD'], 'bin_size': 100000})
    hint = refusal.value.hint
    assert refusal.value.what == 'selected samples need different recipes'
    assert 'c1, c2 as cooler/mcool (compartment_method=cooltools)' in hint
    assert 'k1 as .hic (compartment_method=custardpy_juicer)' in hint
    assert 'Give compartment_method explicitly: cooltools or custardpy_juicer' in hint
    assert 'register the missing format' in hint
    # a selection of one format is not refused
    assert default(dataset, {'reference_condition': 'Control', 'conditions': [], 'bin_size': 100000})[0] == 'cooltools'


def test_the_compile_reports_the_refusal_at_the_parameter_and_a_given_value_is_taken(env):
    library, dataset, store, _ = env
    registry(dataset, {'c1': COOLER, 'c2': COOLER, 'k1': HIC})
    query = deepcopy(library.queries['full'])
    query['parameters']['compartment_method'] = SPEC
    query['steps'][0]['params'] = {'method': '$compartment_method'}
    library.operators['score'].spec['params']['method'] = {'type': 'string', 'default': 'x'}
    library.queries['full'] = query
    params = {'conditions': ['KD'], 'reference_condition': 'Control', 'bin_size': 25000,
              'reference_samples': ['c1']}
    refused = compile_query(library, dataset, store, 'full', params=params)
    [error] = [e for e in refused['errors'] if e['where'] == 'params.compartment_method']
    assert error['what'] == 'selected samples need different recipes'
    assert 'k1 as .hic' in error['hint']
    given = compile_query(library, dataset, store, 'full', params={**params, 'compartment_method': 'cooltools'})
    assert not [e for e in given['errors'] if e['where'] == 'params.compartment_method']


def test_the_origin_reads_the_selection_and_its_bin_parameter_and_renames_it():
    assert {'bin_size', 'conditions'} <= rules.reads_for(SPEC, LIBRARY)
    assert rename_default(ORIGIN, {'bin_size': 'compartment_bin_size'}) == ORIGIN.replace(':bin_size:', ':compartment_bin_size:')


def test_a_mapping_with_a_mixed_value_gives_it_to_a_mixed_selection_only(env):
    _, dataset, _, _ = env
    registry(dataset, {'c1': COOLER, 'c2': COOLER, 'k1': HIC})
    context = {'reference_condition': 'Control', 'conditions': ['KD'], 'bin_size': 100000}
    assert default(dataset, context, MIXED) == ('cooltools', 'data')
    registry(dataset, {'c1': HIC, 'c2': HIC, 'k1': HIC})
    assert default(dataset, context, MIXED)[0] == 'custardpy_juicer'     # one format: the format's own value


def test_the_compile_of_a_mixed_selection_takes_the_mixed_value(env):
    library, dataset, store, _ = env
    registry(dataset, {'c1': COOLER, 'c2': COOLER, 'k1': HIC})
    query = deepcopy(library.queries['full'])
    query['parameters']['compartment_method'] = MIXED
    query['steps'][0]['params'] = {'method': '$compartment_method'}
    library.operators['score'].spec['params']['method'] = {'type': 'string', 'default': 'x'}
    library.queries['full'] = query
    params = {'conditions': ['KD'], 'reference_condition': 'Control', 'bin_size': 25000, 'reference_samples': ['c1']}
    compiled = compile_query(library, dataset, store, 'full', params=params)
    assert not [e for e in compiled['errors'] if e['where'] == 'params.compartment_method']
    assert compiled['params']['compartment_method'] == 'cooltools'


VIEW = {'type': 'string', 'default_from': 'assembly.view:compartment_method:custardpy_juicer=chrom'}


def test_the_view_follows_the_recipe_and_resolves_after_it_when_declared_first(env):
    """#36 (wrap-up D122): a .hic-only selection takes custardpy_juicer, whose Juicer PC1 is per whole chromosome, so the
    view default is chrom there; a cooler selection keeps the assembly's preferred view (arms, as the assembly registers an
    arm table). view is declared before compartment_method, as in the measures, and still sees its value."""
    library, dataset, store, _ = env
    library.references = {dataset.raw['assembly']: {'chroms': ['chr1'], 'arms': '/arms.bed'}}
    query = deepcopy(library.queries['full'])
    query['parameters'] = {'view': VIEW, **query['parameters'], 'compartment_method': SPEC}
    query['steps'][0]['params'] = {'method': '$compartment_method', 'view': '$view'}
    for p in ('method', 'view'):
        library.operators['score'].spec['params'][p] = {'type': 'string', 'default': 'x'}
    library.queries['full'] = query
    params = {'conditions': ['KD'], 'reference_condition': 'Control', 'bin_size': 100000}
    registry(dataset, {'c1': HIC, 'c2': HIC, 'k1': HIC})
    hic = compile_query(library, dataset, store, 'full', params=params)
    assert hic['params']['compartment_method'] == 'custardpy_juicer' and hic['params']['view'] == 'chrom'
    registry(dataset, {'c1': COOLER, 'c2': COOLER, 'k1': COOLER})
    cool = compile_query(library, dataset, store, 'full', params=params)
    assert cool['params']['compartment_method'] == 'cooltools' and cool['params']['view'] == 'arms'
    given = compile_query(library, dataset, store, 'full', params={**params, 'view': 'arms'})
    assert given['params']['view'] == 'arms'      # a given view is taken as given (the operator refuses arms under Juicer)


def test_the_recipe_view_origin_reads_and_renames_its_recipe_parameter():
    assert rules.reads_for(VIEW, LIBRARY) == {'compartment_method'}
    assert rename_default(VIEW['default_from'], {'compartment_method': 'm'}) == 'assembly.view:m:custardpy_juicer=chrom'


def test_a_derived_matrix_chooses_its_own_recipe_unless_the_caller_set_it(env):
    from tests.helpers.engine import operator

    library, dataset, store, _ = env
    registry(dataset, {'c1': HIC, 'c2': HIC, 'k1': HIC})
    store.add('mat-h1', 'matrix', 'c1', 'Control', matrix_format='juicer_hic',
              binning={'bin_size': 25000})
    library.operators['draw'] = operator(
        {'matrix': {'type': 'matrix'}}, {'matrix': {'type': 'matrix', 'matrix_format': 'cooler'}}, {})
    library.operators['draw'].spec['matrix_formats'] = ['juicer_hic']
    reader = operator({'matrix': {'type': 'matrix'}}, {'track': {'type': 'track'}},
                      {'method': {'type': 'string', 'default': 'cooltools'}})
    reader.spec['matrix_formats'] = ['cooler', 'juicer_hic']
    library.operators['call_axis'] = reader
    query = {
        'name': 'routes',
        'inputs': {'matrices': {'type': 'matrix', 'count': 1}},
        'parameters': {'bin_size': {'type': 'int', 'default': 25000}, 'recipe': MIXED},
        'steps': [
            {'id': 'native', 'operator': 'call_axis', 'in': ['matrices'], 'params': {'method': '$recipe'}},
            {'id': 'draw', 'operator': 'draw', 'in': ['matrices']},
            {'id': 'derived', 'operator': 'call_axis', 'in': ['draw.matrix'], 'params': {'method': '$recipe'}},
        ],
        'outputs': {'native': {'type': 'track', 'from': 'native'}, 'derived': {'type': 'track', 'from': 'derived'}},
    }
    for params, expected in [({}, 'cooltools'), ({'recipe': 'custardpy_juicer'}, 'custardpy_juicer')]:
        result = compile_query(library, dataset, store, query, params=params, provide={'matrices': ['mat-h1']})
        assert not result['errors'], result['errors']
        methods = {s['id']: s['params']['method'] for s in result['steps'] if s['operator'] == 'call_axis'}
        assert methods == {'native': 'custardpy_juicer', 'derived': expected}


def test_pooled_cooler_keeps_the_chosen_axis_when_the_source_maps_are_hic(env):
    from tests.core.engine.test_hic_conversion import with_hic
    from tests.helpers.engine import operator
    from tests.helpers.library import shipped

    library, dataset, store, _ = env
    with_hic(library, dataset, store)
    store.add('mat-h2', 'matrix', 'h2', 'Control', matrix_format='juicer_hic',
              binning={'bin_size': 25000})
    for name in ('merge_replicates', 'rebalance_matrix'):
        library.operators[name] = shipped().operators[name]
    library.operators['compartment_call'] = operator(
        {'matrix': {'type': 'matrix'}}, {'track': {'type': 'track'}},
        {'method': {'type': 'string', 'default': 'cooltools'}, 'axis': {'type': 'string', 'default': 'gc'}})
    library.operators['compartment_call'].spec['matrix_formats'] = ['cooler', 'juicer_hic']
    query = {
        'name': 'pooled-axis',
        'inputs': {'matrices': {'type': 'matrix', 'count': {'min': 2}}},
        'parameters': {'axis': {'type': 'string', 'default': 'gc'}},
        'steps': [
            {'id': 'pool', 'operator': 'merge_replicates', 'in': {'matrices': 'matrices'},
             'params': {}},
            {'id': 'balance', 'operator': 'rebalance_matrix', 'in': {'matrix': 'pool.matrix'}},
            {'id': 'axis', 'operator': 'compartment_call', 'in': {'matrix': 'balance.matrix'},
             'params': {'axis': '$axis'}},
        ],
        'outputs': {'axis': {'type': 'track', 'from': 'axis'}},
    }
    result = compile_query(library, dataset, store, query, provide={'matrices': ['mat-h1', 'mat-h2']})
    assert not result['errors'], result['errors']
    assert any(step['operator'] == 'hic_to_cooler' for step in result['steps'])
    [call] = [step for step in result['steps'] if step['operator'] == 'compartment_call']
    assert call['params']['axis'] == 'gc'
    assert call['params']['method'] == 'cooltools'
