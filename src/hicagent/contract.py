"""The data adapter: every fact about an input that the engine decides is decided here, once.

Before this module each of these facts was decided in several places (the compile, the executor, the importers, the
asset operators), sometimes with different rules. A contract is built per input, from the registry record and, where
a fact is in the file, from the file itself:

- chroms        the chromosomes as the file spells them, their canonical key and length (chromnames.key is the one
                spelling rule and stays in chromnames.py, its home);
- resolutions   per format; for coolers the group each layer is read at, from the file's own groups, not its suffix;
- normalizations  for a .hic, the vectors held at each resolution (from the footer), with the registry's file-level
                list as `declared`; direction (divisive or multiplicative) from one table;
- weights       per layer and column: converged, cis_only, scale/var finite, weights all NaN; one usable predicate;
- empty         chromosomes with no contacts (a .hic without a matrix record, a cooler without pixels);
- lineage       map_kind, merged_from, members, source_samples, pooled, biological_replicate_status, for every format;
- file          where the registered file is (the path the readers open).

This module is domain-neutral: the record shape and the queries every caller makes. A file is reached only through the
reader its format names (hicagent/readers.py over the file reader scripts in hicagent/formats), so the Hi-C readers can
move into the asset set without a change here or in a caller. Chromosome names are genomics-generic and stay.

The contract is not an object fact in this stage: object ids hash the declared facts and reuse keys hash the facts
an operator reads, and neither may move. `of` and `of_sample` build a contract from what the object (or the registry)
already says plus the file; the readers cache by (path, size, mtime), as hic_depth._cis_counts does.
"""
from __future__ import annotations

from . import chromnames, quality as quality_facts
from .chromnames import key, rename, spell  # noqa: F401  (the rule's home is chromnames; queries below use it)
from .readers import MATRIX_FORMATS, clean_attributes, is_divisive, object_format, reader  # noqa: F401  (the only door to a file's format)

LINEAGE_FIELDS = ('map_kind', 'merged_from', 'members', 'source_samples', 'pooled', 'biological_replicate_status')
# The lineage fields a map's object id hashes (they are declared facts of its identity). map_kind and merged_from are not:
# an object that carried them would have a new id, so the contract completes them from the registry (of_identity).
IDENTITY_LINEAGE_FIELDS = ('members', 'source_samples', 'pooled', 'biological_replicate_status')
# The fields `Contract.as_dict` can carry beside sample, format and bin_size.
FIELDS = ('chroms', 'resolutions', 'declared_normalizations', 'vectors', 'weights', 'lineage', 'file', 'layer')


# ---- chromosome records -------------------------------------------------------------------------------------------

def chrom_records(sizes, source=None):
    """[{file, canonical, length, length_source}] of a {name: length} mapping or a [(name, length)] list."""
    items = sizes.items() if isinstance(sizes, dict) else sizes
    return [{'file': str(n), 'canonical': key(n), 'length': None if l is None else int(l), 'length_source': source}
            for n, l in items]


def registered_sizes(format, file):
    """{name: length} a registered file's record lists (as its format's reader reads that record), or None."""
    sizes = reader(format).sizes(file or {})
    return dict(sizes) if sizes else None


def sample_sizes(record):
    """{name: length} of a sample's matrices: the chromsizes of the first of MATRIX_FORMATS that lists them, or {}."""
    for kind in MATRIX_FORMATS:
        sizes = registered_sizes(kind, ((record or {}).get('files') or {}).get(kind))
        if sizes:
            return {str(n): int(l) for n, l in sizes.items()}
    return {}


def shared_sizes(sizes_list):
    """{name: length} of the chromosomes every mapping has, matched by chromnames.key (chr1 and 1 are one) and spelled as
    the first mapping spells them, in its order; {} when none lists its chromosomes. Mappings that are empty are skipped:
    a map that does not list its chromosomes narrows nothing."""
    names = None
    for sizes in sizes_list:
        if not sizes:
            continue
        keys = {key(n) for n in sizes}
        names = dict(sizes) if names is None else {n: l for n, l in names.items() if key(n) in keys}
    return {str(n): int(l) for n, l in (names or {}).items()}


