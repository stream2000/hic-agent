"""C-LIB-2 boundary family, classes and enrichment (boundary-multifactor-enrichment): geometry and denominators of
boundary matching, multifactor classes against the authors' rule, enrichment against hand counts, peak sets that
declare no sample condition."""
import dataclasses
from pathlib import Path
from types import SimpleNamespace as NS

import numpy as np
import pandas as pd
import pytest

from assets.operators import call_domains, feature_summary, interval_relations
from assets.operators._common import read_table, write_table
from hicagent.schema import StepContext, StepInput
from tests.helpers.library import defaults, operator_module, shipped


# ---- matching geometry and denominators ----------------------------------------------------------------------

def match_context(tmp_path, name):
    sizes = tmp_path / 'chromsizes.tsv'
    sizes.write_text('chrA\t1000\nchrB\t1000\n')
    return StepContext(tmp_path / name, tmp_path / 'tmp', 1, {'test': {'chromsizes': str(sizes)}})


def intervals(tmp_path, name, rows, kind='boundary_set', facts=None):
    path = tmp_path / (name + '.parquet')
    pd.DataFrame(rows, columns=['chrom', 'start', 'end']).to_parquet(path)
    return StepInput(name, kind, path, None, {'sample': name, 'condition': 'group', 'reference': {'assembly': 'test'}, **(facts or {})})


def test_boundary_matching_keeps_every_pair_counts_a_distinct_denominator_and_never_joins_across_arms(tmp_path):
    left = intervals(tmp_path, 'reference', [('chrA', 100, 120), ('chrA', 200, 220), ('chrB', 100, 120)])
    right = intervals(tmp_path, 'query', [('chrA', 80, 100), ('chrA', 120, 140), ('chrA', 221, 241)])
    result = interval_relations.run(match_context(tmp_path, 'pairs'), {'left': [left], 'right': [right]},
                                    {'operation': 'match', 'tolerance_bp': 20, 'min_overlap_bp': 1, 'flank_bp': 0})
    pairs = read_table(result.files['relations'])[0]
    assert pairs.right_id.tolist() == ['0', '1', None, None, '2'] and pairs.distance_bp.dropna().tolist() == [20, 20]
    slots = {key: [] for key in ['matrices', 'boundaries', 'loops', 'domains', 'tads', 'peaks', 'relations', 'metrics', 'measurements']}
    relation = StepInput('pairs', 'interval_relation_table', result.files['relations'], None, {})
    summary = feature_summary.run(match_context(tmp_path, 'summary'), {**slots, 'relations': [relation]},
                                  {'feature_kinds': [], 'chroms': [], 'group_by': [], 'bins_per_decade': 10, 'label': 'test'})
    values = read_table(summary.files['summary'])[0].set_index('metric').value
    assert values.n_reference == 3 and values.n_retained_any == 1 and values.frac_retained_any == 1 / 3     # two reference boundaries pair; one is the denominator
    assert values.n_lost == 2 and values.n_new == 1
    # half-open geometry; a chromosome absent from the other side has no partner
    a = pd.DataFrame([('chrA', 0, 20), ('chrA', 20, 40), ('chrB', 0, 20)], columns=['chrom', 'start', 'end'])
    b = pd.DataFrame([('chrA', 20, 21)], columns=['chrom', 'start', 'end'])
    assert interval_relations.relation_pairs(a, b, 'overlap') == [(1, 0, 1, 0), (0, None, None, None), (2, None, None, None)]
    assert interval_relations.relation_pairs(a, b, 'nearest')[-1] == (2, None, None, None)
    # domains between adjacent boundaries do not cross the view's arms
    boundaries = intervals(tmp_path, 'b', [('chrA', x, x + 20) for x in [100, 200, 400, 600, 800]], facts={'binning': {'bin_size': 20}})
    expected = StepInput('exp', 'expected_table', write_table(match_context(tmp_path, 'exp'), 'expected.parquet', pd.DataFrame(),
                                                              {'view_regions': [['chrA', 0, 500, 'left'], ['chrA', 500, 1000, 'right']]}), None, {})
    frame = read_table(call_domains.run(match_context(tmp_path, 'domains'), {'boundaries': [boundaries], 'expected': [expected]},
                                        {'method': 'adjacent_boundaries', 'chroms': [], 'min_length_bp': 0, 'max_length_bp': None}).files['domains'])[0]
    assert frame[['start', 'end']].values.tolist() == [[100, 200], [200, 400], [600, 800]]


