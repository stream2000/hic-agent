"""Register whole asset sets and provide pinned filesystem roots to the loader."""

from collections.abc import Iterator
from contextlib import ExitStack, contextmanager
import hashlib
import json
import shutil
import os
from pathlib import Path
import stat
import subprocess
import sys
from tempfile import TemporaryDirectory

import yaml

from hicagent.schema import sha256_json

from .store import dumps


_RENDER_CANDIDATE = '_HICAGENT_RENDER_CANDIDATE'


def _file(path):
    mode = path.lstat().st_mode
    if not stat.S_ISREG(mode):
        raise ValueError(f'Expected a regular asset file: {path}')
    return mode & 0o111, path.read_bytes()


def _asset_files(source):
    from hicagent.library.sets import is_content
    files = {}

    def visit(directory):
        for path in directory.iterdir():
            if not is_content(path.relative_to(source)):
                continue
            if stat.S_ISDIR(path.lstat().st_mode):
                visit(path)
            else:
                files[path.relative_to(source).as_posix()] = _file(path)

    visit(source)
    return files


def _reference_paths(value) -> Iterator[str]:
    if isinstance(value, dict):
        if 'path' in value:
            if not value.get('external'):
                yield value['path']
        else:
            for entry in value.values():
                yield from _reference_paths(entry)


def _snapshot(source):
    """(revision, root, files) of one set: its files under `assets/`. A bundled reference file lies inside the set."""
    files = _asset_files(source)
    for rel, record in sorted(files.items()):
        # a registered reference or image (references/<kind>/<name>.yaml) names its files relative to references/
        if Path(rel).parent.as_posix() in ('references/assemblies', 'references/images') and rel.endswith('.yaml'):
            for name in _reference_paths(yaml.safe_load(record[1])):
                path = Path(os.path.normpath(Path('references') / Path(name).expanduser()))
                if path.is_absolute() or path.parts[:1] == ('..',):
                    raise ValueError(f'{source / rel}: the bundled file {name!r} lies outside the set; put it inside '
                                     'the set or mark the entry external (config references:)')
    root = Path('assets')
    files = {(root / name).as_posix(): file for name, file in files.items()}
    manifest = [(name, mode, hashlib.sha256(content).hexdigest()) for name, (mode, content) in sorted(files.items())]
    revision = 'sha256:' + hashlib.sha256(dumps(manifest).encode('utf-8')).hexdigest()
    return revision, root.as_posix(), files


def _inside(root, base, name):
    path = (base / name).resolve()
    if Path(name).is_absolute() or not path.is_relative_to(root) or not path.is_file():
        raise ValueError(f'{base.relative_to(root)}: expected a file inside the asset set for {name!r}')
    return path


def _steps(steps):
    for step in steps:
        yield step
        yield from _steps(step.get('steps', []))


def _validate(root, revision):
    from hicagent.library.load import load, module_at, registration_files

    documents = {}
    for path in sorted(root.rglob('*')):
        if path.suffix == '.py':
            compile(path.read_bytes(), str(path), 'exec')
        if path.suffix in {'.yaml', '.yml'}:
            # PyYAML's own parser: what a set may register is its rules (libyaml differs on tabs)
            documents[path.relative_to(root).as_posix()] = yaml.safe_load(path.read_bytes())

    manifest = documents['assetset.yaml']
    _inside(root, root, manifest['environment'])
    for field, symbol in (('cards', 'cards'), ('response', None), ('listing', 'listing')):
        entry = manifest.get(field)
        if entry:
            name, function = (entry, symbol) if symbol else entry.rsplit(':', 1)
            path = _inside(root, root, name)
            if not callable(getattr(module_at(path), function)):
                raise ValueError(f'assetset.yaml: {field} requires a callable {function}')

    operators = set()
    for path in sorted((root / 'operators').glob('*.yaml')):
        document = documents[path.relative_to(root).as_posix()]
        entries = document.get('operators', document)
        entries = entries.items() if isinstance(entries, dict) else ((entry['name'], entry) for entry in entries)
        for name, spec in entries:
            if name in operators:
                raise ValueError(f'Duplicate operator: {name}')
            operators.add(name)
            for source in registration_files(spec):
                _inside(root, path.parent, source)
    for pattern in ('queries/*/query.yaml', 'fragments/*/fragment.yaml'):
        for path in sorted(root.glob(pattern)):
            for step in _steps(documents[path.relative_to(root).as_posix()]['steps']):
                if 'script' in step:
                    _inside(root, path.parent, step['script'])

    library = load(root)
    for name in library.queries:
        # Resolves operator/include dependencies and hashes scripts without executing any jobs.
        library.query_version(name)
    if manifest.get('build'):
        # The set's build-time checker (`<build> --check`) checks the library, planning against this staged revision in
        # disposable workspaces. Its workers may read the candidate, while publication waits for this check.
        env = dict(os.environ, **{_RENDER_CANDIDATE: dumps([str(root), revision])})
        subprocess.run([sys.executable, '-B', root / manifest['build'], '--check'], check=True, env=env)
    if manifest.get('composition'):
        # The engine's checks of what composes and compiles (library/check.py), in the same disposable way
        env = dict(os.environ, **{_RENDER_CANDIDATE: dumps([str(root), revision])})
        subprocess.run([sys.executable, '-B', '-m', 'hicagent.library.check', str(root)], check=True, env=env)