# ---- the contract ------------------------------------------------------------------------------------------------

class Contract:
    """The decided facts of one input: a registered file at one format (and, for a matrix, one resolution), or an
    object of the workspace. Fields are plain data; the file is read only for the facts the registry does not hold
    and only when asked (held_vectors, stored_weights_all_nan, empty_chroms)."""

    def __init__(self, *, sample=None, format=None, bin_size=None, chroms=(), resolutions=(),
                 declared_normalizations=None, weights=None, nan_attributes=(), lineage=None, file=None,
                 layer=None, object_id=None, quality=None):
        self.object_id = object_id
        self.sample = sample
        self.format = format              # mcool | cool | juicer_dense | hic | None (an imported object)
        self.bin_size = bin_size
        self.chroms = list(chroms)        # [{file, canonical, length, length_source}]
        self.resolutions = sorted(int(r) for r in resolutions)
        self.declared_normalizations = None if declared_normalizations is None else list(declared_normalizations)
        self.weights = weights or {}      # {column: attributes as registered, NaN cleaned to None}
        self._nan_attributes = set(nan_attributes)   # the columns whose scalar attributes were NaN as registered
        self.lineage = dict(lineage or {})
        self.file = file or {}            # {path}
        self.layer = layer                # {'path', 'internal'} for a cooler layer, else None
        # The quality facts (hicagent.quality): `converged` per weight column from the attributes the registry or the object
        # carries (no file is read), and what a producing operator declares for its output. Not a field of as_dict, not an
        # object fact: nothing hashes it.
        self.quality = {**({'converged': c} if (c := quality_facts.converged_of(self.weights)) else {}), **(quality or {})}

    # plain data
    def as_dict(self, fields=None):
        """The contract as plain data, the record a standalone format reader returns as JSON: `sample`, `format` and `bin_size`
        always, and of the others (`chroms`, `resolutions`, `declared_normalizations`, `vectors`, `weights`, `lineage`, `file`,
        `layer`) those named in `fields`, else all. It holds what the readers already gave; the one field that lives in the
        file, `vectors` (the vectors the footer lists at each resolution, {bin size as text: [names]}, None when the file cannot
        be read here), is read only when asked for."""
        wanted = FIELDS if fields is None else tuple(fields)
        unknown = [f for f in wanted if f not in FIELDS]
        if unknown:
            raise ValueError(f'no contract field {unknown[0]!r}: one of {", ".join(FIELDS)}')
        out = dict(sample=self.sample, format=self.format, bin_size=self.bin_size)
        if 'chroms' in wanted:
            out['chroms'] = [dict(c) for c in self.chroms]
        if 'resolutions' in wanted:
            out['resolutions'] = list(self.resolutions)
        if 'declared_normalizations' in wanted:
            out['declared_normalizations'] = None if self.declared_normalizations is None else list(self.declared_normalizations)
        if 'vectors' in wanted:
            held = self.held_vectors()
            out['vectors'] = None if held is None else {str(r): list(v) for r, v in held.items()}
        if 'weights' in wanted:
            out['weights'] = {c: dict(a) for c, a in self.weights.items()}
        if 'lineage' in wanted:
            out['lineage'] = dict(self.lineage)
        if 'file' in wanted:
            out['file'] = dict(self.file)
        if 'layer' in wanted:
            out['layer'] = None if self.layer is None else dict(self.layer)
        return out

    # chromosomes
    def sizes(self):
        """{name as the file spells it: length}."""
        return {c['file']: c['length'] for c in self.chroms}

    def spell(self, names, lengths=None):
        """names in the spelling of this input (unchanged where it has no matching name)."""
        return chromnames.spell(list(names), self.sizes(), lengths)

    def has_chrom(self, name, lengths=None):
        """Whether the input has the chromosome under this name or, by the one spelling rule, under another."""
        sizes = self.sizes()
        return name in sizes or name in chromnames.rename([name], sizes, lengths)

    # .hic vectors
    def held_vectors(self):
        """{bin size: [vector names]} the file holds at each resolution, from the file itself; None when the format
        holds none here or its index cannot be read (the declared list then stands at every resolution)."""
        if not self.file.get('path'):
            return None
        return reader(self.format).vectors(self.file['path'])

    def vector_table(self, resolutions=None):
        """What `vectors_at` decides from, as plain data: {held, footer, registry, resolutions}. `registry` is the
        registry's file-level list (`declared`); `footer` is {bin size: [vectors]} for the resolution(s) the read concerns
        that the file lists, or None when the file cannot be read here, no resolution is named, or none of those named is
        one the file lists; `held` is the vectors the read may use: the vectors held at every listed resolution, in the
        file's order, else the registry's list."""
        declared = list(self.declared_normalizations or [])
        table = self.held_vectors()
        if table is None or resolutions is None:
            return dict(held=declared, footer=None, registry=declared, resolutions=None)
        asked = [resolutions] if isinstance(resolutions, (int, str)) else list(resolutions)
        footer = {int(r): list(table[int(r)]) for r in asked if int(r) in table}
        if not footer:
            return dict(held=declared, footer=None, registry=declared, resolutions=[int(r) for r in asked])
        first = next(iter(footer.values()))
        return dict(held=[v for v in first if all(v in h for h in footer.values())], footer=footer, registry=declared,
                    resolutions=[int(r) for r in asked])

    def vectors_at(self, resolutions=None):
        """The vectors the .hic holds at the resolution(s) a read concerns (a bin size or a list: the vectors held at every
        one of them, in the file's order), as the file's footer says. The registry's file-level list (`declared`) when the
        file cannot be read here, when no resolution is named, or when none of those named is one the file lists: a vector
        is never taken to be held at a resolution the read does not use."""
        return self.vector_table(resolutions)['held']

    def vector_disagreement(self):
        """A line where the registry's file-level list and the file's own table differ, else None: the adapter reads the
        file and reports; it does not change the registration. (A note for the plan page: no default reads this.)"""
        table = self.held_vectors()
        if table is None or self.declared_normalizations is None:
            return None
        held = [set(table[r]) for r in (self.resolutions or table) if r in table]
        found = set.intersection(*held) if held else set()
        declared = set(self.declared_normalizations) - {'NONE'}
        if found == declared:
            return None
        return (f'{self.sample}: the registry lists {sorted(declared)} for its .hic, and the file holds {sorted(found)} at '
                'every registered resolution')

    # weights
    def usable_weights(self, columns=None):
        """{column: (usable, reasons)} for the layer's weight columns. Unusable, with the reason named: `nan_attributes`
        when a scalar attribute (scale, var) is NaN, as cooler leaves a balance it could not finish; `all_nan` when the
        balance did not converge (scalar converged: false) and the stored weights have no finite value (cooler balance
        --convergence-policy store_nan). Everything else is usable: a converged: false with finite weights is cooler's
        store_final, and a False in a cis-only list is one chromosome (D110, D114); the run's notes say both, the plan
        does not refuse them. The one predicate for both halves the engine used to decide separately."""
        out = {}
        for column in (columns if columns is not None else self.weights):
            attrs = self.weights.get(column) or {}
            reasons = tuple(r for r, hit in (
                ('nan_attributes', column in self._nan_attributes),
                ('all_nan', attrs.get('converged') is False and self.stored_weights_all_nan(column))) if hit)
            out[column] = (not reasons, reasons)
        return out

    def stored_weights_all_nan(self, column):
        """Whether the layer's stored weight column has no finite value (False when it cannot be read here)."""
        if not self.layer or not self.layer.get('path'):
            return False
        return reader(self.format).stored_weights_all_nan(self.layer, column)

    def rebalanceable(self):
        """Whether every unusable weight column has all-NaN stored weights (the counts are intact: the engine's own
        balance can replace it); NaN attributes alone say nothing about the weights."""
        return all('all_nan' in reasons for ok, reasons in self.usable_weights().values() if not ok)

    def is_divisive(self, column):
        """Whether a weight column is read as a divisor: one of the divisive vector names, or one that carries
        divisive_weights (cooler's attribute for KR, VC, VC_SQRT written by hic_to_cooler)."""
        return is_divisive(column) or bool((self.weights.get(column) or {}).get('divisive_weights'))

    def unconverged(self, chroms=None):
        """{column: [chromosome labels]} whose balance did not converge but whose weights are used as stored: a scalar
        converged: false is every chromosome ('*'); a list is the chromosomes it marks False, in the file's order."""
        out = {}
        axis = [c['file'] for c in self.chroms]
        for column, attrs in self.weights.items():
            converged = (attrs or {}).get('converged')
            if converged is False:
                out[column] = ['*']
            elif isinstance(converged, list) and False in converged:
                labels = axis if len(axis) == len(converged) else [f'#{i + 1}' for i in range(len(converged))]
                out[column] = [c for c, v in zip(labels, converged) if v is False]
        return out

    def finite_fraction(self, name, bin_size=None, chroms=()):
        """The `finite_fraction` fact of a stored normalization, a weight column of the cooler layer or a vector of the .hic,
        on a grid: `bin_size` (the contract's when not given) and `chroms` (any spelling the one rule matches; none: every
        chromosome the file holds it for). Read from the file by its format's reader; None when it cannot be read here or
        does not hold it for a chromosome asked for."""
        size = self.bin_size if bin_size is None else bin_size
        file = self.layer if self.layer and self.layer.get('path') else self.file
        names = self.spell(chroms) if chroms else ()
        return quality_facts.fraction_record(reader(self.format).finite_counts(file, name, size, names), size, names)

    # empty chromosomes
    def empty_chroms(self):
        """The canonical keys of chromosomes with no contacts, read from the file by its format's reader (a .hic with no
        matrix record for it, a cooler with no stored pixel on it). None when the file cannot be read (nothing is said)."""
        path = self.file.get('path')
        if not path:
            return None
        names = reader(self.format).empty_chroms(path, self.layer)
        return None if names is None else {key(n) for n in names}

    # lineage
    def is_merged(self):
        return str(self.lineage.get('map_kind') or '') == 'merged'

    def merged_from(self):
        value = self.lineage.get('merged_from')
        return [value] if isinstance(value, str) else list(value or [])

    def is_pool(self):
        return is_pool_lineage(self.lineage, self.sample)


