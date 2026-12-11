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


def _sizes(kind, record):
    """The chromosome-size layers of an inspected map."""
    return [record['chromsizes']] if kind == 'hic' else [r['chromsizes'] for r in record['resolutions'].values()]


def _fits(observed, build):
    """Whether chromosomes 1, 2 and X ({'1': {lengths}, ...}) are the build's, where the map has them."""
    return all(observed.get(key, {size}) == {size} for key, size in zip(('1', '2', 'x'), ASSEMBLIES[build][1]))


def infer_assembly(kind, record, builds):
    observed = {}
    for layer in _sizes(kind, record):
        for name, length in layer.items():
            name = name.lower().removeprefix('chr')
            if name in ('1', '2', 'x'):
                observed.setdefault(name, set()).add(length)
    inferred = {build for build in ASSEMBLIES if len(observed) >= 2 and _fits(observed, build)}
    declared = {_build_name(build) for build in builds if _build_name(build) in ASSEMBLIES}
    if len(declared) > 1 or inferred and declared and inferred != declared:
        raise ValueError('the map metadata and chromosome sizes give conflicting assemblies')
    if inferred:
        return next(iter(inferred))
    if declared and not observed:
        return next(iter(declared))
    if declared and _fits(observed, next(iter(declared))):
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
            raise ValueError(f'{name} assignment {item!r} must identify one supplied file (its path or its sample name)'
                             + (f'; the sample names: {", ".join(names)}' if names else ''))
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


# a trailing replicate-like part: a separator and one letter or a number up to two digits (Hap1-A, Control_1), or
# rep and a number (WT.rep2); what is left is the proposed condition
REPLICATE_SUFFIX = re.compile(r'(?P<condition>.+?)(?:[-_.](?P<letter>[A-Za-z])|[-_.](?P<number>\d{1,2})|[-_.]?'
                              r'(?:rep|replicate)(?P<rep>\d+))', re.I)


def replicate_proposal(name, names):
    """The `hic register <name> --condition ... --replicate ...` line that groups samples whose names differ only in a
    trailing replicate-like part (Hap1-A/B/C, Control_1/3, WT.rep1 beside WT-B), or ''. Proposed, never applied: the person (or
    the agent with the user) accepts it, and says what the replicates are (--replicates)."""
    found = [REPLICATE_SUFFIX.fullmatch(n) for n in names]
    if not all(found):
        return ''
    groups = {}
    for n, m in zip(names, found):
        groups.setdefault(m['condition'], []).append((n, m))
    if len(groups) == len(names):            # no two samples share a stem: nothing to group
        return ''
    number = {n: ord(m['letter'].upper()) - ord('A') + 1 if m['letter'] else int(m['number'] or m['rep'])
              for n, m in zip(names, found)}           # A 1, B 2, C 3: the letter's place, as a number keeps its own
    for members in groups.values():
        taken = [number[n] for n, _ in members]
        if len(set(taken)) != len(taken) or min(taken) < 1:
            return ''
    return (f'hic register {name} ' + ' '.join(f'--condition {n}={m["condition"]}' for n, m in zip(names, found))
            + ' ' + ' '.join(f'--replicate {n}={number[n]}' for n in names))


MAP_SUFFIXES = ('.mcool', '.cool', '.hic')

# the folders a pipeline writes a sample's map into, below the sample's own folder (CustardPy: <sample>/cool/*.mcool,
# <sample>/hic/*.hic; Juicer: <sample>/aligned/inter_30.hic)
MAP_FOLDERS = ('cool', 'hic', 'aligned')
# the pipeline QC a sample folder holds, first found first: pairtools dedup's own stats (CustardPy's cooler branch
# writes it with `pairtools dedup --output-stats`), else CustardPy's table made from them (get_qc.py). Juicer writes
# its statistics beside each map it makes, and they are the QC of a map in aligned/: inter.txt (juicer.sh:477-480,
# the sequencing, duplicate and LibraryComplexity lines), copied to inter_30.txt, to which `pre -s` adds the contacts
# of inter_30.hic (MAPQ >= 30, juicer.sh:516-518)
QC_FILES = ('qc_report/pairtools_dedup.stats.txt', 'qc_report/mapping_stats.txt')


