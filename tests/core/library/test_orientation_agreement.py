"""The orientation of E1 is judged by two standard phasing tracks, GC and gene density (4b lane D, D1), and a region that is too
short for an eigenvector is a row with the reason, not a skip (the `min_n` class, item 7).

When a gene annotation is bound beside the default GC orientation, compartment_call also reads the gene density of it and
writes, for every region, E1's rho with both tracks and whether they agree in sign (`orientation_agreement` in the track's facts;
orientation_agreement.tsv from compartment_orientation). Without one, or with one that cannot be read, the step still runs and the
row says why there is one track only."""
import numpy as np
import pandas as pd
import pytest

from tests.core.library.test_compartment import BIN, axis_map
from tests.helpers.library import (SYNTH1, context, defaults, matrix_input, shipped, table_input, write_cooler)


def _gc():
    gc = pd.read_parquet(SYNTH1 / 'gc.100000.parquet')
    return gc[gc.chrom == 'chrA'].sort_values('start').reset_index(drop=True)


def _genes(tmp_path, name, follow_gc, strand=True):
    """A gene annotation of chrA: three + genes (TSS = start) in each bin of the high-GC half when follow_gc, else in each bin
    of the low-GC half, so its gene density correlates with GC positively or negatively."""
    gc = _gc()
    high = gc.GC.to_numpy() > np.median(gc.GC)
    bins = np.flatnonzero(high if follow_gc else ~high)
    rows = [('chrA', int(k) * BIN + 100 + 10 * g, int(k) * BIN + 5000, '+') for k in bins for g in range(3)]
    table = pd.DataFrame(rows, columns=['chrom', 'start', 'end', 'strand']).assign(gene_id=lambda f: [f'g{i}' for i in range(len(f))])
    if not strand:
        table = table.drop(columns='strand')
    table.to_parquet(tmp_path / f'{name}.parquet')
    return table_input(tmp_path / f'{name}.parquet', 'gene_set', name, sample=name)


def _call(tmp_path, name, genes=None, path=None, chroms=('chrA',), **params):
    lib = shipped()
    path = path or axis_map(tmp_path / f'{name}.mcool')
    references = {'synth1': {'gc': {BIN: SYNTH1 / 'gc.100000.parquet'}, 'arms': SYNTH1 / 'arms.tsv'}}
    inputs = {'matrix': [matrix_input(path, chroms=[['chrA', 20000000]])], **({'genes': [genes]} if genes else {})}
    values = defaults(lib, 'compartment_call', **{'view': 'chrom', 'chroms': list(chroms), **params})
    return lib.operators['compartment_call'].run(context(tmp_path, name, references=references), inputs, values)


def test_a_gene_annotation_that_follows_gc_agrees_and_one_that_opposes_it_does_not(tmp_path):
    agree = _call(tmp_path, 'follows', _genes(tmp_path, 'g_follow', True))
    oppose = _call(tmp_path, 'opposes', _genes(tmp_path, 'g_oppose', False))
    for done, expected in ((agree, True), (oppose, False)):
        record = done.facts['track']['orientation_agreement']
        assert record['orienting_track'] == 'gc' and record['other_track'] == 'gene_density' and record['other_track_available']
        row = record['regions']['chrA']
        assert row['rho_gc'] > 0 and row['agree'] is expected
        assert (row['rho_gene_density'] > 0) is expected and row['not_evaluable'] is None
        # the orienting track is the same either way: the default's E1, its sign set by GC; the companion changes no number
    assert np.allclose(pd.read_parquet(agree.files['track']).E1, pd.read_parquet(oppose.files['track']).E1, equal_nan=True)
    assert 'gene_density_correlation' not in agree.facts['track']     # that key still means "oriented by gene density"


def test_orientation_agreement_table_has_both_rhos_per_region_and_the_flag(tmp_path):
    done = _call(tmp_path, 'both', _genes(tmp_path, 'g_both', False))
    track = table_input(done.files['track'], 'pc1_track', 'both', **done.facts['track'])
    out = shipped().operators['compartment_orientation'].run(context(tmp_path, 'orient'), {'tracks': [track]}, {'depth_seed': None})
    table = pd.read_parquet(str(out.files['orientation']).rsplit('/', 1)[0] + '/orientation_agreement.parquet')
    [row] = table.itertuples(index=False)
    assert (row.sample, row.region, row.orienting_track) == ('S1', 'chrA', 'gc')
    assert row.rho_gc > 0 > row.rho_gene_density and not bool(row.agree)
    assert out.stats['n_orientation_disagree'] == 1 and out.stats['n_orientation_one_track'] == 0