# ---- the chromosome scope of a step ------------------------------------------------------------------------------

def axes(identities):
    """{object id: {name: length}} of the objects whose chromosomes set a spelling: the matrices' axes and what inherits
    them. An imported track's lengths (reference lengths_source: a bigWig header, interval starts) never set the
    spelling or narrow the chromosomes."""
    out = {}
    for oid, identity in identities.items():
        value = ((identity.get('facts') or {}).get('reference') or {}).get('value') or {}
        if value.get('chroms') and not value.get('lengths_source'):
            out[oid] = dict(value['chroms'])
    return out


def step_scope(ancestors, dataset_sizes, assembly_sizes):
    """(axes {oid: sizes}, spelling, known_sizes) of a step: the names a step's chromosomes are spelled in (the first
    matrix ancestor's axis, else the dataset's shared chromosomes) and the lengths known for a name (the assembly's
    table, then each matrix's own): the lengths a request's chrM needs to be MT."""
    found = axes(ancestors)
    known = dict(assembly_sizes or {})
    for oid, sizes in found.items():
        if ancestors[oid].get('type') == 'matrix':
            for chrom, length in sizes.items():
                known.setdefault(chrom, length)
    return found, next(iter(found.values()), None) or dataset_sizes, known


def job_axes(store, bound, references):
    """([{name: length} of each input of a job that sets a spelling], the assembly table's lengths of the last of them
    that has one): what a job's chromosome names are spelled by (the inputs' reference facts; an imported track's
    lengths never set a spelling). references: {assembly: library record}."""
    found, lengths = [], {}
    for ids in bound.values():
        for oid in ids:
            value = ((store.get(oid).get('facts') or {}).get('reference') or {}).get('value') or {}
            if value.get('chroms') and not value.get('lengths_source'):
                found.append(dict(value['chroms']))
                lengths = (references.get(value.get('assembly')) or {}).get('chromsizes_lengths') or lengths
    return found, lengths


