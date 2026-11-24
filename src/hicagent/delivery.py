"""Publish caller files while retaining files written or edited by the caller."""
import io
import json
from pathlib import Path
import shutil

from .schema import sha256_file
from .workspace.store import write_json, write_text


def directory(name):
    """result/<run folder>/<step directory> of a delivered file (files directly in a run folder:
    that folder)."""
    parts = Path(name).parts
    return str(Path(*parts[:3])) if len(parts) > 3 else str(Path(name).parent)


def known_files(store, destination):
    """Digests earlier deliveries wrote to destination, and the (name, size, mtime_ns)
    each such file had when its delivery finished."""
    known, stats = {}, {}
    for path in sorted((store.root / 'runs').glob('*/delivery-files.json')):
        previous = json.loads(path.read_text())
        if previous['directory'] == str(destination):
            for name, digest in previous['files'].items():
                known.setdefault(name, set()).add(digest)
            written = path.stat().st_mtime_ns
            for name, (size, mtime_ns) in previous.get('stats', {}).items():
                # As with git's racy-clean entries: a file stamped in the same clock tick
                # as the ledger could still have been edited unnoticed, so it is read again.
                if mtime_ns < written:
                    stats[name, size, mtime_ns] = previous['files'][name]
    return known, stats


def file_digest(path, name, stats):
    """sha256 of a delivered file; one left untouched since its delivery is not read again."""
    stat = path.stat()
    return stats.get((name, stat.st_size, stat.st_mtime_ns)) or sha256_file(path)


def file_stats(destination, names):
    return {name: [stat.st_size, stat.st_mtime_ns]
            for name in names for stat in [(destination / name).stat()]}


class DeliveryCollision(ValueError):
    """Several jobs of one step wrote different contents to one delivered file name: delivering would keep
    only the last one. clashes: delivered name -> {object_id: sha256}."""

    def __init__(self, receipt, clashes, store):
        jobs = {oid: row for row in receipt['steps'] for oid in row.get('outputs', [])}
        lines = []
        for name, ids in sorted(clashes.items()):
            writers = []
            for oid in ids:
                row = jobs.get(oid, {})
                sample = store.get(oid).get('facts', {}).get('sample', {}).get('value')
                writers.append(f"step {row.get('id', '?')} job {row.get('job', '?')}"
                               + (f" (sample {sample}, object {oid})" if sample else f" (object {oid})"))
            lines.append(f"{name}: {'; '.join(writers)}")
        super().__init__(f"{len(clashes)} delivered files were written with different contents by several jobs of the same step; "
                         "the delivery can keep only one of them: " + ' | '.join(lines))
        steps = sorted({jobs.get(oid, {}).get('id', '?') for ids in clashes.values() for oid in ids})
        self.hint = (f"The jobs of step {', '.join(steps)} wrote files of the same name under result/. Have each job write to its own "
                     "subdirectory (e.g. result/<step>/<sample>/table.tsv); the delivery merges same-named tables in subdirectories "
                     "into one long table. Then run again; unchanged computations are reused.")


class DeliveryDeclarationError(ValueError):
    """A completed producing step left an active table declaration without its file."""

    hint = ("The result was declared by the library but its file is missing. "
            "Check the producing step and delivery paths in the receipt.")


class Delivery:
    def __init__(self, store, destination):
        self.destination = destination
        self.known, self.stats = known_files(store, destination)
        self.written = set()
        self.path = destination / 'result'
        self.info = {'files': {}, 'preserved_files': []}

    def target(self, path):
        self.path = path
        name = str(path.relative_to(self.destination))
        self.existing = None
        if name not in self.written and path.is_file():
            self.existing = file_digest(path, name, self.stats)
            if self.existing not in self.known.get(name, set()):
                preserved = self.info['preserved_files']
                if name not in preserved:
                    preserved.append(name)
                    preserved.sort()
                return False
        self.written.add(name)
        return True

    def copy(self, source, target, digest):
        """digest is the source's registered sha256; an earlier delivery's identical file is kept."""
        if not self.target(target):
            return False
        if self.existing != digest:
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(source, target)
        return True

    def write_json(self, path, value):
        if not self.target(path):
            return False
        write_json(path, value)
        return True

    def write_text(self, path, text):
        if not self.target(path):
            return False
        write_text(path, text)
        return True


