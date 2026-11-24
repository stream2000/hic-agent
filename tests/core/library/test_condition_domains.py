"""Per-condition domains (condition_boundaries; domains_from each_condition) and loop domains (loop_domains, the Rao
2014/2017 corner rule). Synthetic maps and tables only."""
import numpy as np
import pandas as pd

from hicagent.schema import StepInput
from tests.helpers.library import code_files, context, defaults, matrix_input, operator_module, shipped, write_cooler

RES, N = 10000, 120
EDGES = {'A': [30, 60, 90], 'B': [40, 80]}     # block edges (bins) of each condition's map


def blocks(edges):
    def counts(i, j, bins):
        d = np.abs(j - i)
        same = np.searchsorted(edges, i, side='right') == np.searchsorted(edges, j, side='right')
        # a little fixed unevenness, so the insulation minimum at an edge is one bin, not a plateau of two
        uneven = 1 + 0.1 * np.sin(i * 12.9898 + j * 78.233)
        return np.where(d <= 30, 1000.0 / (d + 1) * np.where(same, 4.0, 1.0) * uneven, 0.0)
    return counts


def maps(tmp_path):
    out = []
    for condition, samples in (('A', ['A1', 'A2']), ('B', ['B1'])):
        for sample in samples:
            path = write_cooler(tmp_path / f'{sample}.mcool', {'chrT': N}, blocks(EDGES[condition]), resolution=RES)
            out.append(matrix_input(path, sample=sample, condition=condition, resolution=RES, chroms=[['chrT', N * RES]]))
    return out


def near(starts, edges, tolerance=1):
    """Every edge has a boundary within tolerance bins and every boundary is within tolerance bins of an edge."""
    bins = np.asarray(starts) // RES
    return (all(np.abs(bins - e).min() <= tolerance for e in edges)
            and all(np.abs(np.asarray(edges) - b).min() <= tolerance for b in bins))


def test_each_condition_gets_the_boundaries_of_its_own_pooled_map_and_a_sample_reads_its_condition(tmp_path):
    lib = shipped()
    matrices = maps(tmp_path)
    ctx = context(tmp_path, 'calls')
    out = lib.operators['condition_boundaries'].run(ctx, {'matrices': matrices, 'pooled': []}, defaults(
        lib, 'condition_boundaries', windows=[50000, 30000], threshold=0.8, reference_condition='A'))
    # a fixed cutoff: the block edges are strong (above 1.1); the shallow minima inside A's blocks (below 0.6) are not
    # what this test is about
    table = pd.read_parquet(out.files['boundaries'])
    assert set(zip(table.condition, table.window_bp)) == {(c, w) for c in 'AB' for w in (30000, 50000)}
    for condition, edges in EDGES.items():
        assert near(table.loc[table.condition.eq(condition) & table.window_bp.eq(50000), 'start'], edges), condition
    # B is measured on B's domains (between its adjacent boundaries), not on the control's
    mod = operator_module('_condition_rows')
    boundaries = StepInput('b', 'boundary_set', out.files['boundaries'], None, out.facts['boundaries'])
    own = mod.own_rows(context(tmp_path, 'own'), {'matrix': [matrices[2]], 'domains': [boundaries]}, {'window': 50000})
    rows = pd.read_parquet(own['domains'][0].path)
    assert near(rows.start, EDGES['B']) and 'condition' not in rows
    # a set that is not per condition is read as it is
    plain = StepInput('p', 'boundary_set', out.files['boundaries'], None, {})
    assert mod.own_rows(ctx, {'matrix': [matrices[2]], 'domains': [plain]}, {'window': 50000})['domains'] == [plain]


def test_the_pooled_track_retains_its_reference_for_boundary_support(tmp_path):
    lib = shipped()
    matrix = maps(tmp_path)[2]
    track = lib.operators['insulation'].run(context(tmp_path, 'track'), {'matrix': [matrix]}, defaults(
        lib, 'insulation', window=[50000]))
    track_facts = dict(track.facts['track'], reference=matrix.facts['reference'], sample=matrix.facts['sample'],
                       condition=matrix.facts['condition'])
    caller = lib.operators['condition_boundaries']
    read_facts = caller.spec.get('reads_facts', {}).get('pooled_track', [])
    pooled_track = StepInput('track', 'insulation_track', track.files['track'], None,
                             {k: track_facts[k] for k in read_facts})
    references = {'synth1': {'chromsizes_lengths': {'chrT': N * RES}}}
    out = caller.run(context(tmp_path, 'calls', references=references), {
        'matrices': [matrix], 'pooled': [matrix], 'pooled_track': [pooled_track],
    }, defaults(lib, 'condition_boundaries', windows=[50000], threshold=0.8, support_fraction=0.66))
    boundaries = pd.read_parquet(out.files['boundaries'])
    assert near(boundaries.start, EDGES['B'])
    assert boundaries.evaluable.all()