def panel_conflicts(samples_axes, chroms):
    """Conflicts on shared chromosome keys in a selection over multiple registered samples: [(sample, first sample,
    first's names and lengths, this sample's, why)] where one sample's names for a key are ambiguous or the lengths a
    pair gives to one chromosome disagree. samples_axes: [(identity of a matrix, {name: length})]."""
    samples = [(obj['facts']['sample']['value'], axis) for obj, axis in samples_axes
               if obj.get('type') == 'matrix' and obj.get('facts', {}).get('sample', {}).get('value')]
    if len({sample for sample, _ in samples}) < 2:
        return
    selected = {key(c) for c in chroms}
    reference = {}
    for sample, axis in samples:
        by_key = {}
        for name, length in axis.items():
            k = key(name)
            if not selected or k in selected:
                by_key.setdefault(k, {})[name] = length
        for k, choices in by_key.items():
            first_sample, first = reference.get(k, (sample, choices))
            if len(choices) > 1:
                yield sample, first_sample, first, choices, 'ambiguous chromosome names'
                continue
            reference.setdefault(k, (sample, choices))
            if sample == first_sample:
                continue
            ((name, length),) = first.items()
            ((other_name, other_length),) = choices.items()
            if name == other_name:
                compatible = length is None or other_length is None or int(length) == int(other_length)
            else:
                compatible = name in rename(first, choices, first)
            if not compatible:
                yield sample, first_sample, first, choices, 'incompatible chromosome lengths'


