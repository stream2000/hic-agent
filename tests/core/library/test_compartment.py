"""C-LIB-1 compartment family (compartment-stratified-domains), on synthetic maps and tables.

E1 axis default and orientation, compartment strength (shared and own grouping, cis and trans) against the
definition, the reference classes and the integer >70% rule, domain O/E against a hand-computed expected,
domain readouts, CustardPy product identity, and pileups identical for any number of cores."""
import json
from pathlib import Path
from types import SimpleNamespace

import cooler
import numpy as np
import pandas as pd
import pytest
import yaml
from scipy import stats

from hicagent.checks import run_check
from hicagent.schema import StepContext, StepInput
from tests.helpers.library import (SET, SYNTH1, context, defaults, matrix_input, operator_module, shipped, table_input,
                                   write_cooler)

BIN = 100000


# ---- E1 axis and orientation ---------------------------------------------------------------------------------

def axis_map(path):
    """chrA of synth1 (the bundled GC table) at 100 kb: a strong difference between the two arms and a weaker
    pattern that follows GC. Per whole chromosome E1 is the arm difference and E2 the A/B axis (GC)."""
    gc = pd.read_parquet(SYNTH1 / 'gc.100000.parquet')
    gc = gc[gc.chrom == 'chrA'].sort_values('start').reset_index(drop=True)
    g = ((gc.GC - gc.GC.mean()) / gc.GC.std()).clip(-2, 2).to_numpy()
    h = np.where(gc.start.to_numpy() < 8000000, 1.0, -1.0)
    return write_cooler(path, {'chrA': len(gc)}, lambda i, j, b: 300 / (1 + (j - i)) * (1 + 0.6 * h[i] * h[j]) * (1 + 0.4 * g[i] * g[j]))


def call_compartments(lib, tmp, path, name, **params):
    values = defaults(lib, 'compartment_call', **{'view': 'chrom', 'chroms': ['chrA'], **params})
    references = {'synth1': {'gc': {BIN: SYNTH1 / 'gc.100000.parquet'}, 'arms': SYNTH1 / 'arms.tsv'}}
    ctx = context(tmp, name, references=references)
    return lib.operators['compartment_call'].run(ctx, {'matrix': [matrix_input(path, chroms=[['chrA', 20000000]])]}, values)


def test_e1_is_the_default_axis_and_axis_gc_swaps_the_gc_eigenvector_in(tmp_path):
    lib = shipped()
    path = axis_map(tmp_path / 'axis.mcool')
    default = call_compartments(lib, tmp_path, path, 'e1', e1_on_mismatch='keep')
    r = default.facts['track']['gc_correlation']['chrA']
    assert abs(r['E2']) > abs(r['E1']) and r['E2'] > .8                       # E1 follows the arms, E2 follows GC
    assert default.facts['track']['eigvec_index'] == {'chrA': 1} and 'axis' not in default.facts['track']
    gc = call_compartments(lib, tmp_path, path, 'gc', axis='gc')
    assert gc.facts['track']['eigvec_index'] == {'chrA': 2} and gc.facts['track']['axis'] == 'gc'
    before, after = pd.read_parquet(default.files['track']), pd.read_parquet(gc.files['track'])
    np.testing.assert_allclose(after.E1, np.sign(r['E2']) * before.E2, equal_nan=True)
    np.testing.assert_allclose(after.E2, before.E1, equal_nan=True)
    assert gc.stats['n_axis_switched_regions'] == 1 and gc.stats['n_e2_stronger_regions'] == 0
    # per arm E1 is already the GC axis: gc keeps it; the axis rules refuse what they cannot honour
    arms = call_compartments(lib, tmp_path, path, 'arms', axis='gc', view='arms')
    assert set(arms.facts['track']['eigvec_index'].values()) == {1}
    with pytest.raises(ValueError, match='allows only axis=E1'):
        call_compartments(lib, tmp_path, path, 'product', backend='custardpy_product', axis='gc')
    with pytest.raises(ValueError, match='axis must be one of'):
        call_compartments(lib, tmp_path, path, 'bad', axis='E2')


