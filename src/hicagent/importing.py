"""Import registered interval tables without changing coordinates or source files.

Chromosome names are written as the dataset's matrices spell them (a BED in chr9 against matrices in 9 is imported
as 9); the file's own names stay in source_chrom (source_chrom1/2 for BEDPE) and the renaming is in the object's
derivation (chrom_renamed) and content hash.

external_sets.<name> declares type, adapter, file (path/size/mtime_ns/sha256),
declare (coordinate_system/condition/cell/source/role; assembly when the file's source names it, else left out:
the coordinates are then checked against each candidate assembly, assembly_check; peak sets may add
factor, e.g. CTCF), and options.
options.columns maps canonical column names to source column names. A file whose
first line is data (columns 2 and 3 are integers) is read as headerless BED/BEDPE
without being told: the coordinates are the first columns, the next ones take the
BED names (name, score, strand), further ones keep their position. options.header
true/false overrides the guess; a headerless file may map columns by position
({"chrom": 0, "start": 1, "end": 2}). Named headers are split only on TAB.
options.require lists source columns a row must have a value in to be imported (e.g. [padj] for a DESeq2
results table: rows DESeq2 did not test have padj empty); the file is not changed, the rows left out are
counted in the imported object's rows_left_out fact.
"""
from pathlib import Path
import json
import re
import uuid

import pandas as pd

from . import chromnames
from .dataset import matrix_chroms
from .schema import make_object_id, sha256_file, sha256_json


BED = ['chrom', 'start', 'end']
BEDPE = ['chrom1', 'start1', 'end1', 'chrom2', 'start2', 'end2']
# The one adapter table: each adapter's default type and source coordinate columns. Planning and finding
# read it through default_type / adapter_types; a new kind of external set is added here only.
ADAPTERS = {'loop_bedpe': ('loop_set', BEDPE), 'peak_bed': ('peak_set', BED),
            'boundary_table': ('boundary_set', BED), 'gene_bed': ('gene_set', BED),
            'motif_bed': ('motif_set', BED), 'signal_bedgraph': ('signal_track', BED),
            'processed_table': ('metric_table', [])}
# Other types an adapter may import besides its default (a boundary table may hold TADs).
ALSO_IMPORTS = {'boundary_table': ['tad_set']}


def default_type(adapter):
    """The type an adapter imports when the declaration names none; None for an unknown adapter."""
    return ADAPTERS[adapter][0] if adapter in ADAPTERS else None


def adapter_types(adapter):
    """Every type an adapter can import, its default first."""
    return [ADAPTERS[adapter][0], *ALSO_IMPORTS.get(adapter, [])]
# Required of a caller's declaration. assembly is not: a caller often does not know it, and a value copied from an
# example is worse than none; left out, the set is imported with its assembly unknown and its coordinates are checked
# against the candidate assemblies (assembly_check.fit, said on the run).
DECLARE_FIELDS = ('coordinate_system', 'condition', 'cell', 'source', 'role')
# the optional columns after the coordinates (UCSC BED: 4 name, 5 score, 6 strand; BEDPE: 7 name, 8 score, 9-10 strands)
EXTRA = {tuple(BED): ['name', 'score', 'strand'], tuple(BEDPE): ['name', 'score', 'strand1', 'strand2'], (): []}
SHOWN_ROWS = 5   # rows named in a validation error


def ucsc_lines(path):
    """How many leading lines are UCSC `browser` / `track` lines (a bedGraph from a genome browser session begins with
    them); they are not data and not a header, and are skipped."""
    n = 0
    with open(path) as handle:
        for line in handle:
            if not line.startswith(('browser ', 'track ')):
                break
            n += 1
    return n


def headerless(path, options):
    """options.header when given; otherwise the first line is data when its 2nd and 3rd fields are integers (after the
    UCSC browser / track lines, which are skipped)."""
    if 'header' in options:
        return not options['header']
    with open(path) as handle:
        for _ in range(ucsc_lines(path)):
            handle.readline()
        fields = handle.readline().rstrip('\n').split('\t')
    return len(fields) >= 3 and all(re.fullmatch(r'\s*-?\d+\s*', f) for f in fields[1:3])


