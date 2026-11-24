"""Import registered interval tables into canonical BED coordinates without changing source files.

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

gene_gtf imports GTF or GFF3 features as gene_set intervals. The input uses 1-based closed coordinates; the
imported intervals are 0-based half-open. options.feature (default gene) selects the rows, options.id_attribute
(default gene_id) selects the key, and options.attributes lists extra columns to preserve.

A bigWig (adapter signal_bigwig) is not read into a table: the import reads only its header (the chromosome names and
lengths), renames them to the matrices' spelling (with both lengths known), compares the lengths with each candidate
assembly (assembly_check.fit_lengths), and registers the file itself as the signal track's payload (content.external,
as a .hic is). The operators that average a signal read it at the intervals they need, with pyBigWig in a registered
image (bin_signal), so a genome-wide track is never dumped.
"""
from collections import Counter
import gzip
from pathlib import Path
import json
import re
import struct
import uuid
from urllib.parse import unquote

import pandas as pd

from . import chromnames
from . import contract
from .schema import make_object_id, sha256_file, sha256_json
from .schema.file_facts import FileRecordError, file_record, is_file_fact


BED = ['chrom', 'start', 'end']
BEDPE = ['chrom1', 'start1', 'end1', 'chrom2', 'start2', 'end2']
# The one adapter table: each adapter's default type and source coordinate columns. Planning and finding
# read it through default_type / adapter_types; a new kind of external set is added here only.
ADAPTERS = {'loop_bedpe': ('loop_set', BEDPE), 'peak_bed': ('peak_set', BED),
            'boundary_table': ('boundary_set', BED), 'gene_bed': ('gene_set', BED), 'gene_gtf': ('gene_set', BED),
            'motif_bed': ('motif_set', BED), 'signal_bedgraph': ('signal_track', BED),
            'signal_bigwig': ('signal_track', BED), 'processed_table': ('metric_table', [])}
# Adapters of processed signal: the declaration names the sample, unit and normalization, in 0-based half-open.
SIGNAL_ADAPTERS = ('signal_bedgraph', 'signal_bigwig')
# Adapters whose file is registered as it is (read by the operators), not imported into a table.
FILE_ADAPTERS = ('signal_bigwig',)
# Other types an adapter may import besides its default (a boundary table may hold TADs).
ALSO_IMPORTS = {'boundary_table': ['tad_set'], 'peak_bed': ['domain_set']}


def default_type(adapter):
    """The type an adapter imports when the declaration names none; None for an unknown adapter."""
    return ADAPTERS[adapter][0] if adapter in ADAPTERS else None


def adapter_types(adapter):
    """Every type an adapter can import, its default first."""
    return [ADAPTERS[adapter][0], *ALSO_IMPORTS.get(adapter, [])]
# Required of a caller's declaration: what the set is read on (coordinate_system) and which condition it belongs to.
# assembly is not: a caller often does not know it, and a value copied from an example is worse than none; left out, the
# set is imported with its assembly unknown and its coordinates are checked against the candidate assemblies
# (assembly_check.fit, said on the run). cell, source and role are not either: a caller who does not know one is better
# served by the fact `not declared` than by a placeholder that reads as provenance (I-full B2, code audit rows 9, 10).
DECLARE_FIELDS = ('coordinate_system', 'condition')
OPTIONAL_DECLARE_FIELDS = ('cell', 'source', 'role')
SIGNAL_DECLARE_FIELDS = ('sample',)
OPTIONAL_SIGNAL_FIELDS = ('signal_unit', 'signal_normalization')
NOT_DECLARED = 'not declared'
SIGNAL_COORDINATES = '0-based-half-open'
# the spellings of that one convention: case, spaces, hyphens and underscores are ignored
HALF_OPEN_SPELLINGS = ('0-based-half-open', '0-based half-open', '0_based_half_open', 'BED0')


def spelling_key(text):
    return re.sub(r'[\s_-]+', '', str(text)).lower()


def canonical_coordinates(value):
    """The one spelling of the 0-based half-open convention for any of its spellings; another value as it was written."""
    return SIGNAL_COORDINATES if spelling_key(value) in {spelling_key(x) for x in HALF_OPEN_SPELLINGS} else value


