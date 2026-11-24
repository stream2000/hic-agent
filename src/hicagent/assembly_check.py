"""Which genome assembly an imported set's coordinates are on, from the coordinates themselves.

Two checks, run on every imported interval set against each candidate assembly of the asset set
(references/assembly_check/<assembly>.yaml: chromosome lengths and RefSeq transcription start sites per assembly):

1. Chromosome lengths. A row that starts at or past a chromosome's end cannot be on that assembly; rows that fit every
   chromosome are consistent with it (they do not show it). This is the check UCSC's tools make against
   <assembly>.chrom.sizes (bedToBigBed refuses a row past an end; bedClip removes them; Kent et al. 2010
   Bioinformatics 26:2204); interval ends are lower bounds of the chromosome lengths, so a row past an end shows a
   mismatch, and rows inside do not show a match.
2. Known loci. The share of row centres within TSS_WINDOW bp of a RefSeq transcription start site, on each
   candidate, against the share of the genome within that window (the rows' chromosomes weighted by their rows;
   one-sided exact binomial). Peaks of most factors and of open chromatin are enriched at promoters, and peak
   annotation reports exactly this (ChIPseeker annotatePeak, default tssRegion c(-3000, 3000): Yu, Wang & He 2015
   Bioinformatics 31:2382; HOMER annotatePeaks: Heinz et al. 2010 Mol Cell 38:576). Coordinates on another assembly
   of the same species fall off the TSSs by the distance the assemblies differ by there, so the same rows are compared
   on the matrices' assembly and on each other one of the species: the rows near a TSS on one only, against those near
   on the other only (McNemar's exact test: McNemar 1947 Psychometrika 12:153). Another assembly is read as the
   better fit only when it has significantly more such rows and its own share is above chance; a factor not enriched
   at promoters gives no difference and nothing is concluded (absence of enrichment is never read as a mismatch).

The result is a fact of the imported object (assembly_fit) and a sentence on the run (importing.coordinate_notes)."""
from functools import lru_cache
from pathlib import Path

import numpy as np
import pandas as pd
import yaml
from scipy.stats import binomtest

from . import chromnames

TSS_WINDOW = 3000   # ChIPseeker annotatePeak default tssRegion = c(-3000, 3000)
ALPHA = 0.05
ANCHORS = (('chrom', 'start', 'end'), ('chrom1', 'start1', 'end1'), ('chrom2', 'start2', 'end2'))


def load_candidates(references):
    """{assembly: {'species', 'lengths': {chrom: bp}, 'tss': Path}} from <references>/assembly_check/<assembly>.yaml
    (a tss path is relative to <references>); {} when there are none."""
    references = Path(references)
    out = {}
    for path in sorted((references / 'assembly_check').glob('*.yaml')):
        r = yaml.safe_load(path.read_text()) or {}
        out[path.stem] = {'species': r.get('species'), 'lengths': {str(c): int(n) for c, n in r['lengths'].items()},
                          'tss': references / r['tss']['path'] if r.get('tss') else None}
    return out


@lru_cache(maxsize=8)
def _sites(path):
    """{chromosome key: sorted TSS positions} of one known_loci table."""
    table = pd.read_csv(path, sep='\t', dtype={'chrom': str})
    return {chromnames.key(c): np.sort(g.pos.to_numpy()) for c, g in table.groupby('chrom')}


def _covered(sites, length, window):
    """bp of [0, length) within window of a site (the windows merged)."""
    if not len(sites):
        return 0
    lo, hi = np.clip(sites - window, 0, length), np.clip(sites + window + 1, 0, length)
    run_end = np.maximum.accumulate(hi)
    starts = np.r_[True, lo[1:] > run_end[:-1]]
    begin, idx = lo[starts], np.flatnonzero(starts)
    finish = np.r_[run_end[idx[1:] - 1], run_end[-1]]
    return int((finish - begin).sum())


