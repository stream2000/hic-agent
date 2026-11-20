"""Load asset manifests and immutable workspace operator registrations."""
import copy
import hashlib
import importlib.util
import json
import logging
import os
from pathlib import Path
import sys
import threading
import types
from dataclasses import dataclass
from types import SimpleNamespace
from typing import Any, Callable
import yaml

from hicagent_config import Config

from hicagent.container import ContainerRun
from hicagent.schema import sha256_file, sha256_json

from .sets import LIBRARY_FILE, AssetSet, entities, library_record, parse_yaml, set_files, tree_version  # noqa: F401 (re-exported)


# Every find and run loads the library. A file's parse, hash and module are kept per
# process and redone only when its (path, size, mtime_ns) changes.
_MEMO = {}


def _memo(kind, path, make):
    stat = Path(path).stat()
    key = (kind, str(path), stat.st_size, stat.st_mtime_ns)
    if key not in _MEMO:
        _MEMO[key] = make(Path(path))
    return _MEMO[key]


def _yaml(path):
    # Callers edit manifests in place; each gets its own copy.
    return copy.deepcopy(_memo('yaml', path, lambda p: parse_yaml(p.read_text())))


def _param_reference(value):
    return isinstance(value, str) and value.startswith('$')


def _valid_count(count, parameterized):
    def valid_bound(value):
        return (type(value) is int and value >= 0) or (parameterized and _param_reference(value))

    if valid_bound(count):
        return True
    if not isinstance(count, dict) or count.keys() - {'min', 'max'}:
        return False
    lower, upper = count.get('min', 0), count.get('max')
    return (all(valid_bound(value) for value in count.values())
            and (upper is None or _param_reference(lower) or _param_reference(upper) or lower <= upper))


def _validate_requirements(path, requirements):
    if not isinstance(requirements, list):
        raise ValueError(f'{path}: requires must be a list of mappings')
    for index, requirement in enumerate(requirements):
        if isinstance(requirement, dict) and requirement and _valid_requirement(requirement):
            continue
        raise ValueError(f'{path}: invalid requires[{index}] {requirement!r}. '
                         'Use conditions, replicates, resolutions, or declared with of.')


def _valid_requirement(requirement):
    if requirement.keys() - {'conditions', 'replicates', 'resolutions', 'declared', 'of'}:
        return False
    # The compiler substitutes parameters only for the replicate and resolution checks.
    for field in ('conditions', 'replicates'):
        if field in requirement and not _valid_count(requirement[field], parameterized=field == 'replicates'):
            return False
    if 'resolutions' in requirement:
        resolutions = requirement['resolutions']
        if not (_param_reference(resolutions) or (isinstance(resolutions, list) and all(
                _param_reference(value) or (type(value) is int and value > 0) for value in resolutions))):
            return False
    if 'declared' in requirement or 'of' in requirement:
        facts, slot = requirement.get('declared'), requirement.get('of')
        return (isinstance(slot, str) and bool(slot) and isinstance(facts, list)
                and all(isinstance(fact, str) and fact for fact in facts))
    return True


def check_question_text(where, query):
    """`question` is one string and `questions` a list of strings. An unquoted YAML line holding ': ' reads as a
    mapping; the lists and the find page join these texts, so such an entry is refused here."""
    if 'question' in query and not isinstance(query['question'], str):
        raise ValueError(f'{where}: question must be one string (quote a line that holds ": ")')
    texts = query.get('questions', [])
    bad = [i for i, text in enumerate(texts if isinstance(texts, list) else [texts]) if not isinstance(text, str)]
    if not isinstance(texts, list) or bad:
        raise ValueError(f'{where}: questions must be a list of strings; entry {bad[0] if bad else 0} is not '
                         '(quote a line that holds ": ")')


def _query(path):
    """A template file as the engine reads it: entries its generated part adds (`auto_measures`, e.g. the label
    check a cross-condition comparison carries, assets/tools/render.py) join its `measures`."""
    query = _yaml(path)
    if not isinstance(query, dict):
        raise ValueError(f'{path}: query.yaml must contain a mapping')
    check_question_text(path, query)
    if 'requires' in query:
        _validate_requirements(path, query['requires'])
    # `measure_switches`: an entry's switch under the name its parameter has in this template (render.py)
    if query.get('measure_switches'):
        named = query.pop('measure_switches')
        query['measures'] = [dict(e, when=named[e['measure']]) if isinstance(e, dict) and e.get('measure') in named else e
                             for e in query.get('measures') or []]
    if query.get('auto_measures'):
        listed = {e['measure'] for e in query.get('measures') or [] if isinstance(e, dict)}
        query['measures'] = list(query.get('measures') or []) + [e for e in query.pop('auto_measures')
                                                                 if e['measure'] not in listed]
    return query