def complete_declaration(declared, fields=OPTIONAL_DECLARE_FIELDS):
    """The declaration with each of `fields` it leaves out recorded as `not declared`, and the names it filled."""
    missing = [f for f in fields if not declared.get(f)]
    return {**declared, **{f: NOT_DECLARED for f in missing}}, missing


def not_declared_notes(imported):
    """One plan line per imported set whose declaration left fields out (recorded as not declared; summary `not_declared`)."""
    return [f"{item['name']} declares no {', '.join(item['not_declared'])}; recorded as not declared."
            for item in imported or [] if item.get('not_declared')]


def signal_declaration_example(adapter):
    """An external_sets entry for one track, shared by discovery and declaration repair."""
    return {'path': '<path to this track>', 'type': default_type(adapter), 'adapter': adapter,
            'declare': {'coordinate_system': SIGNAL_COORDINATES, 'condition': '<condition>',
                        'cell': '<cell type>', 'source': '<accession or source record>', 'role': 'signal',
                        'sample': '<distinct sample or track name>', 'signal_unit': '<units from the source>',
                        'signal_normalization': '<normalization from the source>'}}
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


BIGWIG_MAGIC, BPT_MAGIC = 0x888FFC26, 0x78CA8C91


def bigwig_chroms(path):
    """{chromosome: length} of a bigWig, from its header and chromosome B+ tree (Kent et al. 2010, Bioinformatics
    26:2204, supplement: bbiFile header, then the bPlusTree at chromTreeOffset whose leaves hold name, id, size).
    Only the header is read, not the data. Raises ValueError for a file that is not a bigWig."""
    with open(path, 'rb') as handle:
        head = handle.read(64)
        if len(head) < 64:
            raise ValueError('not a bigWig file (shorter than its 64-byte header)')
        for order in '<>':
            if struct.unpack(order + 'I', head[:4])[0] == BIGWIG_MAGIC:
                break
        else:
            raise ValueError('not a bigWig file (no bigWig magic number; a bigBed or bedGraph is declared with another adapter)')
        tree = struct.unpack(order + 'Q', head[8:16])[0]
        handle.seek(tree)
        magic, _, key_size, _, _, _ = struct.unpack(order + 'IIIIQQ', handle.read(32))
        if magic != BPT_MAGIC:
            raise ValueError('bigWig chromosome index is damaged (no B+ tree magic number)')
        chroms, nodes = {}, [tree + 32]
        while nodes:
            handle.seek(nodes.pop())
            leaf, _, count = struct.unpack(order + 'BBH', handle.read(4))
            for _ in range(count):
                name = handle.read(key_size).rstrip(b'\0').decode()
                if leaf:
                    _, size = struct.unpack(order + 'II', handle.read(8))
                    chroms[name] = size
                else:
                    nodes.append(struct.unpack(order + 'Q', handle.read(8))[0])
    return chroms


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
    if not coordinates and (key := options.get('key')):
        # A processed table's gene key is text, even when all IDs look like numbers or match a pandas NA token.
        frame = pd.read_csv(path, sep='\t', converters={key: str}, compression='infer')
        if key not in frame:
            raise ValueError(f'options.key names {key!r}; the table columns are {list(frame.columns)}')
        return frame, {}, None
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


GTF_ATTRIBUTE = re.compile(r'\s*([^\s;]+)\s+(?:"((?:[^"\\]|\\.)*)"|([^;]*))\s*(?:;|$)')


def gene_attributes(text, format_):
    if format_ == 'gff3':
        pairs = (field.split('=', 1) for field in text.split(';') if '=' in field)
        return {unquote(key): unquote(value) for key, value in pairs}
    matches = (match.groups() for match in GTF_ATTRIBUTE.finditer(text))
    return {key: re.sub(r'\\(["\\])', r'\1', quoted) if quoted is not None else bare.strip()
            for key, quoted, bare in matches}