def rename_to(names, spelling, lengths=None):
    """{name: its spelling in `spelling`} ({name: length} of the target) for the names it spells otherwise. The one rule
    (chromnames.rename) behind every caller. chrM and MT are one chromosome only when both lengths are known and agree
    (hg19's chrM is 16,571 bp, GRCh37's MT is 16,569): a file that carries lengths (a bigWig header, a matrix) passes
    them; a BED or BEDPE carries none, so its chrM is not renamed to a matrix's MT here and rows_off_matrices says
    so. That is the rule at import and at run time alike; it is by design, not an oversight."""
    return chromnames.rename(list(names), spelling, lengths) if spelling else {}


def off_chroms(names, spelling):
    """{name: [the names the spelling gives the same key]} for each name `spelling` does not have: a chromosome of a file
    the matrices lack, with the matrices' spelling of its key when they have one (an unmatched chrM against MT)."""
    by_key = {}
    for t in spelling or {}:
        by_key.setdefault(key(t), []).append(str(t))
    return {str(n): by_key.get(key(n), []) for n in names if n not in (spelling or {})}


# ---- builders ---------------------------------------------------------------------------------------------------

def lineage_of(record):
    """The six lineage fields a registered sample record carries, whatever its format."""
    return {f: record[f] for f in LINEAGE_FIELDS if f in (record or {})}


def is_pool_lineage(lineage, sample):
    """Whether lineage fields describe a map that stands for other samples: pooled, or made of members / source_samples
    that name a sample other than itself (f3f84a2b8's rule). Such a map holds no biological measurement of its own. A
    registered merged map (map_kind merged) alone is not one: that is `is_merged`, which `pooled_maps` reads."""
    others = any(names and names != [sample] for names in (list(lineage.get('members') or []),
                                                          list(lineage.get('source_samples') or [])))
    return bool(lineage.get('pooled')) or others


def _file_record(file):
    return {k: file[k] for k in ('path',) if k in (file or {})}


def of_sample(dataset, name, format=None, bin_size=None):
    """The contract of a registered sample's map: at `format` (else the first of MATRIX_FORMATS that holds bin_size,
    or that lists chromosomes) and `bin_size`. Built from the registry record; files are read only when a field
    that lives in them is asked for."""
    record = dataset.samples[name]
    files = record.get('files') or {}
    if format is None:
        format = matrix_format(record, bin_size) if bin_size is not None else next(
            (k for k in MATRIX_FORMATS if registered_sizes(k, files.get(k))), None)
    file = files.get(format) or {}
    found = reader(format).registered(file, bin_size, record)
    sizes = found['sizes'] or registered_sizes(format, file)
    return Contract(sample=name, format=format, bin_size=bin_size,
                    chroms=chrom_records(sizes or {}, 'registry'), resolutions=found['resolutions'],
                    declared_normalizations=found['declared_normalizations'], weights=found['weights'],
                    nan_attributes=found['nan_attributes'],
                    lineage=lineage_of(record), file=_file_record(found['file']), layer=found['layer'])


