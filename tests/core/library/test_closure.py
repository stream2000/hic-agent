"""The code closure of an operator implementation (hicagent.library.closure): what its digest covers, and what it must
not miss. Static tests on a synthetic ``operators/`` tree; the engine side (`runtime_closure`) on a synthetic ``src``."""
import shutil
import textwrap
from pathlib import Path

import pytest

from hicagent.library.closure import ClosureSet, operator_closure, runtime_closure

from tests.helpers.library_tree import REPO


def tree(tmp_path, files, name='ops'):
    ops = tmp_path / name
    ops.mkdir()
    for file, text in files.items():
        (ops / file).write_text(textwrap.dedent(text))
    return ops


def digest(ops, impl='op.py', **kw):
    return operator_closure(ops, impl, **kw).digest


def edit(ops, file, old, new):
    path = ops / file
    text = path.read_text()
    assert old in text
    path.write_text(text.replace(old, new))


HELPERS = '''
    LIMIT = 5

    def used(x):
        return x + helper_of_used(x)

    def helper_of_used(x):
        return x * LIMIT

    def unused(x):
        return x - 1
'''
OP = '''
    from ._helpers import used

    def run(x):
        return used(x)
'''


def test_an_edit_to_a_reached_function_moves_the_digest_and_one_to_an_unreached_function_does_not(tmp_path):
    ops = tree(tmp_path, {'_helpers.py': HELPERS, 'op.py': OP})
    before = digest(ops)
    edit(ops, '_helpers.py', 'return x - 1', 'return x - 2')                 # unused
    assert digest(ops) == before
    edit(ops, '_helpers.py', 'return x * LIMIT', 'return x * LIMIT + 1')      # reached through used
    moved = digest(ops)
    assert moved != before
    edit(ops, '_helpers.py', 'LIMIT = 5', 'LIMIT = 6')                        # a constant that a reached function uses
    assert digest(ops) != moved


def test_a_comment_or_docstring_outside_the_reached_units_changes_nothing(tmp_path):
    ops = tree(tmp_path, {'_helpers.py': '"""Helpers."""\n# a note\n' + textwrap.dedent(HELPERS), 'op.py': OP})
    before = digest(ops)
    edit(ops, '_helpers.py', '# a note', '# another note, longer')
    edit(ops, '_helpers.py', '"""Helpers."""', '"""Helpers of the operators."""')
    assert digest(ops) == before


def test_an_edit_to_the_implementation_file_moves_the_digest(tmp_path):
    ops = tree(tmp_path, {'_helpers.py': HELPERS, 'op.py': OP})
    before = digest(ops)
    edit(ops, 'op.py', 'return used(x)', 'return used(x) + 0')
    assert digest(ops) != before


def test_the_digest_does_not_depend_on_where_the_library_lives(tmp_path):
    ops = tree(tmp_path, {'_helpers.py': HELPERS, 'op.py': OP})
    copy = tmp_path / 'elsewhere' / 'deeper' / 'operators'
    shutil.copytree(ops, copy)
    assert digest(ops) == digest(copy)


def test_an_edit_to_a_module_level_statement_moves_every_importer(tmp_path):
    helpers = HELPERS + '''
    REGISTRY = []
    REGISTRY.append(unused)
    TABLE = dict(a=1)
    '''
    ops = tree(tmp_path, {'_helpers.py': helpers, 'op.py': OP,
                          'other.py': 'from ._helpers import used\n\ndef run(x):\n    return used(x)\n'})
    before = {name: digest(ops, name) for name in ('op.py', 'other.py')}
    edit(ops, '_helpers.py', 'REGISTRY.append(unused)', 'REGISTRY.append(used)')
    assert all(digest(ops, name) != before[name] for name in before)
    # a constant computed by a call runs on import too
    again = {name: digest(ops, name) for name in before}
    edit(ops, '_helpers.py', 'TABLE = dict(a=1)', 'TABLE = dict(a=2)')
    assert all(digest(ops, name) != again[name] for name in again)


