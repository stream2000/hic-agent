"""C-LIB-5 loops measured on synthetic maps: strength over its local background (HiCCUPS donut as cooltools dots defines it, Juicer's
APA P2LL) beside the centre O/E, a condition merged, called and measured on its merged map at any number of cores, and requested
calls and draws reused without changing any reading (and recomputed when the caller or the draw differs)."""
from copy import deepcopy
from dataclasses import replace

import cooler
import cooltools
import numpy as np
import pandas as pd
import pytest
import yaml

from hicagent.library.load import module_at
from hicagent.result_rows import method_cards
from hicagent.schema import StepContext, StepInput
from tests.helpers.library import SET, defaults, operator_module, shipped

common = operator_module('_common')
BIN, N = 10000, 300
LOOPS = [(400000, 800000), (1200000, 1500000), (1800000, 2500000)]


def loop_map(tmp_path, name, loop_gain, around=1.0, scale=1e5):
    """A decaying map with a focal gain at each loop centre and `around` times the contacts in the +-5 bin square around each loop."""
    bins = pd.DataFrame({'chrom': 'chrA', 'start': np.arange(N) * BIN, 'end': (np.arange(N) + 1) * BIN})
    ii, jj = np.triu_indices(N)
    counts = scale / (1.0 + (jj - ii)) ** 1.1
    for a, b in LOOPS:
        i, j = a // BIN, b // BIN
        counts = np.where((abs(ii - i) <= 5) & (abs(jj - j) <= 5), counts * around, counts)
        counts = np.where((ii == i) & (jj == j), counts * loop_gain, counts)
    path = tmp_path / f'{name}.cool'
    cooler.create_cooler(str(path), bins, pd.DataFrame({'bin1_id': ii, 'bin2_id': jj, 'count': np.round(counts)}))
    clr = cooler.Cooler(str(path))
    with clr.open('r+') as h:
        h['bins'].create_dataset('weight', data=np.ones(N))
        h['bins/weight'].attrs['ignore_diags'] = 2
    return path, clr


def anchors():
    return pd.DataFrame({'chrom1': 'chrA', 'start1': [a for a, _ in LOOPS], 'end1': [a + BIN for a, _ in LOOPS],
                         'chrom2': 'chrA', 'start2': [b for _, b in LOOPS], 'end2': [b + BIN for _, b in LOOPS]})


def step(tmp_path, name, nproc=1):
    ctx = StepContext(tmp_path / name, tmp_path, nproc, {}, 'test')
    ctx.staging.mkdir(parents=True)
    return ctx


def strengths(tmp_path, gains, around):
    ctx = step(tmp_path, 'out')
    view = pd.DataFrame([['chrA', 0, N * BIN, 'chrA']], columns=['chrom', 'start', 'end', 'name'])
    matrices, expecteds = [], []
    for name, gain in gains.items():
        path, clr = loop_map(tmp_path, name, gain, around.get(name, 1.0))
        exp = cooltools.expected_cis(clr, view_df=view, smooth=False, ignore_diags=0, nproc=1)
        matrices.append(StepInput(name, 'matrix', path, None, {'sample': name, 'condition': name[0]}))
        expecteds.append(StepInput('e' + name, 'expected_table', common.write_table(ctx, f'e{name}.parquet', exp), None, {'source_matrix': name}))
    loops = StepInput('loops', 'loop_set', common.write_table(ctx, 'loops.parquet', anchors()), None, {})
    params = dict(feature_kind='loop', view='chrom', chroms=[], weight='weight', flank=100000, center_window=3, min_diag=2, min_distance=100000,
                  max_distance=2000000, batch_size=2, expected_value_col='balanced.avg', common_support='center', result_key='primary',
                  depth_seed=None, shift_controls=0, min_shift=100000, max_shift=1000000, shift_seed=0, backgrounds=['donut', 'p2ll'])
    result = operator_module('measure_features').run(ctx, {'matrices': matrices, 'expecteds': expecteds, 'reference_set': [loops]}, params)
    return common.read_table(result.files['summary'])[0].set_index(['sample', 'metric']).value


