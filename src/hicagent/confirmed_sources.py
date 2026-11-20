"""Pin confirmed inline scripts and their local Python imports.

At explain, store source_fingerprints(plan, flow=flow) under fingerprints["sources"].
At dispatch, verify the actual compiled plan identity before calling freeze_sources.
Every script step runs one frozen executable: the script with its local helper modules and the modules it imports
from the asset set being run (`assets.*`) embedded, the bytes the step version hashes. Standard-library modules,
installed packages and the engine (`hicagent`) come from the runner environment.
"""
import ast
import builtins
from copy import deepcopy
from dataclasses import dataclass
import hashlib
from importlib.machinery import PathFinder
from importlib.util import resolve_name
from pathlib import Path
import sys
import sysconfig
from tempfile import TemporaryDirectory
from types import ModuleType
from uuid import uuid4

import yaml



_BUNDLE_HEADER = (
    b"from hicagent.confirmed_sources import _load_bundled\n"
    b"run = _load_bundled(__name__, __file__, "
)


class ConfirmedSourceError(ValueError):
    """A source changed or could not be pinned. The invocation needs a new explain."""


def _sha(data):
    return hashlib.sha256(data).hexdigest()


def _version(data):
    return "sha256:" + _sha(data)


def _steps(plan):
    # A full explain receipt records the actual compiler steps as "expanded".
    return plan["expanded"] if "expanded" in plan else plan["steps"]


def _read(path):
    try:
        if path.is_file():
            return path.read_bytes()
    except OSError as exc:
        raise ConfirmedSourceError(f"Could not read confirmed source {path}: {exc}") from exc
    raise ConfirmedSourceError(f"Confirmed source is not a file: {path}")


# The runner provides these: the engine, its configuration and the asset set being run (bound as `assets`). A
# directory of the same name beside a script is not what the script imports.
_RUNTIME_PACKAGES = {"assets", "hicagent", "hicagent_config"}


def _runtime_module(name):
    top = name.partition(".")[0]
    if top in _RUNTIME_PACKAGES:
        return True
    if top in sys.builtin_module_names:
        return True
    loaded = sys.modules.get(top)
    spec = getattr(loaded, "__spec__", None) if loaded is not None else PathFinder.find_spec(top)
    if loaded is not None and spec is None:
        return False
    if spec is None or spec.origin in {"frozen", "built-in"}:
        return top in sys.stdlib_module_names
    locations = [spec.origin] if spec.origin else list(spec.submodule_search_locations or ())
    paths = sysconfig.get_paths()
    runtime = [Path(paths[key]).resolve() for key in ("purelib", "platlib")]
    if top in sys.stdlib_module_names:
        runtime.append(Path(paths["stdlib"]).resolve())
    return bool(locations) and all(any(Path(p).resolve().is_relative_to(root) for root in runtime)
                                   for p in locations)


def _relative(name, package, level):
    namespace = "confirmed"
    base = f"{namespace}.{package}" if package else namespace
    return resolve_name("." * level + name, base).removeprefix(namespace).lstrip(".")


def _bundle_source(entry, modules):
    return _BUNDLE_HEADER + f"{entry!r}, {modules!r})\n".encode()


def _is_bundle(source):
    if not source.startswith(_BUNDLE_HEADER) or not source.endswith(b")\n"):
        return False
    try:
        entry, modules = ast.literal_eval(source[len(_BUNDLE_HEADER):-2].decode())
        filename, contents = entry
    except (SyntaxError, ValueError, TypeError):
        return False
    return (isinstance(filename, str) and isinstance(contents, bytes) and isinstance(modules, dict)
            and _bundle_source(entry, modules) == source)


@dataclass(frozen=True)
class _Module:
    path: Path
    source: bytes
    package: bool


