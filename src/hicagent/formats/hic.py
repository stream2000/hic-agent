"""Juicer .hic: the header and footer a plan can read without a Juicer tool, the vectors held at each resolution, the
chromosomes with no matrix record, and the stored cis matrix sums (read as hictk 2.2.0 reads the count, `sumCount`, in
HiCFileReader::read_index; its CLI and Python bindings do not expose that field). Juicer includes the mirror cell for
off-diagonal contacts; hictk writes the sum of just the stored pixels, the same convention as cooler. Cached by (path, size, mtime), as hic_depth's cis counts are.

A reader script: functions over a file path that return plain JSON-able data, standard library only, no import from
hicagent (it moves into an asset set as it is). hicagent/readers.py turns the data into the contract's record."""
from __future__ import annotations

import functools
import struct
from math import isfinite
from pathlib import Path

# Juicer vectors that divide (cooler balanced = raw / (v_i * v_j)); every other is a multiplying weight. One table
# for the conversion's refusal, hic_to_cooler's carried columns and cooler's own reading (cooler 0.9.3 flags only
# KR, VC, VC_SQRT; SCALE is divisive by what juicer_tools writes but no reader flags it).
DIVISIVE_VECTORS = ('KR', 'VC', 'VC_SQRT', 'SCALE')
# The order a native .hic read falls back through when the files lack the value a template or operator fixes:
# SCALE, the juicer_tools 1.22.01 default and the lab pipeline's -k; KR, the default of juicer_tools 1.9.9.
VECTOR_ORDER = ('SCALE', 'KR')
# The resolutions juicer_tools hiccups runs at, merged (the lab pipeline's call); the native route and the cooler route
# both need a layer at each of them.
HICCUPS_RESOLUTIONS = (5000, 10000, 25000)


def _read(stream, fmt):
    fields = struct.Struct('<' + fmt)
    data = stream.read(fields.size)
    if len(data) != fields.size:
        raise EOFError('truncated .hic')
    return fields.unpack(data)


def _text(stream):
    value = bytearray()
    while (byte := stream.read(1)) != b'\0':
        if not byte:
            raise EOFError('unterminated .hic text')
        value.extend(byte)
    return value.decode()


def _norm_index(stream, count, version, end=None):
    """[(type, chrom index, unit, bin size, position, size in bytes)] of `count` normalization vector index entries at the
    stream's position.
    version 9 sizes are 64-bit; the reader tries that, then 32-bit, and keeps the one that ends where `end` says."""
    start = stream.tell()
    for width in (('q', 'i') if version > 8 else ('i',)):
        stream.seek(start)
        rows = []
        for _ in range(count):
            kind = _text(stream)
            (chrom,) = _read(stream, 'i')
            unit = _text(stream)
            (size,) = _read(stream, 'i')
            position, nbytes = _read(stream, 'q' + width)
            rows.append((kind, chrom, unit, size, position, nbytes))
        if end is None or stream.tell() == end:
            return rows
    raise ValueError('normalization vector index does not fit its recorded size')


def _skip_expected(stream, version):
    """Move past the expected-value sections of a version <= 8 footer (they precede the vector index): the raw ones
    (unit, bin size, values, chromosome scale factors), then the normalized ones (the vector's type first)."""
    scalar = struct.calcsize('<' + ('f' if version > 8 else 'd'))
    for named in (False, True):
        (count,) = _read(stream, 'i')
        for _ in range(count):
            if named:
                _text(stream)
            _text(stream)
            _read(stream, 'i')
            (values,) = _read(stream, 'i')
            stream.seek(values * scalar, 1)
            (scales,) = _read(stream, 'i')
            stream.seek(scales * (4 + scalar), 1)


@functools.lru_cache(maxsize=256)
def _header(path, size, mtime_ns):
    with Path(path).open('rb') as stream:
        if stream.read(4) != b'HIC\0':
            return None
        version, footer = _read(stream, 'iq')
        if version not in (6, 7, 8, 9) or not 16 <= footer < size:
            return None
        genome = _text(stream)
        index = _read(stream, 'qq') if version == 9 else None
        (attributes,) = _read(stream, 'i')
        metadata = dict((_text(stream), _text(stream)) for _ in range(attributes))
        (nchroms,) = _read(stream, 'i')
        chroms = []
        for _ in range(nchroms):
            name = _text(stream)
            (length,) = _read(stream, 'q' if version == 9 else 'i')
            chroms.append((name, length))
        (nbp,) = _read(stream, 'i')
        bp = [_read(stream, 'i')[0] for _ in range(nbp)]
        header = {'version': version, 'genome': genome, 'metadata': metadata, 'chroms': chroms, 'resolutions': bp,
                  'footer': footer, 'vectors': None, 'vector_at': None, 'cis_offsets': None}
        stream.seek(footer)
        _read(stream, 'q' if version == 9 else 'i')           # footer byte count
        (entries,) = _read(stream, 'i')
        cis = {}
        for _ in range(entries):
            name = _text(stream)
            offset, _n = _read(stream, 'qi')
            if name.split('_')[0] == name.split('_')[-1]:
                cis[name] = offset
        header['cis_offsets'] = cis
        # the vectors held per resolution: {bin size: {vector name: [chromosome indexes]}}
        try:
            if version == 9:
                position, length = index
                if length > 0:
                    stream.seek(position)
                    (count,) = _read(stream, 'i')
                    rows = _norm_index(stream, count, version, position + length)
                else:
                    rows = []
            else:
                _skip_expected(stream, version)
                (count,) = _read(stream, 'i')
                rows = _norm_index(stream, count, version)
            vectors, at = {}, {}
            for kind, chrom, unit, resolution, position, nbytes in rows:
                if unit == 'BP':
                    vectors.setdefault(str(resolution), {}).setdefault(kind, []).append(chrom)
                    at[f'{kind}|{chrom}|{resolution}'] = [position, nbytes]
            header['vectors'], header['vector_at'] = vectors, at
        except (EOFError, ValueError, struct.error, UnicodeError):
            header['vectors'] = None
        return header


