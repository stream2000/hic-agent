"""The summary step's `nulls` input (stage 3, S3-8): a measure whose wired association_null step is served gives the summary step
the null tables in their own slot, and a `summary.nulls` spec turns each row of such a table into one contrast row of design
association (observed value, effect over the null, the p it names with its floor, B and the seed). No shipped measure declares
`summary:`, so the plan tests make a private copy of the asset repository in which boundary_retention does."""
import numpy as np
import pandas as pd
import pytest

from hicagent import measure_schema
import copy

import yaml

from tests.core.engine.test_summary_step import refs, render_queries
from tests.helpers.library import copy_repository, operator_module

MEASURE = 'interval_class_enrichment'      # no `readings:`, so its summary needs no reading rows
SUMMARY = {'rows': [{'table': 'chromhmm_overlap_enrichment/enrichment.tsv', 'value': 'fold_enrichment', 'by': ['sample', 'class'],
                     'label': 'ChromHMM fold per class'}],
           'nulls': [{'table': 'association_null/interval_class_enrichment.tsv', 'condition': 'sample', 'reference': 'against',
                      'region': 'class', 'label': 'the null of the class overlap'}]}


def null_table(rows):
    """A spatial-null table as association_null writes it: the columns the summary step reads, the rest left empty."""
    columns = ['statistic', 'method', 'alternative', 'sample', 'condition', 'against_sample', 'against_condition', 'against', 'class',
               'partition', 'tolerance_bins', 'tolerance_bp', 'observed', 'null_mean', 'null_low', 'null_high', 'fold', 'difference',
               'effect', 'effect_kind', 'p', 'p_above', 'p_below', 'p_floor', 'B', 'seed', 'n_observed', 'n_against',
               'n_dropped_outside_universe', 'unit', 'source', 'not_evaluable']
    base = dict(statistic='match_fraction', method='circular_shift', alternative='two-sided', condition='', against_condition='',
                against='', partition='', tolerance_bins=1, tolerance_bp=0, null_low=0.1, null_high=0.3, difference=0.0,
                p_above=0.5, p_below=0.5, B=1000, seed=0, n_observed=100, n_against=120, n_dropped_outside_universe=0,
                unit='fraction of intervals', source='regioneR circularRandomizeRegions (Gel et al. 2016)', not_evaluable='',
                **{'class': ''})
    return pd.DataFrame([{**base, 'p_floor': 2 / 1001, **row} for row in rows], columns=columns)


def test_each_null_row_is_one_contrast_row_of_design_association_with_the_observed_value_the_effect_and_the_p():
    summarize = operator_module('measure_summary').summarize
    nulls = null_table([
        dict(sample='A1', against_sample='B1', observed=0.8, null_mean=0.2, fold=4.0, effect=4.0, effect_kind='fold', p=0.002),
        dict(sample='A1', against_sample='B2', observed=0.25, null_mean=0.2, fold=1.25, effect=1.25, effect_kind='fold', p=0.4),
        dict(sample='A1', against_sample='B2', observed=0.9, null_mean=0.2, fold=4.5, effect=4.5, effect_kind='fold', p=0.002,
             tolerance_bins=2)])
    levels, contrasts = summarize({'association_null/boundary_retention.tsv': nulls},
                                  {'rows': [], 'nulls': [{'table': 'association_null/boundary_retention.tsv', 'where': {'tolerance_bins': 1},
                                                    'condition': 'sample', 'reference': 'against_sample'}]},
                                  measure='boundary_retention', B=1000, seed=0)
    assert len(levels) == 0 and len(contrasts) == 2                                       # the tolerance_bins=2 row is not selected
    first, second = contrasts.iloc[0], contrasts.iloc[1]
    assert (first.design, first.condition, first.reference, first.test, first.unit) == ('association', 'A1', 'B1', 'circular_shift', 'random placements')
    assert (first.statistic, first.effect, first.effect_kind, first.p, first.p_floor, first.n_draws, first.seed) == (0.8, 4.0, 'fold', 0.002, 2 / 1001, 1000, 0)
    assert (first.n_ref, first.n_cond, first.exact) == (120, 100, False) and 'regioneR' in first.test_source and first.test_chosen_by == 'default'
    assert second.p == 0.4 and 'p_floor_above_alpha' not in first['flags']