class _Closure:
    """Collect only Python modules reached by static imports within the script directory."""

    def __init__(self, script, source, asset_root=None):
        self.root = script.parent
        self.asset_root = Path(asset_root).resolve() if asset_root is not None else None
        self.entry = _Module(script, source, False)
        self.modules = {}
        self.bundled = _is_bundle(source)
        if not self.bundled:
            self._inspect(self.entry, "")
        elif self.asset_root:
            changed = changed_asset_import(self.asset_root, asset_imports(source))
            if changed:
                raise ConfirmedSourceError(f"Imported asset helper {changed} changed since this script was frozen")

    def _module(self, name):
        if name in self.modules:
            return self.modules[name]
        parts = name.split(".")
        asset = parts[0] == "assets" and self.asset_root is not None
        root = self.asset_root if asset else self.root
        base = root.joinpath(*(parts[1:] if asset else parts))
        package = base / "__init__.py"
        source = base.with_suffix(".py")
        if not package.is_file() and not source.is_file():
            if asset and base.is_dir():
                # Registered sets commonly use Python namespace packages.
                module = self.modules[name] = _Module(package, b"", True)
                return module
            if base.is_dir():
                raise ConfirmedSourceError(f"Local namespace package needs __init__.py: {base}")
            return None
        path = package if package.is_file() else source
        if not path.resolve().is_relative_to(root):
            raise ConfirmedSourceError(f"Local Python import leaves the script directory: {path}")
        module = _Module(path, _read(path), path == package)
        self.modules[name] = module
        self._inspect(module, name if module.package else name.rpartition(".")[0])
        return module

    def _import(self, module, name, package, level, members=()):
        top = name.partition(".")[0]
        if not level and (top in {"runpy", "zipimport"} or
                          top == "importlib" and name not in {"importlib.metadata", "importlib.resources"}):
            raise ConfirmedSourceError(f"Dynamic source loading is unsupported in {module.path}: {name}")
        try:
            resolved = _relative(name, package, level) if level else name
        except ImportError as exc:
            raise ConfirmedSourceError(f"Relative import leaves the script directory in {module.path}: {name}") from exc
        parts = resolved.split(".") if resolved else []
        if not level and top in _RUNTIME_PACKAGES and not (top == "assets" and self.asset_root):
            return
        if parts and self._module(parts[0]) is None:
            if not level and _runtime_module(resolved) and not (top == "assets" and self.asset_root):
                return
            raise ConfirmedSourceError(f"Cannot pin Python import {resolved!r} in {module.path}")
        for depth in range(1, len(parts)):
            prefix = ".".join(parts[:depth])
            parent = self.modules[prefix]
            if not parent.package or self._module(".".join(parts[:depth + 1])) is None:
                raise ConfirmedSourceError(f"Cannot pin Python import {resolved!r} in {module.path}")
        if not parts or self.modules[resolved].package:
            for member in members:
                if member != "*":
                    child = f"{resolved}.{member}" if resolved else member
                    if self._module(child) is None and not parts:
                        raise ConfirmedSourceError(f"Cannot pin relative import {child!r} in {module.path}")
                elif not parts:
                    raise ConfirmedSourceError(f"Relative wildcard import from the script root in {module.path}")

    def _inspect(self, module, package):
        try:
            tree = ast.parse(module.source, filename=str(module.path))
        except SyntaxError as exc:
            raise ConfirmedSourceError(f"Cannot parse confirmed script {module.path}: {exc}") from exc
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                for alias in node.names:
                    self._import(module, alias.name, package, 0)
            elif isinstance(node, ast.ImportFrom):
                self._import(module, node.module or "", package, node.level, [alias.name for alias in node.names])
            elif (
                (isinstance(node, ast.Name) and node.id in {"__import__", "exec", "eval", "compile"})
                or (isinstance(node, ast.Attribute) and node.attr in
                    {"__import__", "import_module", "exec_module", "load_module", "spec_from_file_location"})
            ):
                raise ConfirmedSourceError(f"Dynamic source loading is unsupported in {module.path}:{node.lineno}")

    def executable(self):
        # A runner binds the entry file. Embed its verified local modules so it
        # can load them in both host mode and an image with that same file bind.
        # Saved queries already contain this executable with the modules embedded.
        if self.bundled:
            return self.entry.source
        entry = (self.entry.path.name, self.entry.source)
        def relative(name, path):
            if self.asset_root and name.split(".", 1)[0] == "assets":
                return str(Path("assets") / path.relative_to(self.asset_root))
            return str(path.relative_to(self.root))

        modules = {name: (relative(name, mod.path), mod.source, mod.package)
                   for name, mod in sorted(self.modules.items())}
        return _bundle_source(entry, modules)


def asset_imports(executable):
    """The registered helper files whose bytes this executable carries."""
    entry, modules = ast.literal_eval(executable[len(_BUNDLE_HEADER):-2].decode())
    if 'assets' not in modules:
        # An older frozen script can contain calls to the asset set without the helper bytes.
        for source in [entry[1], *(data for _, data, _ in modules.values())]:
            for node in ast.walk(ast.parse(source)):
                names = ([a.name for a in node.names] if isinstance(node, ast.Import) else
                         [node.module] if isinstance(node, ast.ImportFrom) and not node.level and node.module else ())
                if any(n.split('.', 1)[0] == 'assets' for n in names):
                    raise ConfirmedSourceError("This executable predates asset helper pinning. Run its authored script again.")
    return {path.removeprefix("assets/"): _version(source) for name, (path, source, _) in modules.items()
            if name.split(".", 1)[0] == "assets"}


