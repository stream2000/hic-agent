"""A minimal .hic file, written to the layout hicagent.formats.hic (its header, vectors and cis records) and hic_depth read: the header (genome id, chromosomes,
BP resolutions), the footer's matrix index (one cis matrix key per chromosome that has contacts), the normalization
vector index per resolution and chromosome. No pixel data: nothing in the engine reads it at plan time."""
import struct


def _text(value):
    return value.encode() + b'\0'


def write_hic(path, *, chroms, resolutions, vectors=None, cis=None, genome='hg19', version=8, software=None, sums=None,
              values=None):
    """chroms: [(name, length)] (the whole-genome 'All' entry is added as index 0); vectors: {resolution: {name: [chrom
    indexes of the entries it has]}} (the indexes count 'All' as 0 and the first chromosome as 1; every chromosome by
    default); cis: the chromosome indexes with a cis matrix (default: every chromosome); sums: {chromosome index:
    {resolution: stored cis sum}} written into that chromosome's matrix record (0 by default); values: {(name, resolution,
    chrom index): [numbers]} the vector blocks the index entries of those vectors point at (a 32-bit count and doubles in
    version 8, a 64-bit count and floats in version 9); an entry without one points at nothing."""
    chroms = [('All', sum(l for _n, l in chroms) // 1000)] + list(chroms)
    wide = 'q' if version == 9 else 'i'
    meta = {'software': software} if software else {}
    head = b''.join([_text(genome)])
    attrs = struct.pack('<i', len(meta)) + b''.join(_text(k) + _text(v) for k, v in meta.items())
    body = struct.pack('<i', len(chroms)) + b''.join(_text(n) + struct.pack('<' + wide, l) for n, l in chroms)
    body += struct.pack('<i', len(resolutions)) + b''.join(struct.pack('<i', r) for r in resolutions)
    body += struct.pack('<i', 0)    # no fragment resolutions
    cis = list(range(1, len(chroms))) if cis is None else cis
    sums = sums or {}
    vectors = {r: {n: list(range(1, len(chroms))) for n in names} if isinstance(names, (list, tuple)) else names
               for r, names in (vectors or {}).items()}
    rows = [(n, i, 'BP', r) for r, per in vectors.items() for n, chs in per.items() for i in chs]
    values = values or {}
    count_format, value_format = ('q', 'f') if version == 9 else ('i', 'd')
    blocks = {(n, r, i): struct.pack('<' + count_format, len(v)) + struct.pack(f'<{len(v)}{value_format}', *v)
              for (n, r, i), v in values.items()}

    def norm_of(positions):
        norm = b''.join(_text(n) + struct.pack('<i', i) + _text(u) + struct.pack('<i', r)
                        + struct.pack('<q' + wide, *positions.get((n, r, i), (0, 0)))
                        for n, i, u, r in rows)
        return struct.pack('<i', len(rows)) + norm
    fixed = 4 + 4 + 8 + (16 if version == 9 else 0)
    start = fixed + len(head) + len(attrs) + len(body)

    def matrix(i):
        zooms = b''.join(_text('BP') + struct.pack('<iffffiiii', z, float(sums.get(i, {}).get(r, 0)), 0, 0, 0, r, 1, 1, 0)
                         for z, r in enumerate(resolutions))
        return struct.pack('<iii', i, i, len(resolutions)) + zooms
    records, offsets, at = b'', {}, start
    for i in cis:
        offsets[i] = at
        record = matrix(i)
        records += record
        at += len(record)
    entries = [f'{i}_{i}' for i in cis]
    index = b''.join(_text(f'{i}_{i}') + struct.pack('<qi', offsets[i], 0) for i in cis)
    footer = struct.pack('<i', len(entries)) + index
    footer_pos = at

    def assemble(norm_index):
        if version == 9:
            norm_pos = footer_pos + 8 + len(footer)
            header = b'HIC\0' + struct.pack('<iq', version, footer_pos) + head + struct.pack('<qq', norm_pos, len(norm_index))
            return header + attrs + body + records + struct.pack('<q', len(footer)) + footer + norm_index
        footer_bytes = footer + struct.pack('<i', 0) + struct.pack('<i', 0) + norm_index    # no expected-value vectors
        header = b'HIC\0' + struct.pack('<iq', version, footer_pos) + head
        return header + attrs + body + records + struct.pack('<i', len(footer_bytes)) + footer_bytes
    out = assemble(norm_of({}))
    if blocks:    # the index has the same size whatever the positions, so the blocks go after it at known offsets
        positions, at = {}, len(out)
        for key, block in blocks.items():
            positions[key], at = (at, len(block)), at + len(block)
        out = assemble(norm_of(positions)) + b''.join(blocks.values())
    path.write_bytes(out)
    return path