def read_source(path, options, coordinates):
    """(frame, columns, problem): the table, the canonical-to-frame column map, and what is wrong with the
    declaration (None when it reads). Headerless: positions in options.columns, or names given in file order
    (fewer names than columns name the first ones), or by default the coordinates first and the BED names after."""
    skip = ucsc_lines(path)
    if not headerless(path, options):
        with open(path) as handle:
            for _ in range(skip):
                handle.readline()
            first = handle.readline().rstrip('\r\n')
        if first.startswith('#'):
            # Juicer's own tables (Arrowhead blocks, HiCCUPS loops): the header line starts with '#', and a second
            # '# juicer_tools version ...' line follows; every '#' line is a comment, the header is the first.
            names = first.lstrip('#').split('\t')
            names = [n if n not in names[:i] else f'{n}.{i}' for i, n in enumerate(names)]   # Arrowhead has two 'score'
            return (pd.read_csv(path, sep='\t', header=None, names=names, skiprows=skip + 1, comment='#'),
                    options.get('columns', {c: c for c in coordinates}), None)
        return pd.read_csv(path, sep='\t', skiprows=skip), options.get('columns', {c: c for c in coordinates}), None
    frame = pd.read_csv(path, sep='\t', header=None, skiprows=skip)
    width, given = frame.shape[1], options.get('columns')
    if given is None:
        names = list(coordinates) + EXTRA[tuple(coordinates)]
        if width < len(coordinates):
            return frame, {}, f'the file without a header has only {width} columns, fewer than the coordinate columns {", ".join(coordinates)}'
        frame.columns = [names[i] if i < len(names) else str(i) for i in range(width)]
        return frame, {c: c for c in coordinates}, None
    values = list(given.values())
    if all(isinstance(v, int) for v in values):
        if max(values, default=0) >= width:
            return frame, given, f'the file without a header has {width} columns (numbers 0–{width - 1}); options.columns uses column number {max(values)}'
        frame.columns = [str(i) for i in range(width)]
        return frame, {k: str(v) for k, v in given.items()}, None
    if len(values) > width:
        return frame, given, f'the file without a header has {width} columns; options.columns gives {len(values)} column names'
    frame.columns = [str(v) for v in values] + [str(i) for i in range(len(values), width)]
    return frame, given, None


def failed_set(error):
    """The declared set an error of declare_sets is about (its where is external_sets.<name>…)."""
    return error['where'][len('external_sets.'):].split('.')[0] if error['where'].startswith('external_sets.') else None


def fold_consequences(import_errors, errors):
    """The compile errors left after a failed declaration: an input that cannot select a set whose declaration
    failed is a consequence, not a second mistake. It is dropped and named once on that set's first error ("then"),
    so the caller fixes the declaration and the rest goes away."""
    failed = {failed_set(e) for e in import_errors}
    kept, follows = [], {}
    for e in errors:
        if e.get('external_set') in failed:
            follows.setdefault(e['external_set'], []).append(e['where'])
        else:
            kept.append(e)
    for name, wheres in follows.items():
        first = next(e for e in import_errors if failed_set(e) == name)
        first['then'] = (f"as a consequence: {', '.join(wheres)} cannot select set {name} (this declaration did not pass, so nothing was imported); "
                         "these go away once the declaration is fixed, nothing else to change.")
    return kept


