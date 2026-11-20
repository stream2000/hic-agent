"""gene_compartment_class (genes at their TSS in the Hi-C bins, A/B or switch class) against a direct per-gene
reading, class_comparison's class_pairs against scipy, and the refusals (strand, assembly, spelling, condition)."""
import numpy as np
import pandas as pd
import pytest
from scipy import stats

from hicagent.schema import StepContext, StepInput
from tests.helpers.library import operator_module

BINS = pd.DataFrame({'chrom': ['c1'] * 4 + ['c2'] * 2, 'start': [0, 100, 200, 300, 0, 100],
                     'end': [100, 200, 300, 400, 100, 200]})


def gene_files(where, frame):
    """A gene table as the importer stores it: coordinates, the other BED columns in annotations.parquet beside it."""
    where.mkdir(parents=True, exist_ok=True)
    frame[['chrom', 'start', 'end']].to_parquet(where / 'coordinates.parquet')
    frame.drop(columns=['chrom', 'start', 'end']).to_parquet(where / 'annotations.parquet')
    return where / 'coordinates.parquet'


GENES = pd.DataFrame({'chrom': ['c1', 'c1', 'c1', 'c1', 'c2', 'c3'], 'start': [10, 150, 250, 90, 120, 5],
                      'end': [60, 210, 380, 260, 180, 50], 'gene_id': list('abcdef'),
                      'strand': ['+', '-', '+', '-', '+', '+'], 'value': [1., 2., np.nan, 4., 5., 6.]})


def place(tmp_path, compartments, genes=GENES, gene_facts=None, **params):
    tmp_path.mkdir(parents=True, exist_ok=True)
    comps = []
    for i, (kind, frame, facts) in enumerate(compartments):
        frame.to_parquet(tmp_path / f'comp{i}.parquet')
        comps.append(StepInput(f'c-{i}', kind, tmp_path / f'comp{i}.parquet', None, {'reference': {'assembly': 'asmA'}, **facts}))
    gs = [StepInput('gen-1', 'gene_set', gene_files(tmp_path / 'genes', genes), None,
                    {'sample': 'G', 'condition': 'T', 'assembly': 'asmA', **(gene_facts or {})})]
    out = operator_module('gene_compartment_class').run(StepContext(tmp_path / 'staging', tmp_path, 1, {}, 'test'),
                                                        {'genes': gs, 'compartments': comps},
                                                        dict(dict(value_column='value', match_condition=False, result_key='genes'), **params))
    return pd.read_parquet(out.files['genes'])


def test_each_gene_takes_the_class_of_the_bin_holding_its_tss_and_its_switch_class(tmp_path):
    track = BINS.assign(E1=[.5, -.2, np.nan, .3, 0., .4])
    got = place(tmp_path / 'track', [('pc1_track', track, {'sample': 'S1', 'condition': 'C'})]).set_index('gene_id')
    # TSS: a + 10 (bin 0, A); b - 209 (bin 2, no E1); c + 250 (bin 2); d - 259 (bin 2); e + 120 (c2 bin 1, A); f: no bin
    assert got.tss.tolist() == [10, 209, 250, 259, 120, 5]
    assert got['class'].tolist() == ['A', None, None, None, 'A', None]
    assert got.loc['a', 'bin_start'] == 0 and np.isnan(got.loc['f', 'bin_start']) and got.loc['d', 'value'] == 4
    bins = pd.concat([BINS.assign(reference_condition='C', condition='T', reference_pc1=[.5, -.2, .1, .3, -.4, .4],
                                  pc1=[-.1, -.3, .2, np.nan, .2, .4])])
    sw = place(tmp_path / 'switch', [('compartment_bins', bins, {})], match_condition=True).set_index('gene_id')
    assert sw['class'].tolist() == ['A-to-B', 'A-to-A', 'A-to-A', 'A-to-A', 'A-to-A', None]
    assert (sw.reference_condition == 'C').all() and sw['sample'].isna().all()


def test_class_pairs_give_one_row_per_pair_equal_to_scipy(tmp_path):
    rng = np.random.default_rng(2)
    frame = pd.DataFrame({'g': 'x', 'klass': rng.choice(['A-to-A', 'A-to-B', 'B-to-A', 'B-to-B'], 120),
                          'value': np.round(rng.normal(size=120), 1)})
    tmp_path.mkdir(parents=True, exist_ok=True)
    frame.to_parquet(tmp_path / 't.parquet')
    out = operator_module('class_comparison').run(
        StepContext(tmp_path / 'staging', tmp_path, 1, {}, 'test'), {'table': [StepInput('m', 'metric_table', tmp_path / 't.parquet', None, {})]},
        dict(value_column='value', value_name='change', class_column='klass', class_sign=False, classes=[],
             class_pairs=[['A-to-B', 'A-to-A'], ['B-to-A', 'B-to-B']], by=['g'], result_key='switch'))
    assert out.files['comparison'].name == 'switch.parquet'
    got = pd.read_parquet(out.files['comparison'])
    for row, (a, b) in zip(got.itertuples(), [('A-to-B', 'A-to-A'), ('B-to-A', 'B-to-B')]):
        x, y = frame.value[frame.klass.eq(a)], frame.value[frame.klass.eq(b)]
        u = stats.mannwhitneyu(x, y, alternative='two-sided')
        assert (row.class_a, row.class_b, row.n_a, row.n_b, row.n_unclassified) == (a, b, len(x), len(y), 120 - len(x) - len(y))
        np.testing.assert_allclose([row.U, row.p, row.auc], [u.statistic, u.pvalue, u.statistic / (len(x) * len(y))], rtol=1e-12)


def test_refusals_strand_assembly_spelling_and_an_unmatched_condition(tmp_path):
    track = [('pc1_track', BINS.assign(E1=.1), {'sample': 'S1', 'condition': 'C'})]
    with pytest.raises(ValueError, match='without a \\+ or - strand'):
        place(tmp_path / 'strand', track, GENES.assign(strand='.'))
    with pytest.raises(ValueError, match='assembly asmB but the compartments are on asmA'):
        place(tmp_path / 'assembly', track, gene_facts={'assembly': 'asmB'})
    with pytest.raises(ValueError, match='no gene on any chromosome.*genes: 1;.*compartments: c1, c2'):
        place(tmp_path / 'spelling', track, GENES.assign(chrom='1'))
    with pytest.raises(ValueError, match="no column 'tpm'"):
        place(tmp_path / 'column', track, value_column='tpm')
    with pytest.raises(ValueError, match='name a condition with no compartments'):
        place(tmp_path / 'condition', track, match_condition=True)