def test_loop_strength_over_its_background_follows_the_loop_not_its_surroundings(tmp_path):
    # C: loops 4x; T: loops 4x and their +-5 bin surroundings 2x as well. The centre O/E doubles; over the donut and P2LL the loop is as strong as before
    out = strengths(tmp_path / 'a', {'C1': 4.0, 'T1': 4.0}, {'T1': 2.0})
    assert out[('T1', 'center_oe')] / out[('C1', 'center_oe')] > 1.5
    assert out[('T1', 'center_over_donut')] == pytest.approx(out[('C1', 'center_over_donut')], rel=0.15)
    assert out[('C1', 'center_over_donut')] > 1.0 and out[('C1', 'apa_p2ll')] > 1.0
    # a weaker loop is weaker in every reading
    weaker = strengths(tmp_path / 'b', {'C1': 4.0, 'T1': 1.5}, {})
    for metric in ('center_oe', 'center_over_donut', 'apa_p2ll'):
        assert weaker[('T1', metric)] < weaker[('C1', metric)], metric


def cool_input(tmp_path, name, gain, scale, **facts):
    path, clr = loop_map(tmp_path, name, gain, scale=scale)
    with clr.open('r+') as h:          # balanced values of the size a balanced map has (dots reads them so)
        h['bins/weight'][:] = 1e-3
    return StepInput(name, 'matrix', path, None, {'sample': name, 'condition': name[0], 'reference': {'assembly': 'toy'}, **facts})


def test_loop_strength_identifies_nonconverged_recomputed_weights(tmp_path):
    lib = shipped()
    sample = cool_input(tmp_path, 'recomputed', 4.0, 2000)
    balance = lib.operators['rebalance_matrix'].run(
        step(tmp_path, 'balance'), {'matrix': [sample]}, defaults(lib, 'rebalance_matrix', max_iters=1))
    matrix = replace(sample, path=balance.files['matrix'], facts={
        'sample': 'recomputed', 'condition': 'Control', **balance.facts['matrix']})
    clr = cooler.Cooler(matrix.uri)
    with clr.open('r') as handle:
        assert not handle['bins/weight'].attrs['converged']
    status = pd.read_parquet(tmp_path / 'balance/result/rebalance_matrix/recomputed/balance_status.parquet')
    assert status.loc[0, 'n_iterations'] == 1

    ctx = step(tmp_path, 'strength')
    view = pd.DataFrame([['chrA', 0, N * BIN, 'chrA']], columns=['chrom', 'start', 'end', 'name'])
    exp = cooltools.expected_cis(clr, view_df=view, smooth=False, ignore_diags=0, nproc=1)
    expected = StepInput('e', 'expected_table', common.write_table(ctx, 'expected.parquet', exp), None,
                         {'source_matrix': matrix.object_id})
    loops = StepInput('loops', 'loop_set', common.write_table(ctx, 'loops.parquet', anchors()), None, {})
    operator = lib.operators['loop_pileup']
    result = operator.run(ctx, {'matrices': [matrix], 'expecteds': [expected], 'loops': [loops]},
                          defaults(lib, 'loop_pileup', shift_controls=0, center_window=3))
    jobs = [{'id': 'strength', 'status': 'completed', 'settings': result.stats['settings'], 'params': {}}]
    methods = method_cards([{'id': 'strength', 'operator': 'loop_pileup', 'spec': operator.spec}], jobs)
    cards = module_at(SET / 'tools/cards.py')._balance_lines({'steps': jobs})
    for lines in (methods, cards):
        assert any('recomputed weight: recomputed, not converged' in line and '1 iteration' in line for line in lines)


MERGED = dict(view='chrom', chroms=[], lambda_bin_fdr=0.1, flank=100000, center_window=3, min_distance=100000, max_distance=2000000)