def _sha256(path):
    return _memo('sha256', path, sha256_file)


@dataclass
class Operator:
    """A registered verb: its registration, its implementation, its version (what reuse keys take) and, for a verb
    registered with `container`, how to run its commands in the image (hicagent.container.ContainerRun)."""
    spec: dict
    run: Callable
    version: str
    name: str = ''
    container: Any = None
    script: Any = None    # a script entry, {path, interpreter} (hicagent.script_entry); run is then None
    # An operator registered with `methods:` is this object for its default method, plus one Operator per declared
    # method (this one among them), each with its own spec, implementation and version.
    methods: Any = None   # {method name: Operator}; None for an operator without methods
    default_method: Any = None

    def for_params(self, params):
        """The Operator that runs a step with these parameters: the one of its `method`, the default method when the
        step names none; itself when the operator has no methods. An unknown name is the compiler's refusal to make,
        not this lookup's, so it returns the default."""
        if not self.methods:
            return self
        return self.methods.get((params or {}).get('method'), self.methods[self.default_method])


def operator_of(library, step):
    """The Operator that runs a step: its operator's, for the step's `method` when the operator has methods."""
    return library.operators[step['operator']].for_params(step.get('params'))


def module_at(path, package=None):
    """Load current code within its source root, preserving relative imports and __file__."""
    path = Path(path).resolve()
    digest = _sha256(path).split(':')[1]
    # Identical tool code may read different sibling manifests in two registered
    # revisions. Sharing its module by bytes alone retains the first __file__.
    location = hashlib.sha256(str(path).encode()).hexdigest()
    name = f'{package}._h{digest}' if package else f'_hicasset_{location}_{digest}'
    if name in sys.modules:
        return sys.modules[name]
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    # Asset identity is its content hash. Timestamp/size-based .pyc validation
    # can execute the previous same-size revision edited within one second.
    exec(compile(path.read_bytes(), str(path), 'exec'), module.__dict__)
    return module


def _package(root):
    """Each loaded copy of an asset set is its own package, so two sets (or two
    versions of one) coexist in a process; the set's code imports siblings relatively."""
    name = '_hicset_' + hashlib.sha256(str(root).encode()).hexdigest()[:16]
    for suffix, path in (('', root), ('.operators', root / 'operators')):
        if name + suffix not in sys.modules:
            module = types.ModuleType(name + suffix)
            module.__path__, module.__package__ = [str(path)], name + suffix
            sys.modules[name + suffix] = module
    return name


_BOUND = {'runs': 0, 'saved': None}
_BIND_LOCK = threading.Lock()


def bind_scripts(library):
    """Script steps import the set being run as ``assets`` (``from assets.operators._common import ...``). Returns the
    release to call when the run ends: the last run of the process to end puts back the ``assets`` modules there were
    before the first one bound (runs in one process run one set). Unreleased, the binding outlived the run and a later
    ``import assets.operators`` in the same process got the layered set (tests went red by the order they ran in)."""
    with _BIND_LOCK:
        if _BOUND['runs'] == 0:
            _BOUND['saved'] = {k: m for k, m in sys.modules.items() if k == 'assets' or k.startswith('assets.')}
        _BOUND['runs'] += 1
        for key in [k for k in sys.modules if k == 'assets' or k.startswith('assets.')]:
            del sys.modules[key]
        for key in [k for k in sys.modules if k == library.package or k.startswith(library.package + '.')]:
            sys.modules['assets' + key[len(library.package):]] = sys.modules[key]

    def release():
        with _BIND_LOCK:
            _BOUND['runs'] -= 1
            if _BOUND['runs'] == 0:
                for key in [k for k in sys.modules if k == 'assets' or k.startswith('assets.')]:
                    del sys.modules[key]
                sys.modules.update(_BOUND['saved'])
    return release



def _content(record):
    """A registered reference with each file entry reduced to its sha256 and size."""
    if not isinstance(record, dict):
        return record
    if 'path' in record:
        return {'sha256': record['sha256'], 'size': record['size']}
    return {k: _content(v) for k, v in record.items()}

