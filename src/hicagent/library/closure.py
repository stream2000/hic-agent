"""The code an operator's job runs, as a digest: the symbol-level closure of its implementation.

An operator's code is its implementation file plus the part of the code that file reaches. A *unit* is a top-level
definition of a module: a ``def``, a ``class`` or a plain-name assignment, with its source (decorators, defaults, bases and
annotations included). The closure of an implementation starts at the whole file and follows every name it uses:

* a name resolves through the module's imports: a relative import (``from ._common import x``), an absolute import of a
  sibling file of the same ``operators/`` directory (``import arrowhead_domains``, the ``sys.path.insert`` pattern), or
  ``hicagent.*`` (the engine: not followed here, returned as ``core_refs`` for the ``runtime`` part, ``runtime_closure``);
  other modules (the standard library, the image's packages) are not followed, the execution identity covers them;
* a reached unit adds its source and follows the names it uses, in its own module and through that module's imports;
* ``m.x`` where ``m`` is an imported module reaches ``x``; any other use of the module object (passing it, ``getattr(m, ..)``,
  ``vars(m)``, ``from m import *``), a module that uses ``globals()`` or ``exec``, and a name the module does not define
  (``__getattr__``) take the **whole file**;
* every module the closure imports at module level also runs its module-level statements (calls, registrations,
  ``sys.path`` edits): they are in, and their names are followed. A function-level import is followed only when its
  function is reached. A top-level ``if __name__ == '__main__'`` block does not run on import and is left out;
* a string literal that is the name of a file beside the module (``Path(__file__).with_name('x.R')``) makes that file a
  whole-file dependency.

The digest is ``sha256`` over the sorted ``(relative file, unit, sha256 of its source)`` list, so it does not depend on
where the library lives or on the engine's Python version. ``Closure.files`` lists the files the closure touches: what the
loaded-files check (hicagent.step) compares a job's imports with.
"""
from __future__ import annotations

import ast
import hashlib
import json
from dataclasses import dataclass
from pathlib import Path

DEFINITIONS = (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)
# A decorator that only wraps the function and runs nothing else when it is defined.
PURE_DECORATORS = {'staticmethod', 'classmethod', 'property', 'cache', 'lru_cache', 'cached_property', 'dataclass',
                   'functools.cache', 'functools.lru_cache', 'functools.cached_property', 'dataclasses.dataclass',
                   'functools.wraps', 'typing.overload', 'overload', 'contextmanager', 'contextlib.contextmanager'}
CORE_ROOTS = ('hicagent', 'hicagent_config')
WHOLE_FILE_NAMES = {'globals', 'exec'}
EXECUTE_ONLY = ''       # a reference that runs a module's module-level code and takes nothing of its names
WHOLE = '*'


def _sha(text):
    return hashlib.sha256(text if isinstance(text, bytes) else text.encode()).hexdigest()


@dataclass(frozen=True)
class Closure:
    digest: str
    parts: tuple                  # sorted (relative file, unit, sha256) rows: what the digest covers
    files: frozenset              # the files the closure touches, by the labels of `parts` (relative to the library's operators/ or the engine's src/)
    core_refs: frozenset = frozenset()    # (hicagent module, name | '*' | '') the library code imports from the engine

    def labels(self):
        return sorted({file for file, _, _ in self.parts})


def _plain_value(node):
    """A value that runs no code beyond names and operators: a constant, a container of them, a name, an attribute."""
    return not any(isinstance(n, (ast.Call, ast.Await, ast.Yield, ast.YieldFrom, ast.NamedExpr)) for n in ast.walk(node))


def _dotted(node):
    parts = []
    while isinstance(node, ast.Attribute):
        parts.append(node.attr)
        node = node.value
    if isinstance(node, ast.Name):
        return [node.id, *reversed(parts)]
    return None


def _decorator_name(node):
    node = node.func if isinstance(node, ast.Call) else node
    chain = _dotted(node)
    return '.'.join(chain) if chain else None


def _runs_on_import(node):
    """False for the block ``if __name__ == '__main__'``."""
    test = node.test if isinstance(node, ast.If) else None
    return not (isinstance(test, ast.Compare) and isinstance(test.left, ast.Name) and test.left.id == '__name__'
                and len(test.comparators) == 1 and isinstance(test.comparators[0], ast.Constant)
                and test.comparators[0].value == '__main__')