def test_each_condition_is_merged_then_called_and_measured_on_its_merged_map_identically_at_any_core_count(tmp_path):
    op = operator_module('condition_merged_loops')
    ctx = step(tmp_path, 'out')
    matrices = [cool_input(tmp_path, name, gain, 2000) for name, gain in (('C1', 4.0), ('C2', 4.0), ('T1', 1.5))]
    loops = StepInput('loops', 'loop_set', common.write_table(ctx, 'loops.parquet', anchors()), None, {})
    result = op.run(ctx, {'matrices': matrices, 'positions': [loops]}, MERGED)
    summary = common.read_table(result.files['summary'])[0]
    parallel = op.run(step(tmp_path, 'parallel', nproc=4), {'matrices': matrices, 'positions': [loops]}, MERGED)
    for field in ('summary', 'loops'):          # scheduling conditions concurrently keeps every count, strength, eligibility and branch identical
        pd.testing.assert_frame_equal(common.read_table(result.files[field])[0], common.read_table(parallel.files[field])[0], check_exact=True)
    rows = summary.loc[summary.branch.eq('main')].set_index(['condition', 'metric'])
    assert rows.loc[('C', 'center_oe'), 'n_replicates'] == 2 and rows.loc[('T', 'center_oe'), 'n_replicates'] == 1
    assert rows.loc[('C', 'center_oe'), 'value'] > rows.loc[('T', 'center_oe'), 'value']         # strong in C, weak in T, on the merged maps
    assert {'loop_count', 'loop_length_median_bp', 'center_over_donut', 'apa_p2ll'} <= set(summary.metric)
    assert not list((tmp_path / 'out').rglob('merged.cool'))                                      # the merged map is not kept
    # the control map the fixed positions were called on is read as it is (not merged again): given a pooled map whose loops are weak, C's strength is read off it
    pooled = cool_input(tmp_path, 'pooledC', 1.0, 4000, sample='pooled_reference', condition='C', members=['C2', 'C1'])
    reused = common.read_table(op.run(step(tmp_path, 'again'), {'matrices': matrices, 'positions': [loops], 'pooled': [pooled]}, MERGED).files['summary'])[0]
    reused = reused.loc[reused.branch.eq('main')].set_index(['condition', 'metric'])
    assert reused.loc[('C', 'center_oe'), 'value'] < rows.loc[('C', 'center_oe'), 'value']
    assert reused.loc[('T', 'center_oe'), 'value'] == rows.loc[('T', 'center_oe'), 'value']
    # the pooled slot declares the facts a merged map carries (an operator is given only the facts its slot declares: this failed 25 long chains)
    reads = yaml.safe_load((SET / 'operators/condition_merged_loops.yaml').read_text())['operators']['condition_merged_loops']['reads_facts']
    assert {'reference', 'binning', 'weights'} <= set(reads['pooled']) and set(reads['matrices']) <= set(reads['pooled'])
    # the loop count is defined at equal depth: C's merged map has about twice T's contacts and is counted again on a map drawn to T's depth (branch=depth)
    counts = summary.loc[summary.metric.eq('loop_count')].set_index(['branch', 'condition'])
    assert counts.loc[('main', 'C'), 'cis_contacts'] > 1.5 * counts.loc[('main', 'T'), 'cis_contacts']
    for condition in 'CT':
        assert counts.loc[('depth', condition), 'cis_contacts'] == pytest.approx(counts.loc[('main', 'T'), 'cis_contacts'], rel=0.02)
    assert counts.loc['depth', 'value'].notna().all()
    # one map per condition has no replicate pair: the count change gives the numbers (no_replicates), never a clear change; main and depth are paired apart
    pairs = operator_module('sample_pair_difference').run(
        step(tmp_path, 'pairs'), {'matrices': [], 'values': [StepInput('s', 'metric_table', result.files['summary'], None, {})]},
        dict(value='loop_count', difference='abs_log2_ratio', filter={}, result_key='loop_count_merged'))
    table = common.read_table(pairs.files['pairs'])[0]
    main = table.loc[table.branch.eq('main')]
    assert set(zip(main.sample_a, main.sample_b)) == {('merged_C', 'T1')}
    depth = table.loc[table.branch.eq('depth')]
    assert set(zip(depth.sample_a, depth.sample_b)) == {('merged_C', 'T1')}
    assert operator_module('pair_contrast').contrast(main, 'difference', 'C', 'distance', False)[0]['verdict'] == 'no_replicates'


