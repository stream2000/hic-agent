"""library_stats gives bins_kept_fraction per sample: the share of the matrix's bins with a finite balancing weight, read
from the matrix (not from a report), for every sample; NaN with the reason when it cannot be counted; no pass mark."""
import cooler
import numpy as np
import pytest

from assets.operators._common import read_table
from hicagent.schema import StepContext, StepInput
from tests.helpers.library import matrix_input, shipped, write_cooler

PAIRTOOLS = 'total\t1000\ntotal_mapped\t800\ntotal_dups\t80\ntotal_nodups\t720\ncis\t600\ntrans\t120\ncis_20kb+\t400\n'


def masked_matrix(root, name, masked, weight='weight'):
    """A 10-bin cooler (two chromosomes of 6 and 4 bins) whose first `masked` bins have a NaN weight."""
    path = write_cooler(root / f'{name}.mcool', {'chr1': 6, 'chr2': 4}, lambda i, j, bins: np.ones(len(i)))
    uri = f'{path}::/resolutions/100000'
    if weight != 'weight':
        with cooler.Cooler(uri).open('r+') as handle:
            handle.move('bins/weight', f'bins/{weight}')
    elif masked:
        with cooler.Cooler(uri).open('r+') as handle:
            column = handle['bins/weight'][:]
            column[:masked] = np.nan
            handle['bins/weight'][:] = column
    return matrix_input(path, sample=name, condition='C')


def run(root, inputs, **params):
    root.mkdir(parents=True, exist_ok=True)
    ctx = StepContext(root / 'out', root, 1, {}, 'test')
    ctx.staging.mkdir(parents=True)
    lib = shipped()
    out = lib.operators['library_stats'].run(ctx, {'matrices': inputs},
                                             {k: v['default'] for k, v in lib.operators['library_stats'].spec['params'].items()} | params)
    return read_table(out.files['library'])[0], out, ctx


def test_bins_kept_is_the_finite_share_of_the_weight_column_for_every_sample(tmp_path):
    report = tmp_path / 'p.stats.txt'
    report.write_text(PAIRTOOLS)
    with_report = masked_matrix(tmp_path, 'A', 3)
    with_report = StepInput(with_report.object_id, 'matrix', with_report.path, with_report.internal,
                            {**with_report.facts, 'alignment_stats': [{'path': str(report)}]})
    library, out, _ = run(tmp_path / 'run', [with_report, masked_matrix(tmp_path, 'B', 0)])
    rows = library[library.metric.eq('bins_kept_fraction')].set_index('sample')
    assert rows.value.to_dict() == {'A': pytest.approx(0.7), 'B': 1.0}
    assert (rows.loc['A', 'numerator'], rows.loc['A', 'denominator'], rows.loc['A', 'format']) == (7, 10, 'matrix')
    assert "weight column 'weight'" in rows.loc['A', 'source'] and 'no pass mark' in rows.loc['A', 'definition']
    # the report metrics are the report's, unchanged, and a sample with no report has only the matrix row
    assert set(library[library['sample'].eq('A')].metric) >= {'total_pairs', 'cis_fraction', 'bins_kept_fraction'}
    assert library[library['sample'].eq('B')].metric.tolist() == ['bins_kept_fraction']
    assert 'no_bins_kept' not in out.stats


def test_a_matrix_whose_bins_cannot_be_counted_gets_nan_and_the_reason(tmp_path):
    library, out, ctx = run(tmp_path / 'run', [
        masked_matrix(tmp_path, 'W', 0, weight='KR'),                                # no column called weight
        StepInput('m', 'matrix', tmp_path / 'absent.cool', None, {'sample': 'M', 'condition': 'C'})])   # no file
    rows = library.set_index('sample')
    assert np.isnan(rows.loc['W', 'value']) and np.isnan(rows.loc['M', 'value'])
    assert "no weight column 'weight'" in rows.loc['W', 'source'] and 'is not at' in rows.loc['M', 'source']
    assert len(out.stats['no_bins_kept']) == 2
    assert 'No bins_kept_fraction' in (ctx.staging / 'result/library_stats/README.md').read_text()
    # the column the caller names is the one counted
    assert run(tmp_path / 'run2', [masked_matrix(tmp_path, 'W2', 0, weight='KR')], weight='KR')[0].value.tolist() == [1.0]


def test_missing_reports_alone_still_refuse_when_only_the_matrix_rows_remain(tmp_path):
    inputs = masked_matrix(tmp_path, 'A', 0)
    inputs = StepInput(inputs.object_id, 'matrix', inputs.path, inputs.internal,
                       {**inputs.facts, 'alignment_stats': [{'path': str(tmp_path / 'gone.txt')}]})
    # the library QC has nothing it was asked for: the matrix rows alone do not make it a result (the set loads its own exception class)
    with pytest.raises(Exception, match='none of the 1 registered alignment'):
        run(tmp_path / 'run', [inputs])