def test_a_floor_above_alpha_is_flagged_and_classes_of_one_annotation_share_a_bh_family():
    summarize = operator_module('measure_summary').summarize
    rows = [dict(sample='S1', against='NAD', **{'class': c}, observed=o, null_mean=1.0, fold=o, effect=o, effect_kind='fold', p=p)
            for c, o, p in (('B1', 2.0, 0.004), ('B2', 3.0, 0.002), ('B3', 0.2, 0.6))]
    spec = {'table': 't.tsv', 'region': 'class', 'condition': 'sample', 'reference': 'against'}
    _, c = summarize({'t.tsv': null_table(rows)}, {'rows': [], 'nulls': [spec]}, measure='interval_class_enrichment', B=1000, seed=0)
    assert list(c.region) == ['B1', 'B2', 'B3'] and (c.m == 3).all() and c.q.astype(float).round(6).tolist() == [0.006, 0.006, 0.6]
    few = null_table([dict(sample='S1', against='NAD', observed=1.0, null_mean=1.0, fold=1.0, effect=1.0, effect_kind='fold', p=1.0, B=19,
                           p_floor=2 / 20)])
    _, c = summarize({'t.tsv': few}, {'rows': [], 'nulls': [{'table': 't.tsv'}]}, measure='x', B=1000, seed=0)
    assert 'p_floor_above_alpha' in c.iloc[0]['flags'] and c.iloc[0].n_draws == 19


def test_a_correlation_null_row_carries_its_difference_and_a_row_with_no_p_says_so():
    summarize = operator_module('measure_summary').summarize
    rows = [dict(sample='', against='DNase', observed=-0.53, null_mean=0.02, fold=np.nan, difference=-0.55, effect=-0.55,
                 effect_kind='difference', p=0.002, unit='Spearman rho'),
            dict(sample='', against='GC', observed=np.nan, null_mean=np.nan, fold=np.nan, difference=np.nan, effect=np.nan,
                 effect_kind='', p=np.nan, not_evaluable='observed_or_null_not_finite')]
    _, c = summarize({'t.tsv': null_table(rows)}, {'rows': [], 'nulls': [{'table': 't.tsv'}]}, measure='oci_feature_association')
    assert (c.effect_kind.iloc[0], c.effect.iloc[0], c.statistic.iloc[0]) == ('difference', -0.55, -0.53)
    assert c.p.iloc[1] == '' and 'not_evaluable' in c['flags'].iloc[1] and c.q.iloc[1] == ''


@pytest.fixture(scope='module')
def repository(tmp_path_factory):
    repo = copy_repository(tmp_path_factory.mktemp('nulls') / 'assets')
    path = repo / 'sets/core/measures' / f'{MEASURE}.yaml'
    doc = yaml.safe_load(path.read_text())
    doc['summary'] = copy.deepcopy(SUMMARY)
    path.write_text(yaml.safe_dump(doc, sort_keys=False, width=10 ** 6))
    render_queries(repo)
    return repo


def test_a_measure_that_serves_a_null_output_gives_its_summary_step_the_nulls_slot(tmp_path, repository):
    from hicagent.library import load
    from hicagent.library.sets import assemble_sources
    from hicagent.planner.compose import compose
    from tests.helpers.library_tree import TEST_SETS
    library = load(assemble_sources(repository, list(TEST_SETS), tmp_path / 'assets'))
    query = compose(library, {'measures': [MEASURE], 'name': 'x', 'question': 'x'})['query']
    step = next(s for s in query['steps'] if s.get('id') == MEASURE + '_summary')
    nulls, tables = refs(step['in']['nulls']), refs(step['in']['tables'])
    assert nulls == ['full.class_null'] and tables and not set(tables) & set(nulls)     # the null tables and the others keep their own slots
    assert step['params']['summary']['nulls'][0]['table'] == 'association_null/interval_class_enrichment.tsv'
    assert 'label' not in step['params']['summary']['nulls'][0]                    # the card's words are not part of the key


def problems(spec):
    m = {'measure': 'x', 'delivers': [{'table': 'association_null/x.tsv', 'columns': ['observed', 'effect', 'effect_kind', 'p', 'p_floor', 'B', 'seed', 'method',
                                                                                  'n_observed', 'n_against', 'source', 'unit', 'sample', 'against']},
                                      {'table': 'a/b.tsv', 'columns': ['v', 'c']}],
         'summary': {'rows': [{'table': 'a/b.tsv', 'value': 'v', 'by': ['c']}], 'nulls': spec}}
    return measure_schema.summary_problems('measures/x', m)


def test_the_nulls_declaration_is_checked_at_load():
    assert problems([{'table': 'association_null/x.tsv', 'condition': 'sample', 'reference': 'against'}]) == []
    assert 'is not declared' in problems([{'table': 'association_null/y.tsv'}])[0]
    assert 'are not declared for' in problems([{'table': 'a/b.tsv'}])[0]                      # a table of another kind lacks the columns
    assert "'nope'" in problems([{'table': 'association_null/x.tsv', 'region': 'nope'}])[0]
    assert 'unknown fields' in problems([{'table': 'association_null/x.tsv', 'value': 'p'}])[0]
    assert 'lists one or more' in problems([])[0]