def require_present(requested, counts, kind, choice):
    """Refuse only when a requested field is absent throughout the selected rows."""
    missing = [name for name in dict.fromkeys(requested) if not counts.get(name)]
    if not missing:
        return
    ranked = sorted((name for name, count in counts.items() if count), key=lambda name: (-counts[name], str(name)))
    shown = ', '.join(repr(name) for name in ranked[:12]) or 'none'
    extra = f' (+{len(ranked) - 12} more)' if len(ranked) > 12 else ''
    raise ValueError(f'No row has {", ".join(map(repr, missing))}. '
                     f'Available {kind} (most frequent first): {shown}{extra}. {choice}')


def table_column_counts(frame):
    return frame.notna().sum().to_dict()


def gene_source(path, options):
    format_ = options.get('format')
    if format_ not in (None, 'gtf', 'gff3'):
        raise ValueError("options.format must be 'gtf' or 'gff3'")
    feature = options.get('feature', 'gene')
    id_attribute = options.get('id_attribute', 'gene_id')
    requested = options.get('attributes', [])
    if not isinstance(requested, list) or any(not isinstance(key, str) for key in requested):
        raise ValueError('options.attributes must be a list of attribute names')
    columns = BED + ['name', 'strand']
    if collisions := set(requested).intersection(columns + ['source_row', 'source_chrom']):
        raise ValueError(f'options.attributes names reserved columns: {sorted(collisions)}')
    attrs = list(dict.fromkeys(['gene_name', 'gene_type', *requested]))
    observed, rows, source_rows = Counter(), [], []
    n_features = 0
    opener = gzip.open if Path(path).suffix.lower() == '.gz' else open
    with opener(path, 'rt') as handle:
        for number, line in enumerate(handle, 1):
            line = line.rstrip('\r\n')
            if line == '##FASTA':
                break
            if format_ is None and line.split() == ['##gff-version', '3']:
                format_ = 'gff3'
            if not line.strip() or line.startswith('#'):
                continue
            fields = line.split('\t')
            if len(fields) != 9:
                raise ValueError(f'line {number}: GTF/GFF3 needs nine tab-separated columns')
            chrom, _, kind, start, end, _, strand, _, text = fields
            n_features += 1
            if kind != feature:
                continue
            try:
                left, right = int(start), int(end)
            except ValueError as exc:
                raise ValueError(f'line {number}: expected integer GTF/GFF3 coordinates') from exc
            if left < 1 or right < left:
                raise ValueError(f'line {number}: expected 1-based closed coordinates (start >= 1 and end >= start)')
            values = gene_attributes(text, format_ or 'gtf')
            name = values.get(id_attribute)
            if name in (None, ''):
                raise ValueError(f'line {number}: {feature} feature lacks {id_attribute!r}; set options.id_attribute '
                                 'to the gene key (usually ID in GFF3)')
            observed.update(values.keys())
            rows.append([chrom, left - 1, right, name, strand, *(values.get(key) for key in attrs)])
            source_rows.append(n_features - 1)
    require_present(requested, observed, f'attributes on {feature!r} features',
                    'Choose an attribute from this list in options.attributes.')
    frame = pd.DataFrame(rows, columns=columns + attrs)
    # A key twice on one chromosome is several features of one gene (transcripts or exons read as genes): refused,
    # nothing is aggregated. The same key on different chromosomes is one gene placed twice, as GENCODE up to v24
    # gives the pseudoautosomal genes on chrX and chrY one gene_id: both loci are kept and counted.
    duplicates = frame.loc[frame.duplicated(['chrom', 'name']), 'name'].unique()[:SHOWN_ROWS]
    if len(duplicates):
        raise ValueError(f'duplicate {id_attribute} keys on one chromosome after filtering for {feature!r}: '
                         f'{", ".join(duplicates)}')
    several = frame.loc[frame['name'].duplicated(keep=False), 'name']
    for key in attrs:
        if key not in requested and key not in observed:
            del frame[key]
            continue
        values = frame[key].replace({'': None, 'NA': None})
        if key not in ('gene_name', 'gene_type', id_attribute) and pd.to_numeric(
                values, errors='coerce').notna().equals(values.notna()):
            values = values.astype(float)
        frame[key] = values
    frame.attrs.update(source_rows=source_rows, rows_other_features=n_features - len(frame),
                       attribute_counts=dict(observed),
                       ids_on_several_chromosomes=int(several.nunique()))
    return frame


