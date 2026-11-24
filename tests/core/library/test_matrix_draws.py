"""C-LIB-6 matrix preparation on small synthetic coolers: same-depth draws (cooltools sampling, targets, reuse of bytes), resident
balancing equal to cooler's own, balance settings a pool inherits only when its sources agree, and a draw too shallow to balance is
a limit of the data (named chromosome), not an error."""
from multiprocessing import active_children
from types import SimpleNamespace

import cooler
import numpy as np
import pandas as pd
import pytest
from cooltools.api.sample import sample

from hicagent.schema import StepContext, StepInput, sha256_file
from tests.helpers.library import operator_module, shipped

LIB = shipped()
draw = operator_module('downsample_matrix').run
merge = operator_module('merge_replicates')
_balance = operator_module('_balance')
rebalance = LIB.operators['rebalance_matrix']


def make_cool(path, empty=False, scale=1):
    bins = pd.DataFrame([(chrom, i * 50000, (i + 1) * 50000) for chrom in ['chr1', 'chr2'] for i in range(30)], columns=['chrom', 'start', 'end'])
    pairs = [(i, j, scale * (90 + (i * 3 + j) % 10)) for i in range(60) for j in range(i, 60) if not empty or (i < 30 and j < 30)]
    cooler.create_cooler(str(path), bins, pd.DataFrame(pairs, columns=['bin1_id', 'bin2_id', 'count']), ordered=True)
    return path


def obj(path, name='arbitrary', condition='custom'):
    clr = cooler.Cooler(str(path))
    facts = dict(sample=name, condition=condition, replicate=1, reference={'assembly': 'synth1', 'chroms': list(clr.chromsizes.items()), 'lengths': 'exact'},
                 binning={'bin_size': 50000}, weights={'weight': {'ignore_diags': 2}})
    return StepInput('mat-' + name, 'matrix', path, None, facts)


def execute(tmp_path, source, target=None, reference=None, scope='chromosome_cis', seed=7):
    ctx = StepContext(tmp_path / 'staging', tmp_path / 'scratch', 1, {})
    refs = reference if isinstance(reference, list) else [reference] if reference else []
    return draw(ctx, {'matrix': [obj(source)], 'reference': [obj(r, r.stem) for r in refs]},
                dict(target_contacts=target, scope=scope, seed=seed, chunksize=10000000))


def pixels_of(result):
    return cooler.Cooler(str(result.files['matrix'])).pixels()[:]


def test_a_draw_is_the_cooltools_draw_of_the_matrix_or_of_each_chromosome_leaves_the_global_rng_alone_and_repeats_to_the_byte(tmp_path):
    source = make_cool(tmp_path / 'source.cool')
    clr = cooler.Cooler(str(source))
    for scope in ('genome', 'chromosome_cis'):
        targets = 20000 if scope == 'genome' else {'chr1': 10000, 'chr2': 12000}
        np.random.seed(99)
        state = np.random.get_state()
        result = execute(tmp_path / f'{scope}-a', source, targets, scope=scope)
        after = np.random.get_state()
        assert state[0] == after[0] and np.array_equal(state[1], after[1]) and state[2:] == after[2:]      # the caller's RNG is restored
        actual = cooler.Cooler(str(result.files['matrix']))
        np.random.seed(7)
        if scope == 'genome':
            direct = tmp_path / 'direct.cool'
            sample(clr, str(direct), count=targets, nproc=1)
            pd.testing.assert_frame_equal(actual.pixels()[:], cooler.Cooler(str(direct)).pixels()[:])
        else:
            tables = []
            for index, chrom in enumerate(clr.chromnames):
                lo, hi = clr.extent(chrom)
                pixels = clr.matrix(balance=False, as_pixels=True).fetch(chrom).copy()
                pixels[['bin1_id', 'bin2_id']] -= lo
                block, out = tmp_path / f'block{index}.cool', tmp_path / f'direct{index}.cool'
                cooler.create_cooler(str(block), clr.bins()[lo:hi][['chrom', 'start', 'end']], pixels, ordered=True)
                sample(cooler.Cooler(str(block)), str(out), count=targets[chrom], nproc=1)
                table = cooler.Cooler(str(out)).pixels()[:]
                table[['bin1_id', 'bin2_id']] += lo
                tables.append(table)
            pd.testing.assert_frame_equal(actual.pixels()[:], pd.concat(tables, ignore_index=True))
        pd.testing.assert_frame_equal(actual.bins()[:], clr.bins()[:][['chrom', 'start', 'end']])
        assert 'weight' not in actual.bins().columns and result.facts['matrix']['weights'] == {}       # a draw carries no weights
        again = execute(tmp_path / f'{scope}-b', source, targets, scope=scope)                         # cooler's wall-clock stamp must not give a new object id
        assert sha256_file(result.files['matrix']) == sha256_file(again.files['matrix'])