def declare_sets(declarations, dataset, store):
    """Validate the whole batch before importing into the workspace overlay."""
    from .workspace.store import write_json

    records, errors = {}, []
    for name, declaration in declarations.items():
        where = f'external_sets.{name}'
        declared = declaration.get('declare', {})
        adapter, type_ = declaration.get('adapter'), declaration.get('type')
        options = declaration.get('options', {})
        for field in DECLARE_FIELDS:
            if not declared.get(field):
                errors.append({'where': f'{where}.declare.{field}', 'what': 'required declaration'})
        if differs := assembly_differs(name, declared.get('assembly'), dataset.raw['assembly']):
            errors.append({'where': f'{where}.declare.assembly', 'what': differs,
                           'expected': dataset.raw['assembly'], 'actual': declared['assembly']})
        if adapter not in ADAPTERS:
            errors.append({'where': f'{where}.adapter', 'what': 'unknown adapter',
                           'actual': adapter, 'choices': list(ADAPTERS)})
        elif type_ not in adapter_types(adapter):
            choices = adapter_types(adapter)
            errors.append({'where': f'{where}.type', 'what': 'type and adapter do not match',
                           'actual': type_, 'adapter': adapter, 'choices': choices,
                           'hint': f"adapter {adapter} reads {' or '.join(choices)}; change type to that, or use another adapter ("
                                   + ', '.join(f'{a} → {t[0]}' for a, t in ADAPTERS.items()) + ').'})
        if adapter == 'signal_bedgraph':
            for field in ('sample', 'signal_unit', 'signal_normalization'):
                if not declared.get(field):
                    errors.append({'where': f'{where}.declare.{field}', 'what': 'required processed-signal declaration'})
            if declared.get('coordinate_system') != '0-based-half-open':
                errors.append({'where': f'{where}.declare.coordinate_system', 'what': 'processed signal requires 0-based-half-open'})
        source = declaration.get('path')
        if not source:
            errors.append({'where': f'{where}.path', 'what': 'required file path'})
            continue
        path = Path(source).resolve()
        try:
            stat = path.stat()
            # Hash the actual bytes; the caller never supplies an identity or stat.
            digest = sha256_file(path)
        except OSError as exc:
            errors.append({'where': f'{where}.path', 'what': str(exc), 'actual': source})
            continue
        if adapter not in ADAPTERS:
            continue
        coordinates = ADAPTERS[adapter][1]
        try:
            frame, columns, problem = read_source(path, options, coordinates)
        except (OSError, ValueError, pd.errors.ParserError) as exc:
            errors.append({'where': f'{where}.path', 'what': f'cannot read table: {exc}'})
            continue
        hint = (f"BED without a header (chrom start end [name score strand …]) and BEDPE need no options; the engine recognizes them; "
                f"for another column order, map column numbers with options.columns, e.g. {{\"{coordinates[0]}\": 0, \"{coordinates[1]}\": 1, \"{coordinates[2]}\": 2}}"
                f" (numbers from 0; other columns are kept as they are); with a header write {{standard column name: column name in the file}}.") if coordinates else "Processed table with named columns; options.header=true."
        if problem:
            errors.append({'where': f'{where}.options.columns', 'what': problem, 'hint': hint})
            continue
        missing = [c for c in coordinates if c not in columns]
        absent = [columns[c] for c in coordinates if c in columns and columns[c] not in frame]
        if missing or absent:
            errors.append({'where': f'{where}.columns', 'what': 'missing coordinate columns',
                           'missing': missing + absent, 'hint': f"the file's columns are {list(map(str, frame.columns))[:12]}; {hint}"})
            continue   # the mapping is off: the values of the other columns are checked once it is fixed
        for column in coordinates:
            if column not in columns or columns[column] not in frame:
                continue
            values = frame[columns[column]]
            if column.startswith('chrom'):
                invalid = values.isna() | values.astype(str).str.strip().eq('')
            else:
                numeric = pd.to_numeric(values, errors='coerce')
                invalid = numeric.isna() | numeric.mod(1).ne(0)
            if invalid.any():
                rows = frame.index[invalid]
                errors.append({'where': f'{where}.columns.{columns[column]}',
                               'what': 'expected chromosome names' if column.startswith('chrom') else 'expected integer coordinates',
                               'rows': [int(r) for r in rows[:SHOWN_ROWS]], 'n_rows': len(rows),
                               'example': {str(k): str(v) for k, v in frame.loc[rows[0]].items()},
                               'hint': hint + ' The other coordinate columns are checked once this one is fixed (when the mapping is off, the later columns are usually off too).'})
                break
        records[name] = {'type': type_, 'adapter': adapter, 'declare': dict(declared), 'options': options,
                         'file': {'path': str(path), 'size': stat.st_size, 'mtime_ns': stat.st_mtime_ns,
                                  'sha256': digest}}
    if errors:
        return [], errors
    imported = []
    for name, record in records.items():
        try:
            oid = import_set(name, record, store, dataset.name, spelling=matrix_chroms(dataset),
                             assembly=dataset.raw['assembly'], candidates=getattr(dataset, 'assembly_check', None))
        except ValueError as exc:   # coordinates past the matrices' chromosome ends
            return [], [{'where': f'external_sets.{name}.path', 'what': str(exc)}]
        # A relocated byte-identical source has the same object ID. Refresh only
        # provenance so file checks use the file explicitly declared for this run.
        identity = store.get(oid)
        identity['provenance'].update(external_set=name, source_files=[record['file']])
        store.rewrite(identity)
        imported.append({'name': name, 'object_id': oid, 'type': record['type'],
                         'sha256': record['file']['sha256'], 'select': {'external_sets': [name]}})
    overlay = store.root / 'external_sets.json'
    existing = json.loads(overlay.read_text()) if overlay.exists() else {}
    write_json(overlay, {**existing, **records})
    dataset.external_sets.update(records)
    return imported, []