def folder(store, destination, base, request):
    """(result/<base> for this run, why earlier candidates were passed over). A folder is reused only by the same
    request of this workspace and only while it holds nothing that would be kept instead of this run's files:
    an earlier delivery of a different request keeps its folder, as does one another workspace's engine wrote
    (its receipt.json or index.json names a run this store does not have), or one whose engine files the
    caller changed. This run then takes base-2, base-3, ... Files the caller added (notes, a README) stay."""
    request = json.loads(json.dumps(request, default=str))
    taken = {}
    for path in (store.root / 'runs').glob('*/delivery-files.json'):
        previous = json.loads(path.read_text())
        if previous['directory'] == str(destination) and previous.get('folder'):
            taken[previous['folder']] = previous['request']
    known, stats = known_files(store, destination)
    name, n, passed = 'result/' + base, 1, []
    while True:
        why = 'another request' if name in taken and taken[name] != request else held(store, destination, name, known, stats)
        if not why:
            return name, passed
        passed.append(f'{name}: {why}')
        n += 1
        name = f'result/{base}-{n}'


def delivered_elsewhere(store, top):
    """The run of another workspace whose engine delivered into folder `top` (its receipt.json or an index.json
    names a run this store does not have), or None."""
    for path in [top / 'receipt.json', *sorted(top.rglob('index.json'))]:
        run = path.is_file() and json.loads(path.read_text()).get('run_id')
        if run and not (store.root / 'runs' / run).is_dir():
            return run
    return None


def held(store, destination, name, known, stats):
    """Why delivering into folder `name` would keep files that are not this run's, or None."""
    top = destination / name
    if not top.is_dir():
        return None
    run = delivered_elsewhere(store, top)
    if run:
        return f'another workspace delivered there ({run})'
    changed = sorted(file for file in known if file.startswith(name + '/') and (destination / file).is_file()
                     and file_digest(destination / file, file, stats) not in known[file])
    if changed:
        return 'files of an earlier delivery were changed: ' + ', '.join(changed[:5]) + (' ...' if len(changed) > 5 else '')
    return None


def _table(path):
    import pandas as pd
    if path.suffix == '.parquet':
        frame = pd.read_parquet(path)
        # Same text form as the operators' own TSV copies (assets/operators/_common.write_table).
        return pd.read_csv(io.StringIO(frame.to_csv(sep='\t', index=False, na_rep='NaN', float_format='%.17g')),
                           sep='\t', dtype=str, keep_default_na=False, na_filter=False)
    return pd.read_csv(path, sep='\t', dtype=str, keep_default_na=False, na_filter=False)


# Fixed-meaning identity columns that assets write into their tables (asset-semantics COLUMNS.md).
IDENTITY_COLUMNS = ('branch', 'analysis', 'depth_seed', 'window_bp', 'tolerance_bp', 'flank_bp', 'low_bp', 'high_bp',
                    'feature_kind', 'sample', 'condition')
# Columns only some tables of one kind carry, at the end of the table: where a registered feature set comes from (the
# dataset registry's caller, resolution and file; feature_summary writes them only for those rows). Tables that differ
# in them alone merge, the other parts blank there. positions_from: which control replicate's calls are the positions
# (the per-sample insulation numbers a range-over-conditions reading takes); the same reading of the other quantities has none.
OPTIONAL_COLUMNS = ('annotation_caller', 'annotation_resolution_bp', 'annotation_file', 'positions_from')
# Values of `branch` other than main (COLUMNS.md): a step inside an include alias or a for_values block of
# that name is on that branch.
BRANCHES = ('depth_baseline', 'depth')


def path_identity(labels):
    """branch and depth_seed of one expanded step from where it sits (compiled['labels'][step id]), not
    from label parameters: the innermost enclosing include alias or block id named a branch; else depth when
    the step is on a seeded draw (inside an include that binds `seed`, or reading what one made); else main.
    On the depth branch, depth_seed is the value its sweep bound to `seed`, or the draw's seed."""
    branch = next((name for name in reversed(labels['scope']) if name in BRANCHES),
                  'depth' if 'drawn' in labels else 'main')
    columns = {'branch': branch}
    seed = labels['bound'].get('seed', labels.get('drawn'))
    if branch == 'depth' and seed is not None:
        columns['depth_seed'] = int(seed)
    return columns


def _identified(members, frames):
    """True when the tables' own identity columns already tell the merged files apart: every non-empty
    file has a distinct tuple of identity values constant within it (then no `subset` is added)."""
    columns = [c for c in IDENTITY_COLUMNS if all(c in f for f in frames)]
    seen = set()
    for m, frame in zip(members, frames):
        if frame.empty:
            continue
        constant = tuple((c, frame[c].iloc[0]) for c in columns if frame[c].nunique() == 1)
        key = (constant, m['sample'] if m['sample'] and not m.get('in_table') else None)
        if not constant or key in seen:
            return False
        seen.add(key)
    return True


