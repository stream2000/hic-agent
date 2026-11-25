"""An operator handed fewer samples, bins or points than it needs writes its normal row with no value, the n it saw, the
minimum and the reason in words; it does not stop the step (the `min_n` class, lane H of 4b). The shared helper is
`short_of` in `_common.py`; `min_n` in an operator's YAML declares the minimum."""
import ast
import os
import re
import subprocess
from pathlib import Path

import numpy as np
import pytest
import pandas as pd

from hicagent.schema import StepInput
from tests.helpers.library import (closure_set, context, defaults, matrix_input, operator_module, shipped, table_input,
                                   write_cooler)


def _counts(i, j, bins):
    return np.where(bins.chrom.to_numpy()[i] == bins.chrom.to_numpy()[j], 40.0 / (1 + (j - i)) + ((i * 7 + j * 3) % 5), 0)


def _matrices(tmp_path, chroms, samples=('S1', 'S2'), conditions=None):
    return [matrix_input(write_cooler(tmp_path / f'{s}.mcool', chroms, _counts), sample=s,
                         condition=(conditions or {}).get(s, 'Control'), chroms=list(chroms)) for s in samples]


def _similarity(tmp_path, matrices, **params):
    ctx = context(tmp_path, 'scc')
    out = operator_module('replicate_similarity').run(
        ctx, {'matrices': matrices}, defaults(shipped(), 'replicate_similarity', bin_size=100000, **params))
    return ctx, out, pd.read_csv(ctx.staging / 'result/replicate_similarity/similarity.tsv', sep='\t')


def _downstream(tmp_path, out, operator):
    ctx = context(tmp_path, operator)
    scc = StepInput('scc-x', 'scc_matrix', Path(out.files['scc']), None, out.facts['scc'])
    operator_module(operator).run(ctx, {'scc': [scc]}, defaults(shipped(), operator))
    return ctx


def test_scc_leaves_a_chromosome_shorter_than_the_window_out_and_says_so(tmp_path):
    """chrB has 20 bins and the window is 5 Mb = 50 bins: HiCRep's Pearson correlation on the last diagonals has no
    pair of points. The row says so; the genome-wide row is the computable chromosome's own value."""
    _, _, table = _similarity(tmp_path, _matrices(tmp_path, {'chrA': 80, 'chrB': 20}))
    short = table[table.chrom.eq('chrB')]
    assert short.scc.isna().all() and set(short.n) == {20} and set(short.min_n) == {51}
    assert short.not_evaluable.str.contains('51 bins needed').all() and short.not_evaluable.str.contains('20 given').all()
    whole = table[table.chrom.eq('ALL')]
    own = table[table.chrom.eq('chrA')].set_index(['sample_a', 'sample_b']).scc
    assert np.allclose(whole.set_index(['sample_a', 'sample_b']).scc, own)
    assert whole.left_out.str.contains('chrB').all() and set(whole.n) == {1}


def test_scc_with_every_chromosome_too_short_writes_the_table_and_the_checks_do_not_pass_it(tmp_path):
    """No chromosome is long enough: the genome-wide value is empty with its reason. The checks that read it neither
    stop nor call the replicates poolable on a value that was never computed."""
    conditions = {'S1': 'a', 'S2': 'a', 'S3': 'b', 'S4': 'b'}
    ctx, out, table = _similarity(tmp_path, _matrices(tmp_path, {'chrA': 20, 'chrB': 30}, tuple(conditions), conditions))
    whole = table[table.chrom.eq('ALL')]
    assert len(whole) == 16 and whole.scc.isna().all() and set(whole.n) == {0}
    assert whole.not_evaluable.str.contains('1 chromosomes needed').all()
    _downstream(tmp_path, out, 'similarity_groups')
    check = pd.read_csv(_downstream(tmp_path, out, 'replicate_merge_check').staging
                        / 'result/replicate_merge_check/merge_check.tsv', sep='\t')
    assert set(check.status) == {'not_evaluable'} and check.reason.str.contains('not computed').all()


