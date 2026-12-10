"""Register cooler and Juicer files without editing the input maps."""
import json
import os
import re
import struct
import subprocess
import sys
import tempfile
import time
from pathlib import Path

import yaml

from hicrun import config, data
from hicrun.run import _sha as sha256

# Lengths of chromosomes 1, 2 and X from the UCSC .chrom.sizes for each build.
ASSEMBLIES = {
    'hg19': ('Homo sapiens', (249250621, 243199373, 155270560)),
    'hg38': ('Homo sapiens', (248956422, 242193529, 156040895)),
    'mm9': ('Mus musculus', (197195432, 181748087, 166650296)),
    'mm10': ('Mus musculus', (195471971, 182113224, 171031299)),
    'mm39': ('Mus musculus', (195154279, 181755017, 169476592)),
}
ALIASES = {'grch37': 'hg19', 'grch38': 'hg38', 'grcm38': 'mm10', 'grcm39': 'mm39', 'ncbi37': 'mm9'}
COOLER_INSPECT = """
import json
import math
import sys
import h5py

def value(x):
    if hasattr(x, 'tolist'):
        return value(x.tolist())
    if isinstance(x, bytes):
        return x.decode('utf-8')
    if isinstance(x, list):
        return [value(item) for item in x]
    if isinstance(x, float) and not math.isfinite(x):
        return None
    return x

def layer(group):
    if group.attrs.get('bin-type') in ('variable', b'variable'):
        raise ValueError('variable-width Cooler bins are unsupported')
    resolution = int(group.attrs.get('bin-size', 0))
    if resolution <= 0:
        raise ValueError('Cooler layer has no positive bin size')
    chroms = group['chroms']
    bins = group['bins']
    weights = sorted(set(bins) - {'chrom', 'start', 'end'})
    return resolution, {
        'chromsizes': dict(zip(map(value, chroms['name'][:]), map(int, chroms['length'][:]))),
        'weight_columns': weights,
        'weight_attributes': {key: {k: value(v) for k, v in bins[key].attrs.items()} for key in weights},
    }

def inspect(path):
    with h5py.File(path, 'r') as root:
        groups = list(root['resolutions'].values()) if 'resolutions' in root else [root]
        if not groups:
            raise ValueError('Cooler has no resolution layers')
        assembly = [value(group.attrs.get('genome-assembly', '')) for group in groups]
        if not any(assembly):
            assembly = [value(root.attrs.get('genome-assembly', ''))]
        return ('mcool' if 'resolutions' in root else 'cool'), {'resolutions': dict(map(layer, groups))}, assembly

if __name__ == '__main__':
    print(json.dumps(inspect(sys.argv[1])))
"""


def _inspect_cooler(path):
    namespace = {}
    try:
        exec(COOLER_INSPECT, namespace)
    except ImportError:
        # the default compute image has h5py; with prefer_light_images on, its lighter substitute (a header read only)
        from hicrun import engine, fetch, run
        image, record = run.image_of(fetch.substitute(None, run.DEFAULT_IMAGE)[0])
        payload = [*run.interpreter(record), '-c', COOLER_INSPECT, str(path)]
        command = engine.run_argv(image, payload, read=[path])
        child = subprocess.run(command, text=True, capture_output=True, check=False)
        if child.returncode:
            raise ValueError(f'could not inspect {path}: {child.stderr.strip()}')
        kind, record, assembly = json.loads(child.stdout)
        record['resolutions'] = {int(size): row for size, row in record['resolutions'].items()}
        return kind, record, assembly
    return namespace['inspect'](path)


def _number(handle, fmt):
    fmt = '<' + fmt
    return struct.unpack(fmt, handle.read(struct.calcsize(fmt)))[0]


def _cstring(handle):
    parts = bytearray()
    while len(parts) < 65536:
        char = handle.read(1)
        if char == b'\0':
            return parts.decode('utf-8')
        if not char:
            break
        parts += char
    raise ValueError('unterminated string in .hic')


def _count(handle):
    count = _number(handle, 'i')
    if count < 0 or count > 10_000_000:
        raise ValueError('invalid count in .hic')
    return count