def test_draw_targets_come_from_a_count_or_the_shallowest_reference_and_a_target_above_the_source_keeps_it_whole(tmp_path):
    source = make_cool(tmp_path / 'source.cool', scale=4)
    reference = make_cool(tmp_path / 'reference.cool')
    result = execute(tmp_path / 'by_ref', source, reference=reference)
    ref = cooler.Cooler(str(reference))
    targets = {c: int(ref.matrix(balance=False, as_pixels=True).fetch(c)['count'].sum()) for c in ref.chromnames}
    pd.testing.assert_frame_equal(pixels_of(result), pixels_of(execute(tmp_path / 'by_count', source, targets)))
    assert cooler.Cooler(str(execute(tmp_path / 'zero', source, {'chr1': 0, 'chr2': 0}).files['matrix'])).info['sum'] == 0
    shallow, deep = make_cool(tmp_path / 'shallow.cool'), make_cool(tmp_path / 'deep.cool', scale=2)
    for scope in ('genome', 'chromosome_cis'):           # several references: the smallest depth is the target, whatever their order
        both = execute(tmp_path / f'both-{scope}', source, reference=[deep, shallow], scope=scope)
        single = execute(tmp_path / f'single-{scope}', source, reference=shallow, scope=scope)
        assert both.facts['matrix']['sampling']['counts'] == single.facts['matrix']['sampling']['counts']
        assert both.facts['matrix']['sampling']['reference_matrix'] == ['mat-deep', 'mat-shallow']
        pd.testing.assert_frame_equal(pixels_of(both), pixels_of(single))
    # a target equal to or above the source's contacts keeps every pixel; a chromosome with none stays empty
    sparse = make_cool(tmp_path / 'sparse.cool', empty=True)
    clr = cooler.Cooler(str(sparse))
    for factor in (1, 2):
        result = execute(tmp_path / f'full{factor}', sparse, {'chr1': factor * int(clr.info['sum']), 'chr2': 1000})
        pd.testing.assert_frame_equal(pixels_of(result), clr.pixels()[:])
        counts = result.facts['matrix']['sampling']['counts']
        assert counts['chr2'] == {'source': 0, 'target': 1000, 'effective_target': 0, 'realized': 0}
        assert counts['chr1']['effective_target'] == int(clr.info['sum'])
    for target, scope, error in [(-1, 'genome', 'nonnegative'), (10, 'chromosome_cis', 'map'), ({'chr1': -1, 'chr2': 1}, 'chromosome_cis', 'nonnegative')]:
        with pytest.raises(ValueError, match=error):
            execute(tmp_path / 'bad', source, target, scope=scope)