def plan_import(path, declare, options, adapter, type_=None):
    """Read by named columns; return coordinates and unchanged extra columns."""
    own, coordinates = ADAPTERS[adapter]
    type_ = type_ or own
    if type_ not in adapter_types(adapter):
        raise ValueError(f'{adapter} cannot import {type_}')
    frame, columns, problem = read_source(path, options, coordinates)
    if problem:
        raise ValueError(problem)
    # Preserve source row order/IDs and ancillary measurements such as centroids.
    frame.insert(0, 'source_row', range(len(frame)))
    required = list(options.get('require') or [])
    absent = [c for c in required if c not in frame]
    if absent:
        raise ValueError(f'columns in options.require are not in the file: {absent}; the file\'s columns: {list(frame.columns[1:])}')
    total = len(frame)
    if required:
        frame = frame.loc[frame[required].notna().all(axis=1)].reset_index(drop=True)
    if not coordinates:
        return type_, frame.drop(columns=['source_row']), pd.DataFrame(index=frame.index)
    selected = [columns[c] for c in coordinates]
    table = frame[selected].set_axis(coordinates, axis=1).copy()
    for column in coordinates:
        table[column] = table[column].astype(str if column.startswith('chrom') else 'int64')
    side = frame.drop(columns=selected).copy()
    if adapter == 'signal_bedgraph':
        source_value = columns.get('value', 'name' if headerless(path, options) else 'value')
        if source_value not in side:
            raise ValueError('processed signal needs a value column (or options.columns.value)')
        side = side.rename(columns={source_value: 'value'})
        side['value'] = pd.to_numeric(side.value, errors='raise')
        if side.value.isin([float('inf'), float('-inf')]).any():
            raise ValueError('processed signal values must be finite or missing')
    side.attrs['rows_left_out'] = total - len(frame)
    return type_, table, side


def respell(table, spelling):
    """(table, mapping): the chromosome columns renamed to spelling ({name: length} of the dataset's matrices; chr9 /
    9, chrX / X as hicagent/chromnames), the original names kept in source_<column> when anything was renamed.
    mapping is {file name: matrix name}, {} when nothing changes."""
    columns = [c for c in table.columns if c in ('chrom', 'chrom1', 'chrom2')]
    names = list(dict.fromkeys(n for c in columns for n in table[c]))
    mapping = chromnames.rename(names, spelling) if spelling else {}
    if not mapping:
        return table, {}
    table = table.copy()
    for c in columns:
        table['source_' + c] = table[c]
        table[c] = table[c].map(lambda n: mapping.get(n, n))
    return table, dict(sorted(mapping.items()))


