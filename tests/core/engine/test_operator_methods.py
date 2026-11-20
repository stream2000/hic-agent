"""C-COMP-8: an operator registered with `methods:` has one version per method, and gaining methods moves nothing on
the default path (DESIGN 10.1, "Reuse keys stay on the default path"). Toy operators; nothing runs."""
from copy import deepcopy
from pathlib import Path
from types import SimpleNamespace

import pytest

from hicagent.compiler import compile_query, reuse_key
from hicagent.library.load import _operator
from hicagent.schema import sha256_file, sha256_json
from tests.helpers.engine import env  # noqa: F401  (fixture)

SOURCE = 'def run(ctx, inputs, params):\n    return {}\n'
MATRIX = {'matrix': {'type': 'matrix', 'count': 1}}
WINDOW = {'window': {'type': 'int', 'default': 5}}


def old_form():
    """An operator registered without methods."""
    return {'impl': 'first.py', 'inputs': MATRIX, 'outputs': {'track': {'type': 'track'}}, 'params': deepcopy(WINDOW),
            'matrix_formats': ['cooler'], 'does': 'toy'}


def new_form():
    """The same operator with its first implementation as the default method and a second one beside it."""
    return {'inputs': MATRIX, 'params': {**deepcopy(WINDOW), 'method': {'type': 'string', 'default': 'first'}},
            'does': 'toy',
            'methods': {'first': {'impl': 'first.py', 'outputs': {'track': {'type': 'track'}},
                                  'matrix_formats': ['cooler']},
                        'second': {'impl': 'second.py', 'outputs': {'other': {'type': 'boundary'}},
                                   'matrix_formats': ['cooler', 'juicer_dense']}}}


@pytest.fixture
def root(tmp_path):
    for name in ('first.py', 'second.py'):
        (tmp_path / name).write_text(SOURCE + f'# {name}\n')
    return tmp_path


def load(root, spec, name='toy'):
    library = SimpleNamespace(manifest={}, image_records={}, images={})
    return _operator(library, name, deepcopy(spec), Path(root), 'toy_package')


def legacy_version(root, spec):
    """The version an operator without methods has: its registration without the described fields, with the digest
    of its implementation file, as the engine hashed them before methods existed."""
    described = {k: v for k, v in spec.items() if k != 'does'}
    return sha256_json([described, [sha256_file(Path(root) / spec['impl'])]])


def test_an_operator_without_methods_keeps_its_version(root):
    operator = load(root, old_form())
    assert operator.version == legacy_version(root, old_form())
    assert operator.methods is None and operator.for_params({'method': 'anything'}) is operator


def test_the_default_method_has_the_version_and_the_step_key_of_the_old_form(root):
    old, new = load(root, old_form()), load(root, new_form())
    assert new.version == old.version
    assert new.methods['first'] is new and new.default_method == 'first'
    library = SimpleNamespace(operators={'toy': old}, references={})
    renamed = SimpleNamespace(operators={'toy': new}, references={})

    def key(lib, operator, params):
        step = {'operator': 'toy', 'version': operator.version, 'execution': {}, 'spec': operator.spec,
                'params': params}
        return reuse_key(lib, None, step, {})
    before = key(library, old, {'window': 5})
    assert key(renamed, new, {'window': 5, 'method': 'first'}) == before    # the default is left out of the key
    assert key(renamed, new, {'window': 5, 'method': 'second'}) != before


def test_another_method_has_its_own_version_implementation_outputs_and_key(root):
    new = load(root, new_form())
    second = new.for_params({'method': 'second'})
    assert second is new.methods['second'] and second is not new
    assert second.version != new.version
    assert second.spec['impl'] == 'second.py' and list(second.spec['outputs']) == ['other']
    assert second.spec['matrix_formats'] == ['cooler', 'juicer_dense']
    assert second.run.__globals__['__file__'].endswith('second.py') and new.run.__globals__['__file__'].endswith('first.py')
    assert new.for_params({})  is new                               # a step that names no method runs the default
    library = SimpleNamespace(operators={'toy': new}, references={})
    keys = {m: reuse_key(library, None, {'operator': 'toy', 'version': op.version, 'execution': {}, 'spec': op.spec,
                                         'params': {'window': 5, 'method': m}}, {}) for m, op in new.methods.items()}
    assert keys['first'] != keys['second']
    # the method is in the second method's version (its own fields, and its name) even when two methods differ in nothing else
    twin = new_form()
    twin['methods']['second'] = deepcopy(twin['methods']['first'])
    assert load(root, twin).methods['second'].version != load(root, twin).version