def test_orientation_is_checked_after_every_call_and_e2_stronger_than_e1_is_a_mismatch(tmp_path):
    lib = shipped()
    assert lib.operators['compartment_call'].spec['checks'] == [{'check': 'pc1_orientation', 'on': ['track'], 'after': True}]
    # the check reads gc_correlation by magnitude: E2 stronger than E1 (either sign) is a mismatch, a tie is not
    correlations = {'e2_stronger': {'E1': .1, 'E2': .9}, 'e2_stronger_negative': {'E1': .1, 'E2': -.9},
                    'e1_stronger': {'E1': .5, 'E2': -.4}, 'equal': {'E1': .5, 'E2': .5}, 'missing_e2': {'E1': .2, 'E2': None},
                    'unknown': {'E1': None, 'E2': .2}, 'zero': {'E1': 0., 'E2': .0}, 'negative': {'E1': -.3, 'E2': .1}}
    store = SimpleNamespace(get=lambda oid: {'facts': {'gc_correlation': {'value': correlations, 'source': 'engine'},
                                                        'sample': {'value': 'S1', 'source': 'engine'}}})
    result = run_check(lib, 'pc1_orientation', {'track': ['t']}, {}, store)
    got = {v['unit'].split(' × ')[1]: v['result'] for v in result['verdicts']}
    assert got == {'e2_stronger': 'mismatch', 'e2_stronger_negative': 'mismatch', 'e1_stronger': 'pass', 'equal': 'pass',
                   'missing_e2': 'pass', 'unknown': 'unchecked', 'zero': 'mismatch', 'negative': 'mismatch'}
    # the orientation table of real calls says which axis each track used and which regions have E2 stronger
    path = axis_map(tmp_path / 'axis.mcool')
    tracks = []
    for name, axis in (('e1', 'E1'), ('gc', 'gc')):
        out = call_compartments(lib, tmp_path, path, name, axis=axis)
        tracks.append(table_input(out.files['track'], 'pc1_track', name, sample=name, condition='Control',
                                  **{k: out.facts['track'][k] for k in ('gc_correlation', 'eigvec_index')}))
    table = pd.read_parquet(lib.operators['compartment_orientation'].run(
        context(tmp_path, 'orientation'), {'tracks': tracks}, {'depth_seed': None}).files['orientation']).set_index('sample')
    assert table.loc['e1', ['axis_index', 'e2_stronger']].tolist() == [1, True]
    assert table.loc['gc', ['axis_index', 'e2_stronger']].tolist() == [2, False]