def layout_cool(path, layout, scale=1):
    """A cooler with the chromosomes in the order given, each {name: (bins, bin size)}; cis pixels only, the counts
    of a chromosome a function of its name, so the same chromosome has the same contacts whatever the order."""
    bins = pd.DataFrame([(c, i * size, (i + 1) * size) for c, (n, size) in layout.items() for i in range(n)], columns=['chrom', 'start', 'end'])
    pairs, offset = [], 0
    for c, (n, _) in layout.items():
        salt = sum(map(ord, c))
        pairs += [(offset + i, offset + j, scale * (90 + (i * 3 + j + salt) % 10)) for i in range(n) for j in range(i, n)]
        offset += n
    cooler.create_cooler(str(path), bins, pd.DataFrame(pairs, columns=['bin1_id', 'bin2_id', 'count']), ordered=True)
    return path


def test_a_reference_is_matched_by_chromosome_name_and_a_difference_in_the_drawn_bins_is_named(tmp_path):
    # the mm9 case: one sample's map lists chromosomes in natural order, another's lexicographically with extra
    # chrN_random contigs, the bins of every shared chromosome the same
    natural = {'chr1': (30, 50000), 'chr2': (20, 50000), 'chr10': (10, 50000)}
    source = layout_cool(tmp_path / 'source.cool', natural, scale=4)
    same = layout_cool(tmp_path / 'same.cool', natural)
    other = layout_cool(tmp_path / 'other.cool', {'chr1': (30, 50000), 'chr10': (10, 50000), 'chr1_random': (3, 50000), 'chr2': (20, 50000)})
    run = lambda name, ref, scope='chromosome_cis', chroms=(): draw(
        StepContext(tmp_path / name / 'staging', tmp_path / name / 'scratch', 1, {}),
        {'matrix': [obj(source)], 'reference': [obj(r, r.stem) for r in ref]},
        dict(target_contacts=None, scope=scope, seed=7, chunksize=10000000, chroms=list(chroms)))
    aligned, plain = run('aligned', [other]), run('plain', [same])        # the draw does not depend on the reference's order
    pd.testing.assert_frame_equal(pixels_of(aligned), pixels_of(plain))
    assert aligned.facts['matrix']['sampling']['counts'] == plain.facts['matrix']['sampling']['counts']
    pd.testing.assert_frame_equal(pixels_of(run('mixed', [same, other])), pixels_of(plain))
    assert cooler.Cooler(str(aligned.files['matrix'])).chromnames == ['chr1', 'chr2', 'chr10']
    # the drawn map with the extra contig: drawing everything asks the reference for a contig it lacks
    with pytest.raises(ValueError, match=r"same lacks chromosomes 'chr1_random'.*restrict chroms"):
        draw(StepContext(tmp_path / 'rev' / 'staging', tmp_path / 'rev' / 'scratch', 1, {}),
             {'matrix': [obj(other)], 'reference': [obj(same, 'same')]},
             dict(target_contacts=None, scope='chromosome_cis', seed=7, chunksize=10000000, chroms=[]))
    # scope=genome: the target is the reference's total, so its chromosome set must be the matrix's (order still free)
    with pytest.raises(ValueError, match=r"holds chromosomes 'chr1_random' the matrix lacks"):
        run('genome', [other], scope='genome')
    reordered = layout_cool(tmp_path / 'reordered.cool', {'chr10': (10, 50000), 'chr1': (30, 50000), 'chr2': (20, 50000)})
    pd.testing.assert_frame_equal(pixels_of(run('genome-r', [reordered], scope='genome')), pixels_of(run('genome-p', [same], scope='genome')))
    # bins that truly differ on a drawn chromosome are refused, naming the chromosome and the first differing bin;
    # on a chromosome not drawn they do not matter
    coarse = layout_cool(tmp_path / 'coarse.cool', {'chr1': (30, 50000), 'chr2': (10, 100000), 'chr10': (10, 50000)})
    with pytest.raises(ValueError, match=r"coarse bins chr2 differently: 20 bins in the matrix, 10 in the reference; "
                                         r"bin 0 is chr2:0-50000 in the matrix and chr2:0-100000"):
        run('coarse', [coarse])
    pd.testing.assert_frame_equal(pixels_of(run('coarse-1', [coarse], chroms=['chr1'])), pixels_of(run('plain-1', [same], chroms=['chr1'])))


