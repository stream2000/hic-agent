"""Plan the opt-in SCC screen for grouping, merge suitability and separation.

The DESeq2 vignette uses sample distances and PCA for QC before differential
testing. The Hi-C counterpart compares replicate with non-replicate SCC
(Yang et al. 2017 and Yardimci et al. 2019).
"""
from __future__ import annotations

PARAM = 'label_check'
MEASURES = ('sample_grouping', 'condition_separation')
SIMILARITY_MEASURES = {*MEASURES, 'replicate_scc', 'merge_suitability'}
ON = ['enabled']


def added_by_generator(query, switch):
    """Whether the template carries measures the asset set's generator added under `switch` (its auto entries): a
    switch parameter a family fragment declares for its own steps (qc-family's label_check and batch_check) is not by
    itself a check of the plan."""
    return any(e.get('auto') == switch for e in (query.get('measures') or []) + (query.get('auto_measures') or [])
               if isinstance(e, dict))


def label_plan(query, values, sources, groups):
    """Resolve the opt-in switch and record which selected conditions have replicates.

    Templates with an automatic label screen default to []. An explicit opt-in
    adds its QC measures alongside the selected measures.
    """
    if PARAM not in (query.get('parameters') or {}) or not added_by_generator(query, PARAM):
        return None
    given = values.get(PARAM) if sources.get(PARAM) == 'caller' else None
    if given is None:
        values[PARAM], sources[PARAM] = [], 'label_rule'
    added = []
    asked = values.get('measures')
    if given and isinstance(asked, list) and asked:
        added = [m for m in MEASURES if m not in asked]
        values['measures'] = asked + added
    sizes = {c: len(m) for c, m in groups.items() if m}
    return {'on': bool(given), 'given': given, 'conditions': sizes, 'added': added}


def label_advice(plan, steps, named):
    if not plan or plan['on']:
        return None, None
    if plan['given'] is not None:
        return 'the call set label_check=[]', None
    if len(plan['conditions']) < 2:
        return 'fewer than two conditions are selected', None
    if max(plan['conditions'].values()) < 2:
        return 'each condition has one sample, so there are no replicate labels to compare', None
    if any(step.get('operator') == 'merge_replicates' for step in steps):
        reason = 'the plan pools replicates, so SCC can check whether the samples to be merged group together'
    elif SIMILARITY_MEASURES.intersection(named):
        reason = 'the plan names a measure of sample similarity, labels or merge suitability'
    else:
        return 'the plan contains no replicate pool or named label or similarity measure', None
    return reason, reason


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
    """Describe an enabled label screen on the plan page."""
    if plan and plan['on']:
        return [f'Label check ({", ".join(MEASURES)}): on, requested with {PARAM}={ON}.']
    return []
