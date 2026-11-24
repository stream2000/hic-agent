"""Validate and publish workspace-local operator bundles and image records."""
import ast
from contextlib import contextmanager
import copy
from datetime import date
import fcntl
import json
from pathlib import Path
import re
import subprocess
import tempfile

import yaml

from hicagent import container
from hicagent.schema import sha256_bytes, sha256_file, sha256_json
from hicagent.workspace.store import write_json


def _fail(where, message):
    raise ValueError(f'{where}: {message}')


def _relative(name):
    if not isinstance(name, str) or not name or Path(name).is_absolute() or '..' in Path(name).parts:
        _fail('sources', f'expected a relative file inside the manifest directory, got {name!r}')
    if Path(name).as_posix() != name or name in ('.', 'operator.json'):
        _fail('sources', f'noncanonical or reserved filename {name!r}')
    return name


def _parameter_type(kind):
    if isinstance(kind, list):
        return bool(kind) and all(_parameter_type(k) for k in kind)
    if not isinstance(kind, str):
        return False
    if kind.startswith('list[') and kind.endswith(']'):
        return _parameter_type(kind[5:-1])
    return kind in {'int', 'float', 'bool', 'list', 'string', 'condition', 'sample', 'mapping', 'region', 'locus', 'null'}


def _validate(library, name, spec):
    if not isinstance(name, str) or not re.fullmatch(r'[A-Za-z_][A-Za-z0-9_-]*', name):
        _fail('operator', f'invalid name {name!r}')
    if not isinstance(spec, dict):
        _fail(name, 'expected an operator mapping')
    known = {'impl', 'sources', 'inputs', 'outputs', 'params', 'reads_facts', 'checks', 'combine_checks',
             'container', 'environment', 'interpreter', 'execution', 'references', 'reuse_inputs', 'settings',
             'does', 'reference', 'implementation', 'actions', 'matrix_formats', 'named_in_text',
             'preconditions', 'report', 'candidate', 'memory', 'min_n'}
    if set(spec) - known:
        _fail(name, f'unknown operator fields: {sorted(set(spec) - known)}')
    minimum = spec.get('min_n')
    if minimum is not None and (not isinstance(minimum, dict) or not minimum or not all(
            isinstance(unit, str) and unit.isidentifier() and (isinstance(n, str) and n or isinstance(n, int)
                                                               and not isinstance(n, bool) and n >= 1)
            for unit, n in minimum.items())):
        _fail(name + '.min_n', 'expected {unit: minimum}: a unit name (samples, bins, points, ...) and a whole number of '
                               'at least 1, or an expression of the operator\'s parameters (max_dist // bin_size + 1)')
    if not isinstance(spec.get('impl'), str):
        _fail(name + '.impl', 'expected an implementation filename')
    filename, sep, symbol = spec['impl'].partition(':')
    _relative(filename)
    if Path(filename).parent != Path('.'):
        _fail(name + '.impl', 'entrypoint must be at the manifest directory root; put helpers in sources')
    if 'interpreter' in spec:
        from .load import ADD_IMAGE_GUIDANCE
        from hicagent.script_entry import entry_of
        if not isinstance(spec.get('environment'), str) or not spec['environment']:
            _fail(name + '.interpreter', f'A workspace script entry needs an explicit environment field. {ADD_IMAGE_GUIDANCE}')
        entry_of(name, spec, sep, filename)
    elif not filename.endswith('.py') or (sep and not symbol.isidentifier()):
        _fail(name + '.impl', 'expected file.py[:function]')
    for direction in ('inputs', 'outputs'):
        ports = spec.get(direction)
        if not isinstance(ports, dict) or (direction == 'outputs' and not ports):
            _fail(name + '.' + direction, 'expected named port mappings (at least one output)')
        for port, declaration in ports.items():
            where = f'{name}.{direction}.{port}'
            if not isinstance(port, str) or not port.isidentifier() or not isinstance(declaration, dict):
                _fail(where, 'expected an identifier and a typed port mapping')
            kind = declaration.get('type')
            kinds = kind if isinstance(kind, list) else [kind]
            if not kinds or any(not isinstance(k, str) or k not in library.types for k in kinds):
                _fail(where, f'unknown type {kind!r}')
            if direction == 'outputs' and not isinstance(kind, str):
                _fail(where, 'an output must declare one concrete type')
            bounds = declaration.get('count', {})
            bounds = {'min': bounds, 'max': bounds} if type(bounds) is int else bounds
            if (not isinstance(bounds, dict) or set(bounds) - {'min', 'max'}
                    or any(type(n) is not int or n < 0 for n in bounds.values())
                    or bounds.get('min', 0) > bounds.get('max', float('inf'))):
                _fail(where + '.count', 'expected nonnegative count or {min, max} bounds')
    params = spec.get('params', {})
    if not isinstance(params, dict):
        _fail(name + '.params', 'expected a mapping')
    for param, declaration in params.items():
        if not isinstance(declaration, dict) or not _parameter_type(declaration.get('type')):
            _fail(f'{name}.params.{param}', 'unknown parameter type')
        if 'default' in declaration:
            from hicagent.compiler import _typed
            if not _typed(declaration['default'], declaration['type']):
                _fail(f'{name}.params.{param}', 'default does not match parameter type')
    for field in ('checks', 'combine_checks'):
        checks = spec.get(field, [])
        if not isinstance(checks, list) or any(
                not ((isinstance(c, str) and field == 'combine_checks' and c in library.checks)
                     or (isinstance(c, dict) and isinstance(c.get('check'), str) and c['check'] in library.checks))
                for c in checks):
            _fail(name + '.' + field, 'expected registered check bindings')
    reads = spec.get('reads_facts', {})
    if not isinstance(reads, dict) or set(reads) - set(spec['inputs']) or any(
            not isinstance(v, list) or any(not isinstance(f, str) for f in v) for v in reads.values()):
        _fail(name + '.reads_facts', 'expected input slots mapped to fact-name lists')
    from .load import check_execution
    check_execution(name, spec)
    if 'container' in spec:
        container = spec['container']
        if (not isinstance(container, dict) or not isinstance(container.get('image'), str)
                or not isinstance(container.get('commands'), dict)):
            _fail(name + '.container', 'expected registered image and command mapping')
    sources = spec.get('sources', [])
    if not isinstance(sources, list):
        _fail(name + '.sources', 'expected a list of relative filenames')
    names = [filename, *[_relative(p) for p in sources]]
    if len(names) != len(set(names)):
        _fail(name + '.sources', 'duplicate source or implementation file')
    return names