# What a version leaves out: the text an operator or a check is described by. A version decides reuse (an operator's
# is in every reuse key of its jobs) and whether a template's record still holds (review, ran, reference time), so it
# reflects only what the code does with what: rewording a description, or translating it, keeps every cached result.
DESCRIBES_OPERATOR = ('does', 'reference', 'implementation', 'named_in_text', 'preconditions')  # what
# it does, the lab script it follows, library notes, the words that name it in a template's text (delivers.method_claims
# checks texts with them; no job reads them), and its preconditions (what the plan says or leaves out when a selection
# does not meet them; a step that runs computes the same)
DESCRIBES_PARAM = ('basis', 'tunable', 'unit')         # why a default, which defaults saving exposes, bp shown beside bins
DESCRIBES_SETTING = ('value', 'default', 'basis')      # a setting the code fixes, as prose (the code is in the version)
DESCRIBES_OUTPUT = ('headline', 'tables')             # which columns and rows the delivery shows first; the files it names
DESCRIBES_CHECK = ('title', 'requires', 'hint', 'unit', 'if_accepted')  # what a check is called, the fix it suggests
# and what accepting a mismatch means for the conclusions (shown on top of the answer, checks.accepted_note)


def operator_behaviour(spec):
    """An operator's registered spec without what only describes it: the part of the spec its version covers."""
    hashed = {k: v for k, v in spec.items() if k not in DESCRIBES_OPERATOR}
    for field, drop in (('params', DESCRIBES_PARAM), ('settings', DESCRIBES_SETTING), ('outputs', DESCRIBES_OUTPUT)):
        if spec.get(field):
            hashed[field] = {k: ({a: b for a, b in v.items() if a not in drop} if isinstance(v, dict) else v)
                             for k, v in spec[field].items()}
    # A container's `memory` (what a job needs, the Java heap it is given) changes whether a run fits,
    # not its output (Arrowhead with a 12 GB heap gave the 64 GB run's output byte for byte).
    if spec.get('container'):
        hashed['container'] = {k: v for k, v in spec['container'].items() if k != 'memory'}
    return hashed


def check_behaviour(manifest):
    """A check's manifest without its title, requirement text, hint and unit text: the part its version covers."""
    return {k: v for k, v in manifest.items() if k not in DESCRIBES_CHECK}


def image_identity(record):
    """Image content identity, independent of a machine's configured transport path."""
    identity = {k: record[k] for k in ('sha256', 'size') if k in record}
    uri = record.get('path', '')
    if '://' in uri and '@sha256:' in uri:
        identity['oci'] = uri.rsplit('@', 1)[-1]
    if not identity.get('sha256') and not identity.get('oci'):
        raise ValueError('execution images must have a registered content digest')
    return identity


INSTALLED = ('sha256', 'size', 'python', 'environment_sha256', 'base')


def installed_image(config, name, path):
    """What is installed at a local SIF path, as the fields of an image record: config `execution_images[name]`, else
    the sidecar scripts/runtime/build-assets-image.sh wrote beside the image (`<path>.json`). None when neither exists."""
    record = config.get('execution_images', {}).get(name)
    sidecar = Path(path + '.json')
    if record is None and sidecar.is_file():
        record = json.loads(sidecar.read_text())
    return None if record is None else {k: record[k] for k in INSTALLED if k in record}


def image_digest(record):
    """The registered content digest of an image, as one string (sha256 of a SIF, else the OCI digest)."""
    identity = image_identity(record)
    return identity.get('sha256') or identity['oci']


def execution_image_identity(record):
    """Content and interpreter that enter a Python step's version."""
    return {'environment': image_identity(record), 'python': record.get('python')}


def check_execution(name, spec):
    """`execution: {cores: all | N}`: how many cores the scheduler gives the operator's jobs (all of the request's cores
    to one job, or at most N for each job). Anything else is refused when the library loads."""
    execution = spec.get('execution', {})
    if not isinstance(execution, dict):
        raise ValueError(f"{name}.execution: expected a mapping such as {{cores: 1}} or {{cores: all}}")
    cores = execution.get('cores', 'all')
    if cores != 'all' and (type(cores) is not int or cores < 1):
        raise ValueError(f"{name}.execution.cores: expected 'all' or a positive integer, got {cores!r}")
    when = execution.get('when', {})
    if not isinstance(when, dict) or any(key not in spec.get('params', {}) for key in when):
        raise ValueError(f"{name}.execution.when: expected a mapping of operator parameters to values")