def test_scc_of_single_sample_conditions_and_of_one_sample(tmp_path):
    """The pilot's shape (every condition one sample), and a single sample: the step runs, and the merge check reads
    what it can, not a crash."""
    ctx, out, table = _similarity(tmp_path, _matrices(
        tmp_path, {'chrA': 80}, ('S1', 'S2', 'S3'), {'S1': 'c1', 'S2': 'c2', 'S3': 'c3'}))
    assert table[table.chrom.eq('ALL')].scc.notna().all()
    check = pd.read_csv(_downstream(tmp_path, out, 'replicate_merge_check').staging
                        / 'result/replicate_merge_check/merge_check.tsv', sep='\t')
    assert set(check.loc[check.level.eq('condition'), 'status']) == {'single_sample'}
    one = tmp_path / 'one'
    one.mkdir()
    _, out, table = _similarity(one, _matrices(one, {'chrA': 80}, ('S1',)))
    assert len(table[table.chrom.eq('ALL')]) == 1
    _downstream(one, out, 'similarity_groups')


def test_scc_with_conditions_unannotated_runs_and_the_merge_check_says_no_labels(tmp_path):
    matrices = _matrices(tmp_path, {'chrA': 80}, ('S1', 'S2', 'S3'))
    for m in matrices:
        m.facts['condition_annotated'] = False
    _, out, table = _similarity(tmp_path, matrices)
    assert table[table.chrom.eq('ALL')].scc.notna().all()
    check = pd.read_csv(_downstream(tmp_path, out, 'replicate_merge_check').staging
                        / 'result/replicate_merge_check/merge_check.tsv', sep='\t')
    assert set(check.status) == {'not_evaluable'}


def test_similarity_groups_with_fewer_samples_than_clusters_says_so(tmp_path):
    """cluster_counts asks for 3 clusters of 2 samples: no clustering, one row per sample with the reason; the evidence
    and neighbour tables are written as usual."""
    _, out, _ = _similarity(tmp_path, _matrices(tmp_path, {'chrA': 80}))
    scc = StepInput('scc-x', 'scc_matrix', Path(out.files['scc']), None, out.facts['scc'])
    ctx = context(tmp_path, 'groups')
    operator_module('similarity_groups').run(ctx, {'scc': [scc]}, defaults(shipped(), 'similarity_groups', cluster_counts=[3]))
    clusters = pd.read_csv(ctx.staging / 'result/similarity_groups/clusters.tsv', sep='\t')
    assert set(clusters.status) == {'not_evaluable'} and clusters.cluster.isna().all()
    assert clusters.not_evaluable.str.contains('3 samples needed').all() and clusters.not_evaluable.str.contains('2 given').all()
    assert (ctx.staging / 'result/similarity_groups/neighbors.tsv').is_file()


def test_dihmm_names_the_chromosomes_it_did_not_call_and_why():
    op = operator_module('dihmm_domains')
    track = pd.concat([pd.DataFrame({'chrom': 'chrShort', 'start': [0, 10], 'end': [10, 20], 'di': [1., -1.]}),
                       pd.DataFrame({'chrom': 'chrFlat', 'start': [0, 10, 20, 30], 'end': [10, 20, 30, 40], 'di': [0.] * 4}),
                       pd.DataFrame({'chrom': 'chrNone', 'start': [0, 10, 20], 'end': [10, 20, 30], 'di': [np.nan] * 3})])
    not_called = {}
    domains, _ = op.call_track(track, 10, {'n_states': 3, 'min_run_bins': 2, 'min_run_posterior': .99,
                                          'terminal_run_bins': 3}, not_called)
    assert domains.empty and set(not_called) == {'chrShort', 'chrFlat', 'chrNone'}
    assert '3 bins needed for a 3-state fit, 2 given' in not_called['chrShort']


def test_trans_hmm_with_fewer_bins_than_states_is_a_limit_of_the_data_not_a_crash():
    op = operator_module('trans_gaussian_hmm')
    with pytest.raises(Exception) as limit:
        op.fit_models(np.random.default_rng(0).normal(size=(3, 4)), [3],
                      dict(n_states=5, seeds=[0], covariance_type='diag', n_iter=5, tol=1e-2, sweep=False, sweep_states=[]))
    assert getattr(limit.value, 'data_unavailable', False) and '5 bins needed for a 5-state HMM, 3 given' in str(limit.value)