def _code_contract(spec, files):
    """Check syntax and local import closure without importing user code."""
    filename, _, symbol = spec['impl'].partition(':')
    symbol = symbol or 'run'
    for name, content in files.items():
        if not name.endswith('.py'):
            continue
        tree = ast.parse(content, filename=name)
        if name == filename:
            functions = [n for n in tree.body if isinstance(n, ast.FunctionDef) and n.name == symbol]
            if len(functions) != 1:
                _fail('impl', f'{name} must define one synchronous {symbol}(ctx, inputs, params) function')
            args = functions[0].args
            positional = args.posonlyargs + args.args
            if (len(positional) != 3 or args.vararg or args.kwarg
                    or any(d is None for d in args.kw_defaults)):
                _fail('impl', f'{symbol} must accept exactly three positional arguments')
        for node in ast.walk(tree):
            if isinstance(node, ast.ImportFrom) and node.level:
                parent = Path(name).parent
                for _ in range(node.level - 1):
                    if parent == Path('.'):
                        _fail(name, 'relative import escapes the operator bundle')
                    parent = parent.parent
                modules = [node.module] if node.module else [n.name for n in node.names]
                for module in modules:
                    rel = parent / module.replace('.', '/')
                    choices = [rel.with_suffix('.py').as_posix(), (rel / '__init__.py').as_posix()]
                    if not any(p in files for p in choices):
                        _fail(name, f'local import {module!r} missing from sources')
            elif isinstance(node, (ast.Import, ast.ImportFrom)):
                modules = [node.module] if isinstance(node, ast.ImportFrom) else [n.name for n in node.names]
                for module in modules:
                    if module and module.split('.')[0] + '.py' in files:
                        _fail(name, 'bundle helpers must use package-relative imports')
                    if module and module.split('.')[0] == 'assets':
                        # bound only while a flow runs, and their bytes are not in this operator's version
                        _fail(name, f'imports {module}: a registered operator cannot import the asset set\'s helpers '
                                    '(they are pinned into script steps of a flow, not into an operator); import '
                                    'StepOutput from hicagent.asset_api and copy the helper code you need into '
                                    'a file of the bundle listed under sources')