def sample_records(dataset, samples, fields=None):
    """The records (`Contract.as_dict`) of the registered maps of these samples, one per matrix format a sample registers, a
    sample's formats in MATRIX_FORMATS order (the order its matrix is taken from); a sample that registers no matrix is one
    record with no format. What a rule reading `objects` is handed."""
    out = []
    for name in samples:
        files = dataset.samples[name].get('files') or {}
        for kind in [k for k in MATRIX_FORMATS if k in files] or [None]:
            out.append(of_sample(dataset, name, kind).as_dict(fields))
    return out


def of_identity(identity, dataset=None, quality=None):
    """The contract of an object, from what its facts say (the registry's record of its sample too when `dataset` is
    given: lineage fields an object of this format does not carry as facts come from there). `quality`: the library's
    `quality.yaml` `facts:` mapping, from which a computed object's `Contract.quality` takes what its producer declares."""
    facts = identity.get('facts') or {}

    def value(fact):
        return (facts.get(fact) or {}).get('value')

    reference = value('reference') or {}
    external = (identity.get('content') or {}).get('external') or {}
    declared = value('normalizations')
    fmt = object_format(identity.get('type'), value('matrix_format'), external)
    sample = value('sample')
    lineage = {f: value(f) for f in LINEAGE_FIELDS if value(f) is not None}
    if dataset is not None and sample in getattr(dataset, 'samples', {}):
        for field, v in lineage_of(dataset.samples[sample]).items():
            lineage.setdefault(field, v)
    binning = value('binning') or {}
    layer = reader(fmt).object_layer(external)
    source = reference.get('lengths_source') or ('registry' if reference.get('lengths') == 'exact' else reference.get('lengths'))
    weights = {c: clean_attributes(a)[0] for c, a in (value('weights') or {}).items()}
    return Contract(object_id=identity.get('object_id'), sample=sample, format=fmt, bin_size=binning.get('bin_size'),
                    chroms=chrom_records(reference.get('chroms') or [], source),
                    resolutions=value('resolutions') or ([] if binning.get('bin_size') is None else [binning['bin_size']]),
                    declared_normalizations=declared, weights=weights,
                    lineage=lineage, file=_file_record(external),
                    layer=layer, quality=quality_facts.produced(identity, quality))


def of(store, object_id, dataset=None, quality=None):
    """The contract of a workspace object (`quality`: as of_identity)."""
    return of_identity(store.get(object_id), dataset, quality)


# ---- queries the rest of core calls -----------------------------------------------------------------------------

def shared_chroms(objects):
    """{name: length} of the chromosomes every input has, matched by key, spelled as the first input spells them."""
    return shared_sizes([c.sizes() for c in objects])


def dataset_chroms(dataset, samples=None):
    """{name: length} of the chromosomes every sample's matrix has (the run's spelling), as shared_chroms says it."""
    names = dataset.samples if samples is None else samples
    return shared_sizes([sample_sizes(dataset.samples[n]) for n in names])


def default_chroms(chroms, rule, assembly_table=None, leave=()):
    """The chromosomes a default run covers, from the chromosomes the inputs share (`chroms`, {name: length} in the run's
    spelling) and the assembly's table (a record with `chroms`, or None):
    `autosomes`  the numbered chromosomes (key is all digits); with a table, the table's numbered chromosomes spelled as
                 the matrices spell them;
    `primary`    every primary chromosome except those named by key (`leave`): by the table when there is one, else by
                 spelling (no unplaced or alternative contigs).
    One rule for the template defaults and the operators that skip a chromosome."""
    left = {key(c) for c in leave}
    if rule == 'autosomes':
        if assembly_table is None:
            return [c for c in chroms if key(c).isdigit()]
        return chromnames.spell([c for c in assembly_table['chroms'] if key(c).isdigit()], chroms,
                                assembly_table.get('chromsizes_lengths'))
    if rule == 'primary':
        primary = {key(c) for c in assembly_table['chroms']} if assembly_table else None
        return [c for c in chroms if key(c) not in left
                and (key(c) in primary if primary else chromnames.is_primary(c))]
    raise ValueError(f'unknown default chromosome rule {rule!r}')


