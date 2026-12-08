"""Compute <out>/bins.<bin>.parquet and <out>/gc.<bin>.parquet from a genome FASTA (with .fai), run by
hicrun.fetch.ensure_gc inside a registered image (bioframe, pandas, pyarrow, pyfaidx):

    python _gc_table.py <genome.fa> <bin size> <out folder>

Bins: every chromosome of the .fai, in its order, cut at the bin size from 0 (the last bin ends at the chromosome's
length); columns chrom, start, end (start and end int32, as the reference tables hicrun was registered with). GC:
bioframe.frac_gc(mapped_only=True) per bin: the G+C share of the bases that are not N; a bin of only N is NaN."""
import sys
from pathlib import Path

import bioframe
import numpy as np
import pandas as pd


def main(fasta, size, out):
    size, out = int(size), Path(out)
    sizes = {}
    for line in Path(f'{fasta}.fai').read_text().splitlines():
        name, length = line.split('\t')[:2]
        sizes[name] = int(length)
    bins = bioframe.binnify(pd.Series(sizes), size)
    bins = bins.astype({'start': np.int32, 'end': np.int32})
    records = bioframe.load_fasta(str(fasta))
    gc = pd.concat([bioframe.frac_gc(group.reset_index(drop=True), records, mapped_only=True)
                    for _, group in bins.groupby('chrom', sort=False)], ignore_index=True)
    gc = gc[['chrom', 'start', 'end', 'GC']].astype({'start': np.int32, 'end': np.int32})
    for name, table in (('bins', bins[['chrom', 'start', 'end']]), ('gc', gc)):
        part = out / f'{name}.{size}.parquet.part'
        table.to_parquet(part, index=False)
        part.rename(out / f'{name}.{size}.parquet')
    print(f'{len(gc)} bins, {int(gc.GC.isna().sum())} without sequence')


if __name__ == '__main__':
    main(*sys.argv[1:4])