def _trial_load(library, name, spec, files):
    """Load the bundle as the library will on every later call, so an import the engine's environment lacks is
    refused here, with its error, instead of after publication (gap-fill 11-21)."""
    import sys
    from .load import _operator, _package
    library.local.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix='.trial-', dir=library.local) as tmp:
        root = Path(tmp)
        for filename, data in files.items():
            (root / filename).parent.mkdir(parents=True, exist_ok=True)
            (root / filename).write_bytes(data)
        package = _package(root)
        try:
            _operator(library, name, spec, root, package)
        except Exception as exc:
            _fail(name + '.impl', f'the engine loads this code in its own environment each time the library loads, '
                                  f'and it failed: {type(exc).__name__}: {exc}. Import at the top of the file only '
                                  'the standard library, hicagent.asset_api and the libraries the engine has '
                                  '(numpy, pandas, scipy, cooler, cooltools, ...); import any other library '
                                  'inside run()')
        finally:
            for key in [k for k in sys.modules if k == package or k.startswith(package + '.')]:
                del sys.modules[key]


def _descriptor(name, spec, files):
    return {'format': 1, 'name': name, 'spec': spec,
            'files': {p: sha256_bytes(content) for p, content in sorted(files.items())}}


@contextmanager
def _locked(local):
    local.mkdir(parents=True, exist_ok=True)
    with (local / 'operator-registry.lock').open('a') as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        try:
            yield
        finally:
            fcntl.flock(lock, fcntl.LOCK_UN)


def install_bundle(target, files):
    """Make the whole revision visible at once. The caller holds the registry lock."""
    if target.exists():
        return
    target.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix='.register-', dir=target.parent) as tmp:
        stage = Path(tmp) / 'bundle'
        stage.mkdir()
        for name, data in files.items():
            path = stage / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(data)
        stage.rename(target)


def _prepare_operator(library, entries, manifest, replace):
    from .load import bind_environment, image_identity, prepare_method_sentences
    name, spec = next(iter(entries.items()))
    names = _validate(library, name, spec)
    if name in library.operators and name not in library.registered_operators:
        _fail(name, 'cannot replace a shipped operator')
    bind_environment(library, name, spec)
    if 'container' in spec:
        image = spec['container']['image']
        if image not in library.image_records:
            _fail(name + '.container', library.broken_images.get(image) or f'unknown image {image!r}')
        image_identity(library.image_records[image])
    spec['candidate'] = True
    recorded_spec = copy.deepcopy(spec)
    prepare_method_sentences(name, recorded_spec.get('params', {}))
    files = {}
    for filename in names:
        source = manifest.parent / filename
        if not source.resolve().is_relative_to(manifest.parent) or source.is_symlink():
            _fail(filename, 'sources must stay within the manifest directory')
        files[filename] = source.read_bytes()
    if 'interpreter' not in spec:
        _code_contract(spec, files)
        _trial_load(library, name, spec, files)
    descriptor = _descriptor(name, recorded_spec, files)
    params = recorded_spec.get('params', {})
    if any('does_by_value' in param for param in params.values()):
        descriptor['param_order'] = list(params)
    digest = sha256_json(descriptor).split(':')[1]
    local = library.local
    target = local / 'operator-revisions' / digest
    pointer = local / 'operators' / (name + '.json')
    if pointer.exists():
        current = json.loads(pointer.read_text())['revision']
        if current != digest and not replace:
            _fail(name, 'already registered; pass replace=True to publish a new revision')
    install_bundle(target, {**files, 'operator.json': json.dumps(descriptor, sort_keys=True).encode()})
    return pointer, digest


def _image_inputs(library, entries, replace):
    """Check every declaration before starting a pull."""
    for name, spec in entries.items():
        if not isinstance(name, str) or not re.fullmatch(r'[A-Za-z0-9_][A-Za-z0-9_.-]*', name):
            _fail('images', f'invalid name {name!r}')
        existing = library.image_records.get(name)
        if existing is not None and not existing.get('workspace'):
            _fail(name, 'cannot replace a shipped image')
        if (library.local / 'images' / f'{name}.yaml').exists() and not replace:
            _fail(name, 'image already registered; pass replace=True to replace it')
        if not isinstance(spec, dict) or not isinstance(spec.get('source'), str) or not spec['source'].strip():
            _fail(name, 'an image requires source text')
        if 'checked' in spec and not isinstance(spec['checked'], str):
            _fail(name, 'checked must be text')
        path = spec.get('path')
        if not isinstance(path, str):
            _fail(name, 'expected a pinned image URI or an absolute .sif path')
        if path.startswith(('docker://', 'oras://')):
            if not re.fullmatch(r'(?:docker|oras)://[^@\s]+@sha256:[0-9a-f]{64}', path):
                _fail(name, f'pin the image by digest: {path.split("@", 1)[0]}@sha256:<64 hex>')
        elif not (Path(path).is_absolute() and Path(path).suffix == '.sif' and Path(path).is_file()):
            _fail(name, f'expected a pinned image URI or an existing absolute .sif path, got {path!r}')