def test_a_sweep_state_count_above_the_bins_is_left_out_and_does_not_take_the_requested_fit_down(monkeypatch):
    """Integration of the k sweep (lane B) and the min-n rule (lane H): the requested count is the result, a sweep count that has
    more states than bins is an optional extra and is left out; run() names it in stats.sweep_state_counts_left_out."""
    import sys
    from types import SimpleNamespace

    class HMM:
        def __init__(self, **kwargs):
            self.monitor_ = SimpleNamespace(history=[-1, -1], tol=.01, iter=2, n_iter=10)

        def fit(self, observations, lengths):
            return self

        def score(self, observations, lengths):
            return -1.

        def predict(self, observations, lengths):
            return np.zeros(len(observations), dtype=int)

    monkeypatch.setitem(sys.modules, 'hmmlearn.hmm', SimpleNamespace(GaussianHMM=HMM))
    op = operator_module('trans_gaussian_hmm')
    observations = np.random.default_rng(0).normal(size=(4, 3))
    params = dict(n_states=3, seeds=[0], covariance_type='diag', n_iter=5, tol=1e-2, sweep=['enabled'], sweep_states=list(range(2, 15)))
    _, fits = op.fit_models(observations, [4], params)
    assert sorted(fits['k']) == [2, 3, 4] and fits.loc[fits['selected'], 'k'].tolist() == [3]
    with pytest.raises(Exception) as limit:           # the requested count above the bins is still the limit
        op.fit_models(observations, [4], {**params, 'n_states': 5})
    assert getattr(limit.value, 'data_unavailable', False) and '5 bins needed for a 5-state HMM, 4 given' in str(limit.value)


def test_a_correlation_of_too_few_objects_or_bins_is_a_row_without_a_value():
    row = operator_module('feature_association').one_row(np.array([1., 2.]), np.array([2., 1.]), None, None, 0, 0, 'both')
    assert row['n'] == 2 and np.isnan(row['spearman']) and 'too few objects (2)' in row['not_evaluable']
    assert np.isnan(operator_module('association_null')._rho(np.array([1., 2.]), np.array([2., 1.])))
    assert np.isnan(operator_module('compartment_transition_tracks').sdc(np.ones((6, 6)), np.array([2]), 3)).all()


def test_a_class_with_no_object_is_a_row_with_the_reason():
    row = operator_module('_class_comparison').compare(np.array([]), np.array([1., 2.]))
    assert row['n_a'] == 0 and row['n_b'] == 2 and np.isnan(row['p']) and row['not_evaluable']


def test_a_distance_range_with_fewer_than_three_bins_has_no_slope_and_says_how_many(tmp_path):
    path = write_cooler(tmp_path / 'short.cool', {'chrA': 320}, lambda i, j, bins: 1_000_000 / (j - i).clip(min=1),
                        resolution=10_000, internal=False)
    lib = shipped()
    decay = lib.operators['contact_decay'].run(
        context(tmp_path, 'decay'), {'matrix': [matrix_input(path, resolution=10_000, internal=False)]},
        defaults(lib, 'contact_decay', slope_ranges=[[1_000_000, 1_050_000]]))
    slopes = pd.read_parquet(decay.files['slopes'])
    ranged = slopes[slopes.kind.eq('range')]
    assert len(ranged) and ranged.slope.isna().all() and (ranged.n_points < 3).all()


@pytest.mark.skipif(not os.environ.get('HICAGENT_DESEQ2_SIF') or not Path('/usr/bin/apptainer').exists(),
                    reason='needs the registered DESeq2 image (HICAGENT_DESEQ2_SIF) and apptainer')
def test_deseq2_without_a_replicate_writes_the_gene_table_with_empty_estimates(tmp_path):
    import json
    (tmp_path / 'counts.tsv').write_text('gene\ts1\ts2\nG1\t10\t20\nG2\t5\t6\n')
    (tmp_path / 'sheet.tsv').write_text('sample\tcondition\ns1\tA\ns2\tB\n')
    (tmp_path / 'loci.tsv').write_text('chrom\tstart\tend\tgene_id\tstrand\nchr1\t1\t10\tG1\t+\nchr1\t20\t30\tG2\t-\n')
    job = {'params': {'reference_condition': 'A', 'block_column': None, 'gene_id_column': 'gene', 'non_integer_counts': 'round'},
           'inputs': {'samples': [{'path': str(tmp_path / 'sheet.tsv'),
                                   'facts': {'count_matrix': {'path': str(tmp_path / 'counts.tsv')}, 'condition': 'B'}}],
                      'annotation': [{'path': str(tmp_path / 'loci.tsv'), 'facts': {'assembly': 'x'}}]},
           'output_dir': str(tmp_path / 'out'), 'result': str(tmp_path / 'result.json')}
    (tmp_path / 'out').mkdir()
    (tmp_path / 'job.json').write_text(json.dumps(job))
    script = shipped().root / 'operators/count_matrix_deseq2.R'
    done = subprocess.run(['apptainer', 'exec', '--bind', str(tmp_path), '--bind', str(script.parent),
                           os.environ['HICAGENT_DESEQ2_SIF'], 'Rscript', str(script), str(tmp_path / 'job.json')],
                          capture_output=True, text=True)
    assert done.returncode == 0, done.stderr[-400:]
    stats = json.loads((tmp_path / 'result.json').read_text())['stats']
    assert (stats['n_samples'], stats['min_n']) == (2, 3) and '3 samples needed' in stats['not_evaluable']
    genes = pd.read_csv(tmp_path / 'out/result/expression_deseq2/genes.tsv', sep='\t')
    assert len(genes) == 2 and genes.log2FoldChange.isna().all() and genes.padj.isna().all()