# ---- multifactor classes -------------------------------------------------------------------------------------

def test_deltas_keep_missing_majorities_are_strict_and_every_rule_label_is_counted():
    d, m = operator_module('boundary_multifactor_delta'), operator_module('boundary_multifactor_classify')
    values = pd.DataFrame({'chrom': ['x'] * 3, 'start': [10] * 3, 'end': [20] * 3, 'sample': ['control_member', 'a', 'b'],
                           'condition': ['base', 'perturbed', 'perturbed'], 'value': [.5, .8, np.nan], 'evaluable': [True, True, False]})
    got = d.deltas(values, 'base')
    np.testing.assert_allclose(got.delta[:2], [0, .3])
    assert got.n_reference.tolist() == [1, 1, 1] and not got.evaluable.iloc[2]
    with pytest.raises(ValueError):
        d.deltas(pd.concat([values, values.iloc[:1]]), 'base')
    f = pd.DataFrame({'chrom': ['x'] * 5, 'start': [0] * 5, 'end': [10] * 5, 'sample': ['r', 'a', 'b', 'c', 'd'],
                      'condition': ['base', 'p1', 'p1', 'p1', 'p2'], 'value': [.5, .8, .8, .5, .5], 'evaluable': True})
    delta = d.deltas(f, 'base')
    params = defaults(shipped(), 'boundary_multifactor_classify', factor_groups={'a': ['p1', 'p2']}, class_rules=[{'label': 'loss', 'when': {'factor': 'a', 'op': 'gt'}}])
    got, evidence = m.classify(delta, params)
    assert got.classification.iloc[0] == 'unclassified'                  # exactly half is not a majority
    assert m.classify(delta, dict(params, majority_inclusive=True))[0].classification.iloc[0] == 'loss'
    renamed = delta.assign(sample=lambda x: 'renamed_' + x['sample'], condition=lambda x: x.condition.map({'base': 'oak', 'p1': 'cedar', 'p2': 'maple'}))
    pd.testing.assert_frame_equal(got, m.classify(renamed, dict(params, factor_groups={'a': ['cedar', 'maple']}))[0])
    assert evidence.n_passed.iloc[0] == 2 and evidence.n_votes.iloc[0] == 4
    assert m.classify(delta, dict(params, vote_unit='condition'))[1].n_votes.iloc[0] == 2
    unsupported = delta.copy()
    unsupported.loc[1, 'evaluable'] = False
    assert not m.classify(unsupported, params)[0].accepted.iloc[0]
    positions = pd.DataFrame({'classification': ['KA_only', 'unclassified', 'KA_only', 'filtered'], 'accepted': [True, True, True, False]})
    summary = m.summarize(positions, dict(class_rules=[{'label': 'KA_only'}, {'label': 'KB_only'}, {'label': 'KA_KB'}], nonboundary_label='non_boundary',
                                          unmatched_label='unclassified', filtered_label='filtered'))
    assert summary.classification.tolist() == ['KA_only', 'KB_only', 'KA_KB', 'non_boundary', 'unclassified', 'filtered']
    assert summary.n_boundaries.tolist() == [2, 0, 0, 0, 1, 1] and summary.fraction_all.sum() == 1


RES = 25000
ROLES = {'loader': ['NIPBLKD'], 'cohesin': ['Rad21KD'], 'architectural': ['CTCFKD']}


def authors_annotate(control, rad21, nipbl, ctcf, thre=0.13):
    """classify_boundaries.py annotate_boundary, branch by branch (Nakato 2023 authors' script, lines 48-71)."""
    low = -thre
    if nipbl > thre and ctcf > thre:
        return 'All-dependent'
    elif nipbl > thre or rad21 > thre:
        return 'Cohesin-dependent'
    elif ctcf > thre:
        return 'Cohesinsep-CTCFlost' if rad21 <= low and nipbl <= low else 'CTCF-dependent'
    elif ctcf <= low:
        return 'CTCF-separated'
    elif rad21 <= low or nipbl <= low:
        return 'Cohesin-separated'
    elif rad21 <= thre and nipbl <= thre and ctcf <= thre:
        return 'Robust'
    return 'Non-boundary' if control >= 0.8 else 'unknown'