def _stage_images(directory, stage, entries):
    records = {}
    for name, spec in entries.items():
        path = spec['path']
        image_path = Path(path)
        local = path
        if path.startswith(('docker://', 'oras://')):
            image_path = stage / f'{name}.sif'
            local = str(directory / image_path.name)
            try:
                pull = subprocess.run([container.APPTAINER, 'pull', str(image_path), path],
                                      stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, errors='replace')
            except OSError as exc:
                _fail(name, f'apptainer pull could not start: {exc}')
            if pull.returncode or not image_path.is_file():
                tail = '\n'.join(pull.stdout.splitlines()[-20:])
                _fail(name, f'apptainer pull failed for {path} (exit {pull.returncode}):\n{tail}')
        record = {'path': path, 'local': local, 'sha256': sha256_file(image_path).removeprefix('sha256:'),
                  'size': image_path.stat().st_size, 'source': spec['source'], 'checked': spec.get('checked', ''),
                  'workspace': True, 'registered': date.today().isoformat()}
        records[name] = record
        (stage / f'{name}.yaml').write_text(yaml.safe_dump(record))
    return records


def register_operator(library, manifest, *, replace=False):
    """Publish images and/or one candidate operator, with sources relative to the manifest."""
    if library.local is None:
        _fail('registration', 'a writable workspace library is required')
    manifest = Path(manifest).resolve()
    doc = yaml.safe_load(manifest.read_text())
    if not isinstance(doc, dict):
        _fail('registration', 'expected a mapping with operators or images')
    entries, images = doc.get('operators', {}), doc.get('images', {})
    if not isinstance(entries, dict) or len(entries) > 1:
        _fail('registration', 'expected at most one operator under operators')
    if not isinstance(images, dict) or not (entries or images):
        _fail('registration', 'expected one operator or an images mapping with at least one image')
    result = {}
    with _locked(library.local):
        _image_inputs(library, images, replace)
        with tempfile.TemporaryDirectory(prefix='.register-', dir=library.local) as tmp:
            stage = Path(tmp)
            directory = library.local / 'images'
            records = _stage_images(directory, stage, images)
            if entries:
                view = copy.copy(library)
                view.image_records = {**library.image_records, **records}
                view.images = {**library.images, **{n: dict(r, path=r['local']) for n, r in records.items()}}
                pointer, digest = _prepare_operator(view, entries, manifest, replace)
            if records:
                directory.mkdir(exist_ok=True)
                for name in records:
                    sif = stage / f'{name}.sif'
                    if sif.is_file():
                        sif.replace(directory / sif.name)
                    (stage / f'{name}.yaml').replace(directory / f'{name}.yaml')
                result['images'] = records
            if entries:
                write_json(pointer, {'revision': digest})
                result.update(name=pointer.stem, revision='sha256:' + digest, status='candidate')
    return result


def registered_operators(library):
    """Yield verified active bundles. A loaded library retains its revision paths."""
    for pointer in sorted((library.local / 'operators').glob('*.json')):
        digest = json.loads(pointer.read_text())['revision']
        if not isinstance(digest, str) or not re.fullmatch('[0-9a-f]{64}', digest):
            _fail(str(pointer), 'invalid operator revision')
        root = library.local / 'operator-revisions' / digest
        doc = json.loads((root / 'operator.json').read_text())
        name, spec = doc['name'], doc['spec']
        if name != pointer.stem or name in library.operators:
            _fail(name, 'duplicate or mismatched operator registration')
        if sha256_json(doc) != 'sha256:' + digest:
            _fail(name, 'operator registration content changed')
        if order := doc.get('param_order'):
            # The descriptor hashes declaration order separately from the sorted JSON keys.
            spec['params'] = {key: spec['params'][key] for key in order}
            for param in spec['params'].values():
                if 'does_by_value' in param:
                    param['does_by_value'] = dict(param['does_by_value'])
        names = _validate(library, name, spec)
        if set(names) != set(doc['files']) or spec.get('candidate') is not True:
            _fail(name, 'invalid registered source closure or candidate status')
        for filename in names:
            if sha256_bytes((root / filename).read_bytes()) != doc['files'][filename]:
                _fail(name, f'registered source content changed: {filename}')
        yield name, spec, root, 'sha256:' + digest