def result_table_base(path, exact_tables):
    """The directory under result/ where a staged table is delivered."""
    if path.suffix in ('.tsv', '.parquet') and path.with_suffix('.tsv').as_posix() in exact_tables:
        return path.parent
    return Path(path.parts[0]) if len(path.parts) > 1 else Path()


def reshape(planned):
    """Caller-facing shape of a delivery: tables only as TSV (Parquet stays in the engine store and
    index.json points to it; a Parquet-only table is written out as TSV), and the TSVs a step spread
    over subdirectories (per sample, per relation, per window, ...) merged into one long table per
    file name at the step's directory. The tables' own identity columns (IDENTITY_COLUMNS: branch,
    window_bp, tolerance_bp, sample, ...) tell the parts apart; only when they do not is a `subset`
    column (the remaining subdirectory path) added, and a `sample` column (with that sample's `condition`, unless the
    table has one) when the path names one.
    Filtering on these columns gives each original table back cell for cell (columns a part lacks
    are left empty).

    planned: name -> dict(source, digest, info, base, sample, condition). base is the directory whose
    subdirectories are merged (None: delivered as is). Returns name -> dict(info, source, digest)
    or dict(info, text); merged or converted tables list their sources in info['parts']."""
    import pandas as pd

    def parquet(name):
        sibling = planned.get(Path(name).with_suffix('.parquet').as_posix())
        return {'parquet': str(sibling['source'])} if sibling else {}
    final, groups = {}, {}
    for name, item in planned.items():
        path = Path(name)
        if path.suffix == '.parquet' and path.with_suffix('.tsv').as_posix() in planned:
            continue
        if path.suffix not in ('.tsv', '.parquet'):
            final[name] = item
            continue
        if item['base'] is None and path.suffix == '.tsv':
            final[name] = dict(item, info=dict(item['info'], **parquet(name)))
            continue
        base = Path(item['base'] or path.parent)
        original = list(path.parent.relative_to(base).parts)
        within, sample = original, item['sample']
        if sample:
            within = [p for p in original if p not in (sample, item['info']['object_id'])]
            within = [p[:-len(sample) - 1] if p.endswith('_' + sample) else p for p in within]
            sample = sample if within != original else None
        key = (base / path.with_suffix('.tsv').name).as_posix()
        groups.setdefault(key, []).append(dict(item, name=name, base=base, subset='/'.join(within), sample=sample,
                                               path='/'.join(original)))
    for key, members in list(groups.items()):
        if len(members) == 1 and members[0]['name'] == key:
            final[key] = dict(members[0], info=dict(members[0]['info'], **parquet(key)))
            continue
        frames = [_table(Path(m['source'])) for m in members]
        # Files that differ only by which identity columns apply (a dimension present in some) merge
        # with that column blank elsewhere.
        plain = lambda f: tuple(c for c in f.columns if c not in IDENTITY_COLUMNS and c not in OPTIONAL_COLUMNS)
        if len({plain(f) for f in frames}) == 1:
            union = [c for c in IDENTITY_COLUMNS if any(c in f for f in frames)]
            optional = [c for c in OPTIONAL_COLUMNS if any(c in f for f in frames)]
            rest = list(plain(frames[0]))
            # ... and so do files whose columns are the same in another order (an operator puts an identity column
            # it adds in front, one its input already carries where the input has it)
            if any(c not in f for f in frames for c in union + optional) or len({tuple(f.columns) for f in frames}) > 1:
                order = [c for c in IDENTITY_COLUMNS if c in union and c not in ('sample', 'condition')]
                frames = [f.reindex(columns=order + [c for c in f.columns if c not in order]).reindex(
                    columns=order + [c for c in union + rest if c not in order] + optional, fill_value='') for f in frames]
        if len({tuple(f.columns) for f in frames}) != 1:
            # Same file name, different tables: each stays where the step put it.
            for m, frame in zip(members, frames):
                name = Path(m['name']).with_suffix('.tsv').as_posix()
                if name == m['name']:
                    final[name] = dict(m, info=dict(m['info'], **parquet(name)))
                else:
                    final[name] = dict(text=frame.to_csv(sep='\t', index=False, lineterminator='\n'), info=dict(
                        m['info'], parts=[dict(file=Path(m['name']).name, rows={}, n_rows=len(frame), object_id=m['info']['object_id'],
                                               sha256=m['digest'], parquet=str(m['source']))]))
            continue
        columns = list(frames[0].columns)
        for m, frame in zip(members, frames):
            # A table that already has a sample column keeps it as is; when its rows name another
            # sample than the path does (e.g. the reference side of a relation), the path stays in subset.
            m['in_table'] = bool(m['sample']) and 'sample' in columns
            if m['in_table'] and not set(frame['sample']) <= {m['sample']}:
                m['subset'] = m['path']
        extra = (['subset'] if any(m['subset'] for m in members) and not _identified(members, frames) else []) + \
                (['sample'] if any(m['sample'] and not m['in_table'] for m in members) else [])
        # A sample column the delivery adds comes with that sample's condition (as the operators' own tables have it).
        extra += ['condition'] if 'sample' in extra and 'condition' not in columns and any(
            m.get('condition') for m in members) else []
        if set(extra) & set(columns):
            raise ValueError(f'{key}: the table already has the columns {sorted(set(extra) & set(columns))}; '
                             'cannot add them as distinguishing columns')
        keys = [(m['subset'] if 'subset' in extra else None, m['sample'], i if 'subset' not in extra else 0)
                for i, m in enumerate(members)]
        if len(set(keys)) != len(keys):
            raise ValueError(f'{key}: after merging the subdirectories, the distinguishing columns repeat values: {keys}')
        fill = lambda c, m: (m['subset'] if c == 'subset' else (m['sample'] or '') if c == 'sample' else
                             (m.get('condition') or '') if m['sample'] else '')
        merged = pd.concat([frame.assign(**{c: fill(c, m) for c in extra})[extra + columns]
                            for m, frame in zip(members, frames)], ignore_index=True)
        parts = [dict(file=Path(m['name']).relative_to(m['base']).as_posix(),
                      rows={**({'subset': m['subset']} if 'subset' in extra else {}),
                            **({'sample': m['sample']} if m['sample'] else {})},
                      n_rows=len(frame), object_id=m['info']['object_id'], sha256=m['digest'],
                      parquet=str(m['source']) if m['name'].endswith('.parquet') else parquet(m['name']).get('parquet'))
                 for m, frame in zip(members, frames)]
        inputs = {}
        for m in members:
            for slot, ids in m['info']['inputs'].items():
                inputs[slot] = list(dict.fromkeys(inputs.get(slot, []) + ids))
        final[key] = dict(text=merged.to_csv(sep='\t', index=False, lineterminator='\n'),
                          info=dict(members[0]['info'], inputs=inputs, parts=parts, added_columns=extra))
    return final