@pytest.mark.parametrize('change, message', [
    (lambda s: s['params']['method'].update(default='third'), r"toy\.params\.method: the default 'third' is not a declared method"),
    (lambda s: s['params'].pop('method'), r'toy\.params\.method: an operator with methods declares the parameter method'),
    (lambda s: s['methods']['second'].pop('outputs'), r'toy\.methods\.second\.outputs: every method declares its outputs'),
    (lambda s: s['methods']['second'].update(matrix_formats=['cooler', 'bigwig']), r"toy\.methods\.second\.matrix_formats: unknown format \['bigwig'\]"),
    (lambda s: s['methods']['second'].update(label='x'), r'toy\.methods\.second: unknown method fields \[.label.\]'),
])
def test_loading_refuses_a_methods_block_the_engine_cannot_read(root, change, message):
    spec = new_form()
    change(spec)
    with pytest.raises(ValueError, match=message):
        load(root, spec)


def methods_library(env, root):  # noqa: F811
    library, dataset, store, _ = env
    library.operators['pick'] = load(root, new_form(), 'pick')
    library.types.update({'other': {}})
    library.queries['picked'] = {
        'name': 'picked', 'parameters': {'method': {'type': 'string', 'default': 'first'}},
        'inputs': {'matrices': {'type': 'matrix', 'count': {'min': 1}, 'select': {'samples': ['c1', 'c2']}}},
        'steps': [{'id': 'pick', 'operator': 'pick', 'in': ['matrices'], 'for_each': 'matrices',
                   'params': {'method': '$method'}}],
        'outputs': {}}
    return library, dataset, store


def test_the_compiler_wires_the_chosen_method_statically(env, root):
    library, dataset, store = methods_library(env, root)
    default = compile_query(library, dataset, store, 'picked')
    chosen = compile_query(library, dataset, store, 'picked', {'method': 'second'})
    [step_default], [step_second] = default['steps'], chosen['steps']
    pick = library.operators['pick']
    assert step_default['version'] == pick.version and list(step_default['spec']['outputs']) == ['track']
    assert step_second['version'] == pick.methods['second'].version and list(step_second['spec']['outputs']) == ['other']
    assert step_default['params'] == {'window': 5, 'method': 'first'}
    unknown = compile_query(library, dataset, store, 'picked', {'method': 'third'})
    assert [e['what'] for e in unknown['errors'] if e['where'].endswith('params.method')] == ['unknown method']


def test_the_matrix_formats_checked_are_the_chosen_methods(env, root):
    library, dataset, store = methods_library(env, root)
    for sample in dataset.samples:
        store.identities['mat-' + sample]['facts']['matrix_format'] = {'value': 'juicer_dense', 'source': 'data'}
    refused = compile_query(library, dataset, store, 'picked')
    assert [e['what'] for e in refused['errors']] == ['matrix format the operator does not read']
    accepted = compile_query(library, dataset, store, 'picked', {'method': 'second'})
    assert not accepted['errors']



def test_a_method_with_its_own_inputs_replaces_the_shared_ones_and_leaves_the_default_alone(env, root):
    # measure_loops juicer_apa reads a .hic file and a loop set, the default method matrices and expecteds
    spec = new_form()
    spec['methods']['second']['inputs'] = {'table': {'type': 'metric_table', 'count': 1}}
    operator = load(root, spec)
    assert operator.version == load(root, old_form()).version
    assert operator.spec['inputs'] == MATRIX and operator.methods['second'].spec['inputs'] == {
        'table': {'type': 'metric_table', 'count': 1}}
    library, dataset, store = methods_library(env, root)
    library.operators['pick'] = load(root, spec, 'pick')
    assert not compile_query(library, dataset, store, 'picked')['errors']
    # the matrices bound to the step are not what the second method reads: the compiler checks its own inputs
    refused = compile_query(library, dataset, store, 'picked', {'method': 'second'})
    assert any(e['where'].startswith('steps.pick.in') for e in refused['errors'])


def test_a_dotted_override_is_checked_against_the_parameters_of_the_method_the_step_runs(env, root):
    """measure-schema 2b follow-up 5: a dotted override read only the default method's parameters, so a parameter of
    the chosen method (tracks.normalization on custardpy_image) was refused as an unknown step parameter."""
    library, dataset, store = methods_library(env, root)
    spec = new_form()
    spec['methods']['second']['params'] = {'depth': {'type': 'int', 'default': 1}}
    library.operators['pick'] = load(root, spec, 'pick')
    chosen = compile_query(library, dataset, store, 'picked', {'method': 'second', 'pick.depth': 3})
    assert not chosen['errors'] and chosen['steps'][0]['params']['depth'] == 3
    default = compile_query(library, dataset, store, 'picked', {'pick.depth': 3})
    assert [e['what'] for e in default['errors'] if e['where'] == 'params.pick.depth'] == ['unknown step parameter']