PREFERRED = {'.mcool': 0, '.cool': 1, '.hic': 2}       # one map a sample: the first of these a sample has
# Juicer writes two maps in a sample's aligned/: inter.hic (every unique pair) and inter_30.hic (MAPQ >= 30,
# juicer.sh:516-518), which CustardPy's Juicer branch and its downstream steps read: a folder gives inter_30.hic
JUICER_MAP = 'inter_30.hic'


def maps_under(folder):
    """The contact maps under `folder` (recursively, symbolic links followed; a folder reached twice is read once),
    in name order, and the number of other files met."""
    found, others, seen, files = [], 0, set(), set()
    for place, dirs, names in os.walk(folder, followlinks=True):
        real = os.path.realpath(place)
        if real in seen:
            dirs[:] = []
            continue
        seen.add(real)
        dirs.sort()
        for name in sorted(names):
            path = os.path.join(place, name)
            if name.endswith(MAP_SUFFIXES) and os.path.isfile(path):
                if os.path.realpath(path) not in files:          # a map reached through two links: once
                    files.add(os.path.realpath(path))
                    found.append(Path(place) / name)
            else:
                others += 1
    return found, others


def _sample_key(path):
    """What one sample's maps share: a pipeline's sample folder (the map in its cool/, hic/ or aligned/), else the
    folder and the name without its last numeric part (x.mcool, x.5000.cool and x.hic are one sample)."""
    if path.parent.name in MAP_FOLDERS:
        return str(path.parent.parent)
    stem = path.name[:-len(path.suffix)]
    return str(path.parent / re.sub(r'\.\d+$', '', stem))


def expand(items, out=None):
    """The files of `items` (files, folders and URLs, mixed), each folder replaced by the contact maps under it, one map
    a sample (.mcool, else .cool, else .hic; maps_under, _sample_key); what it took and left is said through `out`. A
    folder with no map is refused, named."""
    out = out or (lambda line: print(f'hic register: {line}', file=sys.stderr, flush=True))
    files = []
    for item in items:
        folder = Path(str(item)).expanduser()
        if str(item).startswith(('http://', 'https://')) or not folder.is_dir():
            files.append(item)
            continue
        found, others = maps_under(folder)
        if not found:
            raise ValueError(f'{folder}: no .mcool, .cool or .hic file in it or under it')
        by_sample = {}
        for path in found:
            by_sample.setdefault(_sample_key(path), []).append(path)
        took, left = [], []
        for paths in by_sample.values():
            best = min(PREFERRED[p.suffix] for p in paths)
            chosen = [p for p in paths if PREFERRED[p.suffix] == best]
            if len(chosen) > 1 and any(p.name == JUICER_MAP for p in chosen):
                chosen = [p for p in chosen if p.name == JUICER_MAP]
            took += chosen
            left += [p for p in paths if p not in chosen]
        def shown(paths):
            return ', '.join(p.relative_to(folder).as_posix() for p in paths)
        out(f'{folder}: took {len(took)} map(s): {shown(took)}')
        if left:
            out(f'{folder}: left {len(left)} other map(s) of the same samples (one map a sample: .mcool, else .cool, '
                f'else .hic; of Juicer\'s, inter_30.hic): {shown(left)}')
        if others:
            out(f'{folder}: left {others} file(s) that are not contact maps')
        files += [str(p) for p in took]
    return files


def registered_as(paths):
    """The name of a registered dataset whose maps are exactly these files (resolved), or None."""
    wanted = {Path(p).resolve() for p in paths}
    for name, record in data.datasets().items():
        try:
            dataset = data.Dataset(name, record)
            held = {(dataset.path.parent / path).resolve() for path in _paths(dataset)}
        except (OSError, ValueError, KeyError, TypeError):
            continue
        if held == wanted:
            return name
    return None


# folder names a pipeline gives its output, which say nothing of the study (CustardPyResults_3.5.1/Cooler_hg38/...)
GENERIC_FOLDER = re.compile(r'(?:custardpyresults.*|cooler_.*|juicer_.*|hi-?c|micro-?c|results?|output|data|maps|'
                            r'cool|hic|aligned|mcool)', re.I)


