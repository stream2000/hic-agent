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
from hicagent.dataset import Dataset
from hicagent.schema import StepContext, StepInput
from hicagent.workspace.store import Store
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
        return log, ['stand-in', name]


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
    assert across.level_from == 'calling_replicate'
    assert np.isclose(across.median_a, 0.9) and np.isclose(across.median_b, 0.3) and np.isclose(across.delta_median_depth, -0.6)   # depth = -log2 insulation
    medians = values.loc[values.joint].groupby('sample').insulation_depth.median()
    assert np.isclose(medians['Ctl_R1'], across.median_a) and np.isclose(medians['Trt_R1'], across.median_b)
    # two control replicates: the calling one is not measured at its own calls
    pairs, values = run('two', [('Ctl_R1', 'Ctl', {200000: -1.0}), ('Ctl_R2', 'Ctl', {200000: -0.6, 600000: -0.9}),
                                ('Trt_R1', 'Trt', {200000: -0.2, 600000: -0.3})], {'Ctl_R1': [200000], 'Ctl_R2': [600000]})
    across = pairs.loc[(pairs.pair == 'across') & (pairs.positions_from == 'Ctl_R1')].iloc[0]
    assert across.level_from == 'other_reference_replicates' and np.isclose(across.median_a, 0.6) and np.isclose(across.median_b, 0.2)
    assert not (values['sample'] == values.positions_from).any()
    assert pairs.loc[pairs.pair == 'within_reference'].iloc[0].level_from == 'sample_a'