def _revision_path(store, revision):
    # This tree lives with the workspace payloads so runners on other hosts can
    # read precisely the executable bytes the engine validated.
    return store.root.resolve() / '.registered-assets' / revision.removeprefix('sha256:')


@contextmanager
def _stage(destination, files):
    destination.parent.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(prefix='.stage-', dir=destination.parent) as tmp:
        draft = Path(tmp) / 'revision'
        for name, (mode, content) in files.items():
            path = draft / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(content)
            path.chmod(0o444 | mode)
        yield draft


def _validate_staged(root, revision):
    # Validation imports modules in a separate process so their temporary paths
    # cannot get into the engine's module cache.
    from hicagent.container import THREAD_LIMITS

    # It plans and executes no job, so whether the worker image is installed here is not its question.
    env = dict(os.environ, HICAGENT_RUNNER='host', **{name: '1' for name in THREAD_LIMITS})
    env.pop(_RENDER_CANDIDATE, None)
    result = subprocess.run(
        [sys.executable, '-B', '-c',
         'from pathlib import Path; import sys; '
         'from hicagent.workspace.registry import _validate; _validate(Path(sys.argv[1]), sys.argv[2])',
         root, revision],
        capture_output=True, text=True, env=env,
    )
    if result.returncode:
        details = '\n'.join(part.strip() for part in (result.stdout, result.stderr) if part.strip())
        raise ValueError(f'Asset validation failed:\n{details}')


def _publish(destination, root, draft):
    # Called under the database writer lock. A complete revision is never replaced.
    if (destination / root).is_dir():
        return
    if destination.exists():
        destination.rename(draft.parent / 'incomplete')
    draft.rename(destination)


def _active(store, source):
    with store._connect() as db:
        return db.execute('''SELECT revision, root FROM active_assets
                             JOIN asset_revisions ON id = revision WHERE source = ?''',
                          (str(source),)).fetchone()


def _pinned(store, revision, root):
    """The pinned tree of a registered revision, rewritten from the database when its directory is gone."""
    destination = _revision_path(store, revision)
    if not (destination / root).is_dir():
        with store._connect() as db:
            files = {name: (mode, content) for name, mode, content in db.execute(
                'SELECT path, mode, contents FROM asset_files WHERE revision = ?', (revision,))}
        with _stage(destination, files) as draft, store._connect(write=True):
            _publish(destination, root, draft)
    return destination / root


def _known(store, revision):
    with store._connect() as db:
        return db.execute('SELECT 1 FROM asset_revisions WHERE id = ?', (revision,)).fetchone() is not None


def _tree_path(store, sets, record):
    """Where the library of these revisions is kept: named by the library version and the revisions, so two revisions
    of one version never share a tree."""
    key = sha256_json([record['version'], [s.revision for s in sets]]).removeprefix('sha256:')
    return store.root.resolve() / '.registered-assets' / 'library' / key


def _view(sets, tree):
    """The root a library loads from: one set's own root, or the tree assembled at `tree`."""
    return sets[0].root if len(sets) == 1 else tree / 'assets'


@contextmanager
def _validated_stage(store, sets, record):
    """Assemble (when several sets) and validate the library of these sets in a temporary directory; yields it. Its
    files are hard links, so the tree stays whole when the staged revisions it was assembled from are published."""
    from hicagent.library.sets import assemble
    registered = store.root.resolve() / '.registered-assets'
    registered.mkdir(exist_ok=True)
    with TemporaryDirectory(prefix='.stage-', dir=registered) as tmp:
        stage = Path(tmp) / 'tree'
        stage.mkdir()
        if len(sets) > 1:
            assemble(sets, stage / 'assets')
        _validate_staged(_view(sets, stage), record['version'] if len(sets) > 1 else sets[0].revision)
        yield stage


def _mark(store, sets, stage, tree):
    """Keep a validated stage as the combination's tree (once: a tree already marked stays)."""
    (stage / 'validated').write_text(json.dumps([s.revision for s in sets]) + '\n')
    tree.parent.mkdir(parents=True, exist_ok=True)
    with store._connect(write=True):
        if not (tree / 'validated').is_file():
            if tree.exists():
                shutil.rmtree(tree)
            stage.rename(tree)


def _tree(store, sets):
    """(root, record) of the library of these registered sets. A combination of revisions is validated once before
    it is first used; a combination registered together was validated when it was registered."""
    from hicagent.library.load import _sha256
    from hicagent.library.sets import library_record
    record = library_record(sets, _sha256)
    tree = _tree_path(store, sets, record)
    if not (tree / 'validated').is_file():
        with _validated_stage(store, sets, record) as stage:
            _mark(store, sets, stage, tree)
    return _view(sets, tree), record


