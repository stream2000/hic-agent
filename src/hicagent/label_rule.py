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


def batch_only_conversions(library, steps, inputs, store, batch_steps, values=None):
    """Count the .hic layers that only the automatic batch branch needs converted."""
    from .planner.converters import reader_needs

    def required(branch):
        # (matrix, normalization): a layer converted with another normalization for an asked step is not the QC layer
        out = set()
        for step in branch:
            _, needed, normalization = reader_needs(library, step, inputs, store, values)
            out.update((oid, normalization) for ids in needed.values() for oid in ids)
        return out

    qc = required(s for s in steps if s['id'] in batch_steps and s.get('operator') == 'matrix_qc')
    if not qc:
        return 0
    return len(qc - required(s for s in steps if s['id'] not in batch_steps))


def lines(plan):
    """Describe an enabled label screen on the plan page."""
    if plan and plan['on']:
        return [f'Label check ({", ".join(MEASURES)}): on, requested with {PARAM}={ON}.']
    return []
