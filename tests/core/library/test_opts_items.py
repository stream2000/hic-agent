"""Core-set C OPTS: the map resolution search (cooler and .hic counting the same read ends), registered domain ends as
boundaries and as the control's reference positions, the P(s) curve figure on the slope's own curve, r(E, GC) per
eigenvector, and the depth line of the cards. Synthetic data only."""
import json
from pathlib import Path
from types import SimpleNamespace

import numpy as np
import pandas as pd
import pytest

from tests.helpers.library import context, matrix_input, operator_module, write_cooler

SET = Path(__file__).resolve().parents[3] / 'assets' / 'sets' / 'core'


def test_map_resolution_is_the_smallest_passing_bin_size_and_the_search_stops_at_the_first_failure():
    m = operator_module('map_resolution')
    params = {'min_contacts': 1000, 'min_fraction': 0.8}
    levels = [(25000, np.array([2000] * 9 + [10])),      # passes (0.9)
              (100000, np.array([5000] * 10)),
              (10000, np.array([2000] * 7 + [10] * 3)),  # fails (0.7): stop
              (5000, np.array([2000] * 10))]             # would pass, never looked at
    rows = m.search('s', 'c', levels, params)
    assert [r['bin_size'] for r in rows] == [100000, 25000, 10000]
    assert [r['passes'] for r in rows] == [True, True, False]
    assert {r['map_resolution'] for r in rows} == {25000.0}
    assert rows[1]['fraction_enough'] == pytest.approx(0.9) and rows[2]['n_bins_enough'] == 7
    nothing = m.search('s', 'c', [(10000, np.array([1] * 10))], params)
    assert np.isnan(nothing[0]['map_resolution'])
    assert {r['not_evaluable'] for r in rows} == {''}          # a sample with a map resolution has no reason to give
    # N1 (milestone 2026-11-20): a per-resolution .cool holds one size; a sample failing at it is named with that size and share
    assert 'coarsest bin size it holds, 10 kb' in nothing[0]['not_evaluable'] and '0.0% of bins' in nothing[0]['not_evaluable']


def test_map_resolution_counts_read_ends_diagonal_twice_and_trans_to_unanalysed_chromosomes(tmp_path):
    m = operator_module('map_resolution')
    # chrA 3 bins, chrB 2 bins; every pixel count 1 (upper triangle incl. diagonal, cis and trans)
    path = write_cooler(tmp_path / 'm.cool', {'chrA': 3, 'chrB': 2}, lambda i, j, b: np.ones_like(i, dtype=float),
                        internal=False)
    levels, n_chroms = m.cooler_levels(path, str(path), ['A'])     # spelled without chr
    (size, counts), = levels
    # bin i of chrA: pixels (i, j) over all 5 bins, the diagonal counted at both ends -> 5 + 1
    np.testing.assert_array_equal(counts, [6, 6, 6])
    assert n_chroms == 1 and size == 100000


def test_hic_map_resolution_reads_every_block_with_an_analysed_chromosome_and_counts_only_its_ends(tmp_path, monkeypatch):
    m = operator_module('hic_map_resolution')
    assert m.bare_name('chr21') == '21' and m.bare_name('X') == 'X'
    asked = []

    def fake_run(command, **kwargs):
        a, b, out = command[-5], command[-4], Path(command[-1])
        asked.append((a, b))
        lines = {('chr1', 'chr1'): ['0\t0\t3', '0\t100\t2'], ('chr1', 'chr2'): ['100\t0\t5'],
                 ('chr2', 'chr2'): ['0\t0\t7']}.get((a, b), [])
        if lines:
            out.write_text('\n'.join(lines) + '\n')
        return SimpleNamespace(returncode=0, stderr='')
    monkeypatch.setattr(m.subprocess, 'run', fake_run)
    cov = m.counts_at('x.hic', ['chr1'], {'chr1': 200, 'chr2': 100}, 100, tmp_path)
    # chr1 bin 0: diagonal 3 twice + one end of the 2 = 8; bin 1: the other end of the 2 + the trans 5 = 7
    assert cov == {'chr1': [8.0, 7.0]}
    assert ('chr2', 'chr2') not in asked and ('chr1', 'chr2') in asked


def _tad_file(path, rows):
    with open(path, 'w') as f:
        f.write('#chr1\tx1\tx2\tchr2\ty1\ty2\tname\n# juicer_tools version 1.22.01\n')
        for c, s, e in rows:
            f.write(f'{c}\t{s}\t{e}\t{c}\t{s}\t{e}\t.\n')


def _matrix(sample, tad):
    return SimpleNamespace(path=None, object_id=sample, type='matrix', facts={
        'sample': sample, 'condition': 'Ctl', 'binning': {'bin_size': 25000},
        'features': {'tad': {'path': str(tad), 'algorithm': 'Juicer Arrowhead'}},
        'reference': {'assembly': 'toy', 'chroms': [('chr1', 1_000_000)]}})