def test_without_a_gene_annotation_the_step_runs_and_the_row_says_there_is_one_track(tmp_path):
    done = _call(tmp_path, 'plain')
    record = done.facts['track']['orientation_agreement']
    row = record['regions']['chrA']
    assert not record['other_track_available'] and row['agree'] is None and row['rho_gene_density'] is None
    assert 'no gene annotation' in row['note'] and row['rho_gc'] > 0


def test_an_annotation_that_cannot_be_read_does_not_stop_the_orientation_by_gc(tmp_path):
    """No strand: gene density as the orienting track refuses (its own rule); beside GC it is only a missing second track."""
    done = _call(tmp_path, 'nostrand', _genes(tmp_path, 'g_nostrand', True, strand=False))
    row = done.facts['track']['orientation_agreement']['regions']['chrA']
    assert row['agree'] is None and 'without a + or - strand' in row['note'] and row['rho_gc'] > 0


def test_gene_density_as_the_orienting_track_reads_gc_beside(tmp_path):
    done = _call(tmp_path, 'by_genes', _genes(tmp_path, 'g_by', True), orientation_track='gene_density')
    record = done.facts['track']['orientation_agreement']
    row = record['regions']['chrA']
    assert record['orienting_track'] == 'gene_density' and record['other_track'] == 'gc'
    assert row['rho_gene_density'] > 0 and row['rho_gc'] is not None and row['agree'] is (row['rho_gc'] > 0)


def test_a_region_too_short_for_an_eigenvector_is_a_row_with_the_minimum_and_the_reason(tmp_path):
    """chrS has 5 bins; cooltools eigs_cis returns no eigenvector for a region of ignore_diags + 3 (= 5) bins or fewer, so
    it needs 6 (ignore_diags 2). The step does not stop and the region is not left out: its row says n, the minimum and why."""
    path = write_cooler(tmp_path / 'short.mcool', {'chrA': 200, 'chrS': 5}, lambda i, j, b: 300 / (1 + (j - i)))
    done = _call(tmp_path, 'short', path=path, chroms=('chrA', 'chrS'))
    regions = done.facts['track']['orientation_agreement']['regions']
    assert set(regions) == {'chrA', 'chrS'}
    short = regions['chrS']
    assert (short['n_bins'], short['min_n']) == (5, 6) and short['agree'] is None
    assert '6 bins with data needed for an eigenvector' in short['not_evaluable'] and '5 given' in short['not_evaluable']
    assert regions['chrA']['not_evaluable'] is None
    track = pd.read_parquet(done.files['track'])
    assert track.loc[track.chrom.eq('chrS'), 'E1'].isna().all()


def test_an_object_made_before_the_record_gives_a_row_with_the_one_rho_it_has(tmp_path):
    done = _call(tmp_path, 'old')
    facts = {k: v for k, v in done.facts['track'].items() if k != 'orientation_agreement'}
    track = table_input(done.files['track'], 'pc1_track', 'old', **facts)
    out = shipped().operators['compartment_orientation'].run(context(tmp_path, 'old-orient'), {'tracks': [track]}, {'depth_seed': None})
    table = pd.read_parquet(str(out.files['orientation']).rsplit('/', 1)[0] + '/orientation_agreement.parquet')
    [row] = table.itertuples(index=False)
    assert pd.isna(row.agree) and pd.notna(row.rho_gc) and 'no record' in row.note


def test_the_eigenvector_correlation_of_a_region_with_too_few_bins_says_so(tmp_path):
    """eigenvector_gc_correlation (a member of the min_n class): the short region has no eigenvector, so no bin holds both
    values; its row says how many there were, the minimum and why, and the long region's rows carry no reason."""
    path = write_cooler(tmp_path / 'short.mcool', {'chrA': 200, 'chrS': 5}, lambda i, j, b: 300 / (1 + (j - i)))
    done = _call(tmp_path, 'short', path=path, chroms=('chrA', 'chrS'))
    track = table_input(done.files['track'], 'pc1_track', 'short', binning={'bin_size': BIN},
                        reference={'assembly': 'synth1', 'chroms': [['chrA', 20000000]], 'lengths': 'exact'}, **done.facts['track'])
    references = {'synth1': {'gc': {BIN: SYNTH1 / 'gc.100000.parquet'}, 'arms': SYNTH1 / 'arms.tsv'}}
    out = shipped().operators['eigenvector_gc_correlation'].run(context(tmp_path, 'egc', references=references), {'tracks': [track]}, {})
    table = pd.read_parquet(out.files['correlations'])
    assert {'n_bins', 'min_n', 'not_evaluable'} <= set(table)
    short, long = table[table.region.eq('chrS')], table[table.region.eq('chrA')]
    assert short.r_gc.isna().all() and set(short.min_n) == {2} and short.not_evaluable.notna().all()
    assert long.not_evaluable.isna().all() and long.r_gc.notna().all()
