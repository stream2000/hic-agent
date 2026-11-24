"""The reader registry: a matrix format's name -> the reader that turns what its file says into the contract's record.

hicagent/formats holds the file readers (functions over a path that return plain JSON-able data; no import from
hicagent). This module is the core side of that seam: it interprets the registry's record of a file, calls the file
reader of the format, and hands the contract plain Python (int bin sizes, sets). contract.py reaches a file only here.
A reader moved into an asset set changes the calls below and nothing in the callers of the contract.

READERS maps the format a contract carries to its reader; MATRIX_FORMATS is the order a sample's matrix is taken from
when more than one format holds the asked resolution (a registry that already had an mcool gives the objects it always
gave).
"""
from __future__ import annotations

from . import chromnames
from .formats import cooler as cooler_file, hic as hic_file

MATRIX_FORMATS = ('mcool', 'juicer_dense', 'hic')
# Re-exported Hi-C tables: one place for the conversion's refusal, the native HiCCUPS route and the vector fallback.
DIVISIVE_VECTORS = hic_file.DIVISIVE_VECTORS
VECTOR_ORDER = hic_file.VECTOR_ORDER
HICCUPS_RESOLUTIONS = hic_file.HICCUPS_RESOLUTIONS


def _nan(value):
    return isinstance(value, float) and value != value


def clean_attributes(attrs):
    """A weight column's registered attributes with JSON-safe values: NaN becomes None (a list's NaN too). Returns
    (cleaned, any scalar NaN): a NaN scalar (scale, var) is how cooler leaves a balance it could not finish; a NaN
    inside a cis-only list is a chromosome with too few valid bins and says nothing about the others."""
    attrs = dict(attrs or {})
    bad = any(_nan(v) for v in attrs.values())
    for name, value in attrs.items():
        if _nan(value):
            attrs[name] = None
        elif isinstance(value, list):
            attrs[name] = [None if _nan(v) else v for v in value]
    return attrs, bad


def layer_group(layer, bin_size, record=None):
    """The group a registered resolution layer is read at: its explicit `internal`; else, from the layer's own file (`uri`
    or `path`, else the sample record's) read as HDF5: None (the root) for a single-resolution cooler, `/resolutions/<n>`
    for the layer of a multi-resolution one, whatever the file is called; a file that cannot be read here is judged by
    its name (a `.cool` is read at its root), as the registry has always guessed; a `uri` that names a group with `::` is
    read at /resolutions/<bin_size>. The one place that decides it: dataset objects, the depth planner and the HiCCUPS
    route all use it."""
    if 'internal' in layer:
        return layer['internal']
    file = layer.get('uri') or layer.get('path') or (record or {}).get('path')
    default = f'/resolutions/{bin_size}'
    if not file or '::' in str(file):
        return default
    found = cooler_file.layers(file)
    if found is None:
        return None if str(file).endswith('.cool') else default
    groups = {row['bin_size']: row['group'] for row in found}
    if int(bin_size) in groups:
        return groups[int(bin_size)] or None
    return None if '' in groups.values() else default


def _layer_resolutions(file):
    """The bin sizes of a registered file that lists one record per resolution ({bin size: layer record})."""
    return [int(r) for r in file.get('resolutions') or {}]


def _layer_sizes(file):
    """{name: length} of such a file: its own chromsizes, else the first layer's that lists them."""
    layers = file.get('resolutions')
    return file.get('chromsizes') or next((r.get('chromsizes') for r in (layers.values() if isinstance(layers, dict) else ())
                                           if isinstance(r, dict) and r.get('chromsizes')), None)


class Reader:
    """What the contract asks of one matrix format. Every method has a default that says nothing, so a format reads
    only what it holds."""
    divisive = ()                 # names of vectors or columns this format divides by
    vector_order = ()             # the order a native read falls back through
    matrix_format_facts = {}      # {the matrix_format fact an object carries: this format's name}

    def resolutions(self, file):
        """[bin sizes] a registered file of this format lists."""
        return []

    def sizes(self, file):
        """{name: length} a registered file's record lists for its chromosomes, or None."""
        return file.get('chromsizes') or None

    def registered(self, file, bin_size, record):
        """What the registry's record of one file says at bin_size: {resolutions, sizes (this layer's, else None), layer,
        weights, nan_attributes, declared_normalizations, file (the record the file's path is taken from)}."""
        return {'resolutions': self.resolutions(file), 'sizes': None, 'layer': None, 'weights': {}, 'nan_attributes': set(),
                'declared_normalizations': None, 'file': file}

    def object_layer(self, external):
        """{path, internal} of the layer an object of this format is read at, or None."""
        return None

    def object_format(self, object_type, external):
        """This format's name for an object that carries no matrix_format fact, or None when it is not this format's."""
        return None

    def vectors(self, path):
        """{bin size: [normalization vector names]} the file holds at each resolution, or None (not readable here)."""
        return None

    def empty_chroms(self, path, layer):
        """The names (as the file spells them) of chromosomes with no contacts, or None when the file cannot be read."""
        return None

    def stored_weights_all_nan(self, layer, column):
        """Whether a layer's stored weight column has no finite value (False when it cannot be read here)."""
        return False

    def finite_counts(self, file, name, resolution, chroms=()):
        """{'n_bins', 'n_finite', 'by_chrom': {chromosome as the file spells it: [bins, finite bins]}} of a stored
        normalization (a weight column of a cooler layer `file` = {path, internal}; a vector of a .hic `file` = {path}) at
        one bin size, over the chromosomes named (none: every one it holds), or None when it cannot be read here or does not
        hold a chromosome asked for."""
        return None

    def content_digest(self, path):
        """A digest of the content of one file of this format that leaves out what a writer stamps with the time it ran
        (so two runs of the same tool on the same input give the same digest), or None when the file is not of this
        format or the format has no such digest: the caller then hashes the file's bytes."""
        return None


