"""Motif orientation at loop anchors (loop_anchor_motifs) and the FIMO scan on peaks (motif_scan): eligibility over
several peak definitions, the single-site rule, the 25/50/25 shares, and FIMO's sequence positions brought back to
genome coordinates. Synthetic data only; FIMO itself is replaced by a stand-in transport."""
from pathlib import Path

import pandas as pd
import pytest

from hicagent.schema import StepContext, StepInput
from tests.helpers.library import context, shipped

COORDS = ['chrom', 'start', 'end']


def write(path, frame):
    path.parent.mkdir(parents=True, exist_ok=True)
    frame.to_parquet(path, index=False)
    return path


def orientation_run(tmp_path, *, loop_inputs=None, **params):
    # Anchors are 100 bp bins at 1000, 2000, ... ; peaks of two factors; one motif site per (start, strand) below.
    peaks = pd.DataFrame([  # chrom, start, end, condition, definition
        ('chrT', 1010, 1060, 'C', 'CTCF'), ('chrT', 1000, 1090, 'C', 'SMC3'),   # anchor 1000: both factors, site +
        ('chrT', 2010, 2060, 'C', 'CTCF'), ('chrT', 2000, 2090, 'C', 'SMC3'),   # anchor 2000: both factors, site -
        ('chrT', 3010, 3060, 'C', 'CTCF'),                                      # anchor 3000: CTCF only, site +
        ('chrT', 4010, 4090, 'C', 'CTCF'), ('chrT', 4000, 4095, 'C', 'SMC3'),   # anchor 4000: both, two + sites
        ('chrT', 5010, 5060, 'C', 'CTCF'), ('chrT', 5000, 5090, 'C', 'SMC3'),   # anchor 5000: both, site -
    ], columns=COORDS + ['condition', 'definition'])
    sites = pd.DataFrame([('chrT', 1020, 1039, '+', 10.0), ('chrT', 2020, 2039, '-', 11.0), ('chrT', 3020, 3039, '+', 9.0),
                          ('chrT', 4020, 4039, '+', 8.0), ('chrT', 4050, 4069, '+', 12.0), ('chrT', 5020, 5039, '-', 9.5)],
                         columns=COORDS + ['strand', 'score'])
    motifs = write(tmp_path / 'motifs/coordinates.parquet', sites[COORDS])
    write(tmp_path / 'motifs/annotations.parquet', sites[['strand', 'score']])
    loops = write(tmp_path / 'loops.parquet', pd.DataFrame(
        [('chrT', 1000, 1100, 'chrT', 2000, 2100),    # + -   convergent, both factors
         ('chrT', 3000, 3100, 'chrT', 5000, 5100),    # + -   convergent, left anchor CTCF only
         ('chrT', 4000, 4100, 'chrT', 5000, 5100),    # ++ -  convergent unless one site per anchor is asked
         ('chrT', 1000, 1100, 'chrT', 4000, 4100),    # + ++  tandem
         ('chrT', 5000, 5100, 'chrT', 2000, 2100)],   # given right-to-left: left 2000 (-), right 5000 (-): tandem
        columns=['chrom1', 'start1', 'end1', 'chrom2', 'start2', 'end2']))
    combined = write(tmp_path / 'peaks.parquet', peaks)
    out = shipped().operators['loop_anchor_motifs'].run(context(tmp_path, 'out'), {
        'loops': loop_inputs(loops) if loop_inputs else [StepInput('l', 'loop_set', loops, None, {})],
        'peaks': [StepInput('p', 'peak_set', combined, None, {'condition': 'C'})],
        'motifs': [StepInput('m', 'motif_set', motifs, None, {})]},
        dict(dict(reference_condition='C', flank_bins=0, rule='unanimous', peak_rule='any', peaks_from='reference',
                  score_column='score', strand_column='strand', random_draws=20, random_seed=0, depth_seed=None), **params))
    summary = pd.read_parquet(out.files['summary'])
    return summary if loop_inputs else summary.iloc[0], pd.read_parquet(out.files['loops'])