def test_domain_ends_are_bins_of_the_matrix_grid_and_several_replicates_give_their_union(tmp_path):
    m = operator_module('registered_boundary_set')
    common = operator_module('_common')
    a, b = tmp_path / 'a.bedpe', tmp_path / 'b.bedpe'
    _tad_file(a, [('chr1', 100000, 260000), ('chr1', 260000, 1_000_000)])   # shared end once; the chromosome end gives no bin
    _tad_file(b, [('chr1', 110000, 400000)])
    params = {'window': 50000, 'chroms': [], 'support_fraction': None, 'source': 'domain_ends'}
    one = m.run(context(tmp_path, 'one'), {'matrix': [_matrix('R1', a)]}, params)
    calls = common.read_table(one.files['boundaries'])[0]
    assert calls.start.tolist() == [100000, 250000] and calls.evaluable.all()
    assert 'Juicer Arrowhead' in one.facts['boundaries']['detector']
    both = m.run(context(tmp_path, 'both'), {'matrix': [_matrix('R1', a), _matrix('R2', b)]}, params)
    union = common.read_table(both.files['boundaries'])[0]
    assert union.start.tolist() == [100000, 250000, 400000]              # 110000 falls in the 100000 bin
    assert [x['sample'] for x in both.facts['boundaries']['called_on']] == ['R1', 'R2']
    assert 'union over the 2 replicates' in both.facts['boundaries']['detector']
    with pytest.raises(ValueError, match='source must be one of'):
        m.run(context(tmp_path, 'bad'), {'matrix': [_matrix('R1', a)]}, {**params, 'source': 'tads'})


def test_the_reference_positions_switch_to_domain_ends_only_when_asked():
    import yaml
    steps = yaml.safe_load((SET / 'fragments/reference-boundary-calls/fragment.yaml').read_text())['steps']
    pick = {s['operator']: s['when'] for s in steps if s.get('id') == 'boundaries'}
    assert pick['registered_boundary_set'] == ['$registered_sample_boundaries',
                                               {'equals': ['$registered_boundary_source', 'domain_ends']}]
    assert pick['call_boundaries'] == {'not': pick['registered_boundary_set']}


def test_the_p_s_figure_draws_the_curve_the_slope_is_fitted_on(tmp_path):
    from cooltools.api.expected import combine_binned_expected, logbin_expected
    m = operator_module('plot_decay')
    rows = []
    for region in ('chr1', 'chr2'):
        for d in range(0, 400):
            rows.append(dict(region=region, distance_bp=d * 10000, n_valid=1000 - d, balanced_sum=(1000 - d) * (d + 1) ** -1.0,
                             raw_sum=(1000 - d) * 10.0, sample='s', condition='c'))
    table = pd.DataFrame(rows)
    curve = m.combined_curve(table, {'bin_size': 10000, 'ignore_diags': 2}, 10)
    exp = pd.DataFrame({'region1': table.region, 'region2': table.region, 'dist': table.distance_bp // 10000,
                        'n_valid': table.n_valid, 'balanced.sum': table.balanced_sum, 'count.sum': table.raw_sum})
    lb, _, _ = logbin_expected(exp.loc[exp.dist.ge(2)], summary_name='balanced.sum', bins_per_order_magnitude=10)
    want = combine_binned_expected(lb)[0].sort_values('dist_bin_id')
    np.testing.assert_allclose(curve.probability, want['balanced.avg'])
    np.testing.assert_allclose(curve.distance_bp, want['dist.avg'] * 10000)
    assert curve.distance_bp.min() >= 20000                                 # the diagonals below ignore_diags are left out


def test_r_with_gc_is_given_for_every_eigenvector_in_cooltools_order(tmp_path, monkeypatch):
    m = operator_module('eigenvector_gc_correlation')
    common = operator_module('_common')
    starts = np.arange(10) * 100000
    gc = np.linspace(0.35, 0.55, 10)
    e_first = -gc + 0.01 * np.sin(np.arange(10))        # the first computed eigenvector, anti-correlated with GC
    e_gc = gc                                            # the second one follows GC: axis=gc put it in column E1
    track = pd.DataFrame({'chrom': 'chr1', 'start': starts, 'end': starts + 100000, 'E1': e_gc, 'E2': e_first,
                          'E3': np.cos(np.arange(10))})
    track.to_parquet(tmp_path / 't.parquet')
    monkeypatch.setattr(m, 'gc_track', lambda ctx, obj: pd.DataFrame({'chrom': 'chr1', 'start': starts,
                                                                       'end': starts + 100000, 'GC': gc}))
    obj = SimpleNamespace(path=tmp_path / 't.parquet', facts={
        'sample': 's', 'condition': 'c', 'eigvec_index': {'chr1': 2},
        'regions': {'regions': [['chr1', 0, 1_000_000, 'chr1']]}})
    out = m.run(context(tmp_path, 'gc'), {'tracks': [obj]}, {})
    frame = common.read_table(out.files['correlations'])[0].set_index('eigenvector')
    assert frame.loc[1, 'r_gc'] == pytest.approx(np.corrcoef(e_first, gc)[0, 1])   # E1 = the first computed, negative
    assert frame.loc[2, 'r_gc'] == pytest.approx(1.0) and frame.loc[2, 'taken'] and frame.loc[2, 'most_gc_correlated']
    assert not frame.loc[1, 'taken'] and frame.loc[1, 'r_gc'] < 0