def test_e1_is_withheld_where_it_is_not_the_gc_axis_and_the_run_goes_on_saying_so(tmp_path):
    """B5 (coordinator 11-20, decision c): a region whose E1 is not the GC axis gets E1 = NaN, the region is named with
    both correlations and the reason, the check does not stop the run, and accepting it keeps E1 there."""
    from hicagent.checks import accepted_lines
    lib = shipped()
    path = axis_map(tmp_path / 'axis.mcool')
    withheld = call_compartments(lib, tmp_path, path, 'withhold')
    kept = call_compartments(lib, tmp_path, path, 'keep', e1_on_mismatch='keep')
    w, k = pd.read_parquet(withheld.files['track']), pd.read_parquet(kept.files['track'])
    assert w.E1.isna().all() and k.E1.notna().any()                            # E1 left out of the one region, chrA
    np.testing.assert_allclose(w.E2, k.E2, equal_nan=True)                     # E2 is kept: "look at E2"
    record = withheld.facts['track']['e1_withheld']['chrA']
    r = withheld.facts['track']['gc_correlation']['chrA']
    assert (record['r_e1_gc'], record['r_e2_gc']) == (r['E1'], r['E2']) and 'E2' in record['reason']
    assert 'e1_withheld' not in kept.facts['track'] and withheld.stats['n_e1_withheld_regions'] == 1
    # arms: E1 is the GC axis in every arm, nothing is withheld
    arms = call_compartments(lib, tmp_path, path, 'arms', view='arms')
    assert 'e1_withheld' not in arms.facts['track'] and pd.read_parquet(arms.files['track']).E1.notna().any()
    # the check says the withheld region and does not stop; the kept one is a mismatch (accepted as before)
    facts = {'withhold': withheld.facts['track'], 'keep': kept.facts['track']}
    store = SimpleNamespace(get=lambda oid: {'facts': {k: {'value': v, 'source': 'engine'} for k, v in facts[oid].items()}})
    said = run_check(lib, 'pc1_orientation', {'track': ['withhold']}, {}, store)
    assert said['result'] != 'mismatch' and [v['result'] for v in said['verdicts']] == ['withheld']
    assert run_check(lib, 'pc1_orientation', {'track': ['keep']}, {}, store)['result'] == 'mismatch'
    from hicagent.checks import withheld_detail
    row = {**said, 'withheld_detail': withheld_detail(said, lib.checks['pc1_orientation'].manifest)}
    [top] = [line for line in accepted_lines([row]) if line.startswith('- ')]
    assert 'chrA' in top and 'accept=["pc1_orientation"]' in top and 'E2' in top
    with pytest.raises(ValueError, match='e1_on_mismatch must be one of'):
        call_compartments(lib, tmp_path, path, 'bad', e1_on_mismatch='stop')


def test_accepting_pc1_orientation_keeps_e1_on_the_steps_that_place_it(tmp_path):
    """check.yaml if_accepted_params: accept=["pc1_orientation"] compiles compartment_call with e1_on_mismatch=keep,
    a distinct step (reuse key) from the default withhold; steps that do not place the check are unchanged."""
    from hicagent import open_workspace
    from hicagent.compiler import compile_query
    from hicagent.composing import generate, request_of
    from tests.helpers.engine import toy_registry
    ws = open_workspace('toy', root=tmp_path / 'ws', registry_dir=toy_registry(tmp_path))
    lib = ws.library()
    query = generate(lib, request_of(['compartment_sign']))['flow']

    def calls(accept):
        compiled = compile_query(lib, ws.dataset, ws.store, query, {}, accept=accept)
        assert not compiled['errors'], compiled['errors']
        return {s['params'].get('e1_on_mismatch') for s in compiled['steps'] if s.get('operator') == 'compartment_call'}, \
            [s['params'] for s in compiled['steps'] if s.get('operator') != 'compartment_call']
    (default, others), (accepted, others_accepted) = calls([]), calls(['pc1_orientation'])
    assert default == {'withhold'} and accepted == {'keep'} and others == others_accepted


# ---- compartment strength ------------------------------------------------------------------------------------