def readable_name(paths, prefix='maps'):
    """A dataset name for these map files, unused here: the nearest folder above every sample that is not a pipeline's
    output folder, else the common start of the sample names, else `prefix`; -2, -3 ... when the name is taken."""
    paths = [Path(p) for p in paths]
    folders = [Path(_sample_key(p)) if p.parent.name in MAP_FOLDERS else p.parent for p in paths]
    common = Path(os.path.commonpath([str(f) for f in folders]))
    base = ''
    for part in [common, *common.parents][:4]:
        if part.name and not GENERIC_FOLDER.fullmatch(part.name) and part != Path.home():
            base = part.name
            break
    if not base:
        try:
            names = sample_names(paths)
        except ValueError:
            names = [prefix]
        base = os.path.commonprefix(names).rstrip('-_.') if len(names) > 1 else names[0]
    base = re.sub(r'[^\w.-]+', '_', base).strip('._-') or prefix
    taken, name, n = data.datasets(), base, 1
    while name in taken:
        n += 1
        name = f'{base}-{n}'
    return name


def _file_record(path):
    stat = path.stat()
    return {'path': str(path), 'size': stat.st_size, 'mtime_ns': stat.st_mtime_ns, 'sha256': sha256(path)}


# the kinds of calls beside() records, by the start of their role: what they are, and the library call that makes the
# same kind of calls on maps drawn to equal depth (none for Fit-Hi-C's significant contacts)
FEATURE_KINDS = (('arrowhead', 'contact domains (Arrowhead)', 'arrowhead_domains'),
                 ('fithic', 'significant contacts (Fit-Hi-C)', None),
                 ('hiccups', 'loop calls', 'loop_calls caller=hiccups'),
                 ('', 'loop calls', 'loop_calls'))


def _kind_order(role):
    """Loop calls first, then domains, then significant contacts (the order the registration names them in)."""
    return {'loop calls': 0, 'contact domains (Arrowhead)': 1}.get(feature_kind(role)[0], 2)


def feature_kind(role):
    """(what the calls of a registered feature role are, the library call that makes them at equal depth or None)."""
    return next((words, again) for start, words, again in FEATURE_KINDS if str(role).startswith(start))


def beside(path):
    """(folder, alignment_stats, {role: feature record}) found in the sample folder of a pipeline that writes one
    folder a sample (CustardPy; the map in its cool/, hic/ or aligned/): its pipeline QC (pairtools stats, or Juicer's
    statistics beside a map in aligned/), the loop calls it made
    (HiCCUPS merged_loops.bedpe per normalization, Mustache loops) and Fit-Hi-C's significant contacts per bin size
    (bin pairs, many a few bins from the diagonal: not loop calls, and named apart), and Arrowhead's contact domains
    (TAD/<norm>/<bin size>_blocks.bedpe), which reference_loops domains= and the domain measures read. The pipeline's
    compartment tracks (Eigen/) and insulation scores and boundaries (InsulationScore/) are per chromosome, and no
    measure reads such a set, so they are not recorded. Nothing for a map outside such a folder. The files are recorded, not read: the measures read them
    (library_batches the QC, the loop measures a list given to them)."""
    path = Path(path)
    if path.parent.name not in MAP_FOLDERS:
        return None, None, {}
    folder = path.parent.parent
    written = lambda p: p.is_file() and p.stat().st_size > 0        # a step that failed can leave an empty file
    qc = next((q for q in [*(folder / name for name in QC_FILES),
                           *([path.with_suffix('.txt')] if path.parent.name == 'aligned' else [])] if written(q)), None)
    loops = folder / 'loops'
    found = {}
    for bedpe in sorted(filter(written, loops.glob('*/merged_loops.bedpe'))):
        norm = bedpe.parent.name
        layers = sorted(int(m[1]) for p in bedpe.parent.glob('postprocessed_pixels_*.bedpe')
                        if (m := re.fullmatch(r'postprocessed_pixels_(\d+)\.bedpe', p.name)))
        found[f'hiccups_{norm}'] = dict(
            algorithm=f'Juicer HiCCUPS merged loops, {norm} normalization (CustardPy call_HiCCUPS.sh, juicer_tools '
                      'defaults)', normalization=norm, **({'resolution': layers} if layers else {}), file=bedpe)
    for merged in sorted(filter(written, loops.glob('fithic/*/*.merged.gz'))):
        size = merged.parent.name
        found[f'fithic_contacts_{size}'] = dict(
            algorithm=f'Fit-Hi-C significant contacts at {size} bp bins, {size} bp to 1 Mb apart, merged by '
                      "Fit-Hi-C's merge-filter (CustardPy run_fithic.sh, q <= 0.01 by default)",
            **({'resolution': int(size)} if size.isdigit() else {}), file=merged)
    for tsv in sorted(filter(written, loops.glob('mustache/*.tsv'))):
        scale = re.search(r'(\d+(?:kb|mb|bp))', tsv.name)
        found[f'mustache_{scale[1] if scale else tsv.stem}'] = dict(
            algorithm='Mustache loops' + (f' at {scale[1]}' if scale else '') + ' (as CustardPy\'s QuickStart runs '
                      'Mustache: weight normalization, p threshold 0.05; the settings are not read from the file)',
            file=tsv)
    for blocks in sorted(filter(written, folder.glob('TAD/*/*_blocks.bedpe'))):
        norm, size = blocks.parent.name, blocks.name[:-len('_blocks.bedpe')]
        found[f'arrowhead_{norm}_{size}'] = dict(
            algorithm=f'Juicer Arrowhead contact domains at {size} bp, {norm} normalization (CustardPy '
                      'juicer_callTAD.sh, juicer_tools arrowhead -m 2000)', normalization=norm,
            **({'resolution': int(size)} if size.isdigit() else {}), file=blocks)
    features = {role: {**_file_record(spec.pop('file')), **spec} for role, spec in found.items()}
    return folder, (_file_record(qc) if qc else None), features