def adapter_source(path, options, adapter):
    coordinates = ADAPTERS[adapter][1]
    if adapter == 'gene_gtf':
        return gene_source(path, options), {c: c for c in coordinates}, None
    if adapter == 'gene_bed' and re.search(r'\.(?:gtf|gff3?)(?:\.gz)?$', str(path), re.IGNORECASE):
        raise ValueError("GTF/GFF3 files use adapter 'gene_gtf', which converts their 1-based coordinates")
    return read_source(path, options, coordinates)


def fold_consequences(import_errors, errors, declarations):
    """A refused declaration refuses that item only: each refused item is listed with its reason, then what registered, and the
    selections that named a refused set follow their refusal (F1 item 5: one refused `rna` declaration once held back the whole
    batch and the 17 bigWig tracks with it)."""
    if not import_errors:
        return errors
    # Match complete declaration names, including names containing dots.
    prefixes = [(f'external_sets.{name}.', name) for name in sorted(declarations, key=len, reverse=True)]
    first_by_set = {}
    for error in import_errors:
        name = next((name for prefix, name in prefixes if error['where'].startswith(prefix)), None)
        if name is not None:   # a batch-level error (not under one declaration) has no set to fold into
            first_by_set.setdefault(name, error)

    kept, follows = [], {}
    for e in errors:
        if e.get('external_set') in first_by_set:
            follows.setdefault(e['external_set'], []).append(e['where'])
        else:
            kept.append(e)
    for name, wheres in follows.items():
        first_by_set[name]['then'] = (f"Fix this declaration to select {name!r} in {', '.join(wheres)}, "
                                      "then send it again.")
    registered = [repr(name) for name in declarations if name not in first_by_set]
    if registered and first_by_set:
        last = list(first_by_set.values())[-1]
        refused = ', '.join(repr(name) for name in first_by_set)
        # the refused items and their reasons come first, then what registered (F1 item 5)
        last['then'] = ' '.join(filter(None, [last.get('then'), f"Registered from this call: {', '.join(registered)}; they stay "
                                              f"in this workspace, so send only {refused} again, fixed."]))
    return kept


