"""The second diagonal on both counts (4b lane PS, Q05; PRIORITY item 1, L08).

The card's second-diagonal reading is the reliable local peak of P(s) itself, on balanced contacts (the primary reading, cooltools'
practice) with the same reading on the raw mapped counts over the possible pairs beside it (the P(s) Gibcus et al. 2018 describe); the
derivative peak is a remark. Synthetic data only: a small cooler for the opportunity correction (hand arithmetic, real cooltools), and
planted second diagonals for the two peaks."""
import types

import cooler
import numpy as np
import pandas as pd
import pytest

from tests.core.library.test_ps_peak import BINSIZE, second_diagonal as planted
from tests.core.library.test_readings_beside_parity import card_blocks
from tests.helpers.library import operator_module

op = operator_module('decay_derivative_peak')
ps = operator_module('ps_peak')
NO_PEAK = 'no reliable P(s) peak at this depth'


def masked_cooler(tmp_path):
    """chrA 12 bins and chrB 8 bins (10 kb), balancing weight 1 except one masked bin (chrA bin 5, weight NaN).
    Upper-triangle pixels (bin ids, chrB starts at 12): (0,2) 30, (1,3) 10, (3,5) 8 [touches the masked bin], (0,3) 12 on chrA;
    (12,14) 6, (12,15) 3 on chrB."""
    bins = pd.concat([pd.DataFrame({'chrom': c, 'start': np.arange(n) * BINSIZE, 'end': (np.arange(n) + 1) * BINSIZE})
                      for c, n in {'chrA': 12, 'chrB': 8}.items()], ignore_index=True).assign(weight=1.0)
    bins.loc[5, 'weight'] = np.nan
    bins['chrom'] = pd.Categorical(bins.chrom, categories=['chrA', 'chrB'])
    pixels = pd.DataFrame({'bin1_id': [0, 1, 3, 0, 12, 12], 'bin2_id': [2, 3, 5, 3, 14, 15], 'count': [30, 10, 8, 12, 6, 3]})
    uri = str(tmp_path / 'masked.cool')
    cooler.create_cooler(uri, bins, pixels, ordered=True, columns=['count'], dtypes={'count': int})
    return cooler.Cooler(uri)


def test_the_raw_curve_divides_by_the_possible_pairs_not_by_the_valid_ones_and_not_at_all(tmp_path):
    """The opportunity correction by hand. Diagonal 2: possible pairs (12 - 2) + (8 - 2) = 16, of which 2 on chrA touch the masked
    bin, so 14 are valid. Raw counts 30 + 10 + 8 + 6 = 54 (the pixel on the masked bin counts: it is a mapped read), so raw P = 54 / 16
    = 3.375; the balanced contacts are 30 + 10 + 6 = 46 over 14 valid pairs = 46 / 14. Diagonal 3: possible 9 + 5 = 14, valid 12 (two
    chrA pairs touch bin 5), raw 12 + 3 = 15: raw 15 / 14, balanced 15 / 12. A raw TOTAL (the paper's named method error) would read
    54 and 15."""
    clr = masked_cooler(tmp_path)
    view = op.chrom_view(clr)
    import cooltools
    balanced = cooltools.expected_cis(clr, view_df=view, clr_weight_name='weight', ignore_diags=2, nproc=1)
    raw = cooltools.expected_cis(clr, view_df=view, clr_weight_name=None, ignore_diags=2, nproc=1)
    r = raw.loc[raw.dist.eq(2)]
    assert int(r.n_valid.sum()) == 16 and float(r['count.sum'].sum()) == 54          # cooltools masks no bin without weights
    assert int(balanced.loc[balanced.dist.eq(2)].n_valid.sum()) == 14
    raw_curve = ps.binned_ps(raw, BINSIZE, 2, 1.12, counts='raw', min_nvalid=1).set_index('low_bp').ps
    bal_curve = ps.binned_ps(balanced, BINSIZE, 2, 1.12, counts='balanced', min_nvalid=1).set_index('low_bp').ps
    assert raw_curve[2 * BINSIZE] == pytest.approx(54 / 16) and raw_curve[3 * BINSIZE] == pytest.approx(15 / 14)
    assert bal_curve[2 * BINSIZE] == pytest.approx(46 / 14) and bal_curve[3 * BINSIZE] == pytest.approx(15 / 12)
    assert raw_curve[2 * BINSIZE] != 54 and raw_curve[3 * BINSIZE] != 15              # not the raw bin totals


def two_counts(centre_balanced, centre_raw, height=2.0, seed=5):
    """(rows, maxima, curve) of second_diagonal with a bump at `centre_*` diagonals in the balanced / raw expected table (the raw pass
    of cooltools is replaced by the planted raw table)."""
    balanced, _ = planted(centre_balanced, height, 0.10, sigma=0.004, seed=seed)
    raw, _ = planted(centre_raw, height, 0.10, sigma=0.004, seed=seed + 1)
    original = op.cooltools.expected_cis
    op.cooltools.expected_cis = lambda *a, **k: raw
    try:
        return op.second_diagonal(types.SimpleNamespace(nproc=1), types.SimpleNamespace(binsize=BINSIZE), None, balanced,
                                  dict(ignore_diags=2), None, None, 3.0)
    finally:
        op.cooltools.expected_cis = original