def rows_off_matrices(table, spelling):
    """{chromosome: {'rows': n, 'matrices_spell_it': [names]}} for the table's chromosomes (after respell) that the
    dataset's matrices do not have; {} without a spelling. Such rows can never overlap anything a matrix gives; most
    are expected (chrY peaks against a matrix without Y, unplaced contigs), but a name the matrices have under another,
    unmatched spelling (a BED's chrM against b37 MT: no length on the file side to tell hg19 chrM from rCRS) would
    silently give 0 overlaps on that chromosome, so it is named with the matrices' spelling."""
    if not spelling:
        return {}
    columns = [c for c in table.columns if c in ('chrom', 'chrom1', 'chrom2')]
    counts = pd.concat([table[c].astype(str) for c in columns]).value_counts() if columns else pd.Series(dtype=int)
    by_key = {}
    for t in spelling:
        by_key.setdefault(chromnames.key(t), []).append(str(t))
    return {str(c): {'rows': int(n), 'matrices_spell_it': by_key.get(chromnames.key(c), [])}
            for c, n in sorted(counts.items()) if c not in spelling}


def assembly_differs(name, declared, matrices):
    """The error of a set declaring an assembly other than the matrices' (None when they agree or one is not known):
    both versions and the two ways out. Coordinates are never converted, so computing on would compare positions of
    two genomes."""
    if not declared or not matrices or str(declared).lower() == str(matrices).lower():
        return None
    return (f'external_sets.{name}: the declared genome assembly is {declared}, the matrices are {matrices}; coordinates are '
            f'not converted, and positions on two assemblies cannot be computed together. To fix: if the file is in fact '
            f'{matrices}, change declare.assembly to {matrices}; if unsure which it is, remove declare.assembly and it is '
            f'imported with its assembly unknown (computed as usual; its coordinates are checked against each candidate '
            f'assembly\'s chromosome lengths and RefSeq TSSs, and the run says which they fit); if the file really is '
            f'{declared}, liftOver it to {matrices} first and register that.')


def past_chrom_end(table, spelling):
    """(beyond, overhang) against the matrices' chromosome lengths (spelling, after respell): rows whose start lies at or
    past the chromosome's end (beyond: no position of the matrices can hold them; the file's coordinates are not this
    matrix's genome, or shifted), and rows that only end past it ({chromosome: {'rows', 'length', 'max_end'}}; peak
    callers write such ends at chromosome ends, which the ENCODE pipelines clip with UCSC bedClip). beyond is
    [(chromosome, rows, length, furthest start)]. BEDPE: either anchor. Chromosomes the matrices lack are
    rows_off_matrices, not here."""
    beyond, overhang = {}, {}
    for chrom, start, end in (('chrom', 'start', 'end'), ('chrom1', 'start1', 'end1'), ('chrom2', 'start2', 'end2')):
        if chrom not in table:
            continue
        length = table[chrom].map(spelling)
        known = length.notna()
        for kind, mask, at in ((beyond, known & (table[start] >= length), start),
                               (overhang, known & (table[start] < length) & (table[end] > length), end)):
            for c, group in table.loc[mask].groupby(chrom):
                entry = kind.setdefault(str(c), {'rows': 0, 'length': int(spelling[c]), 'max': 0})
                entry['rows'] += len(group)
                entry['max'] = max(entry['max'], int(group[at].max()))
    overhang = {c: {'rows': e['rows'], 'length': e['length'], 'max_end': e['max']} for c, e in sorted(overhang.items())}
    return [(c, e['rows'], e['length'], e['max']) for c, e in sorted(beyond.items())], overhang


def read_as_matrices(evidence, assembly):
    """Whether the coordinates check (assembly_check.fit) places a set on the matrices' assembly: it names it, and
    the rows fit its chromosome lengths."""
    return bool(evidence and assembly and evidence.get('likely') == assembly
                and evidence.get('candidates', {}).get(assembly, {}).get('fits_lengths', True))