def _hic_norms(handle, version, footer, norm_offset):
    if version >= 9:
        if norm_offset <= 0:
            return []
        handle.seek(norm_offset)
    else:
        # In v6–8 the unnormalized footer gives its byte count. Skip the normalized expected values that follow it.
        handle.seek(footer)
        remaining = _number(handle, 'i')
        if remaining < 0:
            raise ValueError('invalid .hic footer')
        handle.seek(remaining, os.SEEK_CUR)
        probe = handle.read(4)
        if not probe:
            return []
        handle.seek(-4, os.SEEK_CUR)
        for _ in range(_count(handle)):
            _cstring(handle)   # normalization
            _cstring(handle)   # unit
            _number(handle, 'i')   # resolution
            handle.seek(8 * _count(handle), os.SEEK_CUR)
            handle.seek(12 * _count(handle), os.SEEK_CUR)
    found = set()
    for _ in range(_count(handle)):
        norm = _cstring(handle)
        _number(handle, 'i')   # chromosome index
        unit = _cstring(handle)
        handle.seek(20 if version >= 9 else 16, os.SEEK_CUR)   # resolution, offset, byte length
        if unit == 'BP':
            found.add(norm)
    return sorted(found)


def _inspect_hic(path):
    with path.open('rb') as handle:
        if handle.read(4) != b'HIC\0':
            raise ValueError('missing Juicer .hic magic')
        version = _number(handle, 'i')
        if not 6 <= version <= 9:
            raise ValueError(f'unsupported .hic version {version}')
        footer = _number(handle, 'q')
        genome = _cstring(handle)
        norm_offset = _number(handle, 'q') if version >= 9 else 0
        if version >= 9:
            _number(handle, 'q')   # normalization index length
        for _ in range(_count(handle)):
            _cstring(handle)
            _cstring(handle)
        length = 'q' if version >= 9 else 'i'
        chroms = {_cstring(handle): _number(handle, length) for _ in range(_count(handle))}
        resolutions = sorted({_number(handle, 'i') for _ in range(_count(handle))})
        record = {'resolutions': resolutions, 'chromsizes': chroms,
                  'normalizations': _hic_norms(handle, version, footer, norm_offset)}
        return 'hic', record, [genome]


def inspect_map(path):
    path = Path(path)
    try:
        with path.open('rb') as handle:
            is_hic = handle.read(4) == b'HIC\0'
        kind, record, builds = (_inspect_hic if is_hic else _inspect_cooler)(path)
        stat = path.stat()
        record.update(path=str(path), size=stat.st_size, mtime_ns=stat.st_mtime_ns,
                      ctime_ns=stat.st_ctime_ns, ino=stat.st_ino, sha256=sha256(path))
    except (OSError, KeyError, struct.error, ValueError) as exc:
        raise ValueError(f'{path}: {exc}') from exc
    return kind, record, builds


def _build_name(build):
    value = str(build).strip().lower()
    return ALIASES.get(value, value)


def infer_assembly(kind, record, builds):
    sizes = [record['chromsizes']] if kind == 'hic' else [r['chromsizes'] for r in record['resolutions'].values()]
    observed = {}
    for layer in sizes:
        for name, length in layer.items():
            name = name.lower().removeprefix('chr')
            if name in ('1', '2', 'x'):
                observed.setdefault(name, set()).add(length)
    inferred = {build for build, (_, lengths) in ASSEMBLIES.items() if len(observed) >= 2 and
                all(observed.get(key, {size}) == {size} for key, size in zip(('1', '2', 'x'), lengths))}
    declared = {_build_name(build) for build in builds if _build_name(build) in ASSEMBLIES}
    if len(declared) > 1 or inferred and declared and inferred != declared:
        raise ValueError('the map metadata and chromosome sizes give conflicting assemblies')
    if inferred:
        return next(iter(inferred))
    if declared and not observed:
        return next(iter(declared))
    if declared and all(observed.get(key, {size}) == {size}
                        for key, size in zip(('1', '2', 'x'), ASSEMBLIES[next(iter(declared))][1])):
        return next(iter(declared))
    return None