def delta_frame(rng, n):
    grid = np.array([-0.3, -0.13, -0.12, 0.0, 0.12, 0.13, 0.14, 0.3])      # on and beside the thresholds
    planted = [(.3, .3, .3), (.3, -.3, 0.0), (-.3, -.3, .3), (-.13, 0.0, -.3), (-.3, 0.0, 0.0), (-.13, -.13, .14), (0.0, 0.0, 0.0)]  # one per class
    rows, truth = [], []
    for i in range(n):
        rad21, nipbl, ctcf = planted[i] if i < len(planted) else rng.choice(grid, 3)
        control = 0.5 + 0.2 * rng.random()
        truth.append(authors_annotate(control, rad21, nipbl, ctcf))
        for sample, delta in (('Control', 0.0), ('Rad21KD', rad21), ('NIPBLKD', nipbl), ('CTCFKD', ctcf), ('WAPLKD', 0.5)):
            rows.append(dict(chrom='chrT', start=i * RES, end=(i + 1) * RES, sample=sample, condition=sample, reference_value=control,
                             value=control + delta, delta=delta, evaluable=True, window_bp=500000))
    return pd.DataFrame(rows), truth


def test_paper_mode_gives_the_authors_class_of_every_boundary_and_refuses_what_is_not_one_map_per_factor():
    m = operator_module('boundary_multifactor_classify')
    frame, truth = delta_frame(np.random.default_rng(3), 48)
    base = defaults(shipped(), 'boundary_multifactor_classify', factor_groups=ROLES)
    params = m.effective(dict(base, mean_score_min=0.0), frame)
    positions, evidence = m.classify(frame, params)
    assert positions.classification.tolist() == truth                    # including the values that sit on the thresholds
    assert set(truth) >= {'All-dependent', 'Cohesin-dependent', 'CTCF-dependent', 'CTCF-separated', 'Cohesin-separated', 'Cohesinsep-CTCFlost', 'Robust'}
    assert set(evidence.n_votes) == {1} and not evidence.conditions.str.contains('WAPLKD').any()   # the bystander map takes no part
    assert int(m.summarize(positions, params).n_boundaries.sum()) == len(truth)
    # the mean over all maps at a boundary decides who is kept
    kept = m.classify(frame, m.effective(dict(base, mean_score_min=0.9), frame))[0]
    assert kept.accepted.tolist() == frame.groupby('start').value.mean().gt(0.9).to_numpy().tolist()
    assert kept.loc[~kept.accepted, 'classification'].eq('filtered').all()
    for bad in (dict(factor_groups={'loader': ['NIPBLKD', 'WAPLKD'], 'cohesin': ['Rad21KD'], 'architectural': ['CTCFKD']}), dict(factor_groups={'a': ['NIPBLKD']})):
        with pytest.raises(ValueError, match='exactly \\{loader, cohesin, architectural'):
            m.effective(dict(base, **bad), frame)
    two = pd.concat([frame, frame.loc[frame['sample'].eq('NIPBLKD')].assign(sample='NIPBLKD_2')])
    with pytest.raises(ValueError, match='one registered map per factor'):
        m.effective(base, two)


