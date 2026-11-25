"""C-LIB-2 boundary family, the insulation side: the CustardPy score from cooler and Juicer dense maps, several windows in one
cooltools pass, the two boundary sources counting the same bins, and the control level of crossed insulation."""
import gzip
from pathlib import Path
from types import SimpleNamespace

import numpy as np
import pandas as pd
import pytest
import yaml

from assets.operators import insulation
from hicagent.compiler import compile_query
from hicagent.composing import generate, request_of
from hicagent.dataset import Dataset
from hicagent.schema import StepContext, StepInput
from hicagent.workspace.store import Store
from tests.helpers.engine import toy_workspace
from tests.helpers.library import context, defaults, matrix_input, operator_module, shipped, write_cooler

RES = 25000
N = 60


def calceach(mat, window_bins):
    """InsulationScore.py's calceach (CustardPy 3.6.1), as the stand-in image computes it."""
    n, raw = len(mat), np.zeros(len(mat))
    for i in range(window_bins, n - window_bins):
        raw[i] = mat[i - window_bins:i - 1, i + 1:i + window_bins].mean()
    mean = np.nanmean(raw)
    return np.nan_to_num(np.log1p(raw / mean)) if mean else raw


def custard(tmp_path, name, obj, **params):
    """insulation, method custardpy_image, run with the stand-in image; (stand-in, output, track)."""
    lib = shipped()
    method = lib.operators['insulation'].methods['custardpy_image']
    work = tmp_path / name
    (work / 'tmp').mkdir(parents=True)
    (work / 'staging').mkdir()
    ctx = SimpleNamespace(tmp=work / 'tmp', staging=work / 'staging', container=StandInImage(work / 'tmp'), nproc=1)
    out = method.run(ctx, {'matrix': [obj]}, {**{k: v['default'] for k, v in method.spec['params'].items() if 'default' in v},
                                              'method': 'custardpy_image', **params})
    return ctx.container, out, pd.read_parquet(out.files['track'])


def test_a_cooler_reaches_the_image_as_juicer_vc_sqrt_of_its_raw_counts_and_depth_does_not_move_the_score(tmp_path):
    rng = np.random.default_rng(4)
    n, res = 40, 100000
    d = np.abs(np.subtract.outer(np.arange(n), np.arange(n)))
    counts = np.round(rng.uniform(1, 30, (n, n)) * 50 / (1 + d))
    counts = np.triu(counts) + np.triu(counts, 1).T
    counts[7, :] = counts[:, 7] = 0                                      # an empty bin: no VC_SQRT entry
    objs = {}
    for scale in (1, 19):
        path = write_cooler(tmp_path / f'x{scale}.cool', {'chrA': n}, lambda i, j, b: counts[i, j] * scale, resolution=res,
                            internal=False)
        objs[scale] = SimpleNamespace(uri=str(path), facts={'sample': f'x{scale}'})
    image, out, track = custard(tmp_path, 'one', objs[1], window=500000)
    (name, fields), = image.calls
    sent = image.matrices[0]
    r = counts.sum(1)
    with np.errstate(divide='ignore', invalid='ignore'):
        juicer = np.nan_to_num(counts / np.sqrt(np.outer(r, r)))        # O_ij / (v_i v_j), v = sqrt(row sum); 0 where v = 0
    np.testing.assert_allclose(sent, juicer, rtol=1e-12, atol=0)
    assert not sent[7].any() and not sent[:, 7].any()
    np.testing.assert_allclose(track.source_value, calceach(juicer, 5))
    assert out.facts['track']['matrix_normalization'] == 'VC_SQRT' and 'raw counts' in out.facts['track']['dense_from']
    _, _, deeper = custard(tmp_path, 'deep', objs[19], window=500000)
    np.testing.assert_allclose(deeper.source_value, track.source_value, rtol=1e-12)
    with pytest.raises(ValueError, match='KR'):                       # Juicer's iterative vectors are not made from a cooler
        custard(tmp_path, 'kr', objs[1], window=500000, normalization='KR')