def _labels(files, assignments, name, conversion, names=()):
    """{file: value} for FILE=VALUE assignments: FILE is a supplied path, a supplied file's name, or its sample name."""
    labels = {}
    for item, label in (assignments or {}).items():
        if not label:
            raise ValueError(f'empty {name} for {item}')
        supplied = Path(item).expanduser().resolve()
        matches = [path for path in files if path == supplied]
        if not matches and Path(item).name == item:
            matches = [path for path, sample in zip(files, names) if sample == item] or \
                [path for path in files if path.name == item]
        if len(matches) != 1:
            raise ValueError(f'{name} assignment {item!r} must identify one supplied file (its path or its sample name)')
        if matches[0] in labels:
            raise ValueError(f'duplicate {name} assignment for {item}')
        labels[matches[0]] = conversion(label)
    return labels


def sample_names(given):
    """The sample name of each file as given (a link keeps its own name): its stem, or, where stems repeat, the nearest
    folder above the files whose names tell them all apart. A pipeline that writes one folder a sample under one file
    name (CustardPy's <sample>/cool/contact.bwa.q30.mcool, Juicer's <sample>/aligned/inter_30.hic) names its samples by
    those folders."""
    stems = [path.stem for path in given]
    if len(set(stems)) == len(stems):
        return stems
    above = [path.parent.parts[::-1] for path in given]          # nearest folder first
    for depth in range(max(len(parts) for parts in above)):
        names = [parts[depth] if depth < len(parts) else None for parts in above]
        if None not in names and len(set(names)) == len(names):
            return names
    raise ValueError(f'sample names: the files share the name {stems[0]!r} and no folder above them tells them apart; '
                     'give each file a distinct name (a symbolic link named after the sample does)')


REPLICATE_NAME = re.compile(r'(?P<condition>.+?)[_.-]?(?:rep|replicate)[_.-]?(?P<number>\d+)', re.I)


def conditions_from_names(names):
    """{sample: (condition, replicate)} when every sample name reads <condition>_rep<N> (rep or replicate, with or
    without _ . -), else {}."""
    found = [REPLICATE_NAME.fullmatch(name) for name in names]
    return {name: (m['condition'], int(m['number'])) for name, m in zip(names, found)} if all(found) else {}


MAP_SUFFIXES = ('.mcool', '.cool', '.hic')


def download_map(name, url):
    """The local copy of a contact map at a public URL, downloaded once into <hicagent home>/data/<dataset>/ under the
    URL's file name (resumed when cut short); the URL is recorded with the sample, so an export can fetch it again."""
    from urllib.parse import unquote, urlsplit
    from hicrun import fetch
    from hicrun.setup import home
    fetch.public_url(url)
    file = unquote(Path(urlsplit(url).path).name)
    if not file.endswith(MAP_SUFFIXES):
        raise ValueError(f'{url}: give a URL that ends in the .mcool, .cool or .hic file name')
    target = home() / 'data' / name / file
    if not target.is_file():
        target.parent.mkdir(parents=True, exist_ok=True)
        print(f'hic register: downloading {url} to {target}', file=sys.stderr, flush=True)
        fetch.download(url, target, label=file)
    return target


def _smart_prompt(prompt, default):
    try:
        return input(f'{prompt} [{default}]: ').strip() or default
    except EOFError:
        return default


def _destination(name, registry):
    if registry is not None:
        return Path(registry).expanduser().resolve() / f'{name}.yaml'
    roots = config.registry_roots()
    for root in roots:
        root = root.expanduser().resolve()
        if root.is_file():
            if root.stem == name:
                return root
        elif root.suffix not in {'.yaml', '.yml'}:
            return root / f'{name}.yaml'
    raise ValueError('configure a registry directory in hicrun config or HICRUN_REGISTRY')