# the folders of the pipeline's own analyses in a sample folder (CustardPy, cooler and Juicer branches alike):
# compartments (Eigen/<bin>/), insulation scores and boundaries (InsulationScore/<norm>/<bin>/), Arrowhead domains
# (TAD/<norm>/)
PIPELINE_OUTPUTS = ('Eigen', 'InsulationScore', 'TAD')


def pipeline_outputs(path):
    """{folder name: path} of the pipeline's own analyses beside a map in a pipeline's sample folder (PIPELINE_OUTPUTS
    that exist and hold a file), {} elsewhere. Recorded so that the agent and the person find the lab's own results
    and set them beside the library's; no measure reads them."""
    path = Path(path)
    if path.parent.name not in MAP_FOLDERS:
        return {}
    folder = path.parent.parent
    return {name: str(folder / name) for name in PIPELINE_OUTPUTS
            if (folder / name).is_dir() and next((folder / name).iterdir(), None) is not None}


def download_map(name, url):
    """The local copy of a contact map at a public URL, downloaded once into <data>/<dataset>/ (config.data(), default
    ~/.hicagent/data) under the URL's file name (resumed when cut short); the URL is recorded with the sample, so an
    export can fetch it again."""
    from urllib.parse import unquote, urlsplit
    from hicrun import fetch
    fetch.public_url(url)
    file = unquote(Path(urlsplit(url).path).name)
    if not file.endswith(MAP_SUFFIXES):
        raise ValueError(f'{url}: give a URL that ends in the .mcool, .cool or .hic file name')
    target = config.data() / name / file
    if not target.is_file():
        target.parent.mkdir(parents=True, exist_ok=True)
        print(f'hic register: downloading {url} to {target}', file=sys.stderr, flush=True)
        fetch.download_mirrored(url, target, label=file)   # a portal copy falls back to its upstream (fetch.MIRRORS)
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


def _registered(target, name, paths):
    """The registration already at `target` when it holds exactly these files (registering them again updates it), else
    None; a name registered with other files, or in another registry, is refused with how to go on."""
    if not target.exists():
        if name in data.datasets():
            raise ValueError(f'dataset {name!r} is already registered elsewhere ({data.dataset(name).path}): '
                             'choose another name')
        return None
    old = data.Dataset(name, target)
    files = {Path(s.map_files()[0]['path']).resolve(): s for s in old.samples() if s.map_files()}
    if set(files) != set(paths):
        listed = ', '.join(str(f) for f in files) or 'none'
        raise ValueError(f'dataset {name!r} is already registered with other files ({listed}). Registering the same '
                         f'files again updates it; for other files choose another name, or remove {target} first')
    return old, files


def _paths(dataset):
    """The map file of each sample of a registration, as recorded."""
    return [Path(s.map_files()[0]['path']) for s in dataset.samples() if s.map_files()]