def header(path):
    """What a .hic file says of itself: version, genome id, chromosomes [(name, length)], BP resolutions, and
    `vectors` {"<bin size>": {vector: [chromosome indexes]}} from the footer (None when the index cannot be read),
    `cis_offsets` {'i_i': position of chromosome i's cis matrix}, or None when the file is not a readable .hic. One reader for every plan-time question about a .hic."""
    try:
        stat = Path(path).stat()
        return _header(str(path), stat.st_size, stat.st_mtime_ns)
    except (OSError, EOFError, UnicodeError, struct.error):
        return None


def vectors(path):
    """{"<bin size>": [normalization vector names]} the .hic holds at each BP resolution (from its footer index), or None
    when the file is not a readable .hic or its index cannot be read."""
    head = header(path)
    if not head or head['vectors'] is None:
        return None
    return {res: sorted(per) for res, per in head['vectors'].items()}


def vector_counts(path, name, resolution, chroms=()):
    """{'n_bins', 'n_finite', 'by_chrom': {chromosome: [bins, finite bins]}} of the normalization vector `name` at one BP
    resolution, over the chromosomes named (as the file spells them; none named: every chromosome that has the vector,
    the all-genome pseudo-chromosome left out), read from the vector blocks the footer index points at (version 8:
    a 32-bit count and doubles; version 9: a 64-bit count and floats). None when the file is not a readable .hic, the
    vector is not held for a chromosome asked for, or a block is not the size its index entry says."""
    head = header(path)
    if not head or not head['vector_at']:
        return None
    version = head['version']
    count_format, value_format = ('q', 'f') if version > 8 else ('i', 'd')
    wanted = set(chroms)
    out, total, finite = {}, 0, 0
    with Path(path).open('rb') as stream:
        for index, (chrom, _length) in enumerate(head['chroms']):
            if chrom.lower() in ('all', '__all__') or (wanted and chrom not in wanted):
                continue
            at = head['vector_at'].get(f'{name}|{index}|{resolution}')
            if at is None:
                if wanted:
                    return None
                continue
            position, nbytes = at
            try:
                stream.seek(position)
                (values,) = _read(stream, count_format)
                size = struct.calcsize('<' + value_format)
                if nbytes != struct.calcsize('<' + count_format) + values * size:
                    return None
                data = stream.read(values * size)
                if len(data) != values * size:
                    return None
            except (EOFError, struct.error):
                return None
            numbers = struct.unpack(f'<{values}{value_format}', data)
            n = sum(1 for x in numbers if isfinite(x) and x > 0)
            out[chrom] = [values, n]
            total, finite = total + values, finite + n
    if wanted and set(out) != wanted:
        return None
    return {'n_bins': total, 'n_finite': finite, 'by_chrom': out} if out else None


def empty_chroms(path):
    """[chromosome names] with no cis matrix record in the footer (the all-genome pseudo-chromosome left out), or None when
    the file is not a readable .hic."""
    head = header(path)
    if not head:
        return None
    held = head['cis_offsets']
    return [name for i, (name, _l) in enumerate(head['chroms'])
            if name.lower() not in ('all', '__all__') and f'{i}_{i}' not in held]


def _count(stream, offset, resolution):
    stream.seek(offset)
    _, _, zooms = _read(stream, 'iii')
    for _ in range(zooms):
        unit = _text(stream)
        _, total, _, _, _, size, _, _, blocks = _read(stream, 'iffffiiii')
        if unit == 'BP' and size == resolution:
            # Some writers leave the sum unset even when the matrix has pixels.
            return total if isfinite(total) and (total > 0 or total == blocks == 0) else None
        stream.seek(16 * blocks, 1)
    return None


def cis_sums(path, resolution, chroms=()):
    """{'total': the stored cis contacts, 'basis': what the number is} summed over the chromosomes named (as the file
    spells them; none named: every chromosome but the all-genome pseudo-chromosome) at one BP resolution, read from the
    matrix headers without decoding pixel blocks; None when the file is not a readable .hic, a named chromosome is not
    in it, or a matrix stores no sum."""
    head = header(path)
    if head is None:
        return None
    software = head['metadata'].get('software', '').casefold()
    basis = 'raw cis contacts' if 'hictk' in software else 'stored .hic cis matrix sums'
    wanted = set(chroms)
    keys = {f'{index}_{index}' for index, (name, _length) in enumerate(head['chroms'])
            if name.lower() not in ('all', '__all__') and (not wanted or name in wanted)}
    if not keys:
        return None
    offsets = [offset for name, offset in head['cis_offsets'].items() if name in keys]
    if any(not 16 <= offset < head['footer'] for offset in offsets):
        return None
    with Path(path).open('rb') as stream:
        counts = [_count(stream, offset, resolution) for offset in offsets]
    return {'total': round(sum(counts)), 'basis': basis} if counts and None not in counts else None
