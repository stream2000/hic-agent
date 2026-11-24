"""What an operator's version and reuse key are made of (hicagent.library.closure, docs: the code and the runtime of a key):
a canary on the real library, and a check that the engine code a worker loads is inside the closure of its runtime."""
import ast
import subprocess
import sys
from pathlib import Path

from hicagent.library.closure import ClosureSet
from hicagent.library.load import load
from hicagent.library.sets import assemble_sources

from tests.helpers.library import copy_repository
from tests.helpers.library_tree import ROOT

SRC = ROOT / 'src'


def library(repo, tmp_path, name):
    return load(assemble_sources(repo, ['core'], tmp_path / name))


def add_line(path, function):
    """The function's source with one more statement at the end of its body."""
    text = path.read_text()
    node = next(n for n in ast.parse(text).body if isinstance(n, ast.FunctionDef) and n.name == function)
    lines = text.split('\n')
    lines.insert(node.end_lineno, ' ' * (node.col_offset + 4) + '_canary = 1')
    path.write_text('\n'.join(lines))


def versions(lib):
    return {n: (o.version, o.code, o.runtime) for n, o in lib.operators.items()}


def test_canary_an_edit_to_a_helper_an_operator_reaches_moves_its_version_and_one_to_a_helper_it_does_not_reach_moves_none(tmp_path):
    """Guards the closure against regressions on the real library: if an import were missed, the edit of a reached helper
    would leave the version alone; if the closure fell back to whole files, the edit of an unreached one would move it."""
    repo = copy_repository(tmp_path / 'assets')
    first = library(repo, tmp_path, 'first')
    ops = first.root / 'operators'
    closures = ClosureSet(ops)
    common = 'sets/core/operators/_common.py'
    helpers = [n.name for n in ast.parse((repo / common).read_text()).body
               if isinstance(n, ast.FunctionDef) and not n.decorator_list]
    reached_by = {}
    for name, op in first.operators.items():
        reached_by[name] = {unit for variant in (op.methods or {None: op}).values()
                            for file, unit, _ in closures.operator(variant.spec['impl'].partition(':')[0],
                                                                   variant.spec.get('sources', [])).parts
                            if file == '_common.py'}
    unreached = next(h for h in helpers if not any(h in units for units in reached_by.values()))
    before = versions(first)
    reached = next(h for h in helpers if 1 <= sum(h in reached_by[n] for n in before) < 40)
    users = {name for name in before if reached in reached_by[name]}
    others = set(before) - users

    add_line(repo / common, unreached)
    assert versions(library(repo, tmp_path, 'unreached')) == before
    add_line(repo / common, reached)
    after = versions(library(repo, tmp_path, 'reached'))
    assert users
    for name in users:
        assert after[name][0] != before[name][0] and after[name][1] != before[name][1], name
        assert after[name][2] == before[name][2], name           # the engine code a worker runs did not change
    for name in others:
        assert after[name] == before[name], name


WORKER_IMPORTS = '''
import sys
from pathlib import Path
sys.path.insert(0, sys.argv[1])
import hicagent.step, hicagent.asset_api
src = Path(sys.argv[1]).resolve()
print("\\n".join(sorted(Path(m.__file__).resolve().relative_to(src).as_posix() for m in list(sys.modules.values())
      if getattr(m, "__file__", None) and Path(m.__file__).resolve().is_relative_to(src))))
'''


def test_every_engine_module_a_worker_loads_is_in_the_closure_of_its_runtime(tmp_path):
    """The static closure against the interpreter: a worker (`python -m hicagent.step`) and an operator that imports
    hicagent.asset_api load only files that the runtime part of the key covers."""
    done = subprocess.run([sys.executable, '-I', '-c', WORKER_IMPORTS, str(SRC)], capture_output=True, text=True,
                          check=True)
    loaded = set(done.stdout.split())
    assert 'hicagent/step.py' in loaded and 'hicagent/api.py' not in loaded
    library_ops = ROOT / 'assets' / 'sets' / 'core' / 'operators'
    closures = ClosureSet(library_ops)
    refs = set()
    for impl in sorted(p.name for p in library_ops.glob('*.py') if not p.name.startswith('_')):
        refs |= closures.operator(impl).core_refs
    covered = set(closures.runtime(refs).files)
    assert loaded <= covered, sorted(loaded - covered)
    assert covered <= loaded, sorted(covered - loaded)      # and it names no module the worker does not load


def test_the_package_import_of_a_worker_does_not_pull_in_the_engine_api():
    from hicagent.library.closure import runtime_closure
    files = runtime_closure(SRC, {('hicagent.asset_api', 'StepInput')}).files
    assert 'hicagent/api.py' not in files and 'hicagent/executor.py' not in files