def sample_resolutions(sample):
    """{format: sorted resolutions} a sample registers a contact map at, as each format's reader reads its record."""
    files = (sample or {}).get('files') or {}
    return {kind: sorted(reader(kind).resolutions(files[kind])) for kind in MATRIX_FORMATS if kind in files}


def matrix_format(sample, bin_size):
    """The format a sample's matrix at bin_size is read from (the first of MATRIX_FORMATS that has it), or None."""
    have = sample_resolutions(sample)
    return next((kind for kind in MATRIX_FORMATS if int(bin_size) in have.get(kind, ())), None)


def shared_resolutions(records, formats=None):
    """The bin sizes every sample record has, ascending. `formats` (a list of format names, or a comma-separated
    string) keeps, per sample, the sizes it would be read at in one of those formats (the first of MATRIX_FORMATS
    that has the size); without it a size any format of the sample has counts. The one function for the
    default-resolution rules and the dataset's option list."""
    if isinstance(formats, str):
        formats = [k.strip() for k in formats.split(',') if k.strip()]
    records = list(records)
    sizes = [{r for r in {r for rs in sample_resolutions(s).values() for r in rs}
              if formats is None or matrix_format(s, r) in formats} for s in records]
    return sorted(set.intersection(*sizes)) if sizes else []


def common_vector(contracts, order=None, resolutions=None):
    """The first of `order` that every .hic contract holds at each of `resolutions` (the registry's file-level list when
    none are named), or None. The one fallback rule: the default of a native read, the switch of the HiCCUPS route and a
    step's fallback all read the vectors one table gives, at the resolutions the read concerns."""
    contracts = list(contracts)
    order = order or (reader(contracts[0].format).vector_order if contracts else ())
    held = [set(c.vectors_at(resolutions)) for c in contracts]
    return next((v for v in order if held and all(v in h for h in held)), None)


def vector_rows(tables, chosen):
    """[{sample, resolution, footer, registry, chosen}]: for each sample's `vector_table` and each resolution it was read at,
    the vectors the file's footer lists there (None when the table was not read or does not list the resolution), the
    registry's file-level list, and the vector chosen. Plain data for the plan record."""
    return [dict(sample=sample, resolution=r, footer=None if r is None else (table['footer'] or {}).get(r),
                 registry=table['registry'], chosen=chosen)
            for sample, table in tables.items() for r in table['resolutions'] or [None]]


def unlisted_vectors(rows):
    """The rows whose chosen vector is one the registry's list for that file does not name (the footer holds it)."""
    return [row for row in rows if row['chosen'] is not None and row['chosen'] not in row['registry']]


def vector(contract, resolution, order=None):
    """The normalization vector a native .hic read uses at this resolution: the first of `order` the file holds there
    (the per-resolution table when the footer can be read, else the declared list), or None."""
    held = contract.vectors_at(resolution)
    return next((v for v in (order or reader(contract.format).vector_order) if v in held), None)


def unusable_layers(dataset):
    """({(sample, bin size): [columns]} whose registered balancing cannot be used, the same of those whose stored weights
    are all NaN and the engine can balance itself): one pass of the one predicate over every registered cooler layer.
    The registry's attributes are read as registered, every time: a NaN scalar is decided here and nowhere else (the
    Dataset cleans the copy it writes into an object's facts, readers.clean_attributes)."""
    unusable, stored_nan = {}, {}
    for name, record in dataset.samples.items():
        mcool = (record.get('files') or {}).get('mcool') or {}
        for size in (mcool.get('resolutions') or {}):
            one = of_sample(dataset, name, 'mcool', int(size))
            state = one.usable_weights()
            for reason, found in (('nan_attributes', unusable), ('all_nan', stored_nan)):
                for column, (_ok, reasons) in state.items():
                    if reason in reasons:
                        found.setdefault((name, int(size)), []).append(column)
    for key, columns in stored_nan.items():
        unusable.setdefault(key, [])
        unusable[key].extend(c for c in columns if c not in unusable[key])
    return unusable, stored_nan