def register(name, files, assembly=None, conditions=None, replicates=None, *, registry=None, interactive=False, urls=None,
             replicate_kind=None):
    """Write a registry YAML and return its path. Conditions and replicates map file paths to labels. replicate_kind
    says what the numbered replicates are: 'biological' (each its own biological unit), 'technical' (the replicates of
    a condition share one unit, the condition), or None (not said: a comparison then says the units are unknown)."""
    if replicate_kind not in (None, 'biological', 'technical'):
        raise ValueError("replicates are 'biological' or 'technical'")
    if not re.fullmatch(r'[\w][\w.-]*', name):
        raise ValueError('dataset name must start with a letter, digit or underscore and use only these plus dots and hyphens')
    urls = dict(urls or {})
    files = list(files)
    for i, item in enumerate(files):
        if str(item).startswith(('http://', 'https://')):
            files[i] = str(download_map(name, item))
            urls.setdefault(files[i], item)
    given = [Path(path).expanduser().absolute() for path in files]
    paths = [path.resolve(strict=True) for path in given]
    if not paths or len(set(paths)) != len(paths) or any(not path.is_file() for path in paths):
        raise ValueError('supply one or more distinct contact-map files')
    names = sample_names(given)
    target = _destination(name, registry)
    if target.exists() or registry is None and name in data.datasets():
        raise ValueError(f'dataset {name!r} is already registered')
    conditions = _labels(paths, conditions, 'condition', str, names)
    replicates = _labels(paths, replicates, 'replicate', int, names)
    if any(number < 1 for number in replicates.values()):
        raise ValueError('replicate numbers must be positive')
    from hicrun.fetch import public_url
    urls = _labels(paths, urls, 'url', public_url, names)
    named = {} if conditions else conditions_from_names(names)
    inspected = []
    for path in paths:      # reading a map and its checksum takes minutes on a large file: say what is being read
        started = time.time()
        print(f'hic register: reading {path.name} ({path.stat().st_size / 1e9:.1f} GB) ...', end='', file=sys.stderr,
              flush=True)
        inspected.append(inspect_map(path))
        kind, facts = inspected[-1][:2]
        layers = sorted(int(r) for r in facts.get('resolutions') or {})
        print(f' {kind}' + (f', {len(layers)} resolution(s) {layers[0]}-{layers[-1]} bp' if layers else '')
              + f', {time.time() - started:.0f} s', file=sys.stderr, flush=True)
    messages = []
    if not assembly:
        inferred = [infer_assembly(*item) for item in inspected]
        present = {build for build in inferred if build}
        if len(present) > 1:
            raise ValueError('maps have different assemblies')
        if present and all(inferred):
            assembly = present.pop()
        else:
            guess = next(iter(present), 'unknown')
            assembly = _smart_prompt('Assembly', guess) if interactive else guess
            messages.append(f'assembly {assembly!r} was not established from every map')
    if names != [path.stem for path in given]:
        messages.append('sample names from the folders that tell the files apart: ' + ', '.join(names))
    if named:
        messages.append('conditions and replicates read from the sample names: ' + '; '.join(
            f'{s} {c} {n}' for s, (c, n) in named.items()) + ' (--condition and --replicate set them instead)')
    samples = {}
    for path, name_in_study, (kind, facts, _) in zip(paths, names, inspected):
        condition = conditions.get(path) or named.get(name_in_study, (None,))[0]
        if not condition:
            condition = _smart_prompt(f'Condition for {name_in_study}', name_in_study) if interactive else name_in_study
            messages.append(f'{name_in_study}: condition {condition!r}')
        replicate = replicates.get(path)
        if replicate is None and name_in_study in named:
            replicate = named[name_in_study][1]
        if replicate is None:
            value = _smart_prompt(f'Replicate for {name_in_study}', '') if interactive else ''
            replicate = int(value) if value else None
            if replicate is not None and replicate < 1:
                raise ValueError('replicate numbers must be positive')
            messages.append(f'{name_in_study}: replicate {replicate if replicate is not None else "unassigned"}')
        if path in urls:
            facts['url'] = urls[path]
        samples[name_in_study] = {'condition': condition, 'replicate': replicate, 'files': {kind: facts}}
        if replicate is not None and replicate_kind:
            # what the replicates are is the user's fact: biological ones are each a unit, technical ones share one
            samples[name_in_study]['biological_unit'] = name_in_study if replicate_kind == 'biological' else condition
    numbered = [s for s, r in samples.items() if r['replicate'] is not None]
    if numbered and replicate_kind:
        messages.append(f'the numbered replicates are registered as {replicate_kind} (biological_unit: '
                        + ('each its own unit' if replicate_kind == 'biological' else "one unit a condition") + ')')
    elif numbered:
        messages.append('the replicates are not said to be biological or technical, so a comparison counts each library '
                        'as a unit and says the units are unknown; --replicates biological (or technical) says it')
    record = {'schema_version': 1, 'assembly': assembly, 'coordinate_system': '0-based half-open', 'samples': samples}
    if _build_name(assembly) in ASSEMBLIES:
        record['species'] = ASSEMBLIES[_build_name(assembly)][0]
    target.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix='.hic-register-', dir=target.parent) as scratch:
        staging = Path(scratch) / target.name
        staging.write_text(yaml.safe_dump(record, sort_keys=False, allow_unicode=True), encoding='utf-8')
        check(data.Dataset(name, staging), inspect=False)
        os.link(staging, target)
    for message in messages:
        print(f'hic register: {message}', file=sys.stderr)
    return target