def test_several_windows_are_one_pass_and_each_window_equals_its_own_run(tmp_path):
    rng = np.random.default_rng(2)
    base = rng.uniform(1, 10, (40, 40))
    base = np.triu(base) + np.triu(base, 1).T
    path = write_cooler(tmp_path / 'm.cool', {'chrA': 40}, lambda i, j, b: base[i, j] * 100 / (1 + np.abs(j - i)), internal=False)
    matrix = matrix_input(path, internal=False)
    lib = shipped()
    run = lambda name, window: pd.read_parquet(lib.operators['insulation'].run(context(tmp_path, name), {'matrix': [matrix]},
                                                                               defaults(lib, 'insulation', window=window, ignore_diags=2)).files['track'])
    both = run('both', [200000, 400000])
    for window in (200000, 400000):
        alone = run(f'w{window}', window)
        cols = [c for c in alone.columns if c.endswith(str(window))]
        assert cols and all(c in both.columns for c in cols)
        pd.testing.assert_frame_equal(both[cols], alone[cols])
    assert not {'log2_insulation_score_200000', 'log2_insulation_score_400000'} - set(both.columns)


def dense_samples(tmp_path):
    """Two Juicer dense samples (observed.VC_SQRT.chrT.matrix.gz at 25 kb) registered in a toy registry."""
    d = np.abs(np.subtract.outer(np.arange(N), np.arange(N)))
    raw, sizes = {}, {'chrT': N * RES}
    for k, name in enumerate(('A', 'B')):
        mat = (1 + np.random.default_rng(k).random((N, N))) / (1 + d)
        mat = (mat + mat.T) / 2
        mat[10, :] = mat[:, 10] = 0.0                                   # an empty bin, as Juicer writes it
        folder = tmp_path / name / 'Matrix' / 'intrachromosomal' / str(RES)
        folder.mkdir(parents=True)
        path = folder / 'observed.VC_SQRT.chrT.matrix.gz'
        starts = np.arange(N) * RES
        with gzip.open(path, 'wt') as handle:
            pd.DataFrame(mat, index=starts, columns=starts).to_csv(handle, sep='\t')
        raw[name] = {'condition': name, 'replicate': None, 'map_kind': 'merged', 'merged_from': [name + '_1', name + '_2'],
                     'files': {'juicer_dense': {'normalization': 'VC_SQRT', 'what': 'observed', 'resolutions': {RES: {
                         'chromsizes': sizes, 'files': {'chrT': {'path': str(path), 'size': path.stat().st_size,
                                                                  'mtime_ns': path.stat().st_mtime_ns, 'sha256': f'{k + 1:064x}'}}}}}}}
    (tmp_path / 'toy.yaml').write_text(yaml.safe_dump({'assembly': 'synth', 'samples': raw, 'conditions': {s: {'members': [s]} for s in raw}}))
    dataset, store = Dataset('toy', tmp_path), Store(tmp_path / 'ws')
    (oid,) = dataset.select({'select': {'conditions': ['A'], 'bin_size': RES}}, {}, store)
    return store.resolve(oid)