_PARSED = {}        # (key, label, sha256 of the source) -> Module: a file is parsed once per process
_OPERATORS = {}     # (the library directory's files, the engine's files, implementation, sources) -> Closure
_RUNTIME = {}       # (engine source and its files, entry, references) -> Closure


def _directory_fingerprint(directory):
    """The files of a directory by content (not its subdirectories): what a closure over it can touch. A file over a
    megabyte (a jar) is told by its size and modification time."""
    rows = []
    for path in sorted(Path(directory).iterdir()):
        if path.is_file():
            stat = path.stat()
            rows.append((path.name, _sha(path.read_bytes()) if stat.st_size <= 1 << 20 else [stat.st_size, stat.st_mtime_ns]))
    return _sha(json.dumps(rows))


def _source_fingerprint(src):
    """The engine's Python files by content."""
    rows = [(path.relative_to(src).as_posix(), _sha(path.read_bytes()))
            for path in sorted([*(src / 'hicagent').rglob('*.py'), *src.glob('hicagent_config.py')])]
    return _sha(json.dumps(rows))


class Module:
    def __init__(self, key, label, source):
        self.key, self.label, self.source = key, label, source
        self.lines = source.splitlines()
        self.units, self.always, self.bound, self.raw_imports, self.collected = {}, [], set(), [], {}
        try:
            self.tree = ast.parse(source)
        except SyntaxError:
            self.tree = None                # opaque: the whole file, nothing followed
            return
        self.opaque_names = {n.id for n in ast.walk(self.tree) if isinstance(n, ast.Name)} & WHOLE_FILE_NAMES
        for node in self.tree.body:
            if isinstance(node, (ast.Import, ast.ImportFrom)):
                self.raw_imports.append(node)
                continue
            if isinstance(node, ast.Expr) and isinstance(node.value, ast.Constant) and isinstance(node.value.value, str):
                continue                    # the docstring
            if isinstance(node, DEFINITIONS):
                if all(_decorator_name(d) in PURE_DECORATORS for d in node.decorator_list):
                    self.units.setdefault(node.name, []).append(node)
                else:               # its decorators run when it is imported (a registration)
                    self.always.append(node)
                    self.bound.add(node.name)
                continue
            if isinstance(node, (ast.Assign, ast.AnnAssign)) and (node.value is None or _plain_value(node.value)):
                targets = node.targets if isinstance(node, ast.Assign) else [node.target]
                if all(isinstance(t, ast.Name) for t in targets):
                    for t in targets:
                        self.units.setdefault(t.id, []).append(node)
                    continue
            if not _runs_on_import(node):
                continue
            self.always.append(node)
            for sub in ast.walk(node):
                if isinstance(sub, (ast.Import, ast.ImportFrom)):
                    self.raw_imports.append(sub)
                    for a in sub.names:
                        self.bound.add((a.asname or a.name).partition('.')[0])
                elif isinstance(sub, ast.Name) and isinstance(sub.ctx, (ast.Store, ast.Del)):
                    self.bound.add(sub.id)
                elif isinstance(sub, DEFINITIONS):
                    self.bound.add(sub.name)

    def facts(self, node):
        """The names and dotted chains `node` uses, its string constants and its function-level imports, once."""
        if id(node) not in self.collected:
            chains, strings, imports, top = set(), set(), [], {id(r) for r in self.raw_imports}

            def visit(n):
                if isinstance(n, ast.Attribute):
                    chain = _dotted(n)
                    if chain:
                        chains.add(tuple(chain))
                        return
                elif isinstance(n, ast.Name):
                    chains.add((n.id,))
                elif isinstance(n, ast.Constant) and isinstance(n.value, str):
                    strings.add(n.value)
                elif isinstance(n, (ast.Import, ast.ImportFrom)) and id(n) not in top:
                    imports.append(n)
                for child in ast.iter_child_nodes(n):
                    visit(child)

            visit(node)
            self.collected[id(node)] = (frozenset(chains), frozenset(strings), tuple(imports))
        return self.collected[id(node)]

    def segment(self, node):
        start = min([node.lineno, *(d.lineno for d in getattr(node, 'decorator_list', []))])
        return '\n'.join(self.lines[start - 1:node.end_lineno])