# ---- balancing ------------------------------------------------------------------------------------------------

def toy_cool(path, count=lambda i, j: 10 + (3 * i + j) % 17, shift=0):
    bins = pd.DataFrame([(chrom, i * 10000, (i + 1) * 10000) for chrom in ['alpha', 'beta'] for i in range(20)], columns=['chrom', 'start', 'end'])
    pixels = pd.DataFrame([(i, j, count(i, j)) for i in range(40) for j in range(i, 40)], columns=['bin1_id', 'bin2_id', 'count'])
    cooler.create_cooler(str(path), bins, pixels, ordered=True)
    return path


def test_resident_balance_equals_coolers_own_bit_for_bit_the_like_matrix_supplies_settings_and_the_same_matrix_gives_the_same_bytes(tmp_path):
    path = toy_cool(tmp_path / 'matrix.cool', lambda i, j: 0 if i in (0, 20) or j in (0, 20) else 10 + (3 * i + j) % 17)
    clr = cooler.Cooler(str(path))
    for mode in ('genome', 'cis', 'trans'):
        for filtered in (False, True):
            params = dict(cis_only=mode == 'cis', trans_only=mode == 'trans', ignore_diags=2 if filtered else 0, mad_max=3 if filtered else 0,
                          min_nnz=3 if filtered else 0, min_count=100 if filtered else 0, tol=1e-5, max_iters=2000, rescale_marginals=filtered,
                          chunksize=73, weight='custom')
            expected, stats = cooler.balance_cooler(clr, **{k: params[k] for k in _balance.BALANCE}, chunksize=params['chunksize'], store=True, store_name='custom')
            with clr.open() as group:
                attrs = dict(group['bins']['custom'].attrs)
            actual, resident = _balance.balance_in_memory(clr, params, nproc=1)
            np.testing.assert_array_equal(expected.view('u8'), actual.view('u8'))
            for key in stats:
                np.testing.assert_equal(stats[key], resident[key])
            with clr.open() as group:
                for key in attrs:
                    np.testing.assert_equal(attrs[key], group['bins']['custom'].attrs[key])
            matrix = StepInput('toy', 'matrix', path, None, dict(sample='arbitrary', condition='baseline', reference={'assembly': 'toy'}))
            done = rebalance.run(StepContext(tmp_path / f'rb-{mode}-{filtered}', tmp_path, 1, {}), {'matrix': [matrix]}, params)       # the single-input operator too
            np.testing.assert_array_equal(expected.view('u8'), cooler.Cooler(str(done.files['matrix'])).bins()['custom'][:].to_numpy().view('u8'))
    # a like matrix supplies the recorded filters (cis_only is set by the plan)
    plain = toy_cool(tmp_path / 'plain.cool')
    recorded = dict(mad_max=3, ignore_diags=1, min_nnz=3, min_count=0, tol=1e-5, scale=1.0)
    params = dict(cis_only=True, trans_only=False, ignore_diags=2, mad_max=5, min_nnz=10, min_count=0, tol=1e-5, max_iters=2000,
                  rescale_marginals=True, chunksize=73, weight='weight')
    used = dict(params, mad_max=3, ignore_diags=1, min_nnz=3)
    expected, _ = cooler.balance_cooler(cooler.Cooler(str(plain)), **{k: used[k] for k in _balance.BALANCE}, chunksize=73)
    matrix = StepInput('toy', 'matrix', plain, None, dict(sample='s', condition='c', reference={'assembly': 'toy'}))
    like = StepInput('orig', 'matrix', plain, None, dict(weights={'weight': recorded}))
    done = rebalance.run(StepContext(tmp_path / 'like', tmp_path, 1, {}), {'matrix': [matrix], 'like': [like]}, params)
    got = done.facts['matrix']['balance_parameters']
    assert (got['mad_max'], got['ignore_diags'], got['min_nnz'], got['cis_only']) == (3, 1, 3, True)
    np.testing.assert_array_equal(expected.view('u8'), cooler.Cooler(str(done.files['matrix'])).bins()['weight'][:].to_numpy().view('u8'))
    # the pool inherits only the settings its sources agree on; a source with no record gives none
    one = lambda **w: StepInput('x', 'matrix', None, None, dict(weights={'weight': w}))
    base = dict(weight='weight', mad_max=5, ignore_diags=2, min_nnz=10, min_count=0, tol=1e-5)
    got, inherited = _balance.balance_like(base, [one(mad_max=3, ignore_diags=2), one(mad_max=3, ignore_diags=2)])
    assert inherited == {'mad_max': 3, 'ignore_diags': 2} and got['mad_max'] == 3 and got['min_nnz'] == 10
    with pytest.raises(ValueError, match='mad_max'):
        _balance.balance_like(base, [one(mad_max=3), one(mad_max=5)])
    assert _balance.balance_like(base, [StepInput('y', 'matrix', None, None, dict(weights={}))])[1] == {}
    # cooler stamps a wall-clock creation date: left in, every balanced matrix would get a new object id
    stamped = dict(cis_only=True, trans_only=False, ignore_diags=2, mad_max=5, min_nnz=10, min_count=0, tol=1e-5, max_iters=200,
                   rescale_marginals=True, chunksize=73, weight='weight')
    files = [rebalance.run(StepContext(tmp_path / n, tmp_path, 1, {}), {'matrix': [matrix]}, stamped).files['matrix'] for n in ('a', 'b')]
    assert sha256_file(files[0]) == sha256_file(files[1])


