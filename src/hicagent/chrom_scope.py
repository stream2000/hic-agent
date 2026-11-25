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

CONTIG_BASE_HOW = ("declare it in the dataset's registration as contig_base: {<contig>: <chromosome>} when the contig "
                   "lies on an assembly chromosome's coordinates (a phased chrXmat / chrXpat on chrX): it then reads that "
                   "chromosome's tracks (data/registry/FIELDS.md)")


def contig_base(declared, matrices, assembly_sizes):
    """({contig: base as the assembly table spells it}, [problems]) of a dataset's contig_base (registry: {contig:
    assembly chromosome}). A haplotype contig of an allele-resolved map (phased chrXmat, chrXpat) lies on its base
    chromosome's coordinates, so every step that reads an assembly track reads the base's rows relabelled to the
    contig (the asset helpers, _common.assembly_table and chromsizes). Declared, not guessed from a suffix: suffixes
    differ by pipeline (mat/pat, _A/_B, .1/.2). A problem: the base is not in the assembly table, or the contig's
    registered length (the matrices' chromsizes) differs from the base's there, so the coordinates would not line
    up. matrices: {name: length} of the registered matrices; assembly_sizes: {name: length} of the table."""
    resolved, problems = {}, []
    for contig, base in (declared or {}).items():
        contig, base = str(contig), str(base)
        found = [t for t in assembly_sizes if t == base] or [t for t in assembly_sizes
                                                              if chromnames.key(t) == chromnames.key(base)]
        if len(found) != 1:
            problems.append(f"contig_base gives {contig} the base {base}, which the assembly table does not name "
                            f"(it names {chromnames.show(assembly_sizes, 30)})")
            continue
        length, base_length = matrices.get(contig), assembly_sizes[found[0]]
        if length is not None and base_length is not None and int(length) != int(base_length):
            problems.append(f"contig_base gives {contig} the base {base}, but {contig} is {int(length):,} bp in the "
                            f"registered matrices and {found[0]} is {int(base_length):,} bp in the assembly table: the "
                            f"coordinates would not line up, so {contig} cannot read {base}'s tracks")
            continue
        resolved[contig] = found[0]
    return resolved, problems

def homolog_rows(chroms, contig_bases):
    """The how.chroms_source rows for a chroms parameter that holds two or more contigs of one declared base: the
    homologs of a phased map (chrXmat and chrXpat on chrX) in one run. chroms: {parameter: [chromosomes]} (chroms_params);
    contig_bases: {contig: base} (contig_base). A run over both is a run over two chromosomes, so a table that names a
    chromosome has a row for each homolog, but a value the run gives once (a pair's value, a verdict, a median over all
    positions) pools them."""
    rows = []
    for param, names in sorted(chroms.items()):
        groups = {}
        for name in names:
            if name in contig_bases:
                groups.setdefault(contig_bases[name], []).append(name)
        rows += [{"kind": "homologs_pooled", "param": param, "base": base, "contigs": contigs}
                 for base, contigs in sorted(groups.items()) if len(contigs) > 1]
    return rows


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


def matching_problem(left, right, params):
    """A certain disjoint-input refusal for interval matchers, using the actual known objects."""
    def table_names(obj, *, left_side=False):
        path = obj.path
        if obj.type == "matrix" or path.suffix != ".parquet" or not path.is_file():
            return {}
        reference = obj.facts.get("reference") or {}
        lengths = {} if reference.get("lengths") == "lower_bound" else dict(reference.get("chroms") or [])
        if left_side and params.get("evaluable_only"):
            import pyarrow.parquet as pq
            if "evaluable" in pq.read_schema(path).names:
                frame = pd.read_parquet(path, columns=["chrom", "evaluable"])
                return {c: lengths.get(c) for c in frame.loc[frame.evaluable.astype(bool), "chrom"].astype(str).unique()}
        # Span removes trans loops. The anchor chromosome set alone cannot prove the span table is nonempty.
        if left_side and obj.type == "loop_set" and params.get("loop_unit") == "span":
            return {}
        rows = dict(reference["chroms"]) if reference.get("lengths_source") == "interval starts" else rows_by_chrom(path)
        return {c: lengths.get(c) for c in rows}

    a, b = table_names(left, left_side=True), table_names(right)
    if not a or not b or a.keys() & set(chromnames.spell(b, a, b)):
        return None

    def label(obj):
        return obj.facts.get("sample") or obj.facts.get("name") or str(obj.object_id)[:12]

    return (f"{left.type} {label(left)!r} names chromosomes {chromnames.show(a)}, "
            f"{right.type} {label(right)!r} names {chromnames.show(b)}. "
            "Check that both inputs use the same assembly and cover a common chromosome. "
            "For equivalent names that cannot be resolved, register the inputs with one unambiguous spelling "
            "per chromosome. For mitochondrial aliases, verify both sequence lengths before renaming.")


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


def source_lines(rows):
    """The lines for how.chroms_source: where a run's chromosome scope stood on the registered matrices instead of the
    assembly's table. outside_assembly: names the caller gave that every input matrix has and the table does not list
    (phased chrXmat / chrXpat, a spike-in contig), accepted as the data's own; no_assembly_table: the asset library has
    no table of the dataset's assembly, so the names (the default: the numbered chromosomes every matrix has) were
    checked against the matrices only; contig_base: the dataset's declared contigs that read their base chromosome's
    tracks ({'bases': {base: [contigs]}}); homologs_pooled: two or more of them in one chroms parameter."""
    lines = []
    for r in rows or []:
        if r['kind'] == 'contig_base':
            for base, contigs in r['bases'].items():
                names = ' and '.join([', '.join(contigs[:-1]), contigs[-1]] if len(contigs) > 1 else contigs)
                lines.append(f"{names} read {base}'s {r['assembly']} reference tracks (contig_base, same length).")
        elif r['kind'] == 'homologs_pooled':
            names = ' and '.join([', '.join(r['contigs'][:-1]), r['contigs'][-1]])
            first = r['contigs'][0]
            lines.append(f"{names} are homologs of {r['base']} in one run ({r['param']}): a table that names a chromosome "
                         f"has a row for each, but a value the run gives once (a pair's value, a verdict, a median over "
                         f"all positions or distances, a decay or insulation summary) pools them and cannot say which "
                         f"homolog changed. To read each homolog alone, run once per contig ({r['param']}: [{first}], "
                         f"then the other).")
        elif r['kind'] == 'outside_assembly':
            lines.append(f"Chromosomes outside the {r['assembly']} table ({r['param']}): {span(r['chroms'])} are in every "
                         f"input matrix but not in the assembly's chromosome table; they are analysed as the matrices "
                         f"have them, and nothing read from the assembly (GC, genes, arms) covers them; to give such a "
                         f"contig its chromosome's tracks, {CONTIG_BASE_HOW}.")
        else:
            how = ("the numbered chromosomes every registered matrix has" if r.get('from') == 'data'
                   else "as given, checked against the registered matrices")
            lines.append(f"No {r['assembly']} table in the asset library: {r['param']} = {span(r['chroms'], 4)} "
                         f"({len(r['chroms'])} chromosomes; {how}). Steps that read assembly tracks (GC, genes, arms) "
                         f"cannot run on this dataset until a {r['assembly']} table is added.")
    return lines