class Walker:
    """One closure: the shared state of a walk from one or more starting points."""

    def __init__(self, ops=None, src=None, follow_core=False, parsed=None, names=None):
        self.ops = Path(ops).resolve() if ops else None
        self.src = Path(src).resolve() if src else None
        self.follow_core = follow_core
        self.names = names if names is not None else (
            {p.name for p in self.ops.iterdir()} if self.ops is not None and self.ops.is_dir() else set())
        # parsed modules and their import bindings: shared by the walks of one library (a module is read once)
        self.modules, self.bindings = parsed if parsed is not None else ({}, {})
        self.reached, self.whole, self.executed = {}, set(), set()
        self.seen, self.data, self.core_refs = set(), {}, set()

    # ---- modules and where they live
    def path_of(self, key):
        space, _, name = key.partition(':')
        if space == 'lib':
            path = self.ops / name
            return path if path.is_file() else None
        if self.src is None:
            return None
        base = self.src.joinpath(*name.split('.'))
        for candidate in (base.with_suffix('.py'), base / '__init__.py'):
            if candidate.is_file():
                return candidate
        return None

    def module(self, key):
        if key not in self.modules:
            path = self.path_of(key)
            if path is None or not path.suffix == '.py':
                self.modules[key] = None
            else:
                root = self.ops if key.startswith('lib:') else self.src
                text = path.read_text()
                label = path.relative_to(root).as_posix()
                known = (key, label, _sha(text))
                if known not in _PARSED:
                    _PARSED[known] = Module(key, label, text)
                self.modules[key] = _PARSED[known]
        return self.modules[key]

    def lib_key(self, name):
        return f'lib:{name}.py' if f'{name}.py' in self.names else None

    def core_key(self, dotted):
        return f'core:{dotted}' if dotted.partition('.')[0] in CORE_ROOTS else None

    def submodule(self, key, name):
        """The module `name` of the package `key`, when there is one."""
        space, _, dotted = key.partition(':')
        if space == 'lib':
            return None
        if self.path_of(f'core:{dotted}.{name}') is not None or (
                self.src is not None and (self.src.joinpath(*dotted.split('.'), name)).is_dir()):
            return f'core:{dotted}.{name}'
        return None

    def package_of(self, key):
        space, _, dotted = key.partition(':')
        path = self.path_of(key)
        return dotted if path is not None and path.name == '__init__.py' else dotted.rpartition('.')[0]

    def parents(self, key):
        """The packages whose ``__init__`` runs when the module is imported."""
        space, _, dotted = key.partition(':')
        if space == 'lib':
            return ['lib:__init__.py'] if '__init__.py' in self.names else []
        parts = dotted.split('.')[:-1]
        return [f'core:{".".join(parts[:i])}' for i in range(1, len(parts) + 1)
                if self.path_of(f'core:{".".join(parts[:i])}') is not None]

    # ---- imports
    def resolve(self, module, node):
        """What an import statement binds: {local name: ('module', key) | ('symbol', key, name)}, and the modules
        it runs."""
        bound, runs = {}, []
        space, _, dotted = module.key.partition(':')
        if isinstance(node, ast.Import):
            for alias in node.names:
                key = self.dotted_key(alias.name)
                if key is None:
                    continue
                runs.append(key)
                if alias.asname:
                    bound[alias.asname] = ('module', key)
                else:
                    head = alias.name.partition('.')[0]
                    bound[head] = ('module', self.dotted_key(head) or key)
            return bound, runs
        base = None
        if node.level:
            if space == 'core':
                package = self.package_of(module.key).split('.') if self.package_of(module.key) else []
                package = package[:len(package) - node.level + 1]
                base = '.'.join([*package, *([node.module] if node.module else [])])
                base_key = self.core_key(base) if base else None
            else:           # `from . import x`, `from .x import y`: the operators/ directory itself
                base_key = self.lib_key(node.module.partition('.')[0]) if node.module else 'lib:'
        else:
            base_key = self.dotted_key(node.module or '')
        if base_key is None:
            return bound, runs
        if base_key != 'lib:':
            runs.append(base_key)
        for alias in node.names:
            local = alias.asname or alias.name
            if alias.name == '*':
                bound['*'] = ('module', base_key)
                continue
            if base_key == 'lib:':
                key = self.lib_key(alias.name)
                if key:
                    runs.append(key)
                    bound[local] = ('module', key)
                continue
            sub = self.submodule(base_key, alias.name)
            if sub:
                runs.append(sub)
                bound[local] = ('module', sub)
            else:
                bound[local] = ('symbol', base_key, alias.name)
        return bound, runs

    def dotted_key(self, dotted):
        """The module key an absolute module name means: a sibling of operators/, or the engine; None for the rest."""
        parts = dotted.split('.')
        if parts[0] in CORE_ROOTS:
            return self.core_key(dotted)
        if parts[:2] == ['assets', 'operators'] and len(parts) == 3:
            return self.lib_key(parts[2])
        if len(parts) == 1:
            return self.lib_key(parts[0])
        return None

    def imports_of(self, module):
        if module.key not in self.bindings:
            bound, runs = {}, []
            for node in module.raw_imports:
                one, ran = self.resolve(module, node)
                bound.update(one)
                runs.extend(ran)
            self.bindings[module.key] = (bound, runs)
        return self.bindings[module.key]

    # ---- the walk
    def reach(self, key, symbol):
        if (key, symbol) in self.seen:
            return
        self.seen.add((key, symbol))
        if key.startswith('core:') and not self.follow_core:
            self.core_refs.add((key[5:], symbol))
            return
        module = self.module(key)
        if module is None:
            return
        self.execute(key)
        if symbol == EXECUTE_ONLY:
            return
        if module.tree is None or symbol == WHOLE or module.opaque_names:
            self.take_whole(module)
        elif symbol in module.units:
            self.reached.setdefault(key, set()).add(symbol)
            for node in module.units[symbol]:
                self.follow(module, node)
        else:
            bound, _ = self.imports_of(module)
            binding = bound.get(symbol)
            if binding and binding[0] == 'symbol':
                self.reach(binding[1], binding[2])
            elif binding:
                self.reach(binding[1], WHOLE)
            elif symbol not in module.bound:
                self.take_whole(module)     # a name the module does not define: __getattr__, star imports

    def take_whole(self, module):
        if module.key in self.whole:
            return
        self.whole.add(module.key)
        self.execute(module.key)
        if module.tree is not None:
            self.follow(module, module.tree)

    def execute(self, key):
        """The module runs: its package ``__init__``, its module-level imports and its module-level statements."""
        if key in self.executed:
            return
        self.executed.add(key)
        if key.startswith('core:') and not self.follow_core:
            self.core_refs.add((key[5:], EXECUTE_ONLY))
            return
        module = self.module(key)
        if module is None:
            return
        for parent in self.parents(key):
            self.reach(parent, EXECUTE_ONLY)
        if module.tree is None:
            return
        _, runs = self.imports_of(module)
        for target in runs:
            self.reach(target, EXECUTE_ONLY)
        for node in module.always:
            self.follow(module, node)
        for name, binding in self.imports_of(module)[0].items():
            if name == '*':
                self.reach(binding[1], WHOLE)

    def follow(self, module, node):
        """Reach what `node`, part of `module`, uses."""
        chains, strings, local_imports = module.facts(node)
        bound, _ = self.imports_of(module)
        local = {}
        for sub in local_imports:
            one, ran = self.resolve(module, sub)
            local.update(one)
            for target in ran:
                self.reach(target, EXECUTE_ONLY)
        names = {**bound, **local}
        for chain in chains:
            head = chain[0]
            binding = names.get(head)
            if binding is None:
                if head in module.units:
                    self.reach(module.key, head)
            elif binding[0] == 'symbol':
                self.reach(binding[1], binding[2])
            else:
                key = binding[1]
                for part in chain[1:]:
                    sub = self.submodule(key, part)
                    if sub is None:
                        self.reach(key, part)
                        break
                    self.reach(sub, EXECUTE_ONLY)
                    key = sub
                else:
                    self.reach(key, WHOLE)      # the module object used as such
        if self.ops is not None:
            for text in strings:
                self.literal(text, module)

    def literal(self, text, module):
        if not text or '/' in text or len(text) > 120 or text == Path(module.label).name:
            return
        path = self.ops / text if module.key.startswith('lib:') and text in self.names else None
        if path is None or not path.is_file():
            return
        if text.endswith('.py') and self.lib_key(text[:-3]):
            self.reach(f'lib:{text}', WHOLE)
        else:
            self.data[text] = path

    # ---- the result
    def result(self, extra=()):
        parts, files = [], set()
        for key in sorted(self.executed | set(self.reached)):
            module = self.modules.get(key)
            if module is None or key.startswith('core:') and not self.follow_core:
                continue
            files.add(module.label)
            if module.tree is None or key in self.whole:
                parts.append((module.label, WHOLE, _sha(module.source)))
                continue
            for name in sorted(self.reached.get(key, ())):
                for node in module.units[name]:
                    parts.append((module.label, name, _sha(module.segment(node))))
            for node in module.always:
                parts.append((module.label, '<module>', _sha(module.segment(node))))
        for name, path in sorted(self.data.items()):
            files.add(name)
            parts.append((name, WHOLE, _sha(path.read_bytes())))
        for label, path in extra:
            files.add(label)
            parts.append((label, WHOLE, _sha(Path(path).read_bytes())))
        parts = tuple(sorted(set(parts)))
        return Closure('sha256:' + _sha(json.dumps(parts, separators=(',', ':'))), parts, frozenset(files), frozenset(self.core_refs))