def test_rebalance_uses_the_allotted_processes_and_preserves_weight_bits(tmp_path, monkeypatch):
    path = toy_cool(tmp_path / 'matrix.cool', lambda i, j: 0 if i == 0 or j == 0 else 10 + (3 * i + j) % 17)
    matrix = StepInput('toy', 'matrix', path, None, dict(sample='s', condition='c', reference={'assembly': 'toy'}))
    params = {key: spec['default'] for key, spec in rebalance.spec['params'].items()}
    params.update(chunksize=73, weight='custom')
    balance = cooler.balance_cooler
    before = {child.pid for child in active_children()}
    workers = []

    def observe_workers(*args, **kwargs):
        result = balance(*args, **kwargs)
        workers.append(len({child.pid for child in active_children()} - before))
        return result

    monkeypatch.setattr(cooler, 'balance_cooler', observe_workers)
    files = []
    for nproc in (1, 4):
        ctx = StepContext(tmp_path / str(nproc), tmp_path, nproc, {})
        files.append(rebalance.run(ctx, {'matrix': [matrix]}, params).files['matrix'])
    assert workers == [0, 4]
    weights = [cooler.Cooler(str(path)).bins()['custom'][:].to_numpy() for path in files]
    assert np.isnan(weights[0]).any() and np.isfinite(weights[0]).any()
    np.testing.assert_array_equal(weights[0].view('u8'), weights[1].view('u8'))


FILTERS = dict(mad_max=5, ignore_diags=2, min_nnz=3, min_count=0, tol=1e-5)
MERGE = dict(chunksize=73)


def replicate(tmp_path, name, shift, **recorded):
    path = toy_cool(tmp_path / f'{name}.cool', lambda i, j: 10 + (3 * i + j + shift) % 17 + (40 if (i < 20) == (j < 20) else 0))
    weights = {'weight': dict(FILTERS, **recorded)} if recorded else {}
    return StepInput(name, 'matrix', path, None, dict(sample=name, condition='c', reference={'assembly': 'toy'}, weights=weights))