def declare_sets(declarations, dataset, store):
    """Validate the whole batch before importing into the workspace overlay."""
    from .workspace.store import write_json

    records, errors = {}, []
    signal_repairs = {}
    for name, declaration in declarations.items():
        where = f'external_sets.{name}'
        declared = dict(declaration.get('declare', {}))
        if declared.get('coordinate_system'):
            declared['coordinate_system'] = canonical_coordinates(declared['coordinate_system'])
        adapter = declaration.get('adapter')
        type_ = declaration.get('type', 'gene_set' if adapter == 'gene_gtf' else None)
        options = declaration.get('options', {})
        field_errors = [{'where': f'{where}.declare.{field}', 'what': 'required declaration'}
                        for field in DECLARE_FIELDS if not declared.get(field)]
        errors.extend(field_errors)
        declared, _ = complete_declaration(declared)
        if differs := assembly_differs(name, declared.get('assembly'), dataset.raw['assembly']):
            errors.append({'where': f'{where}.declare.assembly', 'what': differs,
                           'expected': dataset.raw['assembly'], 'actual': declared['assembly']})
        if adapter not in ADAPTERS:
            errors.append({'where': f'{where}.adapter', 'what': 'unknown adapter',
                           'actual': adapter, 'choices': list(ADAPTERS),
                           'hint': "Use gene_gtf for GTF/GFF3 gene annotations."})
        elif type_ not in adapter_types(adapter):
            choices = adapter_types(adapter)
            errors.append({'where': f'{where}.type', 'what': 'type and adapter do not match',
                           'actual': type_, 'adapter': adapter, 'choices': choices,
                           'hint': f"adapter {adapter} reads {' or '.join(choices)}; change type to that, or use another adapter ("
                                   + ', '.join(f'{a} → {t[0]}' for a, t in ADAPTERS.items()) + ').'})
        signal_errors = []
        if adapter in SIGNAL_ADAPTERS:
            signal_errors = [{'where': f'{where}.declare.{field}', 'what': 'required processed-signal declaration'}
                             for field in SIGNAL_DECLARE_FIELDS if not declared.get(field)]
            declared, _ = complete_declaration(declared, OPTIONAL_SIGNAL_FIELDS)
            coordinate_system = declared.get('coordinate_system')
            if coordinate_system and coordinate_system != SIGNAL_COORDINATES:
                signal_errors.append({'where': f'{where}.declare.coordinate_system',
                                      'what': f'processed signal requires {SIGNAL_COORDINATES}',
                                      'got': coordinate_system, 'accepted': list(HALF_OPEN_SPELLINGS),
                                      'accepted_note': 'case, spaces, hyphens and underscores are ignored'})
            errors.extend(signal_errors)
            signal_errors = field_errors + signal_errors
            if signal_errors:
                if adapter not in signal_repairs:
                    signal_repairs[adapter] = (signal_errors[0], [])
                signal_repairs[adapter][1].append(name)
        for fact in [f for f, v in declared.items() if is_file_fact(f, v)]:
            try:
                declared[fact] = file_record(declared[fact])
            except (FileRecordError, OSError) as exc:
                errors.append({'where': f'{where}.declare.{fact}', 'what': str(exc),
                               **getattr(exc, 'details', {})})
        source = declaration.get('path')
        if not source:
            errors.append({'where': f'{where}.path', 'what': 'required file path'})
            continue
        try:
            # An invalid signal declaration cannot be imported. Still check its format, but defer the full read.
            if signal_errors:
                path = Path(source).resolve()
                file = {}
            else:
                source_record = {'path': source}
                if 'sha256' in declaration:
                    source_record['sha256'] = declaration['sha256']
                file = file_record(source_record, with_stat=True)
                path = Path(file['path'])
        except FileRecordError as exc:
            errors.append({'where': f'{where}.path', 'what': str(exc), **exc.details})
            continue
        except (OSError, ValueError) as exc:
            errors.append({'where': f'{where}.path', 'what': str(exc), 'actual': source})
            continue
        if adapter not in ADAPTERS:
            continue
        record = {'type': type_, 'adapter': adapter, 'declare': declared, 'options': options, 'file': file}
        if adapter in FILE_ADAPTERS:
            try:
                bigwig_chroms(path)
            except (OSError, ValueError, struct.error) as exc:
                errors.append({'where': f'{where}.path', 'what': f'cannot read bigWig: {exc}', 'actual': source})
                continue
            records[name] = record
            continue
        coordinates = ADAPTERS[adapter][1]
        try:
            frame, columns, problem = adapter_source(path, options, adapter)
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
        records[name] = record
    for adapter, (error, names) in signal_repairs.items():
        error['example'] = {'<set name>': signal_declaration_example(adapter)}
        error['hint'] = ('Complete one external_sets entry in this form for each of '
                         + ', '.join(names) + '. Keep each file path and any supplied metadata. '
                         'Keep the set names needed for the comparison in the measure parameter shown under external_inputs.')
    # A refused declaration refuses that item only: the others register (F1 item 5)
    refused = {name for name in declarations if any(e['where'].startswith(f'external_sets.{name}.') or e['where'] == f'external_sets.{name}'
                                                  for e in errors)}
    records = {name: record for name, record in records.items() if name not in refused}
    imported = []
    for name, record in records.items():
        try:
            oid = import_set(name, record, store, dataset.name, spelling=contract.dataset_chroms(dataset),
                             assembly=dataset.raw['assembly'], candidates=getattr(dataset, 'assembly_check', None))
        except ValueError as exc:   # coordinates past the matrices' chromosome ends: this item is refused, the others stay
            errors.append({'where': f'external_sets.{name}.path', 'what': str(exc)})
            continue
        # A relocated byte-identical source has the same object ID. Refresh only
        # provenance so file checks use the file explicitly declared for this run.
        identity = store.get(oid)
        identity['provenance'].update(external_set=name, source_files=[record['file']])
        if identity['content'].get('external'):   # a file registered as it is: the payload is the declared file
            identity['content']['external'] = external_payload(record['file'])
        store.rewrite(identity)
        summary = {'name': name, 'object_id': oid, 'type': record['type'],
                   'sha256': record['file']['sha256'], 'select': {'external_sets': [name]}}
        if left_out := [f for f in (*OPTIONAL_DECLARE_FIELDS, *OPTIONAL_SIGNAL_FIELDS) if record['declare'].get(f) == NOT_DECLARED]:
            summary['not_declared'] = left_out
        if record['adapter'] == 'gene_gtf':
            summary.update({key: identity['facts'][key]['value']
                            for key in ('columns', 'rows_other_features', 'rows_left_out', 'ids_on_several_chromosomes')})
        imported.append(summary)
    overlay = store.root / 'external_sets.json'
    existing = json.loads(overlay.read_text()) if overlay.exists() else {}
    registered = {item['name']: records[item['name']] for item in imported}
    if registered:
        write_json(overlay, {**existing, **registered})
        dataset.external_sets.update(registered)
    return imported, errors