def test_the_boundary_class_sign_is_weakened_for_a_higher_score_and_an_unevaluable_position_leaves_every_pair(tmp_path):
    """Higher log2 insulation = weaker boundary; a position not evaluable in one sample leaves every pair (not filled
    with 0). Caught a NameError in the per-boundary change delivery."""
    run = operator_module('boundary_classes').run
    rng = np.random.default_rng(0)
    n = 50
    base = rng.normal(-0.6, 0.2, n)
    ok = np.ones(n, bool)
    hole = ok.copy()
    hole[0] = False

    def values(sample, condition, scores, evaluable):
        frame = pd.DataFrame({'sample': sample, 'condition': condition, 'replicate': 1, 'chrom': 'chr1', 'start': np.arange(n) * 10000,
                              'end': np.arange(n) * 10000 + 10000, 'is': scores, 'evaluable': evaluable})
        frame.to_parquet(tmp_path / f'{sample}.parquet')
        return NS(path=tmp_path / f'{sample}.parquet', facts={'positions': 'bnd-x'}, object_id=sample)
    inputs = [values('R1', 'C', base, ok), values('R2', 'C', base + rng.normal(0, 0.01, n), ok),
              values('T1', 'T', base + 0.5, hole), values('T2', 'T', base + 0.5 + rng.normal(0, 0.01, n), ok)]

    @dataclasses.dataclass
    class Ctx:
        staging: Path
        nproc: int = 1
    out = run(Ctx(tmp_path / 'staging'), {'values': inputs}, dict(reference_condition='C', noise_quantile=0.95, window=500000, depth_seed=0))
    across = pd.read_parquet(out.files['pairs']).query("pair == 'across'")
    assert (across.n_evaluable == n - 1).all() and (across.frac_weakened == 1).all()
    assert pd.read_parquet(out.files['reading']).reading.tolist() == ['weakened_beyond_replicates']
    positions = pd.read_parquet(out.files['positions'])
    assert set(positions.loc[positions.feature_id.eq('chr1:0-10000'), 'class']) == {'not_evaluable'}
    every = pd.read_parquet(out.files['consistent']).iloc[0]
    assert (every.condition, every.n_across_pairs, every.n_evaluable) == ('T', 4, n - 1)
    assert (every.n_weakened_every_pair, every.n_strengthened_every_pair, every.n_other) == (n - 1, 0, 0)


# ---- enrichment against hand counts --------------------------------------------------------------------------

def test_enrichment_p_values_come_from_the_random_draws_and_empty_sets_give_none():
    m = operator_module('boundary_multifactor_enrichment')
    observed = pd.DataFrame([dict(classification='class', feature_kind='loop', feature_set='loops', condition='any', flank_bp=0, n_features=2, fraction=1.,
                                  background_mode='boundary_subset')])
    random = pd.concat([observed.assign(draw=i, fraction=v) for i, v in enumerate([0, .5, .5, 1])], ignore_index=True)
    got = m.compare(observed, random, .0001).iloc[0]
    assert got.random_mean == pytest.approx(.5) and got.p_above_random == pytest.approx(2 / 5) and got.p_two_sided == pytest.approx(4 / 5)
    assert got.source_min_tail_p == pytest.approx(2 / 4) and got.source_log2_fold == pytest.approx(np.log2(2.0001))
    assert np.isnan(m.compare(observed.assign(n_features=0, fraction=np.nan), random.assign(fraction=np.nan), .0001).p_two_sided.iloc[0])


def test_annotation_counts_are_hand_counts_independent_of_random_settings_and_geometry_is_by_position():
    m = operator_module('boundary_multifactor_annotation')
    positions = pd.DataFrame({'chrom': ['x', 'x'], 'start': [10, 30], 'end': [20, 40], 'accepted': [True, True], 'classification': ['one', 'two']})
    peaks = pd.DataFrame({'chrom': ['x'], 'start': [10], 'end': [15]})
    features = [('peak', 'set', 'condition', m.feature_geometry(peaks, 'peak'), None)]
    params = defaults(shipped(), 'boundary_multifactor_annotation', gene_id_namespace='stable', class_labels=['one', 'absent'])
    observed = m.analyse(positions, features, None, params, 'observed')
    assert observed['summary'].n_with_overlap.tolist() == [1, 0] and observed['summary'].n_boundaries.tolist() == [1, 0]   # an empty class is a zero row
    assert observed['random'].empty and len(observed['annotations']) == 2
    randomized = m.analyse(positions, features, None, dict(params, random_seed=9, random_draws=6), 'random')
    assert len(randomized['random']) == 12 and randomized['annotations'].empty
    # a loop with two overlaps is one loop; distances are to the nearest feature
    boundaries = pd.DataFrame({'chrom': ['x', 'x'], 'start': [10, 30], 'end': [20, 40]})
    loops = pd.DataFrame({'chrom1': ['x', 'x'], 'start1': [10, 50], 'end1': [15, 55], 'chrom2': ['x', 'x'], 'start2': [30, 60], 'end2': [35, 65]})
    geometry = m.feature_geometry(loops, 'loop')
    matrix, _ = m.incidence(boundaries, geometry, 0)
    assert len(m.hit_ids(matrix, [0, 1])) == 1 and sorted(m.nearest_distances(boundaries, geometry).values()) == [0, 10]
    # a class subset of a two-chromosome universe keeps its labels: incidence reads positions, not labels
    universe = pd.DataFrame({'chrom': ['a', 'a', 'b', 'b'], 'start': [100, 500, 100, 500], 'end': [101, 501, 101, 501]})
    genes = pd.DataFrame({'chrom': ['b', 'a'], 'start': [90, 480], 'end': [110, 520], 'feature_id': ['g1', 'g2']}, index=[7, 9])
    mat, ids = m.incidence(universe.iloc[[1, 3]], genes, 0)
    assert ids == ['g1', 'g2'] and mat.toarray().tolist() == [[False, True], [False, False]]
    assert m.nearest_distances(universe.iloc[[1, 3]], genes) == {'g1': 390, 'g2': 0}