def test_the_depth_line_lists_measures_by_their_depth_declaration():
    import importlib.util
    import yaml
    spec = importlib.util.spec_from_file_location('opts_cards', SET / 'tools' / 'cards.py')
    cards = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(cards)
    registry = {'a_sensitive': {'depth_sensitive': {'sensitive': True}}, 'b_plain': {'depth_sensitive': {'sensitive': False}},
                'c_equal': {'equal_depth_definition': 'x'}, 'd_full': {}, 'e_question': {'kind': 'question'}}
    line = cards.depth_per_measure(SimpleNamespace(registry=lambda: registry))
    assert 'else at full depth: a_sensitive; declared not depth-sensitive' in line
    assert 'depth-sensitive measure of its family makes the plan draw): b_plain; computed at equal depth' in line
    assert 'whatever the depths: c_equal; full depth only' in line and line.endswith(': d_full.')
    assert 'e_question' not in line
    for name in ('library_batches', 'map_resolution'):
        assert yaml.safe_load((SET / f'measures/{name}.yaml').read_text()).get('card_depth_table') is True


def test_the_positions_line_names_the_source_this_run_used():
    import importlib.util
    spec = importlib.util.spec_from_file_location('opts_cards_positions', SET / 'tools' / 'cards.py')
    cards = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(cards)
    ends = cards.position_source({'registered_sample_boundaries': ['enabled'], 'registered_boundary_source': 'domain_ends'})
    files = cards.position_source({'registered_sample_boundaries': ['enabled'], 'registered_boundary_source': 'boundaries'})
    called = cards.position_source({'registered_sample_boundaries': [], 'registered_boundary_source': 'domain_ends'})
    assert 'Arrowhead' in ends and 'union of the control replicates' in ends
    assert 'files.boundaries' in files and 'not boundaries called here' not in files
    assert called.startswith('Positions in this run: boundaries called here')


def test_a_card_prints_bin_sizes_of_a_card_value_bp_column_as_kb_not_as_2e04():
    """N1 (milestone 2026-11-20): a map_resolution column with one empty cell is float, so 20000.0 printed as 2e+04."""
    import importlib.util
    spec = importlib.util.spec_from_file_location('opts_cards_bp', SET / 'tools' / 'cards.py')
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    rows = [{'sample': 'A_R1', 'condition': 'A', 'bin_size': '20000', 'map_resolution': '20000.0'},
            {'sample': 'A_R2', 'condition': 'A', 'bin_size': '20000', 'map_resolution': '',
             'not_evaluable': 'cannot be estimated from this input: the coarsest bin size it holds, 20 kb, has 12.4% of bins'}]
    plain = {'value': 'map_resolution', 'rows_by': ['condition']}
    assert module._cell(plain, rows).startswith('2e+04;')                         # the old print
    said = module._cell(dict(plain, bp=['map_resolution']), rows)
    assert said.startswith('20kb;') and 'the coarsest bin size it holds, 20 kb, has 12.4% of bins' in said
    assert module._cell(dict(plain, bp=['map_resolution']), rows[:1] + [dict(rows[0], map_resolution='100000.0')]) == '20kb–100kb (2 rows)'
    assert [who for who, _ in module._grouped({'rows_by': ['bin_size'], 'bp': ['bin_size']}, rows)] == ['20kb']
    assert [who for who, _ in module._grouped({'rows_by': ['bin_size']}, rows)] == ['20000']


def test_decay_ratio_states_its_default_distance_range_and_the_parameter_that_changes_it_under_the_card_head():
    """K6 (milestone 2026-11-20): the 100 kb-10 Mb range of the P(s) ratio was only in the buried limits, and read as the data's limit
    although 5 kb maps exist. The card's Computes line (right under the head) states it as a default beside ratio_range."""
    import yaml
    m = yaml.safe_load((SET / 'measures/decay_ratio.yaml').read_text())
    default = m['parameters']['ratio_range']['default']
    assert default == [100000, 10000000]                       # the number is not changed
    computes = m['computes']
    assert '100 kb' in computes and '10 Mb' in computes and 'default' in computes and 'ratio_range' in computes


def test_the_headline_of_a_size_card_value_is_the_size_not_a_stray_number_of_the_reason_beside_it():
    import importlib.util
    spec = importlib.util.spec_from_file_location('opts_cards_head', SET / 'tools' / 'cards.py')
    cards = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(cards)
    line = cards._headline({}, (None, [], [('Auxin2days', '20kb', 'domains/sizes.tsv'), ('Untreated', '20kb–100kb', 'domains/sizes.tsv')]), 'Untreated', [], '')
    assert line['numbers'] == 'Auxin2days 20kb (control 20kb)', line['numbers']
    assert line['table'] == 'domains/sizes.tsv', line['table']
    assert cards._headline({}, (None, [], [('A', '3.5', 't.tsv'), ('Untreated', '2', 't.tsv')]), 'Untreated', [], '')['numbers'] == 'A 3.5 (control 2)'