def bind_environment(library, name, spec):
    """Resolve the entry's image name in its contract and return its registered content identity."""
    manifest = getattr(library, 'manifest', {})
    for declaration, field in ((spec, 'environment'), (manifest, 'execution_environment')):
        if field in declaration and (not isinstance(declaration[field], str) or not declaration[field]):
            raise ValueError(f'{name}: {field} must name a registered image')
    environment = spec.get('environment', manifest.get('execution_environment'))
    if environment is not None:
        if not isinstance(environment, str) or environment not in library.image_records:
            raise ValueError(f'{name}: unknown execution environment {environment!r}')
        spec['environment'] = environment
        return execution_image_identity(library.image_records[environment])


def operator_version(spec, source_digests, image, behaviour=None):
    version = sha256_json([operator_behaviour(spec) if behaviour is None else behaviour, source_digests])
    return sha256_json([version, image]) if image is not None else version


# An operator registered with `methods:` has one version per method (docs/guides/assets/operators.md, "An operator
# with several methods"). What a method may set of its own; everything else in the registration is shared. Besides
# what it runs and returns, a method has its own inputs (a method that reads a .hic file instead of a matrix and an
# expected: measure_loops juicer_apa), facts it reads, helper sources and settings (they enter its version), and its
# own description and lab-script reference (they do not). A method's `inputs` replace the shared ones whole.
METHOD_FIELDS = ('impl', 'container', 'matrix_formats', 'inputs', 'outputs', 'params', 'reads_facts', 'sources', 'settings',
                 'does', 'reference', 'implementation')
MATRIX_FORMATS = ('cooler', 'juicer_dense', 'juicer_hic')    # the values of the fact matrix_format


def check_methods(name, spec):
    """Refuse a `methods:` block the engine cannot read, in the terms of the registration."""
    methods = spec['methods']
    if not isinstance(methods, dict) or not methods:
        raise ValueError(f'{name}.methods: expected a mapping from method name to its fields')
    for method, fields in methods.items():
        where = f'{name}.methods.{method}'
        if not isinstance(fields, dict):
            raise ValueError(f'{where}: expected a mapping of fields')
        if set(fields) - set(METHOD_FIELDS):
            raise ValueError(f'{where}: unknown method fields {sorted(set(fields) - set(METHOD_FIELDS))}; '
                             f'a method sets only {", ".join(METHOD_FIELDS)}, the rest is shared by all methods')
        if not isinstance(fields.get('impl'), str):
            raise ValueError(f'{where}.impl: every method names its implementation (file.py[:function])')
        if not isinstance(fields.get('outputs'), dict) or not fields['outputs']:
            raise ValueError(f'{where}.outputs: every method declares its outputs (at least one)')
        unknown = set(fields.get('matrix_formats') or []) - set(MATRIX_FORMATS)
        if unknown:
            raise ValueError(f'{where}.matrix_formats: unknown format {sorted(unknown)}; '
                             f'the engine knows {", ".join(MATRIX_FORMATS)}')
    declaration = (spec.get('params') or {}).get('method')
    if not isinstance(declaration, dict) or 'default' not in declaration:
        raise ValueError(f'{name}.params.method: an operator with methods declares the parameter method with a default')
    if declaration['default'] not in methods:
        raise ValueError(f'{name}.params.method: the default {declaration["default"]!r} is not a declared method '
                         f'(declared: {", ".join(map(str, methods))})')


def method_spec(spec, method):
    """The registration as one method sees it: the shared part with the method's own fields in the place an operator
    without methods has them."""
    chosen = copy.deepcopy(spec['methods'][method])
    effective = {k: copy.deepcopy(v) for k, v in spec.items() if k != 'methods'}
    effective.update({k: v for k, v in chosen.items() if k != 'params'})
    if 'params' in chosen:
        effective['params'] = {**effective.get('params', {}), **chosen['params']}
    return effective


def registration_files(spec):
    """The implementation and source files a registration names, of every method for an operator with methods."""
    out = []
    for one in ([method_spec(spec, m) for m in spec['methods']] if isinstance(spec.get('methods'), dict) else [spec]):
        for name in (one['impl'].partition(':')[0], *one.get('sources', [])):
            if name not in out:
                out.append(name)
    return out