class StandInImage:
    """What InsulationScore.py writes (calceach, the 500 kb window, the bedGraph), computed from the dense text matrix."""
    def __init__(self, tmp):
        self.tmp, self.calls, self.matrices = Path(tmp), [], []

    def error(self, message, log):
        return RuntimeError(message)

    def run(self, name, fields, read=(), log_name=None):
        self.calls.append((name, dict(fields)))
        log = self.tmp / f'{name}.log'
        log.write_text('stand-in\n')
        if name == 'insulation':
            mat = pd.read_csv(fields['matrix'], sep='\t', index_col=0).to_numpy()
            self.matrices.append(mat)
            scores = calceach(mat, int(fields['window']) // int(fields['resolution']))
            starts = np.arange(len(mat)) * int(fields['resolution'])
            pd.DataFrame({'c': fields['chrom'], 's': starts, 'e': starts + int(fields['resolution']), 'v': scores}).to_csv(
                f"{fields['prefix']}.{fields['resolution']}.bedGraph", sep='\t', header=False, index=False)
        elif name == 'multi_insulation':
            # the asset script itself, with the image program's functions replaced by calceach
            script = operator_module('custard_multi_insulation')
            assert Path(fields['script']).name == 'custard_multi_insulation.py'
            self.matrices.append(pd.read_csv(fields['matrix'], sep='\t', index_col=0).to_numpy())
            original, script.program = script.program, stand_in_program
            try:
                script.main(str(fields['matrix']), str(fields['prefix']), fields['chrom'], int(fields['resolution']),
                            [int(w) for w in fields['windows'].split(',')])
            finally:
                script.program = original
        return log, ['stand-in', name]


def stand_in_program():
    """InsulationScore.py's loadDenseMatrix and MultiInsulationScore.getInsulationScore, computed by calceach."""
    class Multi:
        def __init__(self, mat, max_sqsize, step, resolution):
            self.mat, self.resolution = mat, resolution

        def getInsulationScore(self, *, distance):
            return pd.DataFrame({distance: calceach(self.mat, distance // self.resolution)},
                                index=np.arange(len(self.mat)) * self.resolution)
    return SimpleNamespace(loadDenseMatrix=lambda path: pd.read_csv(path, sep='\t', index_col=0), MultiInsulationScore=Multi)


def test_a_juicer_dense_map_is_scored_by_the_image_program_and_the_edges_are_marked(tmp_path):
    obj = dense_samples(tmp_path)
    image, out, track = custard(tmp_path, 'image', obj, window=500000)
    w = 500000 // RES
    assert track.evaluable.sum() == N - 2 * w and track.value.iloc[:w].isna().all()
    assert (track.unavailable_reason.iloc[:w] == 'chromosome_edge').all() and (track.end - track.start == RES).all()
    np.testing.assert_allclose(track.source_value, calceach(image.matrices[0], w))
    (name, fields), = image.calls                                        # the program is called as the image has it
    assert name == 'insulation' and fields['window'] == 500000 and fields['resolution'] == RES
    # a window the program cannot give is refused
    with pytest.raises(ValueError, match='multiples of 100000'):
        custard(tmp_path, 'odd', obj, window=450000)


def test_a_list_of_custardpy_windows_is_one_pass_with_one_track_per_window_each_equal_to_its_own_run(tmp_path):
    # Nakato 2023 multi-scale insulation (100 kb to 1 Mb) beside the 500 kb single-window score
    obj = dense_samples(tmp_path)
    image, out, track = custard(tmp_path, 'many', obj, window=[500000, 200000])
    assert [name for name, _ in image.calls] == ['multi_insulation']   # one program pass for the chromosome
    assert out.facts['track']['window'] == [200000, 500000]
    for w in (200000, 500000):
        _, single, alone = custard(tmp_path, f'w{w}', obj, window=w)
        assert single.facts['track']['window'] == w and (alone.window_bp == w).all()
        pd.testing.assert_frame_equal(track[track.window_bp == w].reset_index(drop=True), alone)
    with pytest.raises(ValueError, match='multiples of 100000'):
        custard(tmp_path, 'odd-list', obj, window=[500000, 450000])


SIZES_WINDOW, BIN = 30000, 10000


def test_registered_boundary_calls_are_evaluable_exactly_where_the_calls_made_here_are(tmp_path):
    common = operator_module('_common')
    sizes = tmp_path / 'chromsizes.tsv'
    sizes.write_text('a\t400000\n')
    references = {'toy': {'chromsizes': str(sizes)}}
    bins = pd.DataFrame({'chrom': 'a', 'start': range(0, 400000, BIN)})
    bins['end'] = bins.start + BIN
    strength = np.zeros(len(bins))
    picks = [5, 10, 15, 20, 25, 30, 38]                                  # 38: its window leaves the chromosome
    strength[picks] = 1.0
    valid = np.full(len(bins), 8)
    valid[15] = 2                                                        # too few valid pixels at 0.66
    bad = np.zeros(len(bins), bool)
    bad[20] = True                                                       # a bad centre bin
    track = bins.assign(is_bad_bin=bad, **{f'log2_insulation_score_{SIZES_WINDOW}': np.where(bad, np.nan, -0.5),
                                           f'n_valid_pixels_{SIZES_WINDOW}': valid, f'boundary_strength_{SIZES_WINDOW}': strength})
    path = tmp_path / 'track.parquet'
    common.write_table(SimpleNamespace(staging=tmp_path), 'track.parquet', track, {})
    track_obj = SimpleNamespace(path=path, facts={'sample': 's1', 'condition': 'c', 'window': SIZES_WINDOW, 'reference': {'assembly': 'toy'}},
                                object_id='t', type='insulation_track')
    ctx = lambda name: context(tmp_path, name, references=references)
    called = common.read_table(operator_module('call_boundaries').run(
        ctx('called'), {'track': [track_obj]}, {'window': SIZES_WINDOW, 'threshold': 0.5, 'support_fraction': 0.66}).files['boundaries'])[0]
    bed = tmp_path / 'Boundaries.w30000.strong.bed'
    bins.iloc[picks].assign(name='strong', score=1.0).to_csv(bed, sep='\t', header=False, index=False)
    matrix = SimpleNamespace(path=None, object_id='m', type='matrix', facts={
        'sample': 's1', 'condition': 'c', 'boundaries': [{'window': SIZES_WINDOW, 'path': str(bed)}],
        'reference': {'assembly': 'toy', 'chroms': [('a', 400000)]}})
    registered = common.read_table(operator_module('registered_boundary_set').run(
        ctx('registered'), {'matrix': [matrix], 'track': [track_obj]}, {'window': SIZES_WINDOW, 'chroms': [], 'support_fraction': 0.66}).files['boundaries'])[0]
    key = ['chrom', 'start', 'end', 'evaluable']
    pd.testing.assert_frame_equal(registered[key].reset_index(drop=True), called[key].reset_index(drop=True))
    assert int(registered.evaluable.sum()) == 4                          # 15 (support), 20 (bad bin) and 38 (edge) are not evaluable



def test_a_two_bin_window_keeps_evaluable_boundaries_as_cooltools_does(tmp_path):
    # Q05: a 200 kb window on 100 kb maps. At ignore_diags 2 the 2-bin diamond is one pixel, and the evaluable rule asked
    # for 0.66 * (2^2 - 1) = 1.98 of them, so no call was ever evaluable; cooltools find_boundaries asks for
    # min_frac_valid_pixels times the track's full diamond.
    n, res, block = 60, 100000, 6
    d = np.abs(np.subtract.outer(np.arange(n), np.arange(n)))
    same = np.equal.outer(np.arange(n) // block, np.arange(n) // block)
    rng = np.random.default_rng(5)
    counts = np.where(same, 400.0, 100.0) / (1 + d) * rng.uniform(0.9, 1.1, (n, n))   # no flat minima: ties make no peak
    counts = np.triu(counts) + np.triu(counts, 1).T
    path = write_cooler(tmp_path / 'm.cool', {'chrA': n}, lambda i, j, b: counts[i, j], resolution=res, internal=False)
    lib = shipped()
    built = lib.operators['insulation'].run(context(tmp_path, 'ins'), {'matrix': [matrix_input(path, internal=False)]},
                                            defaults(lib, 'insulation', window=2 * res, ignore_diags=2))
    track = StepInput('S1', 'insulation_track', built.files['track'], None,
                      {'sample': 'S1', 'condition': 'Control', 'window': 2 * res, 'reference': {'assembly': 'toy'}})
    assert pd.read_parquet(built.files['track'])[f'n_valid_pixels_{2 * res}'].max() == 1
    out = lib.operators['call_boundaries'].run(
        context(tmp_path, 'calls', references={'toy': {'chromsizes_lengths': {'chrA': n * res}}}), {'track': [track]},
        {'window': 2 * res, 'threshold': 'Li', 'support_fraction': 0.66})
    called = operator_module('_common').read_table(out.files['boundaries'])[0]
    inner = called[(called.start >= 2 * res) & (called.end + 2 * res <= n * res)]
    assert len(inner) and called.evaluable.tolist() == called.index.isin(inner.index).tolist()
    assert set((inner.start // res) % block) <= {block - 1, 0}          # at the block edges

@pytest.mark.parametrize('threshold', ['Li', 'Otsu', 0.5])
def test_a_track_with_no_finite_strength_is_refused_with_a_sentence_and_writes_no_facts(tmp_path, threshold):
    # Q12 (a balance stored as NaN: every bin bad) and Darrow phased 500 kb: Li gave a NaN cutoff, which crashed the
    # JSON facts; any rule would call no boundary and read as "every boundary lost"
    common = operator_module('_common')
    bins = pd.DataFrame({'chrom': 'a', 'start': range(0, 400000, BIN)})
    bins['end'] = bins.start + BIN
    nan = np.full(len(bins), np.nan)
    track = bins.assign(is_bad_bin=True, **{f'log2_insulation_score_{SIZES_WINDOW}': nan,
                                            f'n_valid_pixels_{SIZES_WINDOW}': 0, f'boundary_strength_{SIZES_WINDOW}': nan})
    common.write_table(SimpleNamespace(staging=tmp_path), 'track.parquet', track, {})
    track_obj = SimpleNamespace(path=tmp_path / 'track.parquet', facts={'sample': 's1', 'condition': 'c', 'window': SIZES_WINDOW},
                                object_id='t', type='insulation_track')
    ctx = context(tmp_path, 'called')
    with pytest.raises(Exception, match='no finite boundary strength') as refused:
        operator_module('call_boundaries').run(ctx, {'track': [track_obj]}, {'window': SIZES_WINDOW, 'threshold': threshold})
    assert getattr(refused.value, 'data_unavailable', False)   # a limit of the data: said in full, the rest runs
    assert 's1' in str(refused.value) and 'exclude_samples' in str(refused.value)
    assert not list(ctx.staging.rglob('*.parquet'))


def test_boundary_count_comparison_delivers_both_counts_and_uses_the_selected_count(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    ws = toy_workspace(tmp_path)
    library = ws.library()
    flow = generate(library, request_of(['boundary_count_change']))['flow']
    references = {'toy': {'chromsizes_lengths': {'a': 400_000}}}
    window = SIZES_WINDOW
    bins = pd.DataFrame({'chrom': 'a', 'start': np.arange(40) * BIN, 'end': (np.arange(40) + 1) * BIN})
    table = bins.assign(is_bad_bin=False, **{f'log2_insulation_score_{window}': -0.5,
                                           f'n_valid_pixels_{window}': 6})   # the full 3-bin diamond at ignore_diags 2
    table.loc[10, f'n_valid_pixels_{window}'] = 3                       # below 0.66 of the full diamond
    table.loc[15, 'is_bad_bin'] = True
    table.loc[20, f'log2_insulation_score_{window}'] = np.nan
    calls = []
    read = operator_module('_common').read_table
    for sample, condition, peaks, eligible in [
        ('A', 'Control', [1, 3, 10, 15, 20, 36, 37], [3, 36]),
        ('B', 'Treatment', [1, 3, 10], [3]),
    ]:
        path = tmp_path / f'{sample}.parquet'
        table.assign(**{f'boundary_strength_{window}': table.index.isin(peaks).astype(float)}).to_parquet(path)
        track = StepInput(sample, 'insulation_track', path, None,
                          {'sample': sample, 'condition': condition, 'reference': {'assembly': 'toy'}})
        output = library.operators['call_boundaries'].run(
            context(tmp_path, sample, references=references), {'track': [track]},
            {'window': window, 'threshold': 0.5, 'support_fraction': 0.66},
        )
        called = read(output.files['boundaries'])[0]
        assert called.start.tolist() == [i * BIN for i in peaks]
        assert called.loc[called.evaluable, 'start'].tolist() == [i * BIN for i in eligible]
        calls.append(StepInput(sample, 'boundary_set', output.files['boundaries'], None, track.facts))

    retention = library.operators['set_retention'].run(
        context(tmp_path, 'retention'), {'reference': calls[:1], 'calls': calls, 'support': []},
        defaults(library, 'set_retention', window=window, reference_condition='Control'),
    )
    summary = StepInput('summary', 'metric_table', retention.files['summary'], None, {})
    recipes = {}
    for mode, given, selected in [('all', {}, (7, 3)), ('evaluable', {'calls': 'evaluable'}, (2, 1))]:
        compiled = compile_query(library, ws.dataset, ws.store, flow,
                                 {'windows': [500_000], 'boundary_depth_seeds': [], **given})
        assert not compiled['errors'], compiled['errors']
        recipes[mode] = {row['id'] for row in compiled['how']['measure_recipes']
                         if row['measure'] == 'boundary_count_change'}
        pair_step = next(step for step in compiled['steps']
                         if step.get('operator') == 'sample_pair_difference'
                         and step['params'].get('result_key') == 'boundary_count')
        result = library.operators['sample_pair_difference'].run(
            context(tmp_path, f'pair-{selected[0]}'), {'values': [summary]}, pair_step['params'],
        )
        pair, = pd.read_csv(result.files['pairs'].with_suffix('.tsv'), sep='\t').itertuples(index=False)
        assert (pair.value_a, pair.value_b) == selected
        assert (pair.n_called_raw_a, pair.n_called_raw_b) == (7, 3)
        assert (pair.n_called_evaluable_a, pair.n_called_evaluable_b) == (2, 1)
        assert pair.difference == pytest.approx(abs(np.log2(selected[1] / selected[0])))
    assert recipes == {
        mode: {f'boundary_count_change[boundary_source=called,calls={mode},window=500000]'}
        for mode in ('all', 'evaluable')
    }
    assert 'boundary_count_change[boundary_source=called,window=500000]' not in recipes['all']


CROSS_WINDOW = 50000


def crossed_inputs(root, samples, positions):
    starts = np.arange(0, 1_000_000, BIN)

    def track(sample, condition, log2):
        frame = pd.DataFrame({'chrom': 'chr1', 'start': starts, 'end': starts + BIN, 'is_bad_bin': False,
                              f'log2_insulation_score_{CROSS_WINDOW}': [log2.get(int(s), 0.0) for s in starts],
                              f'n_valid_pixels_{CROSS_WINDOW}': (CROSS_WINDOW // BIN) ** 2 - 1})
        frame.to_parquet(root / f'{sample}.track.parquet')
        return StepInput(sample, 'insulation_track', root / f'{sample}.track.parquet', None, {'sample': sample, 'condition': condition, 'reference': {'assembly': 'test'}})

    def calls(sample, at):
        pd.DataFrame({'chrom': 'chr1', 'start': at, 'end': np.array(at) + BIN, 'evaluable': True}).to_parquet(root / f'{sample}.calls.parquet')
        return StepInput(sample, 'boundary_set', root / f'{sample}.calls.parquet', None, {'sample': sample})
    return {'calls': [calls(s, positions[s]) for s, _, _ in samples if s in positions], 'tracks': [track(*x) for x in samples]}


def test_the_control_level_of_crossed_insulation_is_never_a_sample_measured_at_its_own_calls(tmp_path):
    lib = shipped()
    crossed = lib.operators['crossed_insulation_pairs']
    params = {'reference_condition': 'Ctl', 'window': CROSS_WINDOW, 'support_fraction': 0.66, 'positions_condition': None, 'depth_seed': None, 'result_key': ''}
    common = operator_module('_common')

    def run(name, samples, positions):
        ctx = StepContext(tmp_path / name, tmp_path, 1, {'test': {'chromsizes_lengths': {'chr1': 1_000_000}}}, 'test')
        ctx.staging.mkdir()
        out = crossed.run(ctx, crossed_inputs(tmp_path, samples, positions), params)
        return common.read_table(out.files['pairs'])[0], common.read_table(out.files['values'])[0]
    # one control replicate: its own median at its own calls is the control level (not an empty level: every across number NaN)
    pairs, values = run('one', [('Ctl_R1', 'Ctl', {200000: -1.0, 400000: -0.8}), ('Trt_R1', 'Trt', {200000: -0.4, 400000: -0.2})], {'Ctl_R1': [200000, 400000]})
    across = pairs.loc[pairs.pair == 'across'].iloc[0]
    assert across.level_from == 'calling_replicate' and across.calling_control == 'Ctl_R1' and across.a_measured     # alone: measured on its own calls
    assert np.isclose(across.level_median_depth, 0.9) and np.isclose(across.median_depth_b, 0.3) and np.isclose(across.delta_median_depth, -0.6)   # depth = -log2 insulation
    medians = values.loc[values.joint].groupby('sample').insulation_depth.median()
    assert np.isclose(medians['Ctl_R1'], across.level_median_depth) and np.isclose(medians['Trt_R1'], across.median_depth_b)
    # two control replicates: the calling one is not measured at its own calls
    pairs, values = run('two', [('Ctl_R1', 'Ctl', {200000: -1.0}), ('Ctl_R2', 'Ctl', {200000: -0.6, 600000: -0.9}),
                                ('Trt_R1', 'Trt', {200000: -0.2, 600000: -0.3})], {'Ctl_R1': [200000], 'Ctl_R2': [600000]})
    across = pairs.loc[(pairs.pair == 'across') & (pairs.positions_from == 'Ctl_R1')].iloc[0]
    assert across.level_from == 'other_reference_replicates' and np.isclose(across.level_median_depth, 0.6) and np.isclose(across.median_depth_b, 0.2)
    assert not (values['sample'] == values.positions_from).any()
    assert across.calling_control == 'Ctl_R1' and across.sample_a == 'Ctl_R1' and not across.a_measured      # sample_a only names the caller: it is not measured there
    assert not {'median_a', 'median_b'} & set(pairs)                                                         # no column that reads as sample_a's / sample_b's own median
    within = pairs.loc[pairs.pair == 'within_reference'].iloc[0]
    assert within.calling_control == '' and within.a_measured
    assert pairs.loc[pairs.pair == 'within_reference'].iloc[0].level_from == 'sample_a'