def test_a_module_level_import_runs_the_imported_module_but_a_function_level_import_only_when_reached(tmp_path):
    files = {'_side.py': 'LOG = []\nLOG.append(1)\n\ndef never():\n    return 0\n',
             '_late.py': 'def late():\n    return 1\n',
             '_helpers.py': '''
                from . import _side

                def used(x):
                    return x

                def lazy():
                    from ._late import late
                    return late()
                ''',
             'op.py': 'from ._helpers import used\n\ndef run(x):\n    return used(x)\n'}
    ops = tree(tmp_path, files)
    before = digest(ops)
    edit(ops, '_side.py', 'LOG.append(1)', 'LOG.append(2)')            # runs when _helpers is imported
    assert digest(ops) != before
    before = digest(ops)
    edit(ops, '_late.py', 'return 1', 'return 2')                        # imported inside lazy(), which nothing reaches
    assert digest(ops) == before
    edit(ops, 'op.py', 'return used(x)', 'return used(x) or lazy()')
    edit(ops, 'op.py', 'import used', 'import used, lazy')
    reached = digest(ops)
    edit(ops, '_late.py', 'return 2', 'return 3')
    assert digest(ops) != reached


@pytest.mark.parametrize('use', [
    'passed = _helpers',
    "got = getattr(_helpers, 'unused')",
    'table = vars(_helpers)',
])
def test_any_other_use_of_a_module_object_takes_the_whole_file(tmp_path, use):
    ops = tree(tmp_path, {'_helpers.py': HELPERS, 'op.py': f'from . import _helpers\n\ndef run(x):\n    {use}\n    return 0\n'})
    before = digest(ops)
    edit(ops, '_helpers.py', 'return x - 1', 'return x - 2')
    assert digest(ops) != before


def test_an_attribute_of_a_module_reaches_that_name_only(tmp_path):
    ops = tree(tmp_path, {'_helpers.py': HELPERS,
                          'op.py': 'from . import _helpers\n\ndef run(x):\n    return _helpers.used(x)\n'})
    before = digest(ops)
    edit(ops, '_helpers.py', 'return x - 1', 'return x - 2')
    assert digest(ops) == before
    edit(ops, '_helpers.py', 'return x + helper_of_used(x)', 'return x + helper_of_used(x) + 1')
    assert digest(ops) != before


def test_a_star_import_a_missing_name_and_globals_take_the_whole_file(tmp_path):
    ops = tree(tmp_path, {'_helpers.py': HELPERS, 'op.py': 'from ._helpers import *\n\ndef run(x):\n    return used(x)\n'})
    before = digest(ops)
    edit(ops, '_helpers.py', 'return x - 1', 'return x - 2')
    assert digest(ops) != before
    # __getattr__: the name is not defined in the file, the file decides what it is
    ops = tree(tmp_path, {'_lazy.py': 'def __getattr__(name):\n    return name\n\ndef other():\n    return 1\n',
                          'op.py': 'from ._lazy import thing\n\ndef run():\n    return thing\n'}, 'ops2')
    before = digest(ops)
    edit(ops, '_lazy.py', 'return 1', 'return 2')
    assert digest(ops) != before
    # a module that reads its own namespace
    ops = tree(tmp_path, {'_ns.py': "def first():\n    return 1\n\ndef pick(name):\n    return globals()[name]\n\n"
                                     "def second():\n    return 2\n",
                          'op.py': 'from ._ns import pick\n\ndef run():\n    return pick("second")\n'}, 'ops3')
    before = digest(ops)
    edit(ops, '_ns.py', 'return 2', 'return 3')
    assert digest(ops) != before


def test_an_absolute_sibling_import_after_a_sys_path_edit_is_followed(tmp_path):
    ops = tree(tmp_path, {'sibling.py': 'def tool(x):\n    return x\n\ndef spare(x):\n    return x\n',
                          'op.py': '''
                              import sys
                              from pathlib import Path
                              sys.path.insert(0, str(Path(__file__).parent))
                              import sibling

                              def run(x):
                                  return sibling.tool(x)
                              '''})
    before = digest(ops)
    edit(ops, 'sibling.py', 'def tool(x):\n    return x', 'def tool(x):\n    return x + 1')
    assert digest(ops) != before
    before = digest(ops)
    edit(ops, 'sibling.py', 'def spare(x):\n    return x', 'def spare(x):\n    return x + 5')
    assert digest(ops) == before