def method_behaviour(effective, method, default):
    """What the version of a method covers. The parameter `method` is not part of the default method's spec, so an
    operator that gains methods keeps its version and its step keys; another method is told apart by its own fields
    and by its name."""
    hashed = operator_behaviour(effective)
    params = {k: v for k, v in hashed.get('params', {}).items() if k != 'method'}
    hashed.pop('params', None)
    if params:
        hashed['params'] = params
    if not default:
        hashed['method'] = method
    return hashed


def _operator(library, name, spec, root, package, extra_sources=()):
    if 'methods' not in spec:
        return _single(library, name, spec, root, package, extra_sources)
    check_methods(name, spec)
    default = spec['params']['method']['default']
    built = {m: _single(library, name, method_spec(spec, m), root, package, extra_sources,
                        behaviour=lambda effective, m=m: method_behaviour(effective, m, m == default))
             for m in spec['methods']}
    operator = built[default]
    operator.methods, operator.default_method = built, default
    return operator


def _single(library, name, spec, root, package, extra_sources=(), behaviour=None):
    spec = copy.deepcopy(spec)
    check_execution(name, spec)
    image = bind_environment(library, name, spec)
    filename, _, symbol = spec['impl'].partition(':')
    source = root / filename
    sources = [source, *extra_sources, *(root / p for p in spec.get('sources', []))]
    version = operator_version(spec, [_sha256(p) for p in sources], image,
                               None if behaviour is None else behaviour(spec))
    container = None
    if spec.get('container'):
        image_name = spec['container']['image']
        version = sha256_json([version, {'image': image_identity(library.image_records[image_name])}])
        image = library.images[image_name]
        container = ContainerRun(image['path'], image['size'], spec['container']['commands'],
                                 spec['container'].get('memory'), registration=image_name,
                                 digest=image_digest(library.image_records[image_name]))
    if 'interpreter' in spec:   # D72: a script run directly in the operator's image
        from hicagent.script_entry import entry_of
        return Operator(spec, None, version, name, container, entry_of(name, spec, symbol, source))
    run = getattr(module_at(source, package), symbol or 'run')
    if not callable(run):
        raise ValueError(f'{name}: implementation entrypoint is not callable')
    return Operator(spec, run, version, name, container)


