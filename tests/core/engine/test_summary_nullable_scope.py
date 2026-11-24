"""A scope value read from a nullable column is pandas' NA. Q05 EC-r2: sample_grouping_summary failed with "TypeError:
boolean value of NA is ambiguous" at measure_summary._row_left_out (`v != ''` on pd.NA), and the measure was lost. The
summary reads NA as a missing cell, like None and NaN."""
from types import SimpleNamespace

import pandas as pd

from tests.helpers.library import operator_module


def test_a_missing_scope_value_of_any_kind_reads_as_empty():
    ms = operator_module('measure_summary')
    assert all(ms._missing(v) for v in (None, float('nan'), pd.NA, pd.NaT))
    assert not any(ms._missing(v) for v in ('', 0, 'chr1'))
    assert ms._one(pd.NA) == '' and ms._one(float('nan')) == '' and ms._one(200000.0) == '200000'
    # a nullable column reads as text with its missing cells empty
    assert ms._text(pd.Series(pd.array([pd.NA, 1], dtype='Int64'))).tolist() == ['', '1']
    assert ms._text(pd.Series(pd.array([True, pd.NA], dtype='boolean'))).tolist() == ['True', '']


def test_left_out_reads_a_companion_table_when_the_scope_holds_pandas_na():
    ms = operator_module('measure_summary')
    companion = pd.DataFrame({'depth_seed': pd.array([pd.NA, 1], dtype='Int64'),
                              'left_out': ['chr16; chr30', 'chr31']})
    run = SimpleNamespace(tables={'skips.tsv': companion})
    spec = {'left_out': {'table': 'skips.tsv', 'column': 'left_out'}}
    # NA in the scope is no filter (as '' and NaN are); a real value still selects its rows
    assert ms._row_left_out(run, spec, None, {'depth_seed': pd.NA}) == 'chr16; chr30; chr31'
    assert ms._row_left_out(run, spec, None, {'depth_seed': 1}) == 'chr31'


def test_a_sample_with_an_infinite_value_is_missing_in_its_group_and_the_summary_still_tests_the_rest():
    """Q05 EC-r2: one chr28 depth draw with strength = inf failed the whole compartment_strength summary
    ("ValueError: condition: no finite values"); the other groups were lost with it."""
    import numpy as np
    summarize = operator_module('measure_summary').summarize
    rows = [dict(sample=s, condition=c, chrom=ch, strength=v)
            for ch, vals in (('chr1', (1.0, 1.1, 2.0, 2.1)), ('chr28', (1.0, 1.2, np.inf, np.inf)))
            for s, c, v in zip(('r1', 'r2', 'g1', 'g2'), ('Ref', 'Ref', 'G2', 'G2'), vals)]
    levels, contrasts = summarize({'s.tsv': pd.DataFrame(rows)},
                                  {'rows': [{'table': 's.tsv', 'value': 'strength', 'by': ['sample', 'condition', 'chrom']}]},
                                  measure='compartment_strength', reference_condition='Ref')
    assert set(levels.region) == {'chr1', 'chr28'}
    assert len(contrasts.loc[contrasts.region.eq('chr1')]) == 1           # chr1 is still compared
    assert not contrasts.loc[contrasts.region.eq('chr28')].condition.eq('G2').any()   # G2 on chr28 has no finite value