def test_shares_are_over_oriented_loops_beside_the_random_25_50_25(tmp_path):
    row, loops = orientation_run(tmp_path)
    assert loops.motif_class.tolist() == ['convergent', 'convergent', 'convergent', 'tandem_forward', 'tandem_reverse']
    assert (row.n_oriented, row.n_convergent, row.n_tandem, row.n_divergent) == (5, 3, 2, 0)
    assert (row.frac_convergent, row.frac_tandem, row.frac_divergent) == pytest.approx((0.6, 0.4, 0.0))
    assert (row.expected_convergent, row.expected_tandem, row.expected_divergent) == (0.25, 0.5, 0.25)
    # one-sided binomial: P(X >= 3 | n = 5, p = 1/4)
    assert row.p_convergent_binomial == pytest.approx(sum(
        __import__('math').comb(5, k) * 0.25 ** k * 0.75 ** (5 - k) for k in (3, 4, 5)))


def test_peak_rule_all_needs_a_peak_of_every_definition_at_both_anchors(tmp_path):
    row, loops = orientation_run(tmp_path, peak_rule='all')
    # the loop whose left anchor has CTCF but no SMC3 peak is no longer evaluable
    assert loops.motif_class.tolist()[1] == 'not_oriented' and not loops.left_peaks.iat[1]
    assert (row.n_peak_eligible, row.n_oriented, row.n_convergent) == (4, 4, 2)


def test_single_rule_takes_only_anchors_with_one_site(tmp_path):
    row, loops = orientation_run(tmp_path, rule='single')
    assert loops.left_orientation.iat[2] == 'several' and loops.motif_class.iat[2] == 'not_oriented'
    assert loops.right_orientation.iat[3] == 'several'
    assert (row.n_oriented, row.n_convergent, row.n_tandem) == (3, 2, 1)


def test_motif_scan_reports_fimo_hits_in_genome_coordinates_of_the_peaks(tmp_path):
    # chrT: 200 bases; a peak at 100-110 is scanned as 100-(19-1) .. 110+(19-1) = 82..128
    seq = ''.join('ACGT'[(i * 7) % 4] for i in range(200))
    fasta = tmp_path / 'ref/genome.fa'
    fasta.parent.mkdir(parents=True)
    lines = [seq[i:i + 60] for i in range(0, 200, 60)]
    fasta.write_text('>chrT\n' + '\n'.join(lines) + '\n')
    (tmp_path / 'ref/genome.fa.fai').write_text('chrT\t200\t6\t60\t61\n')
    peaks = write(tmp_path / 'peaks.parquet', pd.DataFrame({'chrom': ['T'], 'start': [100], 'end': [110],
                                                            'condition': ['C'], 'definition': ['CTCF']}))
    combine = shipped().operators['combine_peaks']
    reference = {'assembly': 'synthT'}
    peak = StepInput('p', 'peak_set', peaks, None, {'condition': 'C', 'reference': reference})
    combine_params = {'rule': 'reproducible', 'min_peak_overlap_fraction': 0.5}
    combine_ctx = context(tmp_path, 'combine')
    combined = combine.run(combine_ctx, {'peaks': [peak]}, combine_params)
    mixed = StepInput('other', 'peak_set', peaks, None, {'condition': 'C', 'reference': {'assembly': 'other'}})

    seen = {}

    def fimo(name, fields, read=(), log_name=None):
        log = tmp_path / f'{name}.log'
        if name == 'convert':
            Path(fields['out']).write_text('MEME version 4\n')
        elif name == 'scan':
            seen['fasta'] = Path(fields['fasta']).read_text()
            Path(fields['out']).write_text('motif_id\tmotif_alt_id\tsequence_name\tstart\tstop\tstrand\tscore\tp-value'
                                           '\tq-value\tmatched_sequence\nMA0139.1\tCTCF\t0\t11\t29\t-\t15.5\t2e-06\t\tACGT\n')
        log.write_text('fimo --version\n5.5.1\n')
        return log, []

    op = shipped().operators['motif_scan']
    staging, work = tmp_path / 'out', tmp_path / 'work'
    staging.mkdir(), work.mkdir()
    ctx = StepContext(staging, work, 1, {'synthT': {'fasta': str(fasta), 'fai': str(fasta) + '.fai'}}, 'test',
                      op.container.bind(staging, work).with_transport(fimo))
    out = op.run(ctx, {'peaks': [StepInput('combined', 'peak_set', combined.files['combined'], None,
                                          combined.facts['combined'])]},
                 {'motif': 'MA0139.1', 'p_threshold': 1e-4})
    assert seen['fasta'] == '>0\n' + seq[82:128] + '\n'
    sites = pd.read_parquet(out.files['motifs']).join(
        pd.read_parquet(Path(out.files['motifs']).with_name('annotations.parquet')))
    # FIMO's 1-based inclusive 11..29 in a sequence starting at 82 -> genome 92..111, in the peaks' spelling
    assert sites[COORDS + ['strand']].values.tolist() == [['T', 92, 111, '-']]
    assert sites.score.iat[0] == 15.5 and sites.p_value.iat[0] == 2e-06
    with pytest.raises(ValueError, match='synthT.*other'):
        combine.run(combine_ctx, {'peaks': [peak, mixed]}, combine_params)


