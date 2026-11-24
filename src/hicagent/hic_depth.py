"""Read stored cis matrix sums without decoding pixel blocks (the .hic reader, formats/hic.cis_sums, reads them; the
requested chromosomes are matched to the file's by the one spelling rule in readers)."""
from functools import lru_cache
from pathlib import Path
import struct

from .readers import reader


@lru_cache(maxsize=128)
def _cis_counts(path, size, mtime_ns, resolution, chroms):
    return reader('hic').cis_sums(path, resolution, chroms)


def cis_depth(path, resolution, chroms):
    """A stored sum and its convention, for the selected chromosomes and bin size."""
    try:
        stat = Path(path).stat()
        return _cis_counts(path, stat.st_size, stat.st_mtime_ns, resolution, tuple(sorted(set(chroms))))
    except (OSError, EOFError, UnicodeError, struct.error):
        return None