def coordinate_notes(identity, assembly):
    """What a run says about an imported set's coordinates (assembly: the dataset's), as [{note, agrees?}]: its
    assembly not declared, or rows ending past a chromosome end (an assembly other than the declared one stops the
    import: assembly_differs; rows starting past an end are the compile-time assembly stop's when the coordinates fit
    another assembly, else stop the import: past_chrom_end). agrees: the assembly was not declared and the coordinates
    check reads them as the matrices' (said as a fact, not as something to check). [] when none applies. Said, not
    refused: the set is used as imported."""
    from .assembly_check import sentence

    facts, notes = identity.get('facts', {}), []
    evidence = facts.get('assembly_fit', {}).get('value')
    if 'reference' in identity.get('unknown', {}):
        if read_as_matrices(evidence, assembly):
            notes.append({'note': f"the registration names no genome assembly; the coordinates are read as {assembly}, "
                                  f"the matrices' assembly ({sentence(evidence)})", 'agrees': True})
        else:
            notes.append({'note': f'the registration names no genome assembly (the matrices are {assembly}); coordinates '
                                  'used as given' + (f'; {sentence(evidence)}' if sentence(evidence) else
                                                     ', not checked to be the same assembly')})
    elif said := sentence(evidence, declared=facts.get('reference', {}).get('value', {}).get('assembly')):
        notes.append({'note': said})
    if over := facts.get('rows_past_chrom_end', {}).get('value'):
        notes.append({'note': 'rows end past a chromosome end of the matrices (' + '; '.join(
            f"{c} length {e['length']:,}, {e['rows']} row{'s' if e['rows'] != 1 else ''}, furthest to {e['max_end']:,}"
            for c, e in over.items())
            + '); peak callers often do this at chromosome ends (the ENCODE pipeline clips them with bedClip), or the '
              'coordinates are not on this assembly'})
    return notes