def _check_assembly(assembly, inspected):
    """Refuse an assembly the maps' chromosome sizes contradict: a build of ASSEMBLIES given while chr1, chr2 or chrX
    has another length, or any chromosome of <references>/<assembly>/genome.fa.fai with another length."""
    expect = {}
    build = _build_name(assembly)
    if build in ASSEMBLIES:
        expect.update(zip(('1', '2', 'x'), ASSEMBLIES[build][1]))
    fai = config.references() / str(assembly) / 'genome.fa.fai'
    try:
        for line in fai.read_text().splitlines() if fai.is_file() else ():
            chrom, length = line.split('\t')[:2]
            expect[chrom.lower().removeprefix('chr')] = int(length)
    except (OSError, ValueError):
        pass
    for kind, record, _ in inspected:
        for layer in _sizes(kind, record):
            for chrom, length in layer.items():
                key = chrom.lower().removeprefix('chr')
                if key in expect and expect[key] != int(length):
                    try:
                        other = infer_assembly(kind, record, [])
                    except ValueError:
                        other = None
                    raise ValueError(f'--assembly {assembly}: the map\'s {chrom} is {int(length):,} bp, {assembly}\'s is '
                                     f'{expect[key]:,} bp' + (f'; the map\'s sizes are {other}\'s' if other else '')
                                     + ': give the assembly the maps were aligned to')


def assembly_guess(paths, inspected=()):
    """A suggestion for a map that does not record its assembly: a build named in the file path (mm10, hg38, GRCh38,
    ...), else the build whose chromosome 1 has the map's length. Only printed, never registered."""
    names = set(ASSEMBLIES) | set(ALIASES)
    for path in paths:
        for token in re.split(r'[^A-Za-z0-9]+', str(path).lower()):
            if token in names:
                return _build_name(token)
    for kind, record, _ in inspected:
        lengths = {length for layer in _sizes(kind, record) for chrom, length in layer.items()
                   if chrom.lower().removeprefix('chr') == '1'}
        found = [build for build, (_, (one, _, _)) in ASSEMBLIES.items() if lengths == {one}]
        if len(found) == 1:
            return found[0]
    return None


def assembly_fix(dataset):
    """The line that says a registration has no assembly and the exact command that gives it, or ''. Register prints
    it last; a call on such a dataset carries it (hicrun.api)."""
    if str(dataset.assembly) != 'unknown':
        return ''
    guess = assembly_guess(_paths(dataset))
    return (f'{dataset.name}: assembly unknown (the files do not record it, and their chromosome sizes do not settle '
            'it), so analyses that need the genome (A/B sign by GC, genes, arms) cannot run. Give it: hic register '
            f'{dataset.name} --assembly {guess or "<name>"}'
            + (f' ({guess} is a guess from the file names or chromosome 1: check it)' if guess else ' (mm10, hg38, ...)'))