def balanced_alone(clr, **settings):
    return cooler.balance_cooler(clr, **dict(FILTERS, rescale_marginals=True, max_iters=2000, **settings), chunksize=73)[0]


def pooled(root, name, reps, **params):
    """The pooled-reference route: the replicates merged (counts only), then rebalanced with the replicates as `like`."""
    raw = merge.run(StepContext(root / name / 'merge', root, 1, {}), {'matrices': reps}, dict(MERGE))
    raw_matrix = StepInput('pool', 'matrix', raw.files['matrix'], None, raw.facts['matrix'])
    settings = {k: v['default'] for k, v in rebalance.spec['params'].items() if 'default' in v}
    settings.update(dict(max_iters=2000, chunksize=73, inherit_contacts=True), **params)
    return rebalance.run(StepContext(root / name / 'balance', root, 1, {}), {'matrix': [raw_matrix], 'like': reps}, settings)


def test_a_pool_is_balanced_on_the_contacts_its_replicates_were_and_replicates_that_balanced_differently_stop_it_naming_who_holds_which(tmp_path):
    for k, recorded in enumerate([dict(cis_only=True, trans_only=False), dict(cis_only=False, trans_only=True)]):
        root = tmp_path / f'rec{k}'
        root.mkdir()
        reps = [replicate(root, 'r1', 0, **recorded), replicate(root, 'r2', 5, **recorded)]
        done = pooled(root, 'pool', reps)                                # the pool asked for the genome-wide default
        used = done.facts['matrix']['balance_parameters']
        assert (used['cis_only'], used['trans_only']) == (recorded['cis_only'], recorded['trans_only'])
        assert {key: done.stats['effective_params'][key] for key in recorded} == recorded
        merged = cooler.Cooler(str(done.files['matrix']))
        np.testing.assert_array_equal(merged.bins()['weight'][:].to_numpy().view('u8'), balanced_alone(merged, **recorded).view('u8'))
        other = dict(cis_only=not recorded['cis_only'] and not recorded['trans_only'], trans_only=False)
        assert not np.allclose(merged.bins()['weight'][:], balanced_alone(merged, **other), equal_nan=True)
    # replicates that balanced differently stop the pool and name who holds which
    root = tmp_path / 'differ'
    root.mkdir()
    differ = [replicate(root, 'Untreated_R1', 0, cis_only=True), replicate(root, 'Untreated_R2', 5, cis_only=False)]
    with pytest.raises(ValueError, match=r'cis_only.*Untreated_R1: True.*Untreated_R2: False'):
        pooled(root, 'pool', differ)
    # an explicit setting the replicates do not record is kept; a depth draw keeps its own contacts even when its source records others
    same = [replicate(root, 'r1', 0, cis_only=False), replicate(root, 'r2', 5, cis_only=False)]
    done = pooled(root, 'same', same, trans_only=False, cis_only=False)
    assert done.facts['matrix']['balance_parameters']['trans_only'] is False and 'trans_only' not in done.facts['matrix']['balance_like']['inherited']
    (root / 'own').mkdir()
    one = replicate(root / 'own', 'r1', 0, cis_only=False)
    done = pooled(root / 'own', 'one', [one], inherit_contacts=False, cis_only=True)
    assert 'cis_only' not in done.stats.get('effective_params', {}) and done.facts['matrix']['balance_parameters']['cis_only'] is True


def merged_pair(tmp_path, name, **params):
    reps = [replicate(tmp_path, f'{name}a', 0), replicate(tmp_path, f'{name}b', 5)]
    return merge.run(StepContext(tmp_path / name, tmp_path, 1, {}), {'matrices': reps}, dict(MERGE, **params))