def _rows(table):
    """(chromosome, start, end) of every interval; both anchors of a BEDPE."""
    parts = [table[[c, s, e]].set_axis(['chrom', 'start', 'end'], axis=1) for c, s, e in ANCHORS if c in table]
    rows = pd.concat(parts, ignore_index=True) if parts else pd.DataFrame(columns=['chrom', 'start', 'end'])
    rows['key'] = rows.chrom.astype(str).map(chromnames.key)
    return rows.astype({'start': 'int64', 'end': 'int64'})


def _near(rows, sites, window):
    """Whether each row's centre is within window bp of a site (rows on chromosomes without sites: False)."""
    near = np.zeros(len(rows), bool)
    centre = ((rows.start + rows.end) // 2).to_numpy()
    for k, idx in rows.groupby('key').indices.items():
        s = sites.get(k)
        if s is None or not len(s):
            continue
        at = np.searchsorted(s, centre[idx])
        left = np.abs(centre[idx] - s[np.clip(at - 1, 0, len(s) - 1)])
        right = np.abs(s[np.clip(at, 0, len(s) - 1)] - centre[idx])
        near[idx] = np.minimum(left, right) <= window
    return near


def fit(table, candidates, matrices=None, window=None):
    """The evidence for each candidate assembly: rows past its chromosome ends and the share of row centres near its
    TSSs, and for the matrices' assembly against each other one of the same species, which one more rows match.
    Rows on chromosomes no candidate has (unplaced contigs, chrY against a candidate without it) are left out."""
    window = TSS_WINDOW if window is None else window
    rows = _rows(table)
    keys = {chromnames.key(c) for r in candidates.values() for c in r['lengths']}
    rows = rows.loc[rows.key.isin(keys)].reset_index(drop=True)
    out, near, inside = {}, {}, {}
    for assembly, record in candidates.items():
        length = {chromnames.key(c): n for c, n in record['lengths'].items()}
        size = rows.key.map(length)
        on = size.notna().to_numpy()
        past = on & (rows.start >= size).to_numpy()
        over = on & ~past & (rows.end > size).to_numpy()
        entry = {'species': record['species'], 'rows': len(rows), 'off_chromosomes': int((~on).sum()),
                 'start_past_end': int(past.sum()), 'end_past_end': int(over.sum()), 'fits_lengths': not past.any()}
        if past.any():
            worst = rows.loc[past].assign(length=size[past]).groupby('chrom').agg(rows=('start', 'size'),
                                                                                  length=('length', 'first'),
                                                                                  furthest=('start', 'max'))
            entry['past'] = {str(c): {'rows': int(r.rows), 'length': int(r.length), 'furthest_start': int(r.furthest)}
                             for c, r in worst.head(3).iterrows()}
        inside[assembly] = on & ~past
        if record.get('tss') is not None and inside[assembly].any():
            sites = _sites(str(record['tss']))
            near[assembly] = _near(rows, sites, window) & inside[assembly]
            used = rows.loc[inside[assembly]]
            share = {k: _covered(sites.get(k, np.array([], int)), length[k], window) / length[k] for k in used.key.unique()}
            chance = float(used.key.map(share).mean())
            k, n = int(near[assembly].sum()), int(inside[assembly].sum())
            p = binomtest(k, n, chance, alternative='greater').pvalue if 0 < chance < 1 else 1.0
            entry.update(near_tss=k, n_tss=n, frac_near_tss=k / n, chance=chance, p_above_chance=float(p),
                         tss_reading='above_chance' if p < ALPHA else 'not_above_chance')
        out[assembly] = entry
    versus = {}
    if matrices in near:
        species = candidates[matrices]['species']
        for other in near:
            if other == matrices or candidates[other]['species'] != species:
                continue
            both = inside[matrices] & inside[other]
            a = int((near[matrices] & ~near[other] & both).sum())
            b = int((near[other] & ~near[matrices] & both).sum())
            p = float(binomtest(b, a + b, 0.5).pvalue) if a + b else 1.0
            better = (other if b > a and out[other]['tss_reading'] == 'above_chance' else
                      matrices if a > b and out[matrices]['tss_reading'] == 'above_chance' else None) if p < ALPHA else None
            versus[other] = {'rows': int(both.sum()), 'near_only_matrices': a, 'near_only_other': b, 'p': p,
                             'better': better}
    return {'window_bp': window, 'matrices': matrices, 'candidates': out, 'versus': versus,
            'likely': likely(out, versus, matrices)}


def fit_lengths(lengths, candidates, matrices=None):
    """The evidence of a file that states its chromosome lengths (a bigWig header): for each candidate assembly, the
    chromosomes both have (by key, chromnames) whose lengths are equal and those that differ. A stated length is the
    assembly's, not a lower bound, so it fits an assembly only when every shared chromosome's length is equal
    (mitochondria left out: hg19 chrM and GRCh37 MT differ while the nuclear chromosomes are the same). likely: the one
    candidate that fits (the matrices' when it is among several); None when none does or nothing is shared. likely and
    fits_lengths as in fit, so coordinate_notes and the compile-time assembly stop read it unchanged; sentence words it
    by its basis."""
    out = {}
    for assembly, record in candidates.items():
        theirs = {chromnames.key(c): n for c, n in record['lengths'].items()}
        shared = {c: (n, theirs[chromnames.key(c)]) for c, n in lengths.items()
                  if chromnames.key(c) in theirs and chromnames.key(c) != 'M'}
        differ = {c: {'file': a, 'assembly': b} for c, (a, b) in shared.items() if a != b}
        out[assembly] = {'species': record['species'], 'chromosomes': len(shared), 'off_chromosomes': len(lengths) - len(shared),
                         'differ': len(differ), 'fits_lengths': bool(shared) and not differ,
                         **({'lengths_differ': dict(list(differ.items())[:3])} if differ else {})}
    fitting = [a for a, e in out.items() if e['fits_lengths']]
    likely_ = matrices if matrices in fitting else (fitting[0] if len(fitting) == 1 else None)
    return {'matrices': matrices, 'likely': likely_, 'window_bp': TSS_WINDOW, 'candidates': out, 'versus': {},
            'basis': 'stated chromosome lengths'}


def likely(candidates, versus, matrices):
    """The assembly the evidence points to, or None: another one of the species when its TSSs match significantly
    more rows (or when the matrices' lengths are exceeded and its are not), the matrices' when it fits and matches
    more rows than every other one; None when nothing tells them apart."""
    others = [o for o, v in versus.items() if v['better'] == o]
    if len(others) == 1:
        return others[0]
    if matrices in candidates and not candidates[matrices]['fits_lengths']:
        species = candidates[matrices]['species']
        fitting = [a for a, c in candidates.items() if c['fits_lengths'] and c['species'] == species]
        return fitting[0] if len(fitting) == 1 else None
    if versus and all(v['better'] == matrices for v in versus.values()):
        return matrices
    return None


def _pct(x):
    return f'{100 * x:.1f}%'


def sentence(evidence, declared=None):
    """One sentence for the run on a set's assembly evidence, or None when it only agrees with a declared assembly
    that is the matrices'. declared: the registration's assembly (None: not declared)."""
    if not evidence or not evidence.get('candidates'):
        return None
    matrices, likely_ = evidence['matrices'], evidence['likely']
    if declared and likely_ in (None, matrices) and evidence['candidates'].get(matrices, {}).get('fits_lengths', True):
        return None
    cands = evidence['candidates']
    species = cands.get(matrices, {}).get('species')
    same = {a: c for a, c in cands.items() if c['species'] == species}
    # the other species' assemblies are named only when none of the matrices' species fits
    named = same if any(c['fits_lengths'] for c in same.values()) else cands
    fits = [a for a, c in named.items() if c['fits_lengths']]
    if evidence.get('basis') == 'stated chromosome lengths':
        differ = [f"{a} ({c['differ']} of {c['chromosomes']} chromosomes differ)" for a, c in named.items() if not c['fits_lengths']]
        parts = ["assembly check from the file's own chromosome lengths: equal to those of " + (', '.join(fits) or 'no candidate')
                 + (f"; not {', '.join(differ)}" if differ else '')]
        if likely_ and likely_ != matrices:
            parts.append(f'the file is most likely on {likely_}, not the matrices\' {matrices}: lift it to {matrices} '
                         '(UCSC liftOver or CrossMap) and declare that')
        elif likely_ == matrices:
            parts.append(f"consistent with the matrices' {matrices}")
        return '; '.join(parts)
    past = [f"{a} ({c['start_past_end']} rows start past an end)" for a, c in named.items() if not c['fits_lengths']]
    parts = ['assembly check from the coordinates: rows fit the chromosome lengths of ' + (', '.join(fits) or 'no candidate')
             + (f"; not {', '.join(past)}" if past else '')]
    shown = {a: c for a, c in cands.items() if 'frac_near_tss' in c and c['species'] == cands.get(matrices, c)['species']}
    if shown:
        parts.append(f"row centres within {evidence['window_bp'] // 1000} kb of a RefSeq TSS: "
                     + ', '.join(f"{a} {_pct(c['frac_near_tss'])} (chance {_pct(c['chance'])})" for a, c in shown.items()))
    for other, v in evidence.get('versus', {}).items():
        parts.append(f"near a TSS on {matrices} only {v['near_only_matrices']} rows, on {other} only {v['near_only_other']}"
                     f" (McNemar exact p {v['p']:.2g})")
    if likely_ and likely_ != matrices:
        parts.append(f'the coordinates are most likely on {likely_}, not the matrices\' {matrices}: lift the file to '
                     f'{matrices} (UCSC liftOver or CrossMap) and declare that')
    elif likely_ == matrices:
        parts.append(f"consistent with the matrices' {matrices}")
    else:
        parts.append('the known loci do not tell the assemblies apart for this set (no difference, or not enriched at '
                     'TSSs); check the assembly in the file\'s source')
    return '; '.join(parts)


CALLER_FILE_ROWS = 50000   # rows of a caller's interval file the find-time check reads: the head, not the whole file


def caller_file_line(path, kind, candidates, matrices):
    """One line for `find` on a caller's file whose coordinates the dataset's build does not hold, or '' when the file
    fits the dataset's own build (or is not a bigWig, BED or BEDPE). The checks are the import's, so find says before
    run what the compile would refuse: a bigWig by its header's chromosome lengths (fit_lengths), a BED or BEDPE by the
    first CALLER_FILE_ROWS rows against the candidate assemblies (fit). The file is not registered or changed.
    candidates: load_candidates of the asset set; matrices: the dataset's assembly."""
    if not candidates or not matrices:
        return ''
    kind = str(kind).lower()
    try:
        if kind in ('bigwig', 'bw'):
            from .importing import bigwig_chroms
            evidence = fit_lengths(bigwig_chroms(path), candidates, matrices)
        elif kind.split('.')[0] in ('bed', 'bedpe'):
            wide = kind.split('.')[0] == 'bedpe'
            names = ['chrom1', 'start1', 'end1', 'chrom2', 'start2', 'end2'] if wide else ['chrom', 'start', 'end']
            table = pd.read_csv(path, sep='\t', header=None, comment='#', usecols=range(len(names)), names=names,
                                nrows=CALLER_FILE_ROWS, dtype={names[0]: str, **({'chrom2': str} if wide else {})})
            table = table.loc[pd.to_numeric(table[names[1]], errors='coerce').notna()].astype({n: 'int64' for n in names if 'start' in n or 'end' in n})
            if table.empty:
                return ''
            evidence = fit(table, candidates, matrices)
        else:
            return ''
    except (OSError, ValueError, KeyError):
        return 'assembly not checked: the file could not be read as a bigWig, BED or BEDPE'
    likely_ = evidence['likely']
    if likely_ == matrices:
        return ''
    if likely_ is None:
        return (f"assembly not placed: the check (chromosome lengths, then known loci) does not say whether it is {matrices}, "
                'the dataset\'s build; check the file\'s source')
    return (f'fits {likely_}; this dataset is {matrices}: it would stop at compile (the engine does not convert '
            f'coordinates; liftOver the file to {matrices}, or use a dataset on {likely_})')