def plan_import(path, declare, options, adapter, type_=None):
    """Read by named columns; return coordinates and unchanged extra columns."""
    own, coordinates = ADAPTERS[adapter]
    type_ = type_ or own
    if type_ not in adapter_types(adapter):
        raise ValueError(f'{adapter} cannot import {type_}')
    frame, columns, problem = adapter_source(path, options, adapter)
    if problem:
        raise ValueError(problem)
    # Preserve source row order/IDs and ancillary measurements such as centroids.
    frame.attrs.pop('attribute_counts', None)
    frame.insert(0, 'source_row', frame.attrs.pop('source_rows', range(len(frame))))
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
    mapped = [columns[key] for key in ('name', 'score') if key in columns]
    if any(source not in side or not side[source].notna().any() for source in mapped):
        require_present(mapped, table_column_counts(side.drop(columns='source_row')), 'annotation columns',
                        'Choose a source column in options.columns or remove the optional mapping.')
    if adapter == 'signal_bedgraph':
        source_value = columns.get('value', 'name' if headerless(path, options) else 'value')
        if source_value not in side or not side[source_value].notna().any():
            require_present([source_value], table_column_counts(side.drop(columns='source_row')), 'signal columns',
                            'Choose a source column in options.columns.value.')
        side = side.rename(columns={source_value: 'value'})
        side['value'] = pd.to_numeric(side.value, errors='raise')
        if side.value.isin([float('inf'), float('-inf')]).any():
            raise ValueError('processed signal values must be finite or missing')
    side.attrs['rows_left_out'] = total - len(frame)
    if adapter == 'gene_gtf':
        side.attrs['rows_left_out'] += side.attrs['rows_other_features']
        side.attrs['ids_on_several_chromosomes'] = frame.attrs['ids_on_several_chromosomes']
    return type_, table, side


def imported_column_problem(obj, column, *, mapped=False, parameter, source_path=None):
    """Check a column on an already imported object, before its consumer runs."""
    import pyarrow.parquet as pq

    primary = pq.ParquetFile(obj.path)
    side_path = obj.path.with_name('annotations.parquet')
    side = pq.ParquetFile(side_path) if side_path.is_file() else None
    derivation = obj.facts['derivation']
    source = column
    if mapped and column not in primary.schema.names:
        source = str(derivation['options'].get('columns', {}).get(column, column))

    def count(table, name):
        index = table.schema.names.index(name)
        total = 0
        for group in range(table.num_row_groups):
            row_group = table.metadata.row_group(group)
            stats = row_group.column(index).statistics
            if stats is None or stats.null_count is None:
                return len(chunk := table.read(columns=[name])[name]) - chunk.null_count
            total += row_group.num_rows - stats.null_count
        return total

    tables = {name: table for table in (side, primary) if table is not None
              for name in table.schema.names if name != 'source_row'}
    if source in tables and count(tables[source], source):
        return None
    rule = f'Choose a populated column with {parameter}.'
    choices = {name: count(table, name) for name, table in tables.items()}
    if derivation['method'] == 'gene_gtf':
        attributes = {}
        if source_path:
            try:
                options = {**derivation['options'], 'attributes': []}
                attributes = gene_source(source_path, options).attrs['attribute_counts']
            except (OSError, ValueError):
                pass  # The imported columns still describe what this object can supply.
        choices.update({name: n for name, n in attributes.items() if name not in choices and name != source})
        if source in attributes and source not in tables:
            rule = (f'Add {source!r} to options.attributes and redeclare the set to use it with {parameter}.')
        else:
            rule += ' To use another GTF/GFF3 attribute, include it in options.attributes and redeclare the set.'
    kind = 'columns and source attributes' if derivation['method'] == 'gene_gtf' else 'columns'
    try:
        require_present([source], choices, kind, rule)
    except ValueError as exc:
        return str(exc)


