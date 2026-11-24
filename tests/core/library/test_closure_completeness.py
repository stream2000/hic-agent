"""The code closure over the real library (hicagent.library.closure): every operator's closure holds what a plain reading of its
imports finds, and the asset sets declare no Python source that the closure reaches by itself."""
import ast

from hicagent.library.closure import ClosureSet

from tests.helpers.library_tree import library_tree
from hicagent.library.load import load


def module_level_siblings(directory, name, seen=None):
    """The files of `directory` that importing `name` runs, by a plain reading: the relative and sibling imports of its
    module-level statements (not those inside a function), transitively."""
    seen = set() if seen is None else seen
    if name in seen or not (directory / name).is_file() or not name.endswith('.py'):
        return seen
    seen.add(name)
    tree = ast.parse((directory / name).read_text())

    def statements(nodes):
        for node in nodes:
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                continue
            yield node
            for field in ('body', 'orelse', 'finalbody', 'handlers'):
                yield from statements(getattr(node, field, []) if not isinstance(node, ast.ClassDef) else [])

    for node in statements(tree.body):
        if isinstance(node, ast.ImportFrom) and node.level == 1:
            if node.module:
                module_level_siblings(directory, node.module.split('.')[0] + '.py', seen)
            else:
                for alias in node.names:
                    module_level_siblings(directory, alias.name + '.py', seen)
        elif isinstance(node, ast.ImportFrom) and node.level == 0 and node.module and '.' not in node.module:
            module_level_siblings(directory, node.module + '.py', seen)
        elif isinstance(node, ast.Import):
            for alias in node.names:
                if '.' not in alias.name:
                    module_level_siblings(directory, alias.name + '.py', seen)
    return seen


def variants(library):
    for name, operator in library.operators.items():
        for method, variant in (operator.methods or {None: operator}).items():
            yield name, method, variant.spec


def test_every_operator_closure_holds_the_modules_its_implementation_imports_at_module_level():
    library = load(library_tree())
    ops = library.root / 'operators'
    closures = ClosureSet(ops)
    missed = []
    for name, method, spec in variants(library):
        impl = spec['impl'].partition(':')[0]
        if not impl.endswith('.py') or spec.get('interpreter'):
            continue
        found = module_level_siblings(ops, impl)
        held = closures.operator(impl).files
        missed += [f'{name}{"." + method if method else ""}: {impl} imports {file}' for file in sorted(found - held)]
    assert not missed, '\n'.join(missed)


def test_no_operator_declares_a_python_source_that_its_closure_reaches_by_itself():
    """`sources:` is for files the code reaches in ways an import does not show (an R script, a jar, a data file, a Python
    file run as a subprocess). A Python module the implementation imports is followed at the level of the definitions it
    uses; declaring it takes the whole file and moves the version when a definition nobody here uses changes."""
    library = load(library_tree())
    closures = ClosureSet(library.root / 'operators')
    redundant = []
    for name, operator in library.operators.items():
        listed = {}         # source -> whether every variant that lists it reaches it by itself
        for variant in (operator.methods or {None: operator}).values():
            impl = variant.spec['impl'].partition(':')[0]
            reached = closures.operator(impl).files
            for source in variant.spec.get('sources', []):
                if source.endswith('.py'):
                    listed[source] = listed.get(source, True) and source in reached
        redundant += [f'{name}: {source}' for source, reached in listed.items() if reached]
    assert not redundant, 'drop from `sources:`, the closure reaches them:\n' + '\n'.join(redundant)
