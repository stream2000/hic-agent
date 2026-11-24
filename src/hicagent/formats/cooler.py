"""cooler / mcool: the layers a file holds (from its HDF5 groups, not its suffix), the weight columns and the pixels per
chromosome, and a digest of the file's content that leaves the write times out. Cached by (path, size, mtime) except the
digest (computed once per output by the caller).

A reader script: functions over a file path that return plain JSON-able data; the standard library and the format
libraries (h5py, numpy) only, no import from hicagent (it moves into an asset set as it is). hicagent/readers.py turns
the data into the contract's record."""
from __future__ import annotations

import functools
import hashlib
from pathlib import Path

# the one attribute the cooler writers stamp with the time of writing (root attribute, second resolution)
TIME_ATTRIBUTES = frozenset({'creation-date'})
DIGEST_SCHEME = 'cooler-content-v1'
_BLOCK_BYTES = 64 << 20


@functools.lru_cache(maxsize=256)
def _layers(path, size, mtime_ns):
    import h5py
    try:
        with h5py.File(path, 'r') as h5:
            found = []
            if 'resolutions' in h5:
                found = [{'bin_size': int(name), 'group': f'/resolutions/{name}'} for name in h5['resolutions']]
            elif 'bins' in h5:
                found = [{'bin_size': int(h5.attrs.get('bin-size', 0)) or None, 'group': ''}]
            return found
    except (OSError, KeyError, ValueError):
        return None


def layers(path):
    """[{bin_size, group}] a cooler file holds, read from its own HDF5 groups: /resolutions/<n> for a multi-resolution
    file, '' (the root) for a single-resolution cooler (bin_size None when it records none), whatever the file is
    called. None when it cannot be read."""
    try:
        stat = Path(path).stat()
    except OSError:
        return None
    return _layers(str(path), stat.st_size, stat.st_mtime_ns)


@functools.lru_cache(maxsize=512)
def _weights(path, group, column, size, mtime_ns):
    import h5py
    import numpy as np
    try:
        with h5py.File(path, 'r') as h5:
            base = h5[group.lstrip('/')] if group else h5
            finite = np.isfinite(base['bins'][column][:])
            by_chrom, counts = {}, {}
            try:
                names = [n.decode() if isinstance(n, bytes) else str(n) for n in base['chroms']['name'][:]]
                offsets = base['indexes']['chrom_offset'][:]
                by_chrom = {names[i]: bool(finite[offsets[i]:offsets[i + 1]].any()) for i in range(len(names))}
                counts = {names[i]: [int(offsets[i + 1] - offsets[i]), int(finite[offsets[i]:offsets[i + 1]].sum())]
                          for i in range(len(names))}
            except (KeyError, IndexError):
                pass
            return {'finite': bool(finite.any()), 'by_chrom': by_chrom, 'n_bins': int(len(finite)),
                    'n_finite': int(finite.sum()), 'counts': counts}
    except (OSError, KeyError, ValueError):
        return None


def weights(path, group, column):
    """{'finite': any finite weight, 'by_chrom': {chromosome: any finite}, 'n_bins', 'n_finite', 'counts': {chromosome:
    [bins, finite bins]}} of one weight column of a cooler layer, or None when it cannot be read here (the file checks say
    why). Only that column is read, once per file version."""
    try:
        stat = Path(path).stat()
    except OSError:
        return None
    return _weights(str(path), group or '', column, stat.st_size, stat.st_mtime_ns)


@functools.lru_cache(maxsize=512)
def _pixels(path, group, size, mtime_ns):
    import h5py
    try:
        with h5py.File(path, 'r') as h5:
            base = h5[group.lstrip('/')] if group else h5
            names = [n.decode() if isinstance(n, bytes) else str(n) for n in base['chroms']['name'][:]]
            offsets = base['indexes']['chrom_offset'][:]
            bin1 = base['indexes']['bin1_offset'][:]
            return {names[i]: int(bin1[offsets[i + 1]] - bin1[offsets[i]]) for i in range(len(names))}
    except (OSError, KeyError, ValueError):
        return None


