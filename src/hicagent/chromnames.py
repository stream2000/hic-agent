"""Chromosome names in UCSC and Ensembl/NCBI spelling are one chromosome when they are the same sequence.

UCSC writes chr1, chrX, chrM; Ensembl and NCBI write 1, X, MT (GRCh37/b37, GRCh38, GRCm38/39, and the 1000 Genomes
b37 that Juicer's hg19 uses). For the primary chromosomes the two spellings differ only by the chr prefix and by
chrM / MT. A primary name's key is the name without a leading chr (any case), with M and MT (any case) as one key
(M); primary means letters and digits only (1, X, 2L, I; UCSC and Ensembl agree on these for human, mouse, fly,
yeast). Two names are the same chromosome when their keys are equal and,
where both lengths are known, the lengths are equal: GRCh38 chrM and MT are both the 16,569 bp rCRS, while hg19
chrM (16,571 bp, NC_001807) is not GRCh37 MT (16,569 bp, rCRS), so in hg19 the length check keeps them apart.
Unplaced and alternative contigs (chrUn_gl000220 / GL000220.1, chr6_ssto_hap7) are spelled differently beyond the
prefix and are matched only by their exact name.

Inside a run every chromosome name is spelled as the dataset's matrices spell it: a request's chroms, an
assembly's defaults, reference tables and an external file's chromosome column are renamed to that spelling, and
deliveries are written in it. References: UCSC hg19 and hg38 chromInfo and chromAlias tables; Ensembl GRCh37 /
GRCh38 and NCBI assembly reports (Sequence-Name / UCSC-style-name columns).

The same rule is copied into each asset set (operators/_chromnames.py), because an asset set imports only
hicagent.asset_api; tests/test_chromnames.py holds the copies to the same answers.
"""
import re

_PRIMARY = re.compile(r'[A-Za-z0-9]+')


def key(name):
    """The chromosome a name spells without chr (chr9 and 9 -> 9, chr2L and 2L -> 2L; chrM, M, MT -> M). A name
    with an underscore, dot or dash after the prefix (an unplaced or alternative contig) is its own key."""
    name = str(name)
    bare = name[3:] if name[:3].lower() == 'chr' else name
    if not _PRIMARY.fullmatch(bare):
        return name
    return 'M' if bare.upper() in ('M', 'MT') else bare


def is_primary(name):
    """A primary chromosome name (letters and digits after the optional chr: 1, X, 2L, chrM); an unplaced or alternative
    contig (chrUn_gl000220, chr6_ssto_hap7, GL000220.1) is not."""
    name = str(name)
    return bool(_PRIMARY.fullmatch(name[3:] if name[:3].lower() == 'chr' else name))


def rename(names, target, lengths=None):
    """{name: the spelling of the same chromosome in target} for each of names that target has under another spelling.

    target is a list of names or a {name: length} mapping; lengths, when given, maps names to their lengths. A name
    target already spells the same way is left out (nothing to rename); so is one whose length disagrees with the
    target's, one whose key two target names share, and chrM / MT unless both lengths are known."""
    target_lengths = dict(target) if isinstance(target, dict) else {}
    target = list(target)
    present = set(target)
    by_key = {}
    for t in target:
        by_key.setdefault(key(t), []).append(t)
    out = {}
    for name in names:
        if name in present:
            continue
        found = by_key.get(key(name), [])
        if len(found) != 1:
            continue
        a, b = (lengths or {}).get(name), target_lengths.get(found[0])
        if a is not None and b is not None and int(a) != int(b):
            continue
        if key(name) == 'M' and (a is None or b is None):
            continue   # chrM / MT differ in hg19 (16571 / 16569 bp): one only when both lengths are known and agree
        out[name] = found[0]
    return out


def spell(names, target, lengths=None):
    """names in target's spelling (unchanged where target has no matching name)."""
    mapping = rename(names, target, lengths)
    return [mapping.get(n, n) for n in names]


def show(names, n=3):
    """A few names for a message: 'chr9', 'chr22', … (n names, sorted as given)."""
    names = list(dict.fromkeys(str(c) for c in names))
    return ', '.join(repr(c) for c in names[:n]) + (', …' if len(names) > n else '')