def _register(store, sets, *, bootstrap):
    """Validate the library of these sets and activate one revision per set. bootstrap: a set resolved to its active
    revision (s.revision set) keeps it, and the others are validated against it."""
    for s in sets:
        if store.root.resolve().is_relative_to(s.path):
            raise ValueError(f'Workspace must be outside the asset source: {s.path}')
    if os.environ.get(_RENDER_CANDIDATE):
        raise ValueError('Cannot register an asset revision while checking one')
    fresh = {}
    with ExitStack() as stack:
        for s in sets:
            if bootstrap and s.revision:
                continue
            s.revision, root, files = _snapshot(s.path)
            destination = _revision_path(store, s.revision)
            if (destination / root).is_dir() and _known(store, s.revision):
                s.root = destination / root
            else:
                draft = stack.enter_context(_stage(destination, files))
                s.root = draft / root
                fresh[s.name] = (destination, root, draft, files)
        from hicagent.library.load import _sha256
        from hicagent.library.sets import SetError, check_scope, library_record
        if len(sets) == 1 and (problems := check_scope(sets)):
            raise SetError('names out of scope in the enabled asset sets:\n' + '\n'.join(problems))
        record = library_record(sets, _sha256)
        tree = _tree_path(store, sets, record)
        # the same revisions (their content) were validated together in this workspace already: not again
        stage = None if (tree / 'validated').is_file() else stack.enter_context(_validated_stage(store, sets, record))
        for s in sets:
            if s.name in fresh and _snapshot(s.root)[0] != s.revision:
                raise ValueError(f'Asset candidate changed during validation: {s.path}')
        with store._connect(write=True) as db:
            for s in sets:
                if s.name in fresh:
                    destination, root, draft, files = fresh[s.name]
                    inserted = db.execute('INSERT OR IGNORE INTO asset_revisions VALUES (?, ?)', (s.revision, root))
                    if inserted.rowcount:
                        db.executemany('INSERT INTO asset_files VALUES (?, ?, ?, ?)',
                                       ((s.revision, name, mode, content) for name, (mode, content) in files.items()))
                    _publish(destination, root, draft)
                    s.root = destination / root
                if bootstrap:
                    db.execute('INSERT OR IGNORE INTO active_assets VALUES (?, ?)', (str(s.path), s.revision))
                else:
                    db.execute('''INSERT INTO active_assets VALUES (?, ?)
                                  ON CONFLICT(source) DO UPDATE SET revision = excluded.revision''', (str(s.path), s.revision))
        if stage:
            _mark(store, sets, stage, tree)
    return sets


def resolve_sets(repository, requested, pin=None, unpinned='raise'):
    from hicagent.library.sets import resolve
    return resolve(repository, requested, pin=pin, unpinned=unpinned)


def register_assets(store, repository, requested=()):
    """Validate and activate the library of the requested sets and the sets they require (one revision per set).
    Returns the library version, each set's name, release, version, revision and source, and the root it loads from."""
    sets = _register(store, resolve_sets(repository, requested), bootstrap=False)
    root, record = _tree(store, sets)
    return {'library': record['version'], 'root': str(root),
            'sets': [dict(e, source=str(s.path)) for e, s in zip(record['sets'], sets)]}


def _active_roots(store, repository):
    """The repository's sets active in this workspace that require nothing, by their registered manifests: the
    library when no set is configured, once registered (a set added to the source later does not join it)."""
    base = Path(repository).expanduser().resolve() / 'sets'
    with store._connect() as db:
        rows = db.execute('SELECT source, revision, root FROM active_assets JOIN asset_revisions ON id = revision').fetchall()
    names = []
    for source, revision, root in rows:
        if Path(source).parent == base:
            manifest = yaml.safe_load((_pinned(store, revision, root) / 'assetset.yaml').read_text()) or {}
            if not manifest.get('requires'):
                names.append(Path(source).name)
    return sorted(names)


def registered_library(store, repository, requested=(), bootstrap=True):
    """(root, record) of the active library: each enabled set's active revision, read as it was registered (its pinned
    manifest decides what it requires, its release and overrides; the source is not read, so an unregistered edit or
    a moved source changes nothing), registering the library on its first use when bootstrap. With no set requested,
    the library is the workspace's active root sets (else the repository's roots, registered on first use). Raises
    FileNotFoundError when a set has no active revision and bootstrap is off."""
    from hicagent.library.sets import Unpinned

    def pin(s):
        active = _active(store, s.path)
        if active is None:
            return False
        s.revision, root = active
        s.root = _pinned(store, s.revision, root)
        s.manifest = yaml.safe_load((s.root / 'assetset.yaml').read_text()) or {}
        return True

    requested = list(requested) or _active_roots(store, repository)
    try:
        return _tree(store, resolve_sets(repository, requested, pin))
    except Unpinned as missing:
        if not bootstrap:
            raise FileNotFoundError(f'No active asset revision for {missing.path}') from None
    # first use: the registered sets keep their revision, the others are read from their source; the list validated
    # is the list marked validated
    sets = _register(store, resolve_sets(repository, requested, pin, unpinned='source'), bootstrap=True)
    return _tree(store, sets)