def checkerboard_map(path, amplitude, trans_amplitude=None, bins=24, seed=4):
    """Two chromosomes with the same A/B bin pattern (s = +-1): count = 1000/(1+d) (1 + a s_i s_j) in cis and
    300 (1 + t s_i s_j) between chromosomes. Returns the map and the E1 track (s with a distinct magnitude per bin)."""
    rng = np.random.default_rng(seed)
    s = rng.permutation(np.r_[np.ones(bins // 2), -np.ones(bins // 2)])
    e1 = s * (1 + rng.uniform(0, 1, bins))
    trans_amplitude = amplitude if trans_amplitude is None else trans_amplitude

    def counts(i, j, b):
        si, sj = np.tile(s, 2)[i], np.tile(s, 2)[j]
        same = b.chrom.cat.codes.to_numpy()[i] == b.chrom.cat.codes.to_numpy()[j]
        return np.where(same, 1000 / (1 + np.abs(j - i)) * (1 + amplitude * si * sj), 300 * (1 + trans_amplitude * si * sj))
    write_cooler(path, {'chrA': bins, 'chrB': bins}, counts)
    track = pd.concat([pd.DataFrame({'chrom': c, 'start': np.arange(bins) * BIN, 'end': (np.arange(bins) + 1) * BIN, 'E1': e1, 'E2': 0.})
                       for c in ('chrA', 'chrB')], ignore_index=True)
    track.to_parquet(Path(path).with_suffix('.track.parquet'))
    return Path(path).with_suffix('.track.parquet')


def strengths(lib, tmp, name, amplitude, trans_amplitude=None, **params):
    """(cis strength, trans strength, own-grouping strength, metrics table of the cis saddle) of a checkerboard map."""
    path = Path(tmp) / f'{name}.mcool'
    track = checkerboard_map(path, amplitude, trans_amplitude)
    matrix = matrix_input(path, sample=name, chroms=[['chrA', 2400000], ['chrB', 2400000]])
    reference = table_input(track, 'pc1_track', 'ref', sample=name, members=[name])
    saddle = dict(n_groups=6, corner_bins=1, view='chrom', chroms=['chrA', 'chrB'], **params)
    out = {}
    for kind in ('cis', 'trans'):
        expected = lib.operators['expected'].run(context(tmp, f'{name}-exp-{kind}'), {'matrix': [matrix]},
                                                 defaults(lib, 'expected', contact_type=kind, chroms=['chrA', 'chrB']))
        e = StepInput(f'e-{kind}', 'expected_table', expected.files['expected'], None, {'contact_type': kind})
        for grouping in ('shared', 'own') if kind == 'cis' else ('shared',):
            done = lib.operators['saddle'].run(context(tmp, f'{name}-{kind}-{grouping}'), {
                'matrix': [matrix], 'expected': [e], 'reference_track': [reference]},
                defaults(lib, 'saddle', contact_type=kind, grouping=grouping, **saddle))
            out[kind, grouping] = pd.read_parquet(done.files['metrics']).set_index('metric').value
            if (kind, grouping) == ('cis', 'shared'):
                out['cells'] = pd.read_parquet(done.files['cells'])
    return out


def test_compartment_strength_rises_with_the_planted_checkerboard_and_is_the_definition(tmp_path):
    lib = shipped()
    weak, strong, none = (strengths(lib, tmp_path, n, a) for n, a in (('weak', 0.2), ('strong', 0.8), ('none', 0.0)))
    cis = lambda m: m['cis', 'shared']['compartment_strength']
    assert cis(strong) > cis(weak) > cis(none)
    assert cis(none) == pytest.approx(1.0, abs=0.1) and cis(strong) > 1.5
    # strength = (AA + BB) / (AB + BA) over the extreme groups of the O/E, recomputed from the delivered cells
    cells = strong['cells'].set_index(['group_i', 'group_j'])
    last = int(cells.index.get_level_values(0).max()) - 1          # the first and last groups are out of range
    inside = lambda i, j: cells.loc[(i, j)]
    aa, bb, ab, ba = inside(last, last), inside(1, 1), inside(last, 1), inside(1, last)
    by_hand = ((aa['sum'] + bb['sum']) / (aa['count'] + bb['count'])) / ((ab['sum'] + ba['sum']) / (ab['count'] + ba['count']))
    assert by_hand == pytest.approx(cis(strong), rel=1e-6)
    # a sample grouped by its own E1 (here the same track) reads the same strength, under its own metric name
    assert strong['cis', 'own']['compartment_strength_own_e1'] == pytest.approx(cis(strong))


def test_trans_strength_follows_the_checkerboard_between_chromosomes_not_within_them(tmp_path):
    lib = shipped()
    a = strengths(lib, tmp_path, 'cis-only', amplitude=0.8, trans_amplitude=0.0)
    b = strengths(lib, tmp_path, 'trans-too', amplitude=0.0, trans_amplitude=0.8)
    trans = lambda m: m['trans', 'shared']['compartment_strength_trans']
    assert trans(a) == pytest.approx(1.0, abs=0.1) and trans(b) > 1.5
    assert a['cis', 'shared']['compartment_strength'] > 1.5
    assert b['cis', 'shared']['compartment_strength'] == pytest.approx(1.0, abs=0.1)