# --------------------------------------------------------------------------------------------- the library-wide check
# What each operator that declares `min_n` is exercised by below its minimum: a test in this file, or an existing one.
CASES = {
    'replicate_similarity': 'test_scc_leaves_a_chromosome_shorter_than_the_window_out_and_says_so',
    'replicate_merge_check': 'test_scc_with_every_chromosome_too_short_writes_the_table_and_the_checks_do_not_pass_it',
    'similarity_groups': 'test_similarity_groups_with_fewer_samples_than_clusters_says_so',
    'count_matrix_deseq2': 'test_deseq2_without_a_replicate_writes_the_gene_table_with_empty_estimates',
    'tadcompare_boundaries': 'tests/core/library/test_chrom_guard.py::test_a_one_bin_contig_is_left_out_with_a_line_and_the_other_contigs_are_kept',
    'tadcompare_pairs': 'tests/core/library/test_chrom_guard.py::test_a_one_bin_contig_is_left_out_with_a_line_and_the_other_contigs_are_kept',
    'dihmm_domains': 'test_dihmm_names_the_chromosomes_it_did_not_call_and_why',
    'trans_gaussian_hmm': 'test_trans_hmm_with_fewer_bins_than_states_is_a_limit_of_the_data_not_a_crash',
    'association_null': 'test_a_correlation_of_too_few_objects_or_bins_is_a_row_without_a_value',
    'feature_association': 'test_a_correlation_of_too_few_objects_or_bins_is_a_row_without_a_value',
    'feature_recovery': 'tests/core/library/test_feature_recovery.py::test_too_few_features_say_so_and_a_wrong_condition_is_refused',
    'compartment_transition_tracks': 'test_a_correlation_of_too_few_objects_or_bins_is_a_row_without_a_value',
    'class_comparison': 'test_a_class_with_no_object_is_a_row_with_the_reason',
    'boundary_class_transition': 'tests/core/library/test_boundary_class_transition.py::'
                                 'test_a_class_with_no_boundary_gives_empty_chances_and_the_class_filter_limits_the_rows',
    'contact_decay': 'test_a_distance_range_with_fewer_than_three_bins_has_no_slope_and_says_how_many',
    'library_batch_check': 'tests/core/library/test_library_composition.py::'
                           'test_library_groups_are_flagged_only_when_a_condition_is_split_across_them_and_a_difference_inside_the_counting_noise_is_no_group',
    'rebalance_matrix': 'assets/sets/core/tests/test_pooled_reference_chroms.py::'
                        'test_a_listed_chromosome_with_every_bin_filtered_is_left_out_with_a_note_and_the_others_are_balanced',
    'decay_derivative_peak': 'tests/core/library/test_derivative_peak_reliability.py::'
                             'test_a_curve_with_too_few_points_for_a_peak_writes_the_min_n_columns_and_the_reason_in_words',
    'loop_size_from_decay': 'tests/core/library/test_derivative_peak_reliability.py::'
                            'test_a_curve_with_too_few_points_for_a_peak_writes_the_min_n_columns_and_the_reason_in_words',
    'compartment_call': 'tests/core/library/test_orientation_agreement.py::'
                        'test_a_region_too_short_for_an_eigenvector_is_a_row_with_the_minimum_and_the_reason',
    'eigenvector_gc_correlation': 'tests/core/library/test_orientation_agreement.py::'
                                  'test_the_eigenvector_correlation_of_a_region_with_too_few_bins_says_so',
    'chromosome_pair_blocks': 'tests/core/library/test_chromosome_pair_blocks.py::'
                              'test_too_few_chromosomes_or_a_pair_with_no_oe_is_a_row_with_the_reason_and_no_block',
    'insulation_differential': 'tests/core/library/test_insulation_differential.py::'
                              'test_fewer_than_two_replicates_is_a_row_with_the_minimum_and_no_positions',
    'class_profile': 'tests/core/library/test_class_profile.py::test_a_class_with_no_object_is_a_pair_row_without_a_value_and_names_nothing',
    'compartment_compare': 'tests/core/library/test_compartment.py::'
                           'test_a_sample_whose_e1_is_withheld_loses_only_its_own_pairs_and_the_other_pairs_are_compared',
}
# Operators that call a function needing a minimum n and are not members of this lane's change, with the reason.
NOT_MEMBERS = {
    'compartment_external_track': 'lab-set operator on a supplied PC1: a region with fewer than two bins holding both values has rho None '
                                  '(eigs_cis._spearman), recorded in the track facts and judged `unchecked` ("E1 correlation is undefined") '
                                  'by the pc1_orientation check; it writes no value of its own and skips nothing',
    'measure_summary': 'its tests carry n and the flag n_too_small_for_test / not_evaluable on the summary row (card task owns the file)',
}
KNOWN = re.compile(r'^(pearsonr|spearmanr|kendalltau|corrcoef|ttest_\w+|mannwhitneyu|wilcoxon|KMeans|\w*HMM|get_scc|linkage|polyfit)$')
KNOWN_R = re.compile(r'\b(DESeq|TADCompare)\(')


