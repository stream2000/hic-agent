"""Chromosomes a run's chroms leaves out although its registered inputs cover them.

A registered track or interval set (an imported external set) carries its own chromosomes; the run's `chroms`
(the caller's, the dataset's, or the assembly's autosomes) says where the analysis goes. When the second is narrower
than the first the objects on the left-out chromosomes (chrX domains of a TAD set, bins of a PC1 track) would
vanish into a class or a status without a word. compile records them in how.chroms_excluded; the plan page, the run reply and the cards read the same
lines from here, and an operator that labels objects (compartment_domain_coverage) marks them excluded_by_chroms
instead of a biological class.

Why the default chroms is not widened to follow the registered data: the autosomes are the stated default of every
template (assembly.autosomes), sex chromosomes differ in copy number between samples and sexes, and a default that
changes with whichever file happens to be registered would make one question mean different things on two datasets;
the caller (or the dataset's `defaults.chroms`) widens it, and this note says when that is wanted."""
from functools import lru_cache

import pandas as pd

from . import chromnames

NOUNS = {'tad_set': 'domains', 'domain_set': 'domains', 'signal_track': 'bins', 'pc1_track': 'bins',
         'peak_set': 'peaks', 'loop_set': 'loops', 'boundary_set': 'boundaries', 'feature_set': 'features'}
_COLUMNS = (('chrom',), ('chrom1', 'chrom2'))


def chroms_params(values):
    """{name: [chromosomes]} of the resolved parameters that say where the analysis goes: `chroms` and `<x>_chroms`
    (qc_chroms), not `exclude_chroms` (what to leave out). An empty list is every chromosome: not listed."""
    return {n: [str(c) for c in v] for n, v in values.items()
            if (n == 'chroms' or n.endswith('_chroms') and not n.startswith('exclude'))
            and isinstance(v, (list, tuple)) and v}


@lru_cache(maxsize=64)
def _rows_by_chrom(path, mtime_ns):
    """{chromosome: rows on it} of an imported table (a BEDPE row counts on each chromosome of its anchors)."""
    import pyarrow.parquet as pq
    names = pq.read_schema(path).names
    columns = next((c for c in _COLUMNS if all(x in names for x in c)), None)
    if not columns:
        return {}
    table = pd.read_parquet(path, columns=list(columns)).astype(str)
    return {str(c): int(table.eq(c).any(axis=1).sum()) for c in pd.unique(table.to_numpy().ravel())}


def rows_by_chrom(path):
    from pathlib import Path
    path = Path(path)
    return _rows_by_chrom(str(path), path.stat().st_mtime_ns)


def excluded(chroms, counts, matrices):
    """{chromosome: rows} of a set (counts: {chromosome: rows}) on chromosomes the matrices have and `chroms` leaves
    out. Chromosomes the matrices lack are not here (importing.rows_off_matrices says those)."""
    wanted = {chromnames.key(c) for c in chroms}
    have = {chromnames.key(c) for c in matrices}
    return {c: n for c, n in sorted(counts.items(), key=lambda kv: -kv[1])
            if chromnames.key(c) in have and chromnames.key(c) not in wanted}


def records(values, sets, matrices):
    """how.chroms_excluded: one row per (chroms parameter, input set) that covers chromosomes the parameter leaves out.
    sets: [{'input': slot, 'set': name, 'type': type, 'counts': {chromosome: rows}}]."""
    out = []
    for param, chroms in chroms_params(values).items():
        for s in sets:
            left = excluded(chroms, s['counts'], matrices)
            if left:
                out.append({'param': param, 'input': s['input'], 'set': s['set'], 'type': s['type'],
                            'chroms_used': chroms, 'excluded': left, 'rows': sum(left.values()),
                            'rows_in_set': sum(s['counts'].values())})
    return out


def span(chroms, limit=6):
    chroms = list(chroms)
    return ', '.join(chroms[:limit]) + (f' … (+{len(chroms) - limit})' if len(chroms) > limit else '')


def chrom_scope_lines(rows):
    """The lines for how.chroms_excluded: which chromosomes of which registered input the run leaves out, how many
    objects that is, and where to widen it. [] when nothing is left out."""
    lines = []
    for r in rows or []:
        noun = NOUNS.get(r['type'], 'rows')
        per = ', '.join(f"{c} {n}" for c, n in list(r['excluded'].items())[:6])
        lines.append(
            f"Chromosomes left out by {r['param']}: the registered {r['type']} {r['set']} (input {r['input']}) has "
            f"{r['rows']} of its {r['rows_in_set']} {noun} on {span(r['excluded'])} ({per}), but {r['param']} is "
            f"{span(r['chroms_used'], 4)} ({len(r['chroms_used'])} chromosomes), so they are not analysed: they are "
            f"marked excluded_by_chroms where the result lists them, not given a class, and the results speak only for "
            f"the chromosomes in {r['param']}. To include them give {r['param']} with those chromosomes added.")
    return lines


def standard_default_lines(rows):
    """The lines for how.standard_defaults: a parameter the call and the dataset left open that took the template's lab
    standard value (`standard_defaults` of the query), with its rule and source and how to replace it."""
    return [f"Lab standard default ({r['name']}): {r['param']} = {span(r['value'], 4)} ({len(r['value'])} chromosomes; "
            f"{r['rule']}). Source: {r['source']}. Give {r['param']} (or the dataset's defaults.{r['param']}) to replace it."
            for r in rows or []]