def test_requested_calls_and_draws_are_reused_without_changing_any_reading_and_recomputed_when_the_caller_or_the_draw_differs(tmp_path, monkeypatch):
    op = operator_module('condition_merged_loops')
    matrices = [cool_input(tmp_path, name, gain, 2000) for name, gain in (('C1', 4.0), ('T1', 1.5))]
    positions = StepInput('positions', 'loop_set', tmp_path / 'positions.parquet', None, {})
    anchors().to_parquet(positions.path)
    ctx = step(tmp_path, 'cache')
    plain = op.run(replace(ctx, staging=tmp_path / 'plain'), {'matrices': matrices, 'positions': [positions]}, MERGED)
    candidates = dict(reuse_expecteds=[], reuse_calls=[], reuse_matrices=[])
    ep = dict(op._defaults('expected.yaml', 'expected'), view='chrom', chroms=[])
    cp = dict(op._defaults('recovery_loops.yaml', 'call_loops'), view='chrom', chroms=[], lambda_bin_fdr=.1)
    dp = dict(op._defaults('downsample_matrix.yaml', 'downsample_matrix'), chroms=[], scope='chromosome_cis', seed=0)
    bp = dict(op._defaults('rebalance_matrix.yaml', 'rebalance_matrix'), chroms=[], cis_only=True, max_iters=2000)

    def published(name, kind, result, slot, operator, settings, inputs):
        facts = dict(result.facts[slot], computation={'operator': operator, 'params': settings, 'current': True,
                                                      'inputs': {k: [o.object_id for o in v] for k, v in inputs.items()}})
        return StepInput(name, kind, result.files[slot], None, facts)
    for i, matrix in enumerate(matrices):
        draws = op.downsample_matrix.run(replace(ctx, staging=ctx.staging / f'draw{i}'), {'matrix': [matrix], 'reference': matrices}, dp)
        drawn = published(f'draw{i}', 'matrix', draws, 'matrix', 'downsample_matrix', dp, {'matrix': [matrix], 'reference': matrices})
        balanced = op.rebalance_matrix.run(replace(ctx, staging=ctx.staging / f'balance{i}'), {'matrix': [drawn], 'like': [matrix]}, bp)
        depth = published(f'depth{i}', 'matrix', balanced, 'matrix', 'rebalance_matrix', bp, {'matrix': [drawn], 'like': [matrix]})
        candidates['reuse_matrices'].append(depth)
        for branch, one in [('main', matrix), ('depth', depth)]:
            here = replace(ctx, staging=ctx.staging / f'{branch}{i}')
            e = op.expected.run(here, {'matrix': [one]}, ep)
            expected = published(f'{branch}e{i}', 'expected_table', e, 'expected', 'expected', ep, {'matrix': [one]})
            candidates['reuse_expecteds'].append(expected)
            settings = dict(cp, depth_seed=0 if branch == 'depth' else None, result_key='already_requested')   # a label can differ while the loop coordinates are identical
            c = op.call_loops.run(replace(here, staging=here.staging / 'calls'), {'matrix': [one], 'expected': [expected]}, settings)
            candidates['reuse_calls'].append(published(f'{branch}c{i}', 'loop_set', c, 'loops', 'call_loops', settings, {'matrix': [one], 'expected': [expected]}))
    invoked, actual_call = [], op.call_loops.run
    monkeypatch.setattr(op.call_loops, 'run', lambda c, inputs, params: invoked.append(inputs['matrix'][0].object_id) or actual_call(c, inputs, params))
    reused = op.run(replace(ctx, staging=tmp_path / 'reused'), {'matrices': matrices, 'positions': [positions], **candidates}, MERGED)
    assert not invoked and reused.stats['nested_reused_jobs'] == {'expected': 4, 'call_loops': 4, 'downsample_matrix': 2, 'rebalance_matrix': 2}
    for field in ('summary', 'loops'):
        pd.testing.assert_frame_equal(common.read_table(plain.files[field])[0], common.read_table(reused.files[field])[0], check_exact=True)

    def again(name, wrong, expect):
        invoked.clear()
        done = op.run(replace(ctx, staging=tmp_path / name), {'matrices': matrices, 'positions': [positions], **wrong}, MERGED)
        assert invoked == expect                                   # the requested calculation is done, the scientific result is the same
        pd.testing.assert_frame_equal(common.read_table(plain.files['summary'])[0], common.read_table(done.files['summary'])[0], check_exact=True)
    wrong = deepcopy(candidates)
    wrong['reuse_calls'][0].facts['computation']['params']['lambda_bin_fdr'] = .01      # an incompatible caller parameter
    again('wrong-caller', wrong, ['C1'])
    wrong = deepcopy(candidates)
    wrong['reuse_calls'][0].facts['computation']['current'] = False                      # a caller of an old version
    again('old-caller', wrong, ['C1'])
    for field in ('seed', 'target'):                           # a different sampling seed or cis quota cannot stand in for the requested equal-depth map
        wrong = deepcopy(candidates)
        sampling = wrong['reuse_matrices'][0].facts['sampling']
        if field == 'seed':
            sampling['seed'] = 17
        else:
            next(iter(sampling['counts'].values()))['target'] += 1
        again(f'wrong-{field}', wrong, ['equal:C'])