def _callers():
    """{core operator: sorted [(file, function)]} of the calls to a function that needs a minimum n, in the definitions
    the operator's code reaches (its implementation and the helper functions it imports: the closure the version hashes)."""
    library, found = shipped(), {}
    core = {p.name for p in (library.root / 'operators').iterdir()}
    for name, op in library.operators.items():
        impl = op.spec['impl'].partition(':')[0]
        if impl not in core:
            continue
        reached = {}
        for file, unit, _ in closure_set(library.root / 'operators').operator(impl, op.spec.get('sources') or []).parts:
            reached.setdefault(file, set()).add(unit)
        for file, units in reached.items():
            path = library.root / 'operators' / file
            if path.suffix == '.R' and KNOWN_R.search(path.read_text()):
                found.setdefault(name, set()).add((file, 'DESeq'))
            elif path.suffix == '.py':
                for top in ast.parse(path.read_text()).body:
                    if getattr(top, 'name', '<module>') not in units:
                        continue
                    for node in ast.walk(top):
                        if isinstance(node, ast.Call):
                            f = node.func
                            called = f.attr if isinstance(f, ast.Attribute) else f.id if isinstance(f, ast.Name) else ''
                            if KNOWN.match(called):
                                found.setdefault(name, set()).add((file, called))
    return {name: sorted(calls) for name, calls in found.items()}


def test_an_operator_that_calls_a_function_with_a_minimum_n_declares_min_n():
    library = shipped()
    missing = {n: c for n, c in _callers().items()
               if not library.operators[n].spec.get('min_n') and n not in NOT_MEMBERS}
    assert not missing, ('declare `min_n: {unit: minimum}` in the operator YAML (docs/guides/assets/operators.md, '
                         f'"Fewer than the operator needs"), make it write a row below it, and add a case: {missing}')


def test_every_declared_min_n_has_a_below_minimum_case_that_exists():
    library = shipped()
    declared = {n for n, op in library.operators.items() if op.spec.get('min_n')}
    core_declared = {n for n in declared if (library.root / 'operators' / library.operators[n].spec['impl'].partition(':')[0]).is_file()}
    assert core_declared <= set(CASES), f'no below-minimum case for {sorted(core_declared - set(CASES))}'
    assert set(CASES) <= declared, f'a case for an operator that declares no min_n: {sorted(set(CASES) - declared)}'
    for operator, case in CASES.items():
        file, _, name = case.rpartition('::')
        text = (Path(__file__).parents[3] / file).read_text() if file else Path(__file__).read_text()
        assert re.search(rf'^def {name}\(', text, re.M), f'{operator}: no test {case}'
    for operator in declared:
        for unit, n in library.operators[operator].spec['min_n'].items():
            assert unit.isidentifier() and (isinstance(n, str) or n >= 1)