def register(name, files, assembly=None, conditions=None, replicates=None, *, registry=None, interactive=False, urls=None,
             replicate_kind=None, pairs=None, batches=None):
    """Write a registry YAML and return its path. Conditions and replicates map file paths to labels. replicate_kind
    says what the numbered replicates are: 'biological' (each its own biological unit), 'technical' (the replicates of
    a condition share one unit, the condition), or None (not said: a comparison then says the units are unknown).
    `pairs` map a file to the control sample it was paired with (paired_control), `batches` a file to its batch."""
    if replicate_kind not in (None, 'biological', 'technical'):
        raise ValueError("replicates are 'biological' or 'technical'")
    if not re.fullmatch(r'[\w][\w.-]*', name):
        raise ValueError('dataset name must start with a letter, digit or underscore and use only these plus dots and hyphens')
    urls = dict(urls or {})
    target = _destination(name, registry)
    files = list(files)
    if not files and target.exists():        # hic register <name> --assembly ...: the files it holds
        files = [str(path) for path in _paths(data.Dataset(name, target))]
    files = expand(files)                     # a folder: the maps under it, one a sample
    for i, item in enumerate(files):
        if str(item).startswith(('http://', 'https://')):
            files[i] = str(download_map(name, item))
            urls.setdefault(files[i], item)
    given = [Path(path).expanduser().absolute() for path in files]
    paths = [path.resolve(strict=True) for path in given]
    if not paths or len(set(paths)) != len(paths) or any(not path.is_file() for path in paths):
        raise ValueError('supply one or more distinct contact-map files, or a folder of them')
    before = _registered(target, name, paths) if registry is None or target.exists() else None
    # an update keeps the registration's sample names (the paths given now may be links named otherwise)
    names = [before[1][path].name for path in paths] if before else sample_names(given)
    conditions = _labels(paths, conditions, 'condition', str, names)
    replicates = _labels(paths, replicates, 'replicate', int, names)
    pairs = _labels(paths, pairs, 'paired control', str, names)
    batches = _labels(paths, batches, 'batch', str, names)
    for path, control in pairs.items():
        if control not in names or control == names[paths.index(path)]:
            raise ValueError(f'paired control {control!r} of {names[paths.index(path)]} must be another sample of the '
                             f'dataset ({", ".join(names)})')
    if before:      # the same files again: what is not given now keeps its registered value
        old, by_path = before
        assembly = assembly or (old.assembly if str(old.assembly) != 'unknown' else None)
        for path, sample in by_path.items():
            if path not in conditions and sample.condition:
                conditions[path] = sample.condition
            if path not in replicates and sample.record.get('replicate') is not None:
                replicates[path] = sample.record['replicate']

    if any(number < 1 for number in replicates.values()):
        raise ValueError('replicate numbers must be positive')
    from hicrun.fetch import public_url
    urls = _labels(paths, urls, 'url', public_url, names)
    for path, sample in (before[1].items() if before else ()):
        if sample.map_record()[1].get('url'):
            urls.setdefault(path, sample.map_record()[1]['url'])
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
    if assembly:
        _check_assembly(assembly, inspected)
    else:
        inferred = [infer_assembly(*item) for item in inspected]
        present = {build for build in inferred if build}
        if len(present) > 1:
            raise ValueError('maps have different assemblies')
        if present and all(inferred):
            assembly = present.pop()
        elif present:
            assembly = _smart_prompt('Assembly', next(iter(present))) if interactive else next(iter(present))
            messages.append(f'assembly {assembly!r} was not established from every map')
        else:       # not guessed silently: register says so last, with the command that gives it (assembly_fix)
            assembly = _smart_prompt('Assembly', assembly_guess(paths, inspected) or 'unknown') if interactive \
                else 'unknown'

    if names != [path.stem for path in given]:
        messages.append('sample names from the folders that tell the files apart: ' + ', '.join(names))
    if named:
        messages.append('conditions and replicates read from the sample names: ' + '; '.join(
            f'{s} {c} {n}' for s, (c, n) in named.items()) + ' (--condition and --replicate set them instead)')
    samples, found = {}, []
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
        if path in pairs:
            samples[name_in_study]['paired_control'] = pairs[path]
        if path in batches:
            samples[name_in_study]['batch'] = batches[path]
        folder, qc, features = beside(path)
        outputs = pipeline_outputs(path)
        if qc:
            samples[name_in_study]['alignment_stats'] = qc
        if features:
            samples[name_in_study]['files']['features'] = features
        if outputs:
            samples[name_in_study]['pipeline_outputs'] = outputs
        if qc or features or outputs:
            found.append((folder, f'{name_in_study}: ' + '; '.join(
                ([f'pipeline QC {Path(qc["path"]).relative_to(folder)}'] if qc else [])
                + [f'{kind} {", ".join(r for r in features if feature_kind(r)[0] == kind)}'
                   for kind in dict.fromkeys(feature_kind(r)[0] for r in sorted(features, key=_kind_order))]
                + ([f'the pipeline\'s own results {", ".join(f"{k}/" for k in outputs)}'] if outputs else []))))
        if replicate is not None and replicate_kind:
            # what the replicates are is the user's fact: biological ones are each a unit, technical ones share one
            samples[name_in_study]['biological_unit'] = name_in_study if replicate_kind == 'biological' else condition
    if found:
        messages += [f'found in the sample folders under {os.path.commonpath([str(f) for f, _ in found])}, '
                     'registered with the maps:', *[line for _, line in found]]
        if any(r['files'].get('features') for r in samples.values()):
            messages.append(f'these lists are registered as feature files (hic samples {name} --detail gives their '
                            'paths); give a loop list to reference_loops calls={name: path} or loop_strength loops=, a '
                            'domain list to reference_loops domains= or compartment_quartile_classes domains=')
        if any(r.get('pipeline_outputs') for r in samples.values()):
            messages.append(f'the pipeline\'s own results (compartments, insulation, domains) are recorded as folders '
                            f'(hic samples {name} --detail gives their paths): read them as files to set the lab\'s '
                            'results beside the library\'s')
        if any(r.get('alignment_stats') for r in samples.values()):
            messages.append('library_batches prints the pipeline QC (mapping, duplicates, valid pairs; pair orientation '
                            'by distance where pairtools stats carry it) beside the composition it reads from the maps')
    proposal = '' if any(r['condition'] != s for s, r in samples.items()) else replicate_proposal(name, list(samples))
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
    if before:      # an update keeps what the registration holds beyond what register writes (notes, cohorts, ...)
        kept = before[0].record
        for sample, entry in samples.items():
            if sample in (kept.get('samples') or {}):
                old_entry = kept['samples'][sample]
                files_now = {**old_entry.get('files', {}), **entry['files']}
                features = {**(old_entry.get('files', {}).get('features') or {}), **(entry['files'].get('features') or {})}
                if features:
                    files_now['features'] = features
                samples[sample] = {**old_entry, **entry, 'files': files_now}
        record = {**kept, **record, 'samples': samples}
        messages = [_changes(kept, record)]          # exactly what changed, nothing printed as if new
    if proposal:
        messages.append('the sample names read as replicates of fewer conditions; each sample is its own condition now. '
                        'If that grouping is right, register again with (add --replicates biological or technical when '
                        f'the user says which): {proposal}')
    target.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix='.hic-register-', dir=target.parent) as scratch:
        staging = Path(scratch) / target.name
        staging.write_text(yaml.safe_dump(record, sort_keys=False, allow_unicode=True), encoding='utf-8')
        check(data.Dataset(name, staging), inspect=False)
        if before:
            os.replace(staging, target)
        else:
            os.link(staging, target)
    for message in messages:
        print(f'hic register: {message}', file=sys.stderr)
    return target


