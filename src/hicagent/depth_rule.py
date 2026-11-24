"""Which depth branch a plan computes and which one each measure's main number reads.

The template says, per family seeds parameter, which of its measures have a same-depth reading and whether each is
declared depth-sensitive (`depth_rule:`, generated from the registry's `depth_sensitive`). At compile time:

- **Depth.** Each selected sample's cis contacts on the analysed chromosomes at the family's bin size (one read of
  the matrix per sample and chromosome, kept in the workspace's `cis_contacts.json`, keyed by the file's path, size
  and modification time). For a .hic-only layer, read the stored cis sums from its matrix headers.
- **Covered.** Each measure is checked on the sample pairs its own verdict compares (pairs()): the reference
  condition's replicate pairs against the reference with each other condition; for a verdict that sets one condition
  against another's baseline (a second baseline) also that condition's replicates against it x the compared one; for an
  ordered series each step's two conditions; for the replicate-agreement rule each condition's replicate pairs against
  those of the other conditions. Which parameters name the conditions and the order is the verdict's own declaration
  (`compares`, see KINDS), never the engine's. When on every one of them the largest depth
  ratio (deeper / shallower) of the compared pairs is no larger than that of the baseline replicate pairs, depth
  differences of that size are already in the baseline: the main number reads full depth.
- **When draws run (D119).** With a replicate baseline, a measured gap beyond that baseline is a hint
  for an asked depth-sensitive measure. Without a replicate baseline, a measured gap above 1x starts
  the draws by default. The family seeds parameter accepts [] to turn draws off or SEEDS to request
  them. depth_seeds can set the same choice for every family.
- **Depth in a measure's definition is not this rule.** A measure computed on maps brought to
  equal depth as part of what it is (registry equal_depth_definition: replicate_scc as HiCRep does it,
  and on its draw replicate_decay_difference, sample_grouping, condition_separation; depth_difference) draws in its own step, with its own seeds, whenever it is asked;
  the rule does not list it and [] does not turn it off; its card says it is computed at equal depth by definition
  (depth_reads `definition`), not that a same-depth check ran.
- **Which branch a main number reads.** An affected measure reads same depth when its missing
  baseline and unequal depths start the draws. Explicitly requested draws give depth-sensitive
  measures a same-depth reading. Otherwise the main number reads full depth.
  Each delivered measure gets {branch: main|depth, reason} in the receipt (depth_reads), the reason one clause a
  card prints as it stands.
- **Seeds.** Whenever the branch is computed it runs with MIN_SEEDS seeds (0, 1, 2), as parallel jobs: one draw
  cannot show how much the draw itself moves a verdict, three can show a disagreement (measures/same_depth.yaml).
- **No comparison.** With no sample of another condition (one condition described) the branch has no default recommendation; a
  descriptive measure (registry verdict: none) is never declared sensitive (assets/tools/render.py checks it),
  so alone it never turns the branch on.
- **One source.** This plan's choice per measure (receipt depth_reads) is what the cards, the plan page and the
  delivery read; the registry says only whether a measure is declared depth-sensitive (depth_sensitive) or computed at
  equal depth by definition (equal_depth_definition), never which branch is "primary".
- Unread depths leave their comparisons unknown and do not trigger hints.
- **An empty baseline.** A time-course step with no replicate pair of its own conditions uses the
  reference condition's replicate pairs, the ruler trajectory_steps lists beside the step. If the baseline
  is still empty, depth coverage remains unknown (covered None). A measured depth ratio above 1 for an
  asked depth-sensitive measure then starts same-depth draws to the shallowest selected depth. This
  matches contact depth and leaves the verdict's replicate-variation assessment as no_replicates.
"""
from __future__ import annotations

import itertools
import json
from pathlib import Path

from . import chromnames, contract

MIN_SEEDS = 3
SEEDS = list(range(MIN_SEEDS))
CACHE = 'cis_contacts.json'
RAW_CIS = 'raw cis contacts'


# what agreeing seeds say, where no verdict card says it (delivery_summary.depth_lines; the cards say it themselves)
SEEDS_NOTE = ('The seeds are random draws of the same samples, not replicates: seeds that agree say only that the draw '
              'barely moves a number at this depth, not that a difference between conditions is beyond replicate variation')


def _layer(dataset, sample, bin_size):
    if not (dataset.samples[sample].get('files') or {}).get('mcool') or bin_size is None:
        return None
    layer = contract.of_sample(dataset, sample, 'mcool', bin_size).layer
    return (layer['path'], layer['internal']) if layer else None


def cis_contacts(dataset, store, samples, bin_size, chroms, bases=None):
    """{sample: cis contacts on chroms at bin_size, or None when it cannot be read}, read once per file and
    chromosome (cached in the workspace)."""
    bases = {} if bases is None else bases
    path = Path(store.root) / CACHE if store is not None else None
    cache = json.loads(path.read_text()) if path and path.is_file() else {}
    out, changed = {}, False
    for sample in samples:
        layer = _layer(dataset, sample, bin_size)
        if layer is None:
            from .hic_depth import cis_depth
            hic = contract.of_sample(dataset, sample, 'hic') if 'hic' in (dataset.samples[sample].get('files') or {}) else None
            read = (cis_depth(hic.file['path'], bin_size, chroms)
                    if hic and hic.file.get('path') and bin_size in hic.resolutions else None)
            if read is None:
                out[sample] = None
            else:
                out[sample], bases[sample] = read
            continue
        bases[sample] = RAW_CIS
        file, internal = layer
        stat = Path(file).stat()
        total, clr = 0, None
        # no chromosomes named (a template whose chroms default is every chromosome of the matrix): all of them
        if not chroms:
            import cooler
            clr = cooler.Cooler(f'{file}::{internal}' if internal else file)
        for chrom in chroms or clr.chromnames:
            key = f'{file}::{internal or ""}|{stat.st_size}|{stat.st_mtime_ns}|{chrom}'
            if key not in cache:
                import cooler
                clr = clr or cooler.Cooler(f'{file}::{internal}' if internal else file)
                # the chromosome under the file's own spelling (chr1 against a cooler that spells 1: one rule)
                name = chrom if chrom in clr.chromnames else chromnames.rename([chrom], list(clr.chromnames)).get(chrom)
                cache[key] = (int(clr.matrix(balance=False, as_pixels=True, join=False).fetch(name)['count'].sum())
                              if name else 0)
                changed = True
            total += cache[key]
        out[sample] = total
    if changed and path:
        path.write_text(json.dumps(cache))
    return out


