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
- **Opt-in (D119).** Draws are off by default. A measured depth gap beyond the baseline
  replicate pairs is a hint for an asked depth-sensitive measure. The family seeds parameter
  accepts [] or the fixed list SEEDS, and depth_seeds can set the same choice for every family.
- **Depth in a measure's definition is not this rule.** A measure computed on maps brought to
  equal depth as part of what it is (registry equal_depth_definition: replicate_scc as HiCRep does it,
  and on its draw replicate_decay_difference, sample_grouping, condition_separation; depth_difference) draws in its own step, with its own seeds, whenever it is asked;
  the rule does not list it and [] does not turn it off; its card says it is computed at equal depth by definition
  (depth_reads `definition`), not that a same-depth check ran.
- **Which branch a main number reads.** Same depth when the branch runs by request and the measure
  is declared depth-sensitive; else full depth.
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
- **An empty baseline is not "beaten by everything".** A time-course step with no replicate pair of its own conditions is set against the
  reference condition's replicate pairs, the ruler trajectory_steps lists beside the step; a comparison that has no
  baseline pair even then is not judged (covered None) and never turns the branch on: with no replicate there is no
  ratio to be beyond, and the verdict itself says so (no_replicates).
"""
from __future__ import annotations

import itertools
import json
from pathlib import Path

MIN_SEEDS = 3
SEEDS = list(range(MIN_SEEDS))
CACHE = 'cis_contacts.json'
RAW_CIS = 'raw cis contacts'


# what agreeing seeds say, where no verdict card says it (delivery_summary.depth_lines; the cards say it themselves)
SEEDS_NOTE = ('The seeds are random draws of the same samples, not replicates: seeds that agree say only that the draw '
              'barely moves a number at this depth, not that a difference between conditions is beyond replicate variation')


def _layer(dataset, sample, bin_size):
    record = (dataset.samples[sample].get('files') or {}).get('mcool')
    if not record or bin_size is None:
        return None
    layer = record['resolutions'].get(bin_size, record['resolutions'].get(str(bin_size)))
    if layer is None:
        return None
    return layer.get('path', record.get('path')), layer.get('internal', f'/resolutions/{bin_size}')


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
            hic = (dataset.samples[sample].get('files') or {}).get('hic') or {}
            read = (cis_depth(hic['path'], bin_size, chroms)
                    if hic.get('path') and bin_size in hic.get('resolutions', []) else None)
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
            clr = cooler.Cooler(f'{file}::{internal}')
        for chrom in chroms or clr.chromnames:
            key = f'{file}::{internal}|{stat.st_size}|{stat.st_mtime_ns}|{chrom}'
            if key not in cache:
                import cooler
                clr = clr or cooler.Cooler(f'{file}::{internal}')
                cache[key] = (int(clr.matrix(balance=False, as_pixels=True, join=False).fetch(chrom)['count'].sum())
                              if chrom in clr.chromnames else 0)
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


# The sample pairs a verdict compares beyond the reference ones are declared as data, in the verdict's `compares`
# (carried into the template's depth_rule): an entry is the bare word `replicates`, or a mapping whose `kind` is one of
# KINDS. The engine names no parameter of any reading; the declaration says which parameters hold what.
#   second_baseline: a second condition pair set against its own replicates.
#     baseline: the parameter naming the baseline condition; compared: the parameter naming the condition set against it;
#     when: the switch parameter (the pairs are compared only when its value is on); what: the words the pair is
#     called by, with {baseline} and {compared} standing for the two condition names.
#   ordered_steps: each step of an ordered series of conditions.
#     order: the parameter holding the order.
KINDS = {'second_baseline': ('baseline', 'compared', 'when', 'what'), 'ordered_steps': ('order',)}
REPLICATES = 'replicates'


def compare_problems(entry):
    """Why one `compares` entry is not a declaration the rule can read (None when it is)."""
    if entry == REPLICATES:
        return None
    if not isinstance(entry, dict) or entry.get('kind') not in KINDS:
        return f'{entry!r} is not `{REPLICATES}` or a mapping with kind: {" | ".join(KINDS)}'
    missing = [k for k in KINDS[entry['kind']] if not isinstance(entry.get(k), str) or not entry[k]]
    extra = sorted(set(entry) - set(KINDS[entry['kind']]) - {'kind'})
    return (f"{entry['kind']} needs {', '.join(KINDS[entry['kind']])}; missing or not text: {', '.join(missing)}" if missing else
            f"{entry['kind']} takes only {', '.join(KINDS[entry['kind']])}; also given: {', '.join(extra)}" if extra else None)


def declared(value):
    """{sensitive, basis, compares} of a measure in the template's depth_rule: compares, the sample pairs its verdict
    compares beyond the reference ones (pairs). An entry the rule cannot read is refused: silently ignoring it would
    leave a comparison out of the coverage."""
    compares = list(value.get('compares') or [])
    for entry in compares:
        problem = compare_problems(entry)
        if problem:
            raise ValueError(f'depth_rule compares: {problem}')
    return {'sensitive': bool(value.get('sensitive')), 'basis': value.get('basis'), 'compares': compares}


def pairs(groups, reference, values, compares=()):
    """[(what, baseline pairs, compared pairs)]: the sample pairs a verdict compares and the replicate pairs it compares
    them against (review 11-15 #8 and flows #4: coverage only on the reference condition missed the rest). `compares`
    is the verdict's declaration (KINDS); `values` the call's parameters it names.
    - always: the reference replicates against the reference with each other condition (without a reference condition,
      as the quality checks compare: every condition's replicate pairs against every pair across conditions);
    - second_baseline (switch on, both conditions present): the baseline condition's replicates against baseline x
      compared condition;
    - ordered_steps (the order parameter given): each step a -> b, the replicates of a and b against a x b; where
      neither has two samples (the usual time series: one sample per time point) that baseline is empty, and an empty
      baseline is not "beaten by everything": the step is set against the reference condition's replicate pairs, the
      ruler trajectory_steps lists beside the step (ruler_condition), the one every dataset has;
    - replicates (the agreement rule: own, other, usual): each condition's replicate pairs against the replicate pairs
      of the other conditions (an outlier is a replicate pair farther apart than the others)."""
    across = lambda a, b: [(x, y) for x in groups.get(a) or [] for y in groups.get(b) or []]
    reps = lambda c: list(itertools.combinations(groups.get(c) or [], 2))
    if reference in groups:
        out = [('reference', reps(reference), [p for c in groups if c != reference for p in across(reference, c)])]
    else:
        out = [('reference', [p for c in groups for p in reps(c)],
                [p for a, b in itertools.combinations(groups, 2) for p in across(a, b)])]
    # in a fixed order whatever the declaration's: the order of the receipt's `compared` list
    for entry in sorted(compares, key=lambda e: list(KINDS).index(e['kind']) if e != REPLICATES else len(KINDS)):
        if entry == REPLICATES:
            out += [(f'the {c} replicates against the replicate pairs of the other conditions',
                     [p for d in groups if d != c for p in reps(d)], reps(c)) for c in groups if len(groups[c]) > 1]
        elif entry['kind'] == 'second_baseline':
            base, other = values.get(entry['baseline']), values.get(entry['compared'])
            if values.get(entry['when']) and base in groups and other in groups:
                out.append((entry['what'].format(baseline=base, compared=other), reps(base), across(base, other)))
        elif entry['kind'] == 'ordered_steps':
            order = [c for c in values.get(entry['order']) or [] if c in groups]
            ruler = reps(reference) if reference in groups else [p for c in groups for p in reps(c)]
            out += [(f'the time-course step {a} -> {b}', reps(a) + reps(b) or ruler, across(a, b),
                     'the reference condition\'s replicate pairs, since neither condition has two samples' if not reps(a) + reps(b) and ruler else '')
                    for a, b in zip(order, order[1:])]
    return out


def coverage(depths, comparisons, bases=None):
    """Compare each verdict's largest depth ratio with its own replicate baseline.

    For a stored symmetric sum S, the raw count lies between S/2 and S. A
    recommendation requires the compared ratios to exceed the baseline even
    at the ends of those intervals. An unread or ambiguous pair stays unknown.
    """
    bases = bases or {}

    def bounds(sample):
        total = depths[sample]
        return (total if bases.get(sample, RAW_CIS) == RAW_CIS else total / 2, total)

    def ratio_bounds(pair):
        (a_low, a_high), (b_low, b_high) = map(bounds, pair)
        return (max(1, a_low / max(1, b_high), b_low / max(1, a_high)),
                max(1, a_high / max(1, b_low), b_high / max(1, a_low)))

    out = []
    for what, base, comp, *source in comparisons:
        if not comp:
            continue
        samples = {s for pair in base + comp for s in pair}
        stored = any(bases.get(s, RAW_CIS) != RAW_CIS for s in samples)
        within = cross = covered = unknown = None
        if any(depths.get(s) is None for s in samples):
            unknown = 'sample depths could not all be read'
        else:
            cross_low, cross_high = map(max, zip(*map(ratio_bounds, comp)))
            cross = cross_low
            if base:
                within_low, within_high = map(max, zip(*map(ratio_bounds, base)))
                within = within_high
                if cross_low > within_high:
                    covered = False
                elif cross_high <= within_low:
                    cross, within, covered = cross_high, within_low, True
                else:
                    unknown = 'the stored .hic cis matrix sums do not establish whether the compared pairs exceed the replicate baseline'
        out.append({'what': what, 'within': within, 'cross': cross, 'baseline': source[0] if source else '',
                    'stored': stored, 'unknown': unknown, 'covered': covered})
    return out


def _x(v):
    return f'{v:.2f}x'


def _cover(c):
    if c['unknown']:
        return f"for {c['what']}, {c['unknown']}"
    if c['covered'] is None:
        return (f"for {c['what']}, no replicate pair to set the depth ratios (up to {_x(c['cross'])}) against: not judged, "
                'not counted as beyond')
    if c['what'] == 'reference':
        return (f"the depth ratios between the reference replicates (up to {_x(c['within'])}) cover the cross-condition "
                f"ones (up to {_x(c['cross'])})")
    return (f"for {c['what']}, the baseline replicates{' (' + c['baseline'] + ')' if c.get('baseline') else ''} "
            f"(up to {_x(c['within'])}) cover the compared pairs (up to {_x(c['cross'])})")


def _beyond(c):
    compared = (f"at least {_x(c['cross'])} from stored .hic cis matrix sums" if c['stored']
                else f"up to {_x(c['cross'])}")
    if c['what'] == 'reference':
        return (f"the cross-condition depth ratios ({compared}) go beyond those between the reference "
                f"replicates (up to {_x(c['within'])})")
    return (f"for {c['what']}, the depth ratios ({compared}) go beyond the baseline replicates"
            f"{' (' + c['baseline'] + ')' if c.get('baseline') else ''} (up to {_x(c['within'])})")


def reason(param, d, seeds, off, checked):
    """(branch, reason) of one measure: main (full depth) or depth (same depth), and why in one clause a card prints
    verbatim ("reads same depth (why: <reason>)", "full depth only this time (same depth not computed: <reason>)");
    off: the call explicitly turned same depth off;
    checked: its coverage (coverage(): one entry per comparison its verdict makes)."""
    basis = f" (registry basis: {d['basis']})" if d.get('basis') else ''
    beyond = [c for c in checked if c['covered'] is False]
    if off:
        return 'main', f'the call turned same depth off ({param}=[])'
    if seeds and d['sensitive']:
        return 'depth', f'the call requested a same-depth reading and this measure is declared depth-sensitive{basis}'
    if not checked:
        return 'main', 'there is no cross-condition pair, so no depth difference enters a change'
    if beyond and d['sensitive']:
        return 'main', '; '.join(_beyond(c) for c in beyond)
    if not d['sensitive']:
        return 'main', f'this measure is not declared depth-sensitive{basis}'
    return 'main', '; '.join(_cover(c) for c in checked)


def depth_plan(query, dataset, store, values, sources, groups, readable=None):
    """{seeds parameter: {family, seeds, why, covered, within, cross_max, depths, measures: {measure: {sensitive,
    reads, branch, reason, covered, compared}}}} and the seeds it sets in values (source depth_rule); None for a
    template without a depth rule. Each measure is checked on the pairs its own verdict compares (pairs()): the
    branch runs when an asked measure declared depth-sensitive is not covered on one of them."""
    rule = query.get('depth_rule')
    if not rule:
        return None
    asked = set(values.get('measures') or [])
    reference = values.get('reference_condition')
    # readable: the measures whose same-depth reading this plan can produce (compiler.depth_readings); one whose
    # reading a switch turns off (registered sample loops) has none here, like a measure without one
    rule = {p: {m: v for m, v in listed.items() if readable is None or m in readable} for p, listed in rule.items()}
    samples = [s for members in groups.values() for s in members]
    plan = {}
    for param, listed in rule.items():
        if param not in values:
            continue
        family = param.removesuffix('depth_seeds').removesuffix('_')
        bin_size = values.get(f'{family}_bin_size', values.get('bin_size'))
        chroms = values.get(f'{family}_chroms', values.get('chroms')) or []
        bases = {}
        depths = cis_contacts(dataset, store, samples, bin_size, chroms, bases)
        exact = all(basis == RAW_CIS for basis in bases.values())
        within, cross = ratios(depths, groups, reference) if exact else (None, None)
        every = {m: declared(v) for m, v in listed.items()}
        checked = {m: coverage(depths, pairs(groups, reference, values, d['compares']), bases) for m, d in every.items()}
        named = {m: d for m, d in every.items() if not asked or m in asked}
        supplied = next((key for key in (param, 'depth_seeds') if sources.get(key) == 'caller'), None)
        off = supplied is not None and not values.get(supplied)
        seeds = SEEDS if named and supplied is not None and not off else []
        comparisons = [c for m in named for c in checked[m]]
        hit = sorted(m for m, d in named.items() if d['sensitive'] and
                     any(c['covered'] is False for c in checked[m]))
        hint = None
        if hit and supplied is None:
            gap = '; '.join(dict.fromkeys(_beyond(c) for m in hit for c in checked[m] if c['covered'] is False))
            hint = gap + ', and ' + ', '.join(hit) + (' is' if len(hit) == 1 else ' are') + ' declared depth-sensitive'
        if seeds:
            why = f'the call set {supplied}={SEEDS}'
        elif off:
            why = f'the call set {supplied}=[]'
        elif not named:
            why = 'no asked measure of this family has a same-depth reading'
        elif not comparisons:
            why = 'no sample of another condition is compared with the reference'
        elif hint:
            why = hint
        elif any(c['unknown'] for c in comparisons):
            why = '; '.join(dict.fromkeys(_cover(c) for c in comparisons if c['unknown']))
            unknown = ', '.join(s for s, count in depths.items() if count is None)
            if unknown:
                why += f' ({unknown})'
        elif any(c['covered'] is False for c in comparisons):
            why = 'no asked measure with a depth gap beyond the baseline is declared depth-sensitive'
        else:
            why = '; '.join(dict.fromkeys(_cover(c) for c in comparisons))
        values[param] = seeds
        if sources.get(param) != 'caller':
            sources[param] = 'depth_rule'
        # every measure the family lists (a composer's added measure is computed though not asked); `asked` marks
        # the ones the seeds decision and the plan page went by
        measures = {}
        for m, d in every.items():
            b, r = reason(param, d, seeds, off, checked[m])
            measures[m] = {'sensitive': d['sensitive'], 'reads': 'same depth' if b == 'depth' else 'full depth',
                           'branch': b, 'reason': r, 'asked': m in named,
                           'covered': all(c['covered'] is not False for c in checked[m]),
                           'compared': [{k: (round(v, 3) if isinstance(v, float) else v) for k, v in c.items()} for c in checked[m]]}
        plan[param] = {'family': family, 'seeds': seeds, 'why': why,
                       'covered': not any(c['covered'] is False for m in named for c in checked[m]), 'off': off,
                       'within': [round(x, 3) for x in within] if within is not None else None,
                       'cross_max': round(max(cross), 3) if cross else None,
                       'depths': {s: count for s, count in depths.items() if bases.get(s, RAW_CIS) == RAW_CIS},
                       'stored_matrix_sums': {s: count for s, count in depths.items() if bases.get(s, RAW_CIS) != RAW_CIS},
                       'measures': measures, 'hint': hint}
    return plan


def retired_hint(name, params):
    family = name.removesuffix('same_depth').removesuffix('depth_seeds').removesuffix('_')
    own = [p for p in params if family and p.removesuffix('depth_seeds').removesuffix('_') == family] or list(params)
    choices = ', '.join(f'{p}={SEEDS}' for p in own)
    return f'Same-depth draws use fixed seeds. To run them, give {choices}. To leave them out, give [] or omit the parameter.'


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