def test_a_merge_only_merges_it_has_no_balance_parameters_and_records_the_labels_it_took_from_the_members(tmp_path):
    spec = shipped().operators['merge_replicates'].spec
    assert not {'rebalance', 'weight', 'max_iters', 'mad_max', 'cis_only', 'tol'} & set(spec['params']) and 'like' not in spec['inputs']
    done = merged_pair(tmp_path, 'raw', sample=None, condition=None)
    assert set(done.stats['effective_params']) == {'sample', 'condition'}      # the labels it took
    assert 'unused_params' not in done.stats and not {'weights', 'balance_parameters'} & set(done.facts['matrix'])
    assert 'weight' not in cooler.Cooler(str(done.files['matrix'])).bins().columns


def test_a_pooled_balance_that_does_not_converge_keeps_its_final_weights_and_says_so(tmp_path):
    """D114 for the pool (wrap-up D122): a pooled rebalance that does not converge keeps the final weights, as
    cooler's store_final does, records converged false and names the pool in a Data: line; it used to raise."""
    reps = [replicate(tmp_path, 'slowa', 0), replicate(tmp_path, 'slowb', 5)]
    slow = pooled(tmp_path, 'slow', reps, tol=1e-30, max_iters=1)
    [note] = slow.stats['data_notes']
    assert 'did not converge after 1 iterations' in note
    converged = slow.facts['matrix']['weights']['weight']['converged']
    assert converged is False or False in converged
    assert np.isfinite(cooler.Cooler(str(slow.files['matrix'])).bins()['weight'][:]).any()

# ---- a draw too shallow to balance --------------------------------------------------------------------------------

def cis_draw(path, deep_beta):
    """A chromosome-cis draw of two chromosomes: alpha deep; beta deep or only a handful of pixels (every bin filtered)."""
    def count(i, j):
        if (i < 20) != (j < 20):
            return 0
        return 10 + (3 * i + j) % 17 if i < 20 or deep_beta or (i + j) % 40 == 0 else 0
    toy_cool(path, count)
    facts = {'sample': 'S', 'condition': 'C', 'reference': {'assembly': 'toy'}, 'binning': {'bin_size': 10000},
             'sampling': {'scope': 'chromosome_cis', 'seed': 0}}
    return StepInput(path.stem, 'matrix', path, None, facts)