def changed_asset_import(root, imports):
    """Name the first imported asset module that differs from the frozen executable."""
    for relative, digest in imports.items():
        path = root / relative
        if path.is_file():
            data = path.read_bytes()
        elif path.name == "__init__.py" and path.parent.is_dir():
            data = b""  # namespace package
        else:
            return relative
        if _version(data) != digest:
            return relative


def script_versions(path, *, asset_root=None):
    """Return the original entry version and the executable closure version."""
    script = Path(path).resolve()
    source = _read(script)
    return _version(source), _version(_Closure(script, source, asset_root).executable())


def _flow_steps(document, path=()):
    for step in document.get("steps", ()):
        key = (*path, step.get("as", step.get("id", "")))
        yield ".".join(key), step
        yield from _flow_steps(step, key)


def candidate_sources(document, candidates):
    """The definitions, executables and current-name pointers this plan resolved."""
    for candidate in candidates.values():
        bundle = Path(candidate["bundle"])
        yield from (bundle / name for name in ("measure.json", "script.py", "origin.json"))
    for key, step in _flow_steps(document):
        if key in candidates and not step["include"].get("revision"):
            bundle = Path(candidates[key]["bundle"])
            yield bundle.parent.parent / "measures" / (candidates[key]["name"] + ".yaml")


def _capture(plan, flow, asset_root):
    flow_path = Path(flow).resolve() if flow and not isinstance(flow, dict) else None
    files, flow_scripts, closures = {}, {}, {}
    document = flow if isinstance(flow, dict) else None
    if flow_path:
        files[flow_path] = _read(flow_path)
        try:
            document = yaml.safe_load(files[flow_path])
        except yaml.YAMLError as exc:
            raise ConfirmedSourceError(f"Cannot parse confirmed flow {flow_path}: {exc}") from exc
        if not isinstance(document, dict):
            raise ConfirmedSourceError(f"Confirmed flow must be a mapping: {flow_path}")
    if document is not None:
        base = flow_path.parent if flow_path else Path.cwd()
        for _, step in _flow_steps(document):
            if "script" not in step:
                continue
            relative = Path(step["script"])
            script = (base / relative).resolve()
            if relative.is_absolute() or ".." in relative.parts or not script.is_relative_to(base):
                raise ConfirmedSourceError(f"Confirmed flows need a project-relative script path: {relative}")
            if relative == Path(flow_path.name if flow_path else "flow.yaml"):
                raise ConfirmedSourceError(f"Flow and script share a snapshot path: {relative}")
            flow_scripts[relative] = script

    versions = {}
    bundle_versions = {}
    for step in _steps(plan):
        if "script" in step:
            script = Path(step["script"]).resolve()
            entry_version = step["script_source_version"]
            versions.setdefault(script, set()).add(entry_version)
            bundle_versions.setdefault(script, set()).add(step["script_closure_version"])
    for script in sorted(set(versions) | set(flow_scripts.values())):
        source = files[script] = _read(script)
        if script in versions and versions[script] != {_version(source)}:
            raise ConfirmedSourceError(f"Script differs from the compiled plan: {script}")
        closure = closures[script] = _Closure(script, source, asset_root)
        if script in bundle_versions and bundle_versions[script] != {_version(closure.executable())}:
            raise ConfirmedSourceError(f"Script imports differ from the compiled plan: {script}")
        for module in closure.modules.values():
            if module.package and not module.path.exists():
                continue
            if files.setdefault(module.path, module.source) != module.source:
                raise ConfirmedSourceError(f"Source changed while collecting imports: {module.path}")
    return files, closures, flow_path, flow_scripts, document


def _fingerprints(files):
    return {str(path): {"sha256": _sha(source)} for path, source in sorted(files.items())}


def source_fingerprints(plan, *, flow=None, asset_root=None):
    """Return path-to-digest records for a compiled plan or full explain receipt."""
    files, _, _, _, _ = _capture(plan, flow, asset_root)
    return _fingerprints(files)