class ClosureSet:
    """The closures of the operators of one library directory: the parsed modules are shared between them, and a closure
    already computed for the same files is reused (a process loads the same library more than once)."""

    def __init__(self, ops_dir, core_src=None):
        self.ops = Path(ops_dir).resolve() if ops_dir else None
        self.src = Path(core_src).resolve() if core_src else Path(__file__).resolve().parents[2]
        self.names = {p.name for p in self.ops.iterdir()} if self.ops is not None and self.ops.is_dir() else set()
        self.fingerprint = _directory_fingerprint(self.ops) if self.ops is not None and self.ops.is_dir() else ''
        self.parsed = ({}, {})
        self.runtime_parsed = ({}, {})
        self.source_fingerprint = None

    def engine_fingerprint(self):
        if self.source_fingerprint is None:
            self.source_fingerprint = _source_fingerprint(self.src)
        return self.source_fingerprint

    def operator(self, impl, sources=()):
        """The closure of the implementation file `impl` (a name in the ``operators/`` directory), with each file of
        `sources` (names beside `impl`: R scripts, jars, JSON, a Python file run as a subprocess) taken whole."""
        known = (self.fingerprint, self.engine_fingerprint(), impl, tuple(sources))
        if known not in _OPERATORS:
            walker = Walker(ops=self.ops, src=self.src, parsed=self.parsed, names=self.names)
            if impl.endswith('.py'):
                walker.reach(f'lib:{impl}', WHOLE)
            extra = [] if impl.endswith('.py') else [(impl, self.ops / impl)]
            extra += [(name, self.ops / name) for name in sources]
            _OPERATORS[known] = walker.result(extra)
        return _OPERATORS[known]

    def runtime(self, refs=(), entry='hicagent.step'):
        """The closure of the engine code a worker runs: the `entry` module (whole) and what the operator's closure
        imports from ``hicagent.*`` (`Closure.core_refs`)."""
        known = (self.engine_fingerprint(), entry, frozenset(refs))
        if known not in _RUNTIME:
            walker = Walker(src=self.src, follow_core=True, parsed=self.runtime_parsed)
            walker.reach(f'core:{entry}', WHOLE)
            for module, symbol in sorted(refs):
                walker.reach(f'core:{module}', symbol)
            _RUNTIME[known] = walker.result()
        return _RUNTIME[known]


def operator_closure(ops_dir, impl, sources=(), core_src=None):
    return ClosureSet(ops_dir, core_src).operator(impl, sources)


def runtime_closure(src_dir, refs=(), entry='hicagent.step'):
    return ClosureSet(None, src_dir).runtime(refs, entry)