def test_a_draw_that_cannot_be_balanced_is_a_limit_of_the_data_naming_the_chromosome_and_a_chromosome_not_analysed_does_not_cause_it(tmp_path):
    defaults = {k: v['default'] for k, v in rebalance.spec['params'].items() if 'default' in v}

    def run(matrix, name, **extra):
        ctx = StepContext(tmp_path / name, tmp_path, 1, {}, 'test')
        ctx.staging.mkdir(parents=True)
        return rebalance.run(ctx, {'matrix': [matrix], 'like': []}, dict(defaults, **{'max_iters': 2000, **extra}))
    # a cis draw asked genome-wide (the leaked default) is balanced per chromosome: a block-diagonal matrix never converges genome-wide
    deep = cis_draw(tmp_path / 'deep.cool', deep_beta=True)
    out = run(deep, 'ok', cis_only=False)
    assert out.stats['effective_params']['cis_only'] is True and out.facts['matrix']['weights']['weight']['converged'] is True
    from hicagent.result_rows import library_settings        # every setting the job wrote is registered, so the method notes can read it
    library_settings([dict(id='r', operator='rebalance_matrix', spec=rebalance.spec)], [dict(id='r', status='completed', settings=out.stats['settings'])])
    shallow = cis_draw(tmp_path / 'shallow.cool', deep_beta=False)
    out = run(shallow, 'default-scope')
    weights = cooler.Cooler(str(out.files['matrix'])).bins()[:]
    assert weights.loc[weights.chrom.eq('alpha'), 'weight'].notna().any()
    assert weights.loc[weights.chrom.eq('beta'), 'weight'].isna().all()
    assert any('beta' in note and 'filtered out' in note for note in out.stats['data_notes'])
    # a named scope skips the empty chromosome the same way, and says the call named it
    out = run(shallow, 'shallow', chroms=['alpha', 'beta'])
    assert any('beta' in note and 'the call named it' in note for note in out.stats['data_notes'])
    with pytest.raises(Exception) as caught:
        run(shallow, 'shallow-only-beta', chroms=['beta'])
    assert getattr(caught.value, 'data_unavailable', False) and 'beta' in str(caught.value)              # a limit of the data naming the chromosome
    # D114: a balance that did not converge keeps its final weights (cooler store_final) and says so
    slow = run(deep, 'one-iteration', cis_only=True, tol=1e-30, max_iters=1)
    [note] = slow.stats['data_notes']
    assert 'did not converge after 1 iterations' in note and 'seed 0' in note and 'alpha' in note
    assert False in slow.facts['matrix']['weights']['weight']['converged']
    assert np.isfinite(cooler.Cooler(str(slow.files['matrix'])).bins()['weight'][:]).any()
    # beta is not analysed: balanced on alpha alone, beta keeps NaN weights and is marked not analysed
    out = run(shallow, 'alpha-only', cis_only=True, chroms=['alpha'])
    weights = cooler.Cooler(str(out.files['matrix'])).bins()[:]
    assert weights.loc[weights.chrom.eq('alpha'), 'weight'].notna().any() and weights.loc[weights.chrom.eq('beta'), 'weight'].isna().all()
    status = pd.read_parquet(next((tmp_path / 'alpha-only').rglob('balance_status.parquet')))
    assert dict(zip(status.chrom, status.analysed)) == {'alpha': True, 'beta': False}
    # the same-depth draw of only the analysed chromosomes leaves the others empty
    reference = StepInput('r', 'matrix', shallow.path, None, shallow.facts)
    ctx = StepContext(tmp_path / 'draw', tmp_path, 1, {}, 'test')
    ctx.staging.mkdir(parents=True)
    params = dict({k: v['default'] for k, v in LIB.operators['downsample_matrix'].spec['params'].items() if 'default' in v}, chroms=['alpha'])
    drawn = LIB.operators['downsample_matrix'].run(ctx, {'matrix': [StepInput('s', 'matrix', deep.path, None, deep.facts)], 'reference': [reference]}, params)
    sampled = cooler.Cooler(str(drawn.files['matrix']))
    pix, chrom = sampled.pixels()[:], sampled.bins()['chrom'][:].to_numpy()
    assert len(pix) and set(chrom[pix.bin1_id]) == {'alpha'} and set(pd.read_parquet(drawn.files['draws']).region_id) == {'alpha'}


def test_trust_names_the_scope_and_iteration_cap_of_retained_rebalance_weights(tmp_path):
    from hicagent.library.load import module_at
    from tests.helpers.library import SET

    # Both chromosomes are in the matrix, but this genome-wide fit uses only chr1.
    matrix = obj(make_cool(tmp_path / 'input.cool'), name='needs_rebalance')
    params = {k: v['default'] for k, v in rebalance.spec['params'].items() if 'default' in v}
    params.update(chroms=['chr1'], cis_only=False, tol=1e-30, max_iters=1)
    ctx = StepContext(tmp_path / 'rebalance', tmp_path, 1, {}, 'test')
    ctx.staging.mkdir()
    result = rebalance.run(ctx, {'matrix': [matrix], 'like': []}, params)
    assert result.facts['matrix']['weights']['weight']['converged'] is False
    weights = cooler.Cooler(str(result.files['matrix'])).bins()[:]
    assert weights.loc[weights.chrom.eq('chr1'), 'weight'].notna().any()
    assert weights.loc[weights.chrom.eq('chr2'), 'weight'].isna().all()

    cards = module_at(SET / 'tools/cards.py')
    receipt = {'dataset_notes': result.stats['data_notes']}
    [line] = cards._balance_lines(receipt)
    assert 'needs_rebalance' in line and 'chr1' in line and 'chr2' not in line
    assert 'did not converge after 1 iterations' in line and '50000 bp' in line