def declared_table_paths(receipt, store, exact_tables=()):
    """Index recorded files by their actual path and by the operator's logical table name."""
    from collections import defaultdict

    folder = Path(receipt['delivery_folder'])
    steps = {step['id']: step for step in receipt.get('expanded') or []}
    delivered = (receipt.get('delivery_info') or {}).get('files') or {}
    files = {**(receipt.get('empty_delivery_tables') or {}), **delivered}
    actual, aliases, nested = set(), defaultdict(list), defaultdict(list)
    for name, info in files.items():
        path = Path(name)
        if path.suffix != '.tsv' or info.get('source') == 'engine_record':
            continue
        parts = path.relative_to(folder).parts
        actual.add(name)
        if Path(*parts).as_posix() in exact_tables:
            continue  # An explicitly declared nested table has its own declaration.
        if len(parts) >= 2:
            nested[(parts[0], parts[-1])].append(name)
        step = steps.get(info.get('step')) or {}
        params = step.get('params') or {}
        for scope in {info.get('operator'), info.get('step'), params.get('result_key')} - {None, ''}:
            aliases[(scope, parts[-1])].append(name)
    omitted = receipt.get('not_produced') or {}
    source_files = {}

    def source_table(name):
        info = files[name]
        source = info.get('source_object_id') or info.get('object_id')
        if source not in source_files:
            source_files[source] = store.get(source)['content']['files']
        contents = source_files[source]
        basename = Path(name).name
        matching = [f for f in contents if Path(f['path']).with_suffix('.tsv').name == basename]
        if not matching:
            return False, None
        return matching[0] == contents[0], tuple(sorted(f['hash'] for f in matching))

    def resolve(item):
        table = Path(item['table'])
        exact = (folder / table).as_posix()
        if len(table.parts) != 2:
            return [exact] if exact in actual or exact in omitted else []
        key = table.parts
        direct = nested.get(key) or []
        candidates = sorted(direct or aliases.get(key) or ())
        if exact in omitted and exact not in candidates:
            candidates.append(exact)
        # A multi-port object can retain sibling files as well as its own primary output.
        # Keep the primary port when the same source table was delivered through two ports.
        if not direct and len(candidates) > 1:
            sources = {name: source_table(name) for name in candidates if name in files}
            primary_digests = {digests for primary, digests in sources.values() if primary}
            candidates = [name for name in candidates
                          if name not in sources or sources[name][0] or sources[name][1] not in primary_digests]
        return candidates

    return resolve