def test_a_file_named_by_a_string_literal_is_a_whole_file_dependency(tmp_path):
    ops = tree(tmp_path, {'overview.yaml': 'a: 1\n', 'tool.R': 'cat(1)\n', '_pair.py': 'def one():\n    return 1\n',
                          'op.py': '''
                              from pathlib import Path

                              def run():
                                  here = Path(__file__)
                                  return [here.with_name('overview.yaml'), here.with_name('tool.R'), here.with_name('_pair.py')]
                              '''})
    before = digest(ops)
    for file, old, new in (('overview.yaml', 'a: 1', 'a: 2'), ('tool.R', 'cat(1)', 'cat(2)'), ('_pair.py', 'return 1', 'return 2')):
        edit(ops, file, old, new)
        assert digest(ops) != before, file
        before = digest(ops)


def test_a_decorator_a_base_class_and_a_default_argument_are_followed(tmp_path):
    ops = tree(tmp_path, {'_base.py': '''
                              DEFAULT = 3

                              class Base:
                                  def value(self):
                                      return 1

                              def wrap(function):
                                  return function
                              ''',
                          'op.py': '''
                              from ._base import Base, wrap, DEFAULT

                              @wrap
                              def decorated():
                                  return 1

                              class Child(Base):
                                  pass

                              def with_default(x=DEFAULT):
                                  return x

                              def run():
                                  return decorated(), Child().value(), with_default()
                              '''})
    before = digest(ops)
    for old, new in (('return function', 'return function or None'), ('return 1\n\ndef wrap', 'return 2\n\ndef wrap'),
                     ('DEFAULT = 3', 'DEFAULT = 4')):
        edit(ops, '_base.py', old, new)
        assert digest(ops) != before, old
        before = digest(ops)


def test_a_decorator_that_registers_runs_when_the_module_is_imported(tmp_path):
    ops = tree(tmp_path, {'_reg.py': '''
                              TABLE = {}

                              def register(function):
                                  TABLE[function.__name__] = function
                                  return function

                              @register
                              def never_called():
                                  return 1

                              def used():
                                  return 0
                              ''',
                          'op.py': 'from ._reg import used\n\ndef run():\n    return used()\n'})
    before = digest(ops)
    edit(ops, '_reg.py', 'return 1', 'return 2')
    assert digest(ops) != before


def test_a_main_block_does_not_run_on_import(tmp_path):
    ops = tree(tmp_path, {'_cli.py': "def used():\n    return 0\n\nif __name__ == '__main__':\n    print('hi')\n",
                          'op.py': 'from ._cli import used\n\ndef run():\n    return used()\n'})
    before = digest(ops)
    edit(ops, '_cli.py', "print('hi')", "print('hello')")
    assert digest(ops) == before


def test_declared_sources_are_taken_whole_and_a_script_implementation_is_its_own_bytes(tmp_path):
    ops = tree(tmp_path, {'job.R': 'cat(1)\n', 'extra.json': '{"a": 1}\n', 'op.py': 'def run():\n    return 1\n'})
    before, script = digest(ops, 'op.py', sources=['extra.json']), digest(ops, 'job.R')
    edit(ops, 'extra.json', '1', '2')
    assert digest(ops, 'op.py', sources=['extra.json']) != before
    assert digest(ops, 'op.py') == digest(ops, 'op.py', sources=[])
    edit(ops, 'job.R', 'cat(1)', 'cat(2)')
    assert digest(ops, 'job.R') != script


def test_the_files_of_a_closure_are_the_files_it_touches(tmp_path):
    ops = tree(tmp_path, {'_helpers.py': HELPERS, '_spare.py': 'X = 1\n', 'op.py': OP})
    files = {Path(path).name for path in operator_closure(ops, 'op.py').files}
    assert files == {'_helpers.py', 'op.py'}