def test_both_counts_are_delivered_in_every_ps_table_and_their_peaks_differ_where_the_data_differ():
    """A bump at 300 diagonals (3 Mb) on the balanced contacts and at 600 (6 Mb) on the raw counts: ps_peaks has one row of each
    counts, each peak sits where its own planted bump is (within 0.03 decade), and ps_curve and ps_maxima carry the `counts` column."""
    rows, maxima, curve = two_counts(300, 600)
    assert list(rows.counts) == ['balanced', 'raw'] and set(maxima.counts) == set(curve.counts) == {'balanced', 'raw'}
    peak = rows.set_index('counts').peak_bp
    assert abs(np.log10(peak['balanced'] / 3e6)) < 0.06 and abs(np.log10(peak['raw'] / 6e6)) < 0.06      # a falling baseline moves the maximum inside
    assert peak['raw'] / peak['balanced'] > 1.7                                       # the two readings are told apart, not one number twice
    assert (rows.selected_reliability == 'reliable').all() and rows.reliable.all()
    for counts in ('balanced', 'raw'):
        assert maxima.loc[maxima.counts.eq(counts)].selected.sum() == 1 and len(curve.loc[curve.counts.eq(counts)]) > 10


def tables_of(rows, maxima, sample='S1', condition='15min'):
    return (rows.assign(sample=sample, condition=condition), maxima.assign(sample=sample, condition=condition))


def derivative_tables(sample, condition, selected, peak_bp):
    peaks = pd.DataFrame([dict(sample=sample, condition=condition, peak_bp=peak_bp, peak_slope=-0.1, selected_reliability=selected,
                               prominence_over_noise=5.0 if selected == 'reliable' else 0.2, reliable=selected == 'reliable', not_evaluable='')])
    return peaks


def test_the_card_prints_the_ps_peak_first_as_the_primary_reading_the_raw_peak_beside_it_and_the_derivative_as_a_remark():
    rows, maxima, _ = two_counts(300, 600)
    ps_rows, ps_max = tables_of(rows, maxima)
    peaks = derivative_tables('S1', '15min', 'reliable', 2.5e6)
    tables = {'contact_decay_balanced/ps_peaks.tsv': ps_rows, 'contact_decay_balanced/ps_maxima.tsv': ps_max,
              'contact_decay_balanced/peaks.tsv': peaks}
    summary, blocks = card_blocks('decay_curve', tables)
    titles = [t for t, _ in blocks]
    assert titles[0].startswith('Numbers, Second diagonal (the primary reading')            # the headline is the P(s) peak, the first block
    assert not any('derivative' in t for t in titles[:1])
    text = {t: '\n'.join(l) for t, l in blocks}
    primary = text[titles[0]]
    assert f"{rows.set_index('counts').peak_bp['balanced']:.3g}" in primary
    raw = next(v for t, v in text.items() if t.startswith('Reading ps_counts:raw'))
    assert f"{rows.set_index('counts').peak_bp['raw']:.3g}" in raw                              # both peak positions are on the card
    remark = next(v for t, v in text.items() if t.startswith('Reading second_diagonal:derivative_remark'))
    assert '2500000' in remark and '2500000' not in primary


def test_a_sample_with_no_reliable_ps_peak_says_so_on_the_card_and_does_not_fall_back_to_an_unreliable_one():
    """A power law with scatter has maxima that are not reliable: no peak on either counts, the card line says 'no reliable P(s) peak at
    this depth' and gives no position; the derivative remark may still print its own (flagged) peak, but never in the primary block."""
    scatter, _ = planted(300, 0.0, 0.10, sigma=0.03, seed=2)
    original = op.cooltools.expected_cis
    op.cooltools.expected_cis = lambda *a, **k: scatter
    try:
        rows, maxima, _ = op.second_diagonal(types.SimpleNamespace(nproc=1), types.SimpleNamespace(binsize=BINSIZE), None, scatter,
                                             dict(ignore_diags=2), None, None, 3.0)
    finally:
        op.cooltools.expected_cis = original
    assert len(maxima) >= 2 and not maxima.reliable.any() and not maxima.selected.any()          # unreliable maxima exist, none is chosen
    assert rows.peak_bp.isna().all() and (rows.selected_reliability == 'no_peak').all()
    assert rows.not_evaluable.str.startswith(NO_PEAK).all() and rows.not_evaluable.str.contains(r'local maxim(?:um|a) of P\(s\) found').all()
    ps_rows, ps_max = tables_of(rows, maxima, 'S2', '60min')
    peaks = derivative_tables('S2', '60min', 'not_reliable', 4.4e5)
    tables = {'contact_decay_balanced/ps_peaks.tsv': ps_rows, 'contact_decay_balanced/ps_maxima.tsv': ps_max,
              'contact_decay_balanced/peaks.tsv': peaks}
    _, blocks = card_blocks('decay_curve', tables)
    text = {t: '\n'.join(l) for t, l in blocks}
    primary = text[[t for t, _ in blocks][0]]
    assert NO_PEAK in primary and '440000' not in primary and 'e+05' not in primary           # the unreliable derivative bump is not a fallback here
    assert NO_PEAK in next(v for t, v in text.items() if t.startswith('Reading ps_counts:raw'))
    assert '440000' in next(v for t, v in text.items() if t.startswith('Reading second_diagonal:derivative_remark'))