class HicReader(Reader):
    divisive = DIVISIVE_VECTORS
    vector_order = VECTOR_ORDER
    matrix_format_facts = {'juicer_hic': 'hic'}

    def resolutions(self, file):
        return [int(r) for r in file.get('resolutions') or []]

    def registered(self, file, bin_size, record):
        out = super().registered(file, bin_size, record)
        out['declared_normalizations'] = file.get('normalizations')
        return out

    def object_format(self, object_type, external):
        return 'hic' if object_type == 'hic_file' else None

    def vectors(self, path):
        found = hic_file.vectors(path)
        return None if found is None else {int(res): names for res, names in found.items()}

    def empty_chroms(self, path, layer):
        found = hic_file.empty_chroms(path)
        return None if found is None else set(found)

    def finite_counts(self, file, name, resolution, chroms=()):
        if not (file or {}).get('path') or resolution is None:
            return None
        return hic_file.vector_counts(file['path'], name, int(resolution), tuple(chroms))

    def cis_sums(self, path, resolution, chroms):
        """(stored cis contacts, what the number is) over the chromosomes asked for (any spelling the one rule matches to
        the file's; none: all) at one resolution, or None."""
        head = hic_file.header(path)
        if head is None:
            return None
        wanted = set(chroms) | set(chromnames.rename(list(chroms), dict(head['chroms'])).values())
        found = hic_file.cis_sums(path, resolution, sorted(wanted) if chroms else ())
        return None if found is None else (found['total'], found['basis'])


class CoolerReader(Reader):
    def resolutions(self, file):
        return _layer_resolutions(file)

    def sizes(self, file):
        return _layer_sizes(file) or None

    def registered(self, file, bin_size, record):
        out = super().registered(file, bin_size, record)
        by_size = file.get('resolutions') or {}
        entry = by_size.get(bin_size, by_size.get(str(bin_size))) if bin_size is not None else None
        if entry is None:
            return out
        out['sizes'] = entry.get('chromsizes')
        out['file'] = entry if 'path' in entry else file
        out['layer'] = {'path': out['file'].get('path'), 'internal': layer_group(entry, bin_size, file)}
        registered = entry.get('weight_attributes') or {}
        for column in dict.fromkeys([*(entry.get('weight_columns') or []), *registered]):
            out['weights'][column], bad = clean_attributes(registered.get(column))
            if bad:
                out['nan_attributes'].add(column)
        return out

    def object_layer(self, external):
        return {'path': external['path'], 'internal': external.get('internal')} if external.get('path') else None

    def object_format(self, object_type, external):
        if object_type == 'matrix':
            return 'cool' if external.get('internal') is None else 'mcool'
        return None

    def empty_chroms(self, path, layer):
        if not layer or not layer.get('path'):
            return None
        found = cooler_file.empty_chroms(layer['path'], layer.get('internal') or '')
        return None if found is None else set(found)

    def content_digest(self, path):
        return cooler_file.content_digest(path)

    def stored_weights_all_nan(self, layer, column):
        if not layer or not layer.get('path'):
            return False
        read = cooler_file.weights(layer['path'], layer.get('internal') or '', column)
        return bool(read) and read['finite'] is False

    def finite_counts(self, file, name, resolution, chroms=()):
        if not (file or {}).get('path'):
            return None
        read = cooler_file.weights(file['path'], file.get('internal') or '', name)
        if not read or not read.get('counts'):
            return None
        wanted = list(chroms) or list(read['counts'])
        if any(c not in read['counts'] for c in wanted):
            return None
        rows = {c: read['counts'][c] for c in wanted}
        return {'n_bins': sum(n for n, _ in rows.values()), 'n_finite': sum(f for _, f in rows.values()), 'by_chrom': rows}


class DenseReader(Reader):
    """Juicer dense: intra-chromosomal text matrices, one file per chromosome; the registry lists them by resolution and
    there is no file header to read."""
    matrix_format_facts = {'juicer_dense': 'juicer_dense'}

    def resolutions(self, file):
        return _layer_resolutions(file)

    def sizes(self, file):
        return _layer_sizes(file) or None


READERS = {'mcool': CoolerReader(), 'juicer_dense': DenseReader(), 'hic': HicReader()}
READERS['cool'] = READERS['mcool']
_NONE = Reader()


def reader(fmt):
    """The reader of a format (one that says nothing for a format without one)."""
    return READERS.get(fmt, _NONE)


def is_divisive(name):
    """Whether a column or vector name is one a reader divides by."""
    return any(str(name) in r.divisive for r in set(READERS.values()))


def object_format(object_type, matrix_format_fact, external):
    """The format an object is: by its matrix_format fact, else by its type (a .hic file, a matrix at a cooler root or in
    a group), or None."""
    named = {k: v for r in set(READERS.values()) for k, v in r.matrix_format_facts.items()}.get(matrix_format_fact)
    if named is not None:
        return named
    for fmt in ('hic', 'mcool'):
        found = READERS[fmt].object_format(object_type, external)
        if found is not None:
            return found
    return None


def content_digest(path):
    """The content digest the reader of the format `path` is in gives (see Reader.content_digest), or None when no reader
    knows the file: an output of any other kind is identified by its bytes. The engine reaches no format but through here."""
    for each in dict.fromkeys(READERS.values()):
        found = each.content_digest(path)
        if found is not None:
            return found
    return None