def test_the_loops_a_distance_parameter_leaves_out_are_counted_before_and_after(tmp_path):
    """R5 (11-19): 127 fixed positions were measured as "120 candidates", the 7 longer than max_distance unsaid. The
    step now records how many each rule removed (stats filtered: before, by rule and parameter, after)."""
    ctx = step(tmp_path, 'out')
    view = pd.DataFrame([['chrA', 0, N * BIN, 'chrA']], columns=['chrom', 'start', 'end', 'name'])
    path, clr = loop_map(tmp_path, 'C1', 4.0)
    exp = cooltools.expected_cis(clr, view_df=view, smooth=False, ignore_diags=0, nproc=1)
    matrices = [StepInput('C1', 'matrix', path, None, {'sample': 'C1', 'condition': 'C'})]
    expecteds = [StepInput('eC1', 'expected_table', common.write_table(ctx, 'eC1.parquet', exp), None, {'source_matrix': 'C1'})]
    extra = pd.DataFrame({'chrom1': ['chrA', 'chrA', 'chrA'], 'start1': [100000, 1000000, 100000], 'end1': [110000, 1010000, 110000],
                          'chrom2': ['chrA', 'chrA', 'chrB'], 'start2': [2900000, 1040000, 500000], 'end2': [2910000, 1050000, 510000]})
    given = pd.concat([anchors(), extra], ignore_index=True)        # 3 measured, 1 longer, 1 shorter, 1 on two chromosomes
    loops = StepInput('loops', 'loop_set', common.write_table(ctx, 'loops.parquet', given), None, {})
    params = dict(feature_kind='loop', view='chrom', chroms=[], weight='weight', flank=100000, center_window=3, min_diag=2, min_distance=100000,
                  max_distance=2000000, batch_size=2, expected_value_col='balanced.avg', common_support='center', result_key='primary',
                  depth_seed=None, shift_controls=0, min_shift=100000, max_shift=1000000, shift_seed=0, backgrounds=[])
    result = operator_module('measure_features').run(ctx, {'matrices': matrices, 'expecteds': expecteds, 'reference_set': [loops]}, params)
    filtered = result.stats['filtered']
    assert (filtered['before'], filtered['after']) == (6, 3)
    assert {r.get('parameter'): (r['removed'], r.get('value')) for r in filtered['by']} == {
        None: (1, None), 'chroms': (0, []), 'min_distance': (1, 100000), 'max_distance': (1, 2000000)}
    summary = common.read_table(result.files['summary'])[0]
    assert set(summary.n_features) == {filtered['after']}                   # what the card's candidates count is


