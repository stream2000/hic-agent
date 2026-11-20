"""Whether a plan checks the sample labels before it reads a change between conditions.

A template or composition with a cross-condition verdict carries the label check (sample_grouping and
condition_separation under the `label_check` switch, added by the asset set's generator, not by each template). At
compile time, in the same place as the depth rule:

- **On** when at least two conditions are compared and every compared condition has at least two samples: each
  sample can then be checked against its own replicates and against the other conditions (the routine sample QC
  before differential analysis: sample distances and PCA before testing, DESeq2 vignette; for Hi-C, replicate
  against non-replicate SCC, Yang et al. 2017, Yardimci et al. 2019).
- **On for the replicated conditions** when a compared condition has a single sample but another has replicates: the
  replicated conditions are checked as usual and a single-sample condition is marked "no replicate to check" (its
  label is not verified).
- **Off** when fewer than two conditions are compared, or no compared condition has a replicate: there is nothing to
  check a label against (a time course of one sample per point).
- **Given by the caller**: used as given; [] leaves it out, and the plan page says so.
The plan page has one line saying which and why; how to leave it out is on it.
"""
from __future__ import annotations

PARAM = 'label_check'
MEASURES = ('sample_grouping', 'condition_separation')
ON = ['enabled']


def added_by_generator(query, switch):
    """Whether the template carries measures the asset set's generator added under `switch` (its auto entries): a
    switch parameter a family fragment declares for its own steps (qc-family's label_check and batch_check) is not by
    itself a check of the plan."""
    return any(e.get('auto') == switch for e in (query.get('measures') or []) + (query.get('auto_measures') or [])
               if isinstance(e, dict))


def label_plan(query, values, sources, groups):
    """{on, why, given, conditions: {condition: n samples}} and the switch it sets in values (source label_rule);
    None for a template without the label check."""
    if PARAM not in (query.get('parameters') or {}) or not added_by_generator(query, PARAM):
        return None
    sizes = {c: len(m) for c, m in groups.items() if m}
    if sources.get(PARAM) == 'caller':
        on = bool(values.get(PARAM))
        why = ('given by the caller' if on else
               f'left out by the caller ({PARAM}=[]): no measure of this plan compares the sample labels with the maps, '
               'and a swapped label reads like replicate variation')
        return {'on': on, 'why': why, 'given': values.get(PARAM), 'conditions': sizes}
    single = sorted(c for c, n in sizes.items() if n < 2)
    replicated = [c for c, n in sizes.items() if n >= 2]
    if len(sizes) < 2:
        on, why = False, 'fewer than two conditions are compared'
    elif not replicated:
        on, why = False, ('every compared condition has a single sample: no replicate to check a label against '
                          '(a time course of one sample per point)')
    elif single:
        # the conditions with replicates are checked as usual; a condition of one sample has no replicate of its own, so
        # the check marks it "no replicate" and cannot say whether its label is right
        on, why = True, (f"each sample of {', '.join(map(str, replicated))} is checked to group with its own condition on the "
                         f"genome-wide SCC; {', '.join(map(str, single))} {'has' if len(single) == 1 else 'have'} a single sample: no "
                         'replicate to check its label against, marked so (its label is not verified)')
    else:
        on, why = True, ('the plan compares conditions that each have replicates: before a change is read, each sample '
                         'is checked to group with its own condition on the genome-wide SCC')
    values[PARAM] = ON if on else []
    sources[PARAM] = 'label_rule'
    # a call naming some measures (measures=[...]) computes only those: the check is computed beside them all the
    # same, whether the call went through a template or a composition, so it does not hang on the caller naming it
    asked, added = values.get('measures'), []
    if on and isinstance(asked, list) and asked and 'measures' in (query.get('parameters') or {}):
        added = [m for m in MEASURES if m not in asked]
        values['measures'] = asked + added
    return {'on': on, 'why': why, 'given': None, 'conditions': sizes, 'added': added}


BATCH_PARAM = 'batch_check'
BATCH_MEASURES = ('library_batches',)


def batch_plan(query, values):
    """The batch check (library_batches under the `batch_check` switch, added by the asset set's generator like the
    label check) is computed beside whatever measures a call names, as the label check is: a call naming some measures
    (measures=[...]) computes only those, so while the switch is on (its default, or as the caller gave it) the check's
    measure is added to the asked list. It needs no replicates, so it does not depend on the label rule. Returns the
    measures added."""
    params = query.get('parameters') or {}
    if BATCH_PARAM not in params or not added_by_generator(query, BATCH_PARAM):
        return []
    on = values[BATCH_PARAM] if BATCH_PARAM in values else (params[BATCH_PARAM] or {}).get('default')
    asked = values.get('measures')
    if not on or not isinstance(asked, list) or not asked or 'measures' not in params:
        return []
    added = [m for m in BATCH_MEASURES if m not in asked]
    values['measures'] = asked + added
    return added


def lines(plan):
    """The plan page's line: whether the labels are checked, why, and how to leave the check out."""
    if not plan:
        return []
    what = ', '.join(MEASURES)
    if plan['on']:
        return [f'Label check ({what}): on, {plan["why"]}. To leave it out give {PARAM}=[].']
    return [f'Label check ({what}): off, {plan["why"]}.']