def ratios(depths, groups, reference):
    """(within, cross): the depth ratios (deeper / shallower) of the reference condition's replicate pairs and of the
    pairs of a reference sample with a sample of another condition; None when some depth is unknown. A template
    without a reference condition (quality checks compare every pair of samples): the replicate pairs of every
    condition and every cross-condition pair."""
    if any(v is None for v in depths.values()):
        return None, None
    def ratio(a, b):
        return max(depths[a], depths[b]) / max(1, min(depths[a], depths[b]))
    if reference not in groups:
        within = [ratio(a, b) for members in groups.values() for a, b in itertools.combinations(members, 2)]
        cross = [ratio(a, b) for (c, ms), (d, ns) in itertools.combinations(groups.items(), 2) for a in ms for b in ns]
        return within, cross
    ref = groups.get(reference) or []
    within = [ratio(a, b) for a, b in itertools.combinations(ref, 2)]
    cross = [ratio(a, b) for a in ref for c, members in groups.items() if c != reference for b in members]
    return within, cross


def depth_plan(query, dataset, store, values, sources, groups, readable=None, library=None):
    """{seeds parameter: {family, seeds, why, covered, within, cross_max, depths, measures: {measure: {sensitive,
    reads, branch, reason, covered, compared}}}} and the seeds it sets in values (source depth_rule); None for a
    template without a depth rule. The engine reads each selected sample's cis contacts (and the depth ratios of the pairs the
    rule compares); the decision is the asset set's rule `depth_seeds` (rules/hic.py)."""
    rule = query.get('depth_rule')
    if not rule:
        return None
    # readable: the measures whose same-depth reading this plan can produce (compiler.depth_readings); one whose
    # reading a switch turns off (registered sample loops) has none here, like a measure without one
    rule = {p: {m: v for m, v in listed.items() if readable is None or m in readable} for p, listed in rule.items()}
    samples = [s for members in groups.values() for s in members]
    reference, measured = values.get('reference_condition'), {}
    for param in rule:
        if param not in values:
            continue
        family = param.removesuffix('depth_seeds').removesuffix('_')
        bases = {}
        depths = cis_contacts(dataset, store, samples, values.get(f'{family}_bin_size', values.get('bin_size')),
                              values.get(f'{family}_chroms', values.get('chroms')) or [], bases)
        within, cross = ratios(depths, groups, reference) if all(b == RAW_CIS for b in bases.values()) else (None, None)
        measured[param] = dict(family=family, depths=depths, bases=bases, within=within, cross=cross)
    from .planner import rules
    decided = rules.apply('depth_seeds', {}, library=library, inputs=dict(
        rule=rule, measured=measured, values=values, groups=groups, reference=reference, seeds=SEEDS,
        called=sorted(k for k, how in sources.items() if how == 'caller')))
    for param, seeds in decided['seeds'].items():
        values[param] = seeds
        if sources.get(param) != 'caller':
            sources[param] = 'depth_rule'
    return decided['plan']


def retired_hint(name, params):
    family = name.removesuffix('same_depth').removesuffix('depth_seeds').removesuffix('_')
    own = [p for p in params if family and p.removesuffix('depth_seeds').removesuffix('_') == family] or list(params)
    choices = ', '.join(f'{p}={SEEDS}' for p in own)
    return f'Same-depth draws use fixed seeds. To run them, give {choices}. To leave them out, give [].'


NO_DEPTH = 'this measure has no same-depth reading'


def depth_reads(plan, delivered, defined=None):
    """{measure: {branch: main|depth, reason}} for every delivered measure (the receipt's depth_reads, which the
    verdict cards read: cards.py _branch_of): a measure defined at equal depth (defined: {measure: its registry
    equal_depth_definition}) reads depth with `definition: true`, whatever the plan; else the plan's choice for a
    measure with a same-depth reading, else main with NO_DEPTH; None when the template has no depth rule and
    delivers no measure defined at equal depth."""
    defined = {m: d for m, d in (defined or {}).items() if m in delivered}
    if plan is None and not defined:
        return None
    chosen = {m: x for p in (plan or {}).values() for m, x in p['measures'].items()}
    return {m: ({'branch': 'depth', 'reason': f"computed at equal depth, as the measure is defined: {defined[m]['basis']}", 'definition': True} if m in defined else
                {'branch': chosen[m]['branch'], 'reason': chosen[m]['reason']} if m in chosen else
                {'branch': 'main', 'reason': NO_DEPTH}) for m in delivered}


def lines(plan):
    """The plan page's lines: per family, whether its same-depth branch runs and why; per measure, the branch its
    main number reads."""
    if not plan:
        return []
    out = []
    for param, p in plan.items():
        if p['seeds']:
            out.append(f"- {p['family'] or 'family'} same depth runs with seeds {p['seeds']}: {p['why']}.")
    return out
