"""Read stored cis matrix sums without decoding pixel blocks.

hictk 2.2.0 reads the count as `sumCount` in HiCFileReader::read_index.
Its CLI metadata and Python bindings do not expose that field. The Juicer
header supplies chromosome IDs, and its footer indexes each matrix header.
Juicer includes the mirror cell for off-diagonal contacts. hictk writes the
sum of just the stored pixels, the same convention as cooler.
"""
from functools import lru_cache
from math import isfinite
from pathlib import Path
import struct


def _read(stream, fmt):
    fields = struct.Struct('<' + fmt)
    return fields.unpack(stream.read(fields.size))


def _text(stream):
    value = bytearray()
    while (byte := stream.read(1)) != b'\0':
        if not byte:
            raise EOFError('unterminated .hic text')
        value.extend(byte)
    return value.decode()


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


@lru_cache(maxsize=128)
def _cis_counts(path, size, mtime_ns, resolution, chroms):
    with Path(path).open('rb') as stream:
        if stream.read(4) != b'HIC\0':
            return None
        version, footer = _read(stream, 'iq')
        if version not in (6, 7, 8, 9) or not 16 <= footer < size:
            return None
        _text(stream)  # assembly
        if version == 9:
            _read(stream, 'qq')  # normalization vector index
        (attributes,) = _read(stream, 'i')
        metadata = dict((_text(stream), _text(stream)) for _ in range(attributes))
        software = metadata.get('software', '').casefold()
        basis = 'raw cis contacts' if 'hictk' in software else 'stored .hic cis matrix sums'
        (nchroms,) = _read(stream, 'i')
        wanted = set(chroms)
        keys = set()
        for index in range(nchroms):
            name = _text(stream)
            _read(stream, 'q' if version == 9 else 'i')
            if name.lower() not in ('all', '__all__') and (not wanted or name in wanted):
                keys.add(f'{index}_{index}')
        if not keys:
            return None
        stream.seek(footer)
        _read(stream, 'q' if version == 9 else 'i')  # footer byte count
        (entries,) = _read(stream, 'i')
        offsets = []
        for _ in range(entries):
            key = _text(stream)
            offset, _ = _read(stream, 'qi')
            if key in keys:
                if not 16 <= offset < footer:
                    return None
                offsets.append(offset)
        counts = [_count(stream, offset, resolution) for offset in offsets]
        return (round(sum(counts)), basis) if counts and None not in counts else None


def cis_depth(path, resolution, chroms):
    """A stored sum and its convention, for the selected chromosomes and bin size."""
    try:
        stat = Path(path).stat()
        return _cis_counts(path, stat.st_size, stat.st_mtime_ns, resolution, tuple(sorted(set(chroms))))
    except (OSError, EOFError, UnicodeError, struct.error):
        return None