def test_same_sample_and_positions_are_reported_once(tmp_path):
    def inputs(path):
        positions = pd.read_parquet(path)
        reversed_order = write(tmp_path / 'same.parquet', positions.iloc[::-1])
        subset = write(tmp_path / 'subset.parquet', positions.iloc[:-1])
        return [StepInput(name, 'loop_set', file, None, {'sample': sample, 'condition': 'C'})
                for name, file, sample in [('fixed', path, 'control'), ('called', reversed_order, 'control'),
                                           ('subset', subset, 'control'), ('other', path, 'treatment')]]

    summary, loops = orientation_run(tmp_path, loop_inputs=inputs)

    assert summary[['sample', 'n_loops']].values.tolist() == [['control', 5], ['control', 4], ['treatment', 5]]
    assert summary.loop_set.nunique() == 3
    assert loops.groupby('loop_set').size().to_dict() == dict(zip(summary.loop_set, summary.n_loops))


def test_combine_peaks_uses_registered_assembly_sizes_for_differing_lower_bounds(tmp_path):
    path = write(tmp_path / 'peaks.parquet', pd.DataFrame([('chrT', 90, 110)], columns=COORDS))
    before = [{'assembly': 'synthT', 'chroms': [['chrT', size]], 'lengths': 'lower_bound'}
              for size in (91, 101)]
    peaks = [StepInput(f'p{i}', 'peak_set', path, None, {'condition': f'C{i}', 'reference': reference})
             for i, reference in enumerate(before)]
    ctx = context(tmp_path, 'combine', references={'synthT': {'chromsizes_lengths': {'chrT': 200, 'chrU': 150}}})

    result = shipped().operators['combine_peaks'].run(
        ctx, {'peaks': peaks}, {'rule': 'union', 'min_peak_overlap_fraction': 0.5})

    ref = result.facts['combined']['reference']
    assert ref['assembly'] == 'synthT'
    assert dict(ref['chroms']) == {'chrT': 200, 'chrU': 150}
    assert ref.get('lengths') != 'lower_bound'
    assert pd.read_parquet(result.files['combined']).condition.tolist() == ['C0', 'C1']


def test_position_sets_of_one_sample_are_named_by_caller_and_size_the_ordinal_only_breaks_a_tie(tmp_path):
    """F-Q09-3: two Control rows read "position set 1" and "position set 2"; the pooled HiCCUPS set (26,236 loops) and the
    per-sample dots set (116 loops) were told apart only by reading n_loops."""
    def inputs(path):
        positions = pd.read_parquet(path)
        fewer = write(tmp_path / 'fewer.parquet', positions.iloc[:-1])
        moved = write(tmp_path / 'moved.parquet', positions.iloc[:-1].assign(start2=lambda f: f.start2 + 0))
        other = write(tmp_path / 'other.parquet', positions.iloc[1:])
        return [StepInput('pooled', 'loop_set', path, None, {'sample': 'Control', 'condition': 'C', 'detector': 'HiCCUPS'}),
                StepInput('dots', 'loop_set', fewer, None, {'sample': 'Control', 'condition': 'C',
                                                            'derivation': {'method': 'cooltools.dots'}}),
                StepInput('dots2', 'loop_set', other, None, {'sample': 'Control', 'condition': 'C',
                                                             'derivation': {'method': 'cooltools.dots'}}),
                StepInput('unique', 'loop_set', moved, None, {'sample': 'Treated', 'condition': 'C'})]

    summary, loops = orientation_run(tmp_path, loop_inputs=inputs)
    assert summary.loop_set.tolist() == ['Control (HiCCUPS, 5 loops)', 'Control (cooltools dots, 4 loops, position set 1)',
                                         'Control (cooltools dots, 4 loops, position set 2)', 'Treated']
    assert set(loops.loop_set) == set(summary.loop_set)