def respell(table, spelling):
    """(table, mapping): the chromosome columns renamed to spelling ({name: length} of the dataset's matrices; chr9 /
    9, chrX / X as hicagent/chromnames), the original names kept in source_<column> when anything was renamed.
    mapping is {file name: matrix name}, {} when nothing changes."""
    columns = [c for c in table.columns if c in ('chrom', 'chrom1', 'chrom2')]
    names = list(dict.fromkeys(n for c in columns for n in table[c]))
    mapping = contract.rename_to(names, spelling)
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
    off = contract.off_chroms(counts.index, spelling)
    return {str(c): {'rows': int(n), 'matrices_spell_it': off[str(c)]}
            for c, n in sorted(counts.items()) if str(c) in off}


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
    (assembly_check.fit) and the evidence kept as the fact assembly_fit, and named when rows start past an end.
    A declared reference gets a lower bound per chromosome (both BEDPE anchors count): the furthest start plus one.
    A row that starts at or past a chromosome's end cannot be on that assembly (the rule the import itself applies);
    an end past it is tolerated (peak callers extend intervals there and ENCODE clips them with UCSC bedClip; bin-tiled
    files round the last bin up), so ends are not taken as evidence of a length."""
    file, declared = record['file'], dict(record['declare'])
    # A registry that does not name the assembly imports the set with its reference unknown (checks report it unchecked).
    for field in DECLARE_FIELDS:
        if field not in declared:
            raise ValueError(f'external_sets.{name}.declare.{field} is required')
    declared, _ = complete_declaration(declared)
    if differs := assembly_differs(name, declared.get('assembly'), assembly):
        raise ValueError(differs)
    adapter, options = record['adapter'], record.get('options', {})
    type_ = record.get('type', ADAPTERS[adapter][0])
    source_hash = 'sha256:' + file['sha256'].removeprefix('sha256:')
    if adapter in FILE_ADAPTERS:
        return import_file(name, record, store, dataset, spelling, assembly, candidates, type_, source_hash)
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
    if adapter == 'gene_gtf':
        derivation.update(coordinate_operation='start minus one, end unchanged (1-based closed to 0-based half-open)')
    if renamed:
        operation = f"chromosomes renamed to the matrices' spelling ({derivation['coordinate_operation'] if adapter == 'gene_gtf' else 'coordinates unchanged'})"
        derivation.update(coordinate_operation=operation,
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
        reference = {'assembly': declared['assembly']}
        if bounds := interval_bounds(table, ADAPTERS[adapter][1]):
            reference.update(chroms=sorted(bounds.items()), lengths='lower_bound', lengths_source='interval starts')
        facts['reference'] = {'value': reference, 'source': 'data' if bounds else 'declared'}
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
    if adapter == 'gene_gtf':
        facts['columns'] = {'value': list(table.columns) + list(side.drop(columns='source_row').columns), 'source': 'data'}
        facts['rows_other_features'] = {'value': side.attrs['rows_other_features'], 'source': 'data'}
        facts['ids_on_several_chromosomes'] = {'value': side.attrs['ids_on_several_chromosomes'], 'source': 'data'}
    if options.get('require') or adapter == 'gene_gtf':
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


def interval_bounds(table, coordinates):
    """{chrom: furthest start + 1} over every anchor (chrom, start, end columns in threes); a lower bound of each
    chromosome's length (import_set)."""
    bounds = {}
    for chrom, start in zip(coordinates[::3], coordinates[1::3]):
        for name, max_start in table.groupby(chrom)[start].max().items():
            bounds[name] = max(bounds.get(name, 0), int(max_start) + 1)
    return bounds