def test_imports_of_the_engine_are_returned_for_the_runtime_part(tmp_path):
    ops = tree(tmp_path, {'op.py': '''
                              import numpy as np
                              from hicagent.asset_api import StepInput, StepOutput

                              def run(x):
                                  return np.zeros(1), StepInput, StepOutput
                              '''})
    closure = operator_closure(ops, 'op.py', core_src=tmp_path / 'nosrc')
    assert {('hicagent.asset_api', 'StepInput'), ('hicagent.asset_api', 'StepOutput')} <= set(closure.core_refs)
    assert not any('numpy' in file for file, _, _ in closure.parts)


def engine(tmp_path, init, name='src'):
    src = tmp_path / name
    (src / 'hicagent').mkdir(parents=True)
    files = {'__init__.py': init,
             'step.py': 'from hicagent.schema import StepInput\n\ndef main():\n    return StepInput()\n',
             'schema.py': 'class StepInput:\n    pass\n\nclass StepOutput:\n    pass\n\ndef spare():\n    return 0\n',
             'api.py': 'from hicagent import extra\nfrom hicagent.schema import spare\n\ndef open_workspace():\n    return spare()\n',
             'extra.py': 'LOG = []\nLOG.append(1)\n',
             'asset_api.py': 'from hicagent.schema import StepInput, StepOutput\n\ndef file_record():\n    return 1\n'}
    for file, text in files.items():
        (src / 'hicagent' / file).write_text(text)
    return src


EAGER = '__version__ = "1"\nfrom .api import open_workspace\n'
LAZY = '''__version__ = "1"

def __getattr__(name):
    if name == "open_workspace":
        from .api import open_workspace
        return open_workspace
    raise AttributeError(name)
'''


def test_the_runtime_part_follows_what_the_worker_imports_at_symbol_level(tmp_path):
    src = engine(tmp_path, LAZY)
    refs = {('hicagent.asset_api', 'StepOutput')}
    before = runtime_closure(src, refs)
    files = {Path(path).name for path in before.files}
    assert not {'api.py', 'extra.py'} & files and {'step.py', 'schema.py', 'asset_api.py', '__init__.py'} <= files
    edit(src / 'hicagent', 'api.py', 'return spare()', 'return spare() + 1')          # not loaded by the worker
    assert runtime_closure(src, refs).digest == before.digest
    edit(src / 'hicagent', 'schema.py', 'def spare():\n    return 0', 'def spare():\n    return 1')   # not reached
    assert runtime_closure(src, refs).digest == before.digest
    edit(src / 'hicagent', 'schema.py', 'class StepOutput:\n    pass', 'class StepOutput:\n    x = 1')
    assert runtime_closure(src, refs).digest != before.digest
    edit(src / 'hicagent', 'step.py', 'return StepInput()', 'return StepInput(), 1')
    assert runtime_closure(src, refs).digest != before.digest


def test_an_eager_package_init_runs_the_api_and_what_it_imports_in_every_runtime_part(tmp_path):
    src = engine(tmp_path, EAGER)
    refs = {('hicagent.asset_api', 'StepOutput')}
    before = runtime_closure(src, refs)
    assert {'api.py', 'extra.py'} <= {Path(path).name for path in before.files}
    edit(src / 'hicagent', 'api.py', 'return spare()', 'return spare() + 1')     # defined, not run, by the import
    assert runtime_closure(src, refs).digest == before.digest
    edit(src / 'hicagent', 'extra.py', 'LOG.append(1)', 'LOG.append(2)')           # runs when api is imported
    assert runtime_closure(src, refs).digest != before.digest
    lazy = runtime_closure(engine(tmp_path, LAZY, 'src2'), refs)
    assert 'extra.py' not in {Path(path).name for path in lazy.files}


def test_every_implementation_of_the_core_set_has_a_closure_that_holds_its_own_file():
    ops = REPO / 'sets' / 'core' / 'operators'
    closures = ClosureSet(ops)
    for impl in sorted(path.name for path in ops.glob('*.py') if not path.name.startswith('_')):
        closure = closures.operator(impl)
        assert impl in closure.files, impl
        assert (impl, '*') in {(file, unit) for file, unit, _ in closure.parts}, impl