def pooled_readout(tmp_path, pooled):
    """Loops at 400 kb (no gain) and at 700 kb / 1.3 Mb (8x at the centre), shifted controls on: the summary."""
    ctx = step(tmp_path, 'out')
    bins = pd.DataFrame({'chrom': 'chrA', 'start': np.arange(N) * BIN, 'end': (np.arange(N) + 1) * BIN})
    ii, jj = np.triu_indices(N)
    counts = 1e5 / (1.0 + (jj - ii)) ** 1.1
    loops = [(500000, 900000, 1.0), (800000, 1500000, 8.0), (1000000, 2300000, 8.0)]
    for a, b, gain in loops:
        counts = np.where((ii == a // BIN) & (jj == b // BIN), counts * gain, counts)
    path = tmp_path / 'C1.cool'
    cooler.create_cooler(str(path), bins, pd.DataFrame({'bin1_id': ii, 'bin2_id': jj, 'count': np.round(counts)}))
    clr = cooler.Cooler(str(path))
    with clr.open('r+') as h:
        h['bins'].create_dataset('weight', data=np.ones(N))
        h['bins/weight'].attrs['ignore_diags'] = 2
    view = pd.DataFrame([['chrA', 0, N * BIN, 'chrA']], columns=['chrom', 'start', 'end', 'name'])
    exp = cooltools.expected_cis(clr, view_df=view, smooth=False, ignore_diags=0, nproc=1)
    matrices = [StepInput('C1', 'matrix', path, None, {'sample': 'C1', 'condition': 'C'})]
    expecteds = [StepInput('eC1', 'expected_table', common.write_table(ctx, 'eC1.parquet', exp), None, {'source_matrix': 'C1'})]
    frame = pd.DataFrame({'chrom1': 'chrA', 'start1': [a for a, _, _ in loops], 'end1': [a + BIN for a, _, _ in loops],
                          'chrom2': 'chrA', 'start2': [b for _, b, _ in loops], 'end2': [b + BIN for _, b, _ in loops]})
    ref = StepInput('loops', 'loop_set', common.write_table(ctx, 'loops.parquet', frame), None, {})
    params = dict(feature_kind='loop', view='chrom', chroms=[], weight='weight', flank=50000, center_window=1, min_diag=2,
                  min_distance=100000, max_distance=2000000, batch_size=2, expected_value_col='balanced.avg',
                  common_support='center', result_key='primary', depth_seed=None, shift_controls=10, min_shift=100000,
                  max_shift=300000, shift_seed=0, backgrounds=[], pooled_control_readout=pooled)
    result = operator_module('measure_features').run(ctx, {'matrices': matrices, 'expecteds': expecteds, 'reference_set': [ref]}, params)
    return common.read_table(result.files['summary'])[0].set_index('metric').value


def test_the_pooled_control_readout_is_coolpups_and_weights_close_loops_by_their_contacts(tmp_path):
    off, on = pooled_readout(tmp_path / 'off', False), pooled_readout(tmp_path / 'on', True)
    # off by default: no new row, and the other readings do not move
    assert 'pooled_observed_over_shifted_control' not in off.index
    pd.testing.assert_series_equal(off, on.drop('pooled_observed_over_shifted_control'))
    # pooled balanced observed weights each loop by its contacts: the close loop without a gain pulls the reading
    # down to (sum of the loops' centres) / (sum of their controls'), below the equal-weight O/E ratio
    pooled, equal = on['pooled_observed_over_shifted_control'], on['center_oe_over_shifted_control']
    assert 1.0 < pooled < equal
    e = lambda d: 1e5 / (1.0 + d) ** 1.1
    near, far1, far2 = e(40), e(70), e(130)
    assert pooled == pytest.approx((near + 8 * far1 + 8 * far2) / (near + far1 + far2), rel=0.05)


def site_pair_run(tmp_path, nproc=1, site_summary=True, shift_controls=2):
    """Sites at 400, 800, 1200 and 1600 kb, every cis pair 400 kb to 1.2 Mb apart (5 pairs) measured as loops in C1 and
    T1; in T1 the pairs of the site at 800 kb have 3x at the centre, the pair 1200-1600 kb 2x."""
    ctx = step(tmp_path, 'out', nproc)
    sites = [400000, 800000, 1200000, 1600000]
    pairs = [(a, b) for k, a in enumerate(sites) for b in sites[k + 1:] if 400000 <= b - a <= 1200000]
    gains = {'C1': {}, 'T1': {**{p: 3.0 for p in pairs if 800000 in p}, (1200000, 1600000): 2.0}}
    view = pd.DataFrame([['chrA', 0, N * BIN, 'chrA']], columns=['chrom', 'start', 'end', 'name'])
    matrices, expecteds = [], []
    for name, gain in gains.items():
        bins = pd.DataFrame({'chrom': 'chrA', 'start': np.arange(N) * BIN, 'end': (np.arange(N) + 1) * BIN})
        ii, jj = np.triu_indices(N)
        counts = 1e5 / (1.0 + (jj - ii)) ** 1.1
        for (a, b), g in gain.items():
            counts = np.where((abs(ii - a // BIN) <= 1) & (abs(jj - b // BIN) <= 1), counts * g, counts)
        path = tmp_path / f'{name}.cool'
        cooler.create_cooler(str(path), bins, pd.DataFrame({'bin1_id': ii, 'bin2_id': jj, 'count': np.round(counts)}))
        with cooler.Cooler(str(path)).open('r+') as h:
            h['bins'].create_dataset('weight', data=np.ones(N))
            h['bins/weight'].attrs['ignore_diags'] = 2
        exp = cooltools.expected_cis(cooler.Cooler(str(path)), view_df=view, smooth=False, ignore_diags=0, nproc=1)
        matrices.append(StepInput(name, 'matrix', path, None, {'sample': name, 'condition': name[0]}))
        expecteds.append(StepInput('e' + name, 'expected_table', common.write_table(ctx, f'e{name}.parquet', exp), None, {'source_matrix': name}))
    frame = pd.DataFrame({'chrom1': 'chrA', 'start1': [a for a, _ in pairs], 'end1': [a + BIN for a, _ in pairs],
                          'chrom2': 'chrA', 'start2': [b for _, b in pairs], 'end2': [b + BIN for _, b in pairs]})
    ref = StepInput('loops', 'loop_set', common.write_table(ctx, 'loops.parquet', frame), None, {})
    params = dict(feature_kind='loop', view='chrom', chroms=[], weight='weight', flank=50000, center_window=3, min_diag=2,
                  min_distance=100000, max_distance=2000000, batch_size=2, expected_value_col='balanced.avg',
                  common_support='center', result_key='site_pair_contacts', depth_seed=None, shift_controls=shift_controls, min_shift=100000,
                  max_shift=300000, shift_seed=0, backgrounds=['p2ll'], site_summary=site_summary)
    return operator_module('measure_features').run(ctx, {'matrices': matrices, 'expecteds': expecteds, 'reference_set': [ref]}, params)


def test_direct_cooltools_calls_stay_single_process_at_any_step_core_count(tmp_path, monkeypatch):
    """K5/R5/R8 (11-20): a separate cooltools pool for each P2LL batch cost 60 s -> 720 s."""
    seen = []
    pileup = cooltools.pileup

    def recording(*args, **kwargs):
        seen.append(kwargs.get('nproc'))
        return pileup(*args, **kwargs)
    monkeypatch.setattr(cooltools, 'pileup', recording)
    one, many = site_pair_run(tmp_path / 'n1', nproc=1), site_pair_run(tmp_path / 'n8', nproc=8)
    assert seen and set(seen) == {1}
    for name in ('values', 'summary', 'cells'):
        pd.testing.assert_frame_equal(common.read_table(one.files[name])[0], common.read_table(many.files[name])[0])


def test_the_site_summary_ranks_each_site_by_the_mean_change_over_its_evaluable_partners(tmp_path):
    """R10 (milestone 11-20): "the super-enhancer with the largest gain" needed a script over the pair values. With
    site_summary, sites.tsv has per site the mean centre O/E over its partners in each sample, the change, its rank
    and the gap to the next site."""
    result = site_pair_run(tmp_path / 'on')
    where = result.files['values'].parent
    sites = common.read_table(where / 'sites.parquet')[0]
    values = common.read_table(result.files['values'])[0]
    anchors = common.read_table(where / 'anchors.parquet')[0]
    oe = values[values.metric == 'center_oe'].pivot(index='feature_id', columns='sample', values='value')
    pairs = anchors.set_index('feature_id').join(oe)
    assert len(sites) == 4 and set(sites.sample_a) == {'C1'} and set(sites.sample_b) == {'T1'}
    for row in sites.itertuples():
        mine = pairs[((pairs.start1 == row.start) | (pairs.start2 == row.start)) & pairs.C1.notna() & pairs.T1.notna()]
        assert (row.n_evaluable, row.mean_a, row.mean_b) == (len(mine), pytest.approx(mine.C1.mean()), pytest.approx(mine.T1.mean()))
        assert row.change == pytest.approx((mine.T1 - mine.C1).mean())   # change of the means = mean of the changes
    sites = sites.sort_values('rank')
    assert sites.start.iloc[0] == 800000 and list(sites['rank']) == [1, 2, 3, 4] and list(sites.rank_in_chrom) == [1, 2, 3, 4]
    change = sites.change.to_numpy()
    assert sites.gap_to_next_lower.iloc[0] == pytest.approx(change[0] - change[1]) and np.isnan(sites.gap_to_next_higher.iloc[0])
    assert np.isnan(sites.gap_to_next_lower.iloc[-1]) and sites.gap_to_next_higher.iloc[-1] == pytest.approx(change[-2] - change[-1])
    # off by default: no sites table, and nothing else moves
    off = site_pair_run(tmp_path / 'off', site_summary=False)
    assert not (off.files['values'].parent / 'sites.parquet').exists()
    for name in ('values', 'summary', 'cells'):
        pd.testing.assert_frame_equal(common.read_table(off.files[name])[0], common.read_table(result.files[name])[0])


def test_site_pair_shift_count_controls_how_many_control_pixels_are_measured(tmp_path):
    default = defaults(shipped(), 'loop_pileup')['shift_controls']
    for count in (default, 2, 0):
        result = site_pair_run(tmp_path / str(count), shift_controls=count)
        rows = common.read_table(result.files['summary'])[0]
        centre = rows.loc[rows.metric.eq('center_oe'), 'n_total'].to_numpy()
        control = rows.loc[rows.metric.eq('center_oe_shifted_control'), 'n_total'].to_numpy()
        if count:
            np.testing.assert_array_equal(control, count * centre)
        else:
            assert control.size == 0 and centre.size == 2


@pytest.mark.parametrize('view_name', ['chrom', 'arms'])
def test_dots_receives_the_same_view_as_its_cis_expected(tmp_path, monkeypatch, view_name):
    arm_file = tmp_path / 'arms.tsv'
    arm_file.write_text('chrom\tstart\tend\tname\nchrA\t0\t1400000\tchrA_p\nchrA\t1600000\t3000000\tchrA_q\n')
    matrix = cool_input(tmp_path, 'C1', 4.0, 2000)
    ctx = replace(step(tmp_path, 'out'), references={'toy': {'arms': str(arm_file)}})
    lib = shipped()
    view_params = {} if view_name == 'chrom' else {'view': view_name}
    expected = operator_module('expected').run(ctx, {'matrix': [matrix]},
        defaults(lib, 'expected', exclude_all_n_arms=False, **view_params))
    table = StepInput('expected', 'expected_table', expected.files['expected'], None, expected.facts['expected'])
    seen = []

    def dots(clr, expected, *, view_df, **kwargs):
        seen.extend(view_df.itertuples(index=False, name=None))
        assert set(expected.region1) == set(view_df.name) == set(expected.region2)
        return pd.DataFrame(columns=operator_module('overview_science').BEDPE)

    monkeypatch.setattr(cooltools, 'dots', dots)
    operator_module('call_loops').run(ctx, {'matrix': [matrix], 'expected': [table]},
                                    defaults(lib, 'call_loops', **view_params))
    assert seen == ([('chrA', 0, 3000000, 'chrA')] if view_name == 'chrom' else
                    [('chrA', 0, 1400000, 'chrA_p'), ('chrA', 1600000, 3000000, 'chrA_q')])