def gene_inputs(tmp_path, tested, de, name):
    (tmp_path / name).mkdir()
    positions = pd.DataFrame({'chrom': ['x'] * 3, 'start': [100, 500, 900], 'end': [110, 510, 910], 'accepted': [True] * 3, 'classification': ['weak', 'weak', 'other']})
    paths = {}
    for key, frame in (('positions', positions), ('tested', tested), ('de', de)):
        paths[key] = tmp_path / name / f'{key}.parquet'
        frame.to_parquet(paths[key])
    gene = dict(coordinate_system='BED0', gene_id_namespace='stable')
    return {'positions': [NS(path=paths['positions'], facts={})], 'tested': [NS(path=paths['tested'], facts=dict(gene, source='tested'))],
            'degs': [NS(path=paths['de'], facts=dict(gene, source='de', condition='T'))]}


def test_gene_loci_are_read_as_transcription_start_sites_by_strand_and_the_fixes_are_named(tmp_path):
    m, b = operator_module('boundary_multifactor_annotation'), operator_module('boundary_multifactor_background')
    # boundaries: weak [100,110) and [500,510), other [900,910); DE bodies g1 [100,400)+, g2 [505,700)-, g3 [880,920)-: TSSs 100, 699, 919
    tested = pd.DataFrame({'chrom': ['x'] * 5, 'start': [100, 505, 880, 600, 40], 'end': [400, 700, 920, 700, 95],
                           'strand': ['+', '-', '-', '+', '+'], 'gene_id': ['g1', 'g2', 'g3', 'g4', 'g5']})
    de = tested.iloc[[0, 1, 2]].reset_index(drop=True)
    params = dict(defaults(shipped(), 'boundary_multifactor_annotation', gene_id_namespace='stable', gene_flanks_bp=[0, 20]), random_draws=50, random_seed=3)
    got = m.run(NS(staging=tmp_path / 'tss_out'), gene_inputs(tmp_path, tested, de, 'tss'), dict(params, de_gene_geometry='tss'))
    rnd = b.run(NS(staging=tmp_path / 'tss_rnd'), gene_inputs(tmp_path, tested, de, 'tss_b'), dict(params, de_gene_geometry='tss'))
    by_hand = lambda f: f.assign(start=np.where(f.strand.eq('+'), f.start, f.end - 1), end=lambda x: x.start + 1)      # the same TSSs as one-base intervals
    hand = m.run(NS(staging=tmp_path / 'hand_out'), gene_inputs(tmp_path, by_hand(tested), by_hand(de), 'hand'), params)
    hand_rnd = b.run(NS(staging=tmp_path / 'hand_rnd'), gene_inputs(tmp_path, by_hand(tested), by_hand(de), 'hand_b'), params)
    for one, other in ((got, hand), (rnd, hand_rnd)):
        for key in one.files:
            pd.testing.assert_frame_equal(pd.read_parquet(one.files[key]), pd.read_parquet(other.files[key]))
    summary = pd.read_parquet(got.files['summary']).set_index(['classification', 'flank_bp'])
    assert summary.loc[('weak', 0), 'n_with_overlap'] == 1 and summary.loc[('weak', 20), 'n_with_overlap'] == 1
    assert summary.loc[('other', 0), 'n_with_overlap'] == 0 and summary.loc[('other', 20), 'n_with_overlap'] == 1   # 919 reaches [900,910) only with the 20 bp flank
    bodies = pd.read_parquet(m.run(NS(staging=tmp_path / 'int_out'), gene_inputs(tmp_path, tested, de, 'int'), params).files['summary']).set_index(['classification', 'flank_bp'])
    assert bodies.loc[('weak', 0), 'n_with_overlap'] == 2 and bodies.loc[('other', 0), 'n_with_overlap'] == 1
    two = tested.iloc[:2]
    with pytest.raises(ValueError, match='strand'):
        m.run(NS(staging=tmp_path / 'a'), gene_inputs(tmp_path, two.drop(columns='strand'), two.iloc[[0]].drop(columns='strand'), 'a'), dict(params, de_gene_geometry='tss'))
    with pytest.raises(ValueError, match='same gene annotation.*boundary_subset'):
        m.run(NS(staging=tmp_path / 'b'), gene_inputs(tmp_path, two, two.iloc[[0]].assign(start=95), 'b'), params)
    with pytest.raises(ValueError, match='1 of 1 DE gene IDs are not in the tested genes.*boundary_subset'):
        m.run(NS(staging=tmp_path / 'c'), gene_inputs(tmp_path, two, two.iloc[[0]].assign(gene_id='g9'), 'c'), params)