def pixels(path, group):
    """{chromosome name: stored pixels whose first bin is on it} of a cooler layer, or None when unreadable."""
    try:
        stat = Path(path).stat()
    except OSError:
        return None
    return _pixels(str(path), group or '', stat.st_size, stat.st_mtime_ns)


def empty_chroms(path, group):
    """[chromosome names] with no stored pixel whose first bin is on them, or None when the layer cannot be read."""
    found = pixels(path, group)
    return None if found is None else [name for name, count in found.items() if not count]


def _is_cooler(h5):
    """A single-resolution cooler (bins, chroms, pixels, indexes at the root) or a multi-resolution one (/resolutions)."""
    return 'resolutions' in h5 or all(name in h5 for name in ('bins', 'chroms', 'pixels'))


def _feed_value(digest, value):
    """One attribute or dataset value in a fixed byte form (type tag, then length-prefixed bytes)."""
    import numpy as np
    if isinstance(value, bytes):
        digest.update(b's' + len(value).to_bytes(8, 'little') + value)
    elif isinstance(value, str):
        _feed_value(digest, value.encode('utf-8'))
    elif isinstance(value, np.ndarray) and value.dtype.kind == 'O':
        digest.update(b'o' + str(value.shape).encode())
        for item in value.ravel():
            _feed_value(digest, item)
    elif isinstance(value, (np.ndarray, np.generic)):
        array = np.ascontiguousarray(value)
        digest.update(b'a' + str(array.dtype).encode() + str(array.shape).encode() + array.tobytes())
    else:
        digest.update(b'r' + repr(value).encode())


def _feed_group(digest, group, path):
    import h5py
    digest.update(f'G {path}\n'.encode())
    for name in sorted(group.attrs):
        if name not in TIME_ATTRIBUTES:
            digest.update(f'A {name}\n'.encode())
            _feed_value(digest, group.attrs[name])
    for name in sorted(group):
        link = group.get(name, getlink=True)
        if not isinstance(link, h5py.HardLink):
            digest.update(f'L {path}/{name} {type(link).__name__}\n'.encode())
            continue
        item = group[name]
        child = f'{path}/{name}'
        if isinstance(item, h5py.Group):
            _feed_group(digest, item, child)
        else:
            _feed_dataset(digest, item, child)


def _feed_dataset(digest, dataset, path):
    digest.update(f'D {path} {dataset.dtype} {dataset.shape}\n'.encode())
    for name in sorted(dataset.attrs):
        if name not in TIME_ATTRIBUTES:
            digest.update(f'A {name}\n'.encode())
            _feed_value(digest, dataset.attrs[name])
    if dataset.shape == ():
        _feed_value(digest, dataset[()])
        return
    row = max(1, dataset.dtype.itemsize) * max(1, int(dataset.size // dataset.shape[0]) if dataset.shape[0] else 1)
    step = max(1, _BLOCK_BYTES // row)
    if dataset.chunks:
        step = max(dataset.chunks[0], step // dataset.chunks[0] * dataset.chunks[0])
    for lo in range(0, dataset.shape[0], step):
        _feed_value(digest, dataset[lo:lo + step])


def content_digest(path):
    """`cooler-content-v1:<sha256>` of a cooler or mcool file's content, or None for a file that is not one.

    The digest covers the structure (every group and dataset path, dtype and shape), every dataset's values and every
    attribute, and leaves out what the writers stamp with the time they ran: the root attribute `creation-date` and the
    HDF5 object-header times, which the HDF5 API reads only through its object-info call and which no dataset or
    attribute holds. Compression, chunking and storage layout are not content either. Two files hold the same
    content exactly when their digests are equal; a changed weight, count, bin or attribute changes it."""
    import h5py
    try:
        if not h5py.is_hdf5(str(path)):
            return None
        with h5py.File(path, 'r') as h5:
            if not _is_cooler(h5):
                return None
            digest = hashlib.sha256(DIGEST_SCHEME.encode() + b'\n')
            _feed_group(digest, h5, '')
    except OSError:
        return None
    return f'{DIGEST_SCHEME}:{digest.hexdigest()}'