def test_loop_domains_follow_the_corner_rule_of_rao(tmp_path):
    lib = shipped()
    ctx = context(tmp_path, 'ld')
    domains = pd.DataFrame({'chrom': ['chr1', 'chr1', 'chr1'], 'start': [100_000, 1_000_000, 3_000_000],
                            'end': [400_000, 1_100_000, 4_000_000]})
    # the tolerance is min(50 kb, 0.2 x length): 50 kb for the 300 kb and 1 Mb domains, 20 kb for the 100 kb one
    loops = pd.DataFrame({'chrom1': '1', 'start1': [140_000, 160_000, 1_015_000, 1_025_000, 3_000_000],
                          'end1': [150_000, 170_000, 1_020_000, 1_030_000, 3_010_000], 'chrom2': '1',
                          'start2': [390_000, 390_000, 1_090_000, 1_090_000, 3_500_000],
                          'end2': [400_000, 400_000, 1_095_000, 1_095_000, 3_510_000]})
    dpath, lpath = tmp_path / 'domains.parquet', tmp_path / 'loops.parquet'
    domains.to_parquet(dpath)
    loops.to_parquet(lpath)
    op = lib.operators['loop_domains']
    assert op.spec['combine_checks'] == ['reference_consistent']
    out = op.run(ctx, {
        'domains': [StepInput('d', 'tad_set', dpath, None, {'binning': {'bin_size': 25_000}})],
        'loops': [StepInput('l', 'loop_set', lpath, None, {'binning': {'bin_size': 10_000}})]},
        defaults(lib, 'loop_domains'))
    settings = out.stats['settings']
    assert settings == {'domain_bin_size_bp': 25_000, 'loop_bin_size_bp': 10_000}
    from hicagent.library.load import module_at
    cards = module_at(lib.root / 'tools' / 'cards.py')
    receipt = {'steps': [{'operator': 'loop_domains', 'status': 'completed', 'settings': settings}]}
    assert any('domains at 25,000 bp and loops at 10,000 bp' in line for line in cards._source_lines(receipt))
    kept = pd.read_parquet(out.files['loops'])
    # 140 kb is 40 kb from the corner (in), 160 kb 60 kb (out); 1,015 kb is 15 kb (in), 1,025 kb 25 kb (out);
    # the last loop's second anchor is 490 kb from the 4 Mb domain end
    assert kept.start1.tolist() == [140_000, 1_015_000] and kept.chrom1.tolist() == ['1', '1']
    assert pd.read_parquet(out.files['domains']).start.tolist() == [100_000, 1_000_000]
    wider = lib.operators['loop_domains'].run(context(tmp_path, 'ld2'), {
        'domains': [StepInput('d', 'tad_set', dpath, None, {})], 'loops': [StepInput('l', 'loop_set', lpath, None, {})]},
        defaults(lib, 'loop_domains', max_offset_bp=100_000, length_fraction=0.5))
    assert pd.read_parquet(wider.files['loops']).start1.tolist() == [140_000, 160_000, 1_015_000, 1_025_000]


def test_the_operators_that_read_a_per_condition_set_are_given_the_facts_they_filter_on():
    # the executor hands an operator only the facts its reads_facts names; without per_condition and condition the
    # per-condition set would be read whole, every condition's domains for every sample
    lib = shipped()
    readers = [name for name, op in lib.operators.items()
               if '_condition_rows.py' in code_files(lib, op.spec) and 'domains' in op.spec['inputs']]
    assert {'measure_domains', 'domain_pileup'} <= set(readers)
    for name in readers:
        reads = lib.operators[name].spec['reads_facts']
        assert 'per_condition' in reads['domains'] and 'condition' in reads['matrix'], name