def freeze_sources(plan, workspace_root, *, fingerprints, flow=None, candidates=None, asset_root=None):
    """Copy verified bytes into a workspace snapshot and redirect scripts.

    The replay flow keeps relative paths to frozen executables and pins the
    candidate revisions resolved by this run.
    """
    files, closures, flow_path, flow_scripts, document = _capture(plan, flow, asset_root)
    actual = _fingerprints(files)
    approved = fingerprints.get("sources", {})
    if actual != approved:
        mismatch = next(path for path in sorted(actual.keys() | approved.keys())
                        if actual.get(path) != approved.get(path))
        raise ConfirmedSourceError(f"Executable source differs from explain: {mismatch}")
    for path, record in actual.items():
        if path in fingerprints.get("files", {}) and fingerprints["files"][path] != record:
            raise ConfirmedSourceError(f"Executable source differs from explain: {path}")

    frozen = deepcopy(plan)
    if not files and document is None:
        return frozen, None
    root = Path(workspace_root).resolve() / ".confirmed-sources"
    root.mkdir(parents=True, exist_ok=True)
    target = root / uuid4().hex
    payload = {}
    paths = {}
    frozen_flow = None
    if document is not None:
        frozen_flow = Path("flow") / (flow_path.name if flow_path else "flow.yaml")
        replay = deepcopy(document)
        pinned = False
        if candidates:
            for key, step in _flow_steps(replay):
                if key in candidates and not step["include"].get("revision"):
                    step["include"]["revision"] = candidates[key]["revision"]
                    pinned = True
        payload[frozen_flow] = (yaml.safe_dump(replay, sort_keys=False).encode()
                                if pinned or flow_path is None else files[flow_path])
        for relative, script in flow_scripts.items():
            path = Path("flow") / relative
            payload[path] = closures[script].executable()
            paths.setdefault(script, path)

    for step in _steps(frozen):
        if "script" in step:
            script = Path(step["script"]).resolve()
            if script not in paths:
                path = Path("scripts") / _sha(str(script).encode()) / script.name
                payload[path] = closures[script].executable()
                paths[script] = path
            path = paths[script]
            step["script"] = str(target / path)
            step["script_origin"] = str(script)   # the caller's own file, named when the frozen copy fails

    # Stage complete files locally before one atomic move. Workers receive a
    # published path only after the snapshot contains every verified byte.
    with TemporaryDirectory(dir=root) as temporary:
        pending = Path(temporary) / "snapshot"
        pending.mkdir(mode=0o700)
        for relative, source in payload.items():
            path = pending / relative
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(source)
        pending.rename(target)
    return frozen, target / frozen_flow if frozen_flow else None


def _load_bundled(owner, filename, entry, sources):
    """Give each dispatched script a private module namespace and no local fallback imports."""
    prefix = owner + "_confirmed_" + uuid4().hex
    modules = {}
    root = Path(filename).parent

    def load(name):
        if name in modules:
            return modules[name]
        relative, source, package = sources[name] if name in sources else (
            (*entry, False) if name else ("", b"", True))
        qualified = prefix + ("." + name if name else "")
        parent, _, child = name.rpartition(".")
        if name:
            parent_module = load(parent)
            if name in modules:  # a package initializer may import this child
                return modules[name]
        module = modules[name] = ModuleType(qualified)
        sys.modules[qualified] = module
        module.__file__ = str(root / relative)
        module.__package__ = qualified if package else (
            prefix + "." + parent if parent else prefix)
        module.__dict__["__builtins__"] = dict(vars(builtins), __import__=import_local)
        if package:
            module.__path__ = []
        if name:
            setattr(parent_module, child, module)
        exec(compile(source, module.__file__, "exec"), module.__dict__)
        return module

    def import_local(name, globals=None, locals=None, fromlist=(), level=0):
        resolved = (resolve_name("." * level + name, globals["__package__"]).removeprefix(prefix).lstrip(".")
                    if level else name)
        if resolved not in sources and not (level and not resolved):
            if level or resolved.partition(".")[0] in sources or not _runtime_module(resolved):
                raise ImportError(f"Import not in the confirmed script bundle: {resolved}")
            return builtins.__import__(name, globals, locals, fromlist, level)
        module = load(resolved)
        for member in fromlist or ():
            child = f"{resolved}.{member}" if resolved else member
            if child in sources:
                load(child)
        return module if fromlist or level else load(resolved.partition(".")[0])

    def run(context, inputs, params):
        try:
            return load("__entry__").run(context, inputs, params)
        finally:
            for module in modules.values():
                sys.modules.pop(module.__name__, None)
            modules.clear()

    return run