def _changes(old, new):
    """What registering the same files again changed: the assembly and each sample's condition, replicate, unit,
    paired control, batch, the pipeline's own results, feature files and pipeline QC."""
    said = []
    if old.get('assembly') != new.get('assembly'):
        said.append(f'assembly {old.get("assembly")} -> {new.get("assembly")}')
    for sample, entry in new['samples'].items():
        before = (old.get('samples') or {}).get(sample, {})
        for field in ('condition', 'replicate', 'biological_unit', 'paired_control', 'batch', 'pipeline_outputs'):
            if before.get(field) != entry.get(field):
                was, now = ((', '.join(f'{k}/' for k in v) if isinstance(v, dict) else v)
                            for v in (before.get(field), entry.get(field)))
                said.append(f'{sample} {field} {was} -> {now}')
        for field, now, was in (('feature files', sorted(entry['files'].get('features') or {}),
                                 sorted(before.get('files', {}).get('features') or {})),
                                ('pipeline QC', (entry.get('alignment_stats') or {}).get('path'),
                                 (before.get('alignment_stats') or {}).get('path'))):
            if now != was:
                said.append(f'{sample} {field} {now or "none"} (was {was or "none"})')
    return ('updated the registration of the same files: ' + '; '.join(said) if said else
            'registered already with these files and values: nothing changed')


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
        entries = sample.map_files()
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
        if (args.files or args.assembly or args.condition or args.replicate or args.url or args.replicates
                or args.paired_control or args.batch):
            raise ValueError('--check takes only the name of an existing dataset')
        print(f'OK {check(data.dataset(args.name))}')
    else:
        if len(args.url) == len(args.files) == 1 and args.url[0].startswith(('http://', 'https://')):
            urls = {args.files[0]: args.url[0]}
        else:
            urls = _assignments(args.url, str.partition)
        print(register(args.name, args.files, args.assembly, _assignments(args.condition),
                       _assignments(args.replicate), interactive=sys.stdin.isatty(),
                       urls=urls, replicate_kind=args.replicates, pairs=_assignments(args.paired_control),
                       batches=_assignments(args.batch)), flush=True)
        fix = assembly_fix(data.dataset(args.name))
        if fix:
            print(f'hic register: {fix}', file=sys.stderr)