def import_set(name, record, store, dataset, spelling=None, assembly=None, candidates=None):
    """Import one declared set. spelling: {name: length} of the dataset's matrices; the file's chromosome names are
    written in it (the original names stay in source_chrom), and the renaming enters the derivation and the content
    hash. Without spelling (or when every name already matches) the coordinates are unchanged. candidates: the asset
    set's candidate assemblies (assembly_check.load_candidates); the coordinates are checked against each
    (assembly_check.fit) and the evidence kept as the fact assembly_fit, and named when rows start past an end."""
    file, declared = record['file'], dict(record['declare'])
    # A registry that does not name the assembly imports the set with its reference unknown (checks report it unchecked).
    for field in ('coordinate_system', 'condition', 'cell', 'source', 'role'):
        if field not in declared:
            raise ValueError(f'external_sets.{name}.declare.{field} is required')
    if differs := assembly_differs(name, declared.get('assembly'), assembly):
        raise ValueError(differs)
    adapter, options = record['adapter'], record.get('options', {})
    type_ = record.get('type', ADAPTERS[adapter][0])
    source_hash = 'sha256:' + file['sha256'].removeprefix('sha256:')
    type_, table, side = plan_import(file['path'], declared, options, adapter, type_)
    table, renamed = respell(table, spelling)
    beyond, overhang = past_chrom_end(table, spelling or {})
    evidence = None
    if candidates and ADAPTERS[adapter][1]:
        from .assembly_check import fit
        evidence = fit(table, candidates, assembly)
    # rows starting past a chromosome end of the matrices, on coordinates the check places on another assembly whose
    # lengths they fit: imported, so the compile-time assembly stop names the assembly they fit (compiler.assembly_mismatch;
    # accept=["assembly"] does not take such rows); otherwise the import stops here
    elsewhere = bool(evidence) and evidence.get('likely') not in (None, assembly) \
        and evidence['candidates'].get(evidence['likely'], {}).get('fits_lengths')
    if beyond and not elsewhere:
        fits = [a for a, c in (evidence or {}).get('candidates', {}).items() if c['fits_lengths']]
        raise ValueError(
            f'external_sets.{name}: {sum(b[1] for b in beyond)} rows start past a chromosome end of the matrices ('
            + '; '.join(f"{c} length {length:,}, {n} row{'s' if n != 1 else ''}, furthest start {furthest:,}"
                        for c, n, length, furthest in beyond)
            + '). Check the coordinates and the genome assembly first: this file\'s coordinates are most likely not on '
            f"the matrices' assembly (the registration says {declared.get('assembly') or 'none'}), or are shifted as a "
            'whole; use a file on the matrices\' assembly, or liftOver it first.'
            + ((' The rows fit the chromosome lengths of ' + (', '.join(fits) or 'none') + ' of the candidate assemblies ('
                + ', '.join(evidence['candidates']) + ')' + (f"; known loci point to {evidence['likely']}"
                                                              if evidence.get('likely') else '') + '.')
               if evidence else ''))
    content_hash = sha256_json([source_hash, adapter, type_, options] + ([{'chrom_renamed': renamed}] if renamed else []))
    derivation = {'external': True, 'method': adapter, 'coordinate_system': declared['coordinate_system'],
                  'options': options, 'coordinate_operation': 'unchanged'}
    if renamed:
        derivation.update(coordinate_operation="chromosomes renamed to the matrices' spelling (coordinates unchanged)",
                          chrom_renamed=renamed,
                          original_names_columns=[c for c in table.columns if c.startswith('source_chrom')])
    oid = make_object_id(type_, content_hash, derivation, declared)
    target = store.root / 'objects' / oid
    if (target / 'identity.json').exists():
        return oid
    stat = Path(file['path']).stat()
    if (stat.st_size, stat.st_mtime_ns) != (file['size'], file['mtime_ns']):
        raise ValueError(f'external_sets.{name}: file does not match its registration: {file["path"]}')
    stage = store.root / 'imports' / uuid.uuid4().hex
    stage.mkdir(parents=True)
    table.to_parquet(stage / 'coordinates.parquet', index=False)
    side.to_parquet(stage / 'annotations.parquet', index=False)
    facts = {k: {'value': v, 'source': 'declared'} for k, v in declared.items()}
    unknown = {}
    if declared.get('assembly'):
        facts['reference'] = {'value': {'assembly': declared['assembly']}, 'source': 'declared'}
    else:
        unknown['reference'] = ('the registration names no genome assembly; coordinates are imported as given, '
                              'not checked against the assembly of the matrices')
    facts['derivation'] = {'value': derivation, 'source': 'data'}
    facts['called_on'] = {'value': [{k: declared[k] for k in ('condition', 'cell', 'source')}],
                          'source': 'declared'}
    facts['row_count'] = {'value': len(table), 'source': 'data'}
    if overhang:
        facts['rows_past_chrom_end'] = {'value': overhang, 'source': 'data'}
    if beyond:
        facts['rows_start_past_chrom_end'] = {'value': [{'chrom': c, 'rows': n, 'length': length, 'furthest_start': far}
                                                        for c, n, length, far in beyond], 'source': 'data'}
    if evidence:
        facts['assembly_fit'] = {'value': evidence, 'source': 'data'}
    if off := rows_off_matrices(table, spelling):
        facts['rows_off_matrices'] = {'value': off, 'source': 'data'}
    if options.get('require'):
        facts['rows_left_out'] = {'value': side.attrs['rows_left_out'], 'source': 'data'}
    identity = {'format': 1, 'object_id': oid, 'type': type_,
                'content': {'hash': content_hash, 'files': [
                    {'path': 'data/' + p.name, 'hash': sha256_file(p)}
                    for p in (stage / 'coordinates.parquet', stage / 'annotations.parquet')]},
                'facts': facts, 'unknown': unknown,
                'provenance': {'kind': 'dataset', 'dataset': dataset, 'external_set': name,
                               'source_files': [file]},
                'label': {'origin': 'dataset', 'checks': None}}
    return store.register(identity, stage)