def check(dataset, *, inspect=True):
    """Validate required fields, referenced maps and the recorded map metadata."""
    if not isinstance(dataset.record.get('assembly'), str) or not dataset.assembly or not dataset.samples():
        raise ValueError(f'{dataset.name}: an assembly and at least one sample are required')
    samples = dataset.samples()
    if any(s.condition for s in samples) and not all(s.condition for s in samples):
        raise ValueError(f'{dataset.name}: give all samples a condition or omit them all')
    for sample in samples:
        if 'replicate' not in sample.record:
            raise ValueError(f'{sample.name}: replicate field is required')
        replicate = sample.record['replicate']
        if replicate is not None and (type(replicate) is not int or replicate < 1):
            raise ValueError(f'{sample.name}: replicate must be a positive integer or null')
        kind, record = sample.map_record()
        entries = [record] if record.get('path') else [
            layer for layer in (record.get('resolutions') or {}).values() if layer and layer.get('path')]
        if not entries or any(int(size) <= 0 for size in sample.resolutions()):
            raise ValueError(f'{sample.name}: a map file and positive resolution sizes are required')
        if not inspect:
            continue
        for entry in entries:
            path = Path(dataset.path.parent / entry['path']).resolve(strict=True)
            actual_kind, actual, _ = inspect_map(path)
            if actual_kind != kind and not (kind == 'mcool' and actual_kind == 'cool' and entry is not record):
                raise ValueError(f'{sample.name}: expected {kind} at {path}, found {actual_kind}')
            for field in ('size', 'sha256'):
                if entry.get(field) is not None and entry[field] != actual[field]:
                    raise ValueError(f'{sample.name}: {field} differs for {path}')
            if not set(sample.resolutions() if entry is record else []).issubset(actual['resolutions']):
                raise ValueError(f'{sample.name}: registered resolutions differ for {path}')
    return dataset.path


def _assignments(values, separator=str.rpartition):
    result = {}
    for value in values:
        file, sep, label = separator(value, '=')
        if not sep or not file or not label or file in result:
            raise ValueError(f'expected a distinct FILE=VALUE assignment, got {value!r}')
        result[file] = label
    return result


def command(args):
    if args.check:
        if args.files or args.assembly or args.condition or args.replicate or args.url or args.replicates:
            raise ValueError('--check takes only the name of an existing dataset')
        print(f'OK {check(data.dataset(args.name))}')
    else:
        if len(args.url) == len(args.files) == 1 and args.url[0].startswith(('http://', 'https://')):
            urls = {args.files[0]: args.url[0]}
        else:
            urls = _assignments(args.url, str.partition)
        print(register(args.name, args.files, args.assembly, _assignments(args.condition),
                       _assignments(args.replicate), interactive=sys.stdin.isatty(),
                       urls=urls, replicate_kind=args.replicates))