def external_payload(file):
    """The content.external record of a file registered as it is: resolved at its path (store.resolve), checked by
    size and mtime, its own sha256 in files (plan_freshness and the dataset's file checks read those)."""
    return {'path': file['path'], 'internal': None, 'size': file['size'], 'mtime_ns': file['mtime_ns'],
            'files': {'source': dict(file)}}


def import_file(name, record, store, dataset, spelling, assembly, candidates, type_, source_hash):
    """Register a bigWig as a signal track without reading its data. Its chromosomes (header) are renamed to the
    matrices' spelling with both lengths known (chromnames.rename), the renaming kept in the derivation
    (chrom_renamed, file name -> matrix name: the operators read the file under its own names); the header lengths are
    stored as exact lengths on the declared reference and compared with each candidate assembly
    (assembly_check.fit_lengths, the fact assembly_fit, which the compile-time
    assembly stop reads like the interval check's)."""
    from .assembly_check import fit_lengths

    file, declared, adapter, options = record['file'], dict(record['declare']), record['adapter'], record.get('options', {})
    lengths = bigwig_chroms(file['path'])
    renamed = dict(sorted(contract.rename_to(lengths, spelling, lengths).items()))
    chroms = {renamed.get(c, c): n for c, n in lengths.items()}
    evidence = fit_lengths(lengths, candidates, assembly) if candidates else None
    content_hash = sha256_json([source_hash, adapter, type_, options] + ([{'chrom_renamed': renamed}] if renamed else []))
    derivation = {'external': True, 'method': adapter, 'coordinate_system': declared['coordinate_system'],
                  'options': options, 'coordinate_operation': 'unchanged', 'format': 'bigwig'}
    if renamed:
        derivation.update(coordinate_operation="chromosomes renamed to the matrices' spelling (coordinates unchanged)",
                          chrom_renamed=renamed)
    oid = make_object_id(type_, content_hash, derivation, declared)
    if store.root.joinpath('objects', oid, 'identity.json').exists():
        return oid
    stat = Path(file['path']).stat()
    if (stat.st_size, stat.st_mtime_ns) != (file['size'], file['mtime_ns']):
        raise ValueError(f'external_sets.{name}: file does not match its registration: {file["path"]}')
    facts = {k: {'value': v, 'source': 'declared'} for k, v in declared.items()}
    unknown = {}
    if declared.get('assembly'):
        facts['reference'] = {'value': {'assembly': declared['assembly'], 'chroms': sorted(chroms.items()),
                                        'lengths': 'exact', 'lengths_source': 'bigWig header'}, 'source': 'data'}
    else:
        unknown['reference'] = ('the registration names no genome assembly; the bigWig\'s chromosome lengths are '
                                'compared with the candidate assemblies (assembly_fit)')
    facts['derivation'] = {'value': derivation, 'source': 'data'}
    facts['called_on'] = {'value': [{k: declared[k] for k in ('condition', 'cell', 'source')}], 'source': 'declared'}
    facts['signal_format'] = {'value': 'bigwig', 'source': 'data'}
    facts['chrom_lengths'] = {'value': chroms, 'source': 'data'}
    if evidence:
        facts['assembly_fit'] = {'value': evidence, 'source': 'data'}
    identity = {'format': 1, 'object_id': oid, 'type': type_,
                'content': {'hash': content_hash, 'files': [], 'external': external_payload(file)},
                'facts': facts, 'unknown': unknown,
                'provenance': {'kind': 'dataset', 'dataset': dataset, 'external_set': name, 'source_files': [file]},
                'label': {'origin': 'dataset', 'checks': None}}
    return store.register(identity)