class Library:
    def __init__(self, path, local=None, sets_record=None):
        """The library at path: one set's root, or the tree of several (hicagent.library.sets.assemble, whose
        library.json names the sets). sets_record: the library record when the caller knows it (the registered
        revisions of the sets)."""
        self.root = Path(path).resolve()
        self.manifest = _yaml(self.root / 'assetset.yaml')
        self.name = self.manifest['name']
        self.package = _package(self.root)
        self.types = entities(self.root, 'types')
        self.queries = {q.parent.name: _query(q) for q in sorted((self.root / 'queries').glob('*/query.yaml'))}
        # Fragments (kind: fragment): step chains only other templates include. Same dictionary, so includes
        # and default_from resolve them by name; the catalog's first layer leaves them out.
        self.fragment_names = set()
        self.generated_fragments = set()
        for f in sorted((self.root / 'fragments').glob('*/fragment.yaml')):
            self.queries[f.parent.name] = _yaml(f)
            self.fragment_names.add(f.parent.name)
        # Workspace queries and explicitly registered operators supplement the reviewed set.
        self.local = Path(local).resolve() if local else None
        self.local_names = set()
        self.invalid_queries = {}
        for q in sorted((self.local / 'queries').glob('*/query.yaml')) if self.local else []:
            name = q.parent.name
            try:
                self.queries[name] = _query(q)
            except (ValueError, yaml.YAMLError, KeyError, TypeError, OSError) as exc:
                message = f'Invalid workspace template {name!r}: {exc}'
                self.invalid_queries[name] = message
                logging.getLogger(__name__).warning('%s', message)
                continue
            self.local_names.add(name)
        # Each template's `delivers:` merged with what its includes deliver (cards and run replies read it).
        from hicagent.delivers import expand_library
        expand_library(self)
        config = Config()
        image_records = entities(self.root, 'references/images')
        self.image_records = image_records
        self.images = {}
        host = config.get('runner', 'image') == 'host'
        for name, image in image_records.items():
            path = config.image_path(name, image)
            # The image installed at a local path decides its identity, so versions and plans use what runs. The host
            # runner runs no image: its versions keep the registered record, the same on every machine.
            installed = None if host or '://' in path else installed_image(config, name, path)
            if installed:
                image = image_records[name] = dict(image, **installed)
            self.images[name] = dict(image, path=path, size=None if '://' in path else image.get('size'))
        self.operators, self.checks = {}, {}
        for path in sorted((self.root / 'operators').glob('*.yaml')):
            doc = _yaml(path)
            entries = doc.get('operators', doc)
            if isinstance(entries, list):
                entries = {x['name']: x for x in entries}
            for name, spec in entries.items():
                # The shared helpers an operator's imports may reach (_common.py imports the chromosome-name rule), so
                # an operator's version covers them; a library without them has none.
                extras = [p for p in (self.root / 'operators/_common.py', self.root / 'operators/_chromnames.py')
                          if p.exists()]
                self.operators[name] = _operator(self, name, spec, self.root / 'operators',
                                                 self.package + '.operators', extras)
        for path in sorted((self.root / 'checks').glob('*/check.yaml')):
            manifest = _yaml(path)
            source = path.with_name('check.py')
            self.checks[manifest['name']] = SimpleNamespace(manifest=manifest, judge=module_at(source).judge,
                version=sha256_json([check_behaviour(manifest), _sha256(source)]), name=manifest['name'])
        # references/assemblies/<assembly>.yaml; the paths in a record are relative to references/
        refs = self.root / 'references'
        self.references = {}
        for assembly, record in entities(refs, 'assemblies').items():
            # Reuse keys take only the registered content of each file (sha256, size), never its path.
            resolved = dict(record, digest=sha256_json(record), content=_content(record))
            resolved['chroms'] = list(record['chromsizes']['chromsizes'])
            resolved['chromsizes_lengths'] = {str(c): int(n) for c, n in record['chromsizes']['chromsizes'].items()}
            for role in ('fasta', 'fai', 'arms', 'chromsizes'):
                if role in record:
                    resolved[role] = str(config.reference_path(record[role], refs))
            resolved['gc'] = {size: str(config.reference_path(entry, refs))
                              for size, entry in record.get('gc', {}).items()}
            self.references[assembly] = resolved
        self.release = self.manifest['version']
        self.environment = _sha256(self.root / self.manifest['environment'])
        # The sets of this library, in order, each with its own version (hicagent.library.sets): the library version
        # hashes their (name, version) list and overrides, so editing one set leaves the others' versions alone.
        record = sets_record
        if record is None and (self.root / LIBRARY_FILE).is_file():
            record = json.loads((self.root / LIBRARY_FILE).read_text())
            # an unregistered tree is known by its content: one edited since it was assembled is another library
            if record.get('tree') and (actual := tree_version(self.root, _sha256)) != record['tree']:
                record = dict(record, version=sha256_json([record['version'], actual]))
        if record is None:
            record = library_record([AssetSet(self.name, self.root, self.manifest, root=self.root)], _sha256)
        self.sets = record['sets']
        self.version = record['version']
        # As the launcher and the query portal write it: per set, sha256 over the `<sha256>  ./<path>` lines of its
        # files (set_files), sorted by path; covers deferred/ too. Several sets: sha256 over `<digest>  <set name>` lines.
        digests = [(e['manifest_sha256'], e['name']) for e in self.sets]
        self.manifest_sha256 = digests[0][0] if len(digests) == 1 else hashlib.sha256(
            ''.join(f'{d}  {n}\n' for d, n in digests).encode()).hexdigest()
        # The commit the library was exported from is known only to whoever exported it (HICAGENT_LIBRARY_COMMIT).
        self.commit = os.environ.get('HICAGENT_LIBRARY_COMMIT') or None
        self.registered_operators = {}
        if self.local:
            from .registration import registered_operators
            for name, spec, root, registration in registered_operators(self):
                self.operators[name] = _operator(self, name, spec, root, _package(root))
                self.registered_operators[name] = registration
            if self.registered_operators:
                self.version = sha256_json([self.version, self.registered_operators])
        # D95: the measures' parameter schema (hicagent.measure_schema): a library that breaks it does not load
        from hicagent.measure_schema import check as check_measure_schema
        check_measure_schema(self)

    def ran_dir(self, name):
        """Where this workspace records completed runs of a template, without writing into the set."""
        return self.query_dir(name) if name in self.local_names else self.local / 'ran' / name

    def query_dir(self, name):
        if name in self.generated_fragments:
            return self.root
        if name in self.fragment_names:
            return self.root / 'fragments' / name
        return (self.local / 'queries' if name in self.local_names else self.root / 'queries') / name

    def with_fragments(self, fragments):
        """A request's generated fragments share the original library's operators and set."""
        lib = copy.copy(self)
        lib.queries = {**self.queries, **fragments}
        lib.fragment_names = self.fragment_names | fragments.keys()
        lib.generated_fragments = self.generated_fragments | fragments.keys()
        lib.own_delivers = {**self.own_delivers, **{name: q.get('delivers') for name, q in fragments.items()}}
        return lib

    def requests(self):
        """Template names the catalog lists: everything but fragments."""
        return [name for name in self.queries if name not in self.fragment_names]

    def registered_response(self):
        """The find page the asset set registers (assetset.yaml `response: <file>.py:<function>`, the file relative
        to the set), written the way planning.get_response reads it; None for a set that registers none."""
        entry = self.manifest.get('response')
        if not entry:
            return None
        file, _, symbol = entry.rpartition(':')
        return f'{self.root / file}:{symbol}'

    def query_version(self, query, base=None, *, lowering=None):
        """Hash the effective query and the definitions it uses."""
        if isinstance(query, str):
            query = self.queries[query]
        if lowering is None:
            from ..measure_plan import lower_measure_plan
            lowering = lower_measure_plan(self, query)
        library, query = lowering.library, lowering.query
        semantics = {key: value for key, value in (
            ('ports', lowering.ports),
            ('checks', lowering.checks),
            ('contexts', lowering.contexts),
            ('fixed_params', lowering.fixed_params),
            ('candidates', {step: item['revision'] for step, item in lowering.candidates.items()}),
        ) if value}
        return library._query_version(query, query['steps'], base, semantics)

    def _query_version(self, query, steps, base, semantics=None):
        base = Path(base or self.query_dir(query['name']))
        sources = []
        for step in steps:
            if 'steps' in step:
                sources.append(self._query_version(query, step['steps'], base))
            elif 'operator' in step:
                operator = self.operators[step['operator']]
                chosen = (step.get('params') or {}).get('method')
                if operator.methods and isinstance(chosen, str) and chosen.startswith('$'):
                    # the method is a query parameter: the version covers every method it may take
                    sources.extend(sorted(m.version for m in operator.methods.values()))
                else:
                    sources.append(operator.for_params(step.get('params')).version)
                sources.extend(c.version for c in self.checks.values())
            elif 'script' in step:
                p = Path(step['script'])
                sources.append(sha256_file(p if p.is_absolute() else base / p))
                image = bind_environment(self, step['id'], dict(step))
                if image is not None:
                    sources.append(image)
            elif 'include' in step:
                child = self.queries[step['include']]
                sources.append(self._query_version(child, child['steps'], None))
        # `delivers:` only says where the quantities are; it is not part of what the template computes.
        definition = [{k: v for k, v in query.items() if k != 'delivers'}, sources]
        if semantics:
            definition.append(semantics)
        return sha256_json(definition)

    def query_status(self, name, *, version=None):
        """reviewed: a person's review.yaml passes this version; shipped: the asset set itself holds it (released with
        the set, not a workspace's own flow); ran: a run of this version completed; else candidate."""
        if version is None:
            version = self.query_version(name)
        path = self.query_dir(name) / 'review.yaml'
        records = (yaml.safe_load(path.read_text()) or []) if path.exists() else []
        if records and records[-1].get('hash') == version and records[-1].get('conclusion') == 'pass':
            return 'reviewed'
        if name not in self.local_names:
            return 'shipped'
        # Runs are recorded in the shipped ran.yaml or, for this workspace's runs, in its writable layer.
        paths = [self.query_dir(name) / 'ran.yaml', *([self.ran_dir(name) / 'ran.yaml'] if self.local else [])]
        records = [r for path in paths if path.exists() for r in (yaml.safe_load(path.read_text()) or [])]
        if any(r.get('hash') == version for r in records):
            return 'ran'
        return 'candidate'


def load(path, local=None, record=None):
    """The library at path (one set's root or several sets' tree); with local, a workspace's writable layer whose
    templates (flows that ran through, or added by hand) and registered operators supplement the sets. Never written."""
    return Library(path, local, record)