def test_a_processed_de_table_joins_genes_by_id_version_and_strand():
    adapter = operator_module('boundary_annotation_adapter')
    a = pd.DataFrame({'gene_id': ['ENSG1.4', 'ENSG2.1'], 'chrom': ['x', 'x'], 'start': [10, 50], 'end': [20, 60], 'strand': ['+', '-']})
    d = pd.DataFrame({'gene_id': ['ENSG1.3', 'ENSG2.1'], 'log2FoldChange': [2, -3], 'padj': [.001, .001]})
    params = defaults(shipped(), 'boundary_annotation_adapter', gene_id_namespace='ensembl', strip_id_version=True)
    got, unmatched = adapter.adapt(a, d, params)
    assert got.start.tolist() == [10, 50] and got.strand.tolist() == ['+', '-'] and not unmatched
    tss = operator_module('boundary_multifactor_annotation').tss_frame(got)
    assert tss.start.tolist() == [10, 59] and tss.end.tolist() == [11, 60]
    with pytest.raises(ValueError):
        adapter.adapt(a, d.assign(gene_id=['missing', 'ENSG2.1']), params)
    assert adapter.adapt(a, d, dict(params, direction='up'))[0].gene_id.tolist() == ['ENSG1']


def test_peak_sets_that_declare_no_sample_condition_are_annotations_not_missing_controls():
    rc = operator_module('right_choice')
    samples = ['untreated', 'treated_6hr']
    assert rc.as_annotation(['external annotation'], 'untreated', samples) and rc.as_annotation(['external annotation', 'super-enhancer'], 'untreated', samples)
    assert not rc.as_annotation(['untreated', 'treated_6hr'], 'untreated', samples)     # the control's own set is there
    assert not rc.as_annotation(['treated_6hr'], 'untreated', samples) and not rc.as_annotation([], 'untreated', samples)
    assert rc.read_conditions(['external annotation'], 'untreated', samples) == ['external annotation']
    assert rc.read_conditions(['treated_6hr'], 'untreated', samples) == ['untreated']
    flags = pd.DataFrame({'right_condition': ['external annotation'] * 2, 'x': [1, 2]})
    chosen, read, _ = rc.choose(flags, 'untreated', samples)
    assert len(chosen) == 2 and read == 'external annotation'
    with pytest.raises(ValueError, match='no peak set has condition'):
        rc.choose(flags.assign(right_condition='treated_6hr'), 'untreated', samples)
