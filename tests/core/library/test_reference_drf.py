"""C-LIB-3 reference DRF chain (reference-drf-segments): DRF numerics on cooler and Juicer dense maps, independent-unit
screening, profiles aligned on both sides with half-open transitions, and the Fig. 7e similarity definitions."""
import gzip
from pathlib import Path
from types import SimpleNamespace

import cooler
import numpy as np
import pandas as pd
import pytest
import yaml
from scipy.ndimage import median_filter
from scipy.sparse import csr_matrix
from scipy.spatial.distance import cosine as scipy_cosine
from scipy.stats import t

from hicagent.compiler import compile_query
from hicagent.dataset import Dataset
from hicagent.schema import StepContext, StepInput
from hicagent.workspace.store import Store
from tests.helpers.engine import toy_workspace
from tests.helpers.library import operator_module

drf = operator_module('reference_drf')
relations = operator_module('reference_drf_relations')
grouping = operator_module('reference_drf_grouping')
profile = operator_module('reference_drf_profiles')
similarity = cosine_op = operator_module('reference_drf_cosine')
common = operator_module('_common')

RES = 10
N = 40
SAMPLES = ['ref', 'a', 'b', 'c', 'd']


def toy(seed):
    rng = np.random.default_rng(seed)
    d = np.abs(np.subtract.outer(np.arange(N), np.arange(N)))
    mat = (1 + 4 * rng.random((N, N))) / (1 + d)
    return (mat + mat.T) / 2


def write_dense(path, mat):
    starts = np.arange(len(mat)) * RES
    with gzip.open(path, 'wt') as handle:
        pd.DataFrame(mat, index=starts, columns=starts).to_csv(handle, sep='\t')


def dense_set(tmp_path, samples=SAMPLES, norm='VC_SQRT'):
    sizes = {'chrT': N * RES}
    raw = {}
    for k, name in enumerate(samples):
        folder = tmp_path / name / 'Matrix' / 'intrachromosomal' / str(RES)
        folder.mkdir(parents=True)
        path = folder / f'observed.{norm}.chrT.matrix.gz'
        write_dense(path, toy(k))
        stat = path.stat()
        raw[name] = {'condition': name, 'replicate': None, 'files': {'juicer_dense': {'normalization': norm, 'what': 'observed',
            'resolutions': {RES: {'chromsizes': sizes, 'files': {'chrT': {'path': str(path), 'size': stat.st_size,
                                                                          'mtime_ns': stat.st_mtime_ns, 'sha256': f'{k + 1:064x}'}}}}}}}
    (tmp_path / 'toy.yaml').write_text(yaml.safe_dump({'assembly': 'synth', 'samples': raw,
                                                       'conditions': {s: {'members': [s]} for s in samples}}))
    dataset, store = Dataset('toy', tmp_path), Store(tmp_path / 'ws')
    objects = {}
    for name in samples:
        ids = dataset.select({'select': {'conditions': [name], 'bin_size': RES}}, {}, store)
        objects[name] = store.resolve(ids[0])
    return objects


def ctx_for(tmp_path, name="out"):
    ctx = StepContext(tmp_path / name, tmp_path, 1, {}, name)
    ctx.staging.mkdir()
    return ctx


def _tiles():
    for smooth, chunk in [(1, 1), (3, 1), (3, 7), (5, 4)]:
        rng = np.random.default_rng(209)
        a, b = rng.integers(0, 100, (31, 31)), rng.integers(0, 100, (31, 31))
        a, b = (a + a.T).astype(float), (b + b.T).astype(float)
        a *= 1e7 / a.sum()
        b *= 1e7 / b.sum()
        m = median_filter(np.log1p(a) - median_filter(np.log1p(b), smooth), smooth)
        expected_down, expected_up = np.zeros(31), np.zeros(31)
        for i in range(5, 26):
            expected_down[i] = m[i + 3:i + 6, i].mean()
            expected_up[i] = m[i, i - 5:i - 2].mean()
        down, up, valid = drf.drf_values(csr_matrix(a), csr_matrix(b), 1, [2, 5], smooth, chunk)
        np.testing.assert_allclose(down, expected_down, atol=1e-14)
        np.testing.assert_allclose(up, expected_up, atol=1e-14)
        np.testing.assert_array_equal(np.flatnonzero(valid), np.arange(5, 26))


def _profiles():
    seg=pd.DataFrame([dict(chrom='chrQ',start=20,end=40,condition='chosen',segment_id='s')])
    trans=pd.DataFrame([dict(chrom='chrQ',start=40,end=50,transition_position=40,left_label='A',right_label='B')])
    paired=relations.relations(seg,trans,0)
    assert paired.relation.tolist()==['unmatched_overlap','nearest']
    assert relations.relations(seg,trans,1).relation.tolist()==['overlap','nearest']
    table=pd.DataFrame({'chrom':['chrQ']*5,'start':np.arange(0,50,10),'end':np.arange(10,60,10),'E1':[-2,-1,0,1,2]})
    frame=profile.local_profiles(seg,[('sample-z','chosen','pc1',table,'E1',None)],2,10,['sample-z'])
    np.testing.assert_array_equal(frame.offset_bp,[-20,-10,0,10,20])
    np.testing.assert_allclose(frame.value,[ -1,0,1,2,np.nan],equal_nan=True)


def _cosine_patterns():
    assert similarity.cosine(np.array([1,2,3]),np.array([-2,-4,-6]))[0]==pytest.approx(-1)
    assert similarity.cosine(np.array([1,2,3]),np.array([2,4,6]))[0]==pytest.approx(1)
    assert np.isnan(similarity.cosine(np.zeros(3),np.ones(3))[0])
    pairs=pd.DataFrame([dict(level='sample',segment_id='s',sample_a=a,sample_b=b,cosine=c)
        for a,b,c in [('u','v',1),('u','w',-1),('v','w',-1)]])
    groups=grouping.cluster_pairs(pairs,[2]).set_index('sample')
    assert groups.loc['u','cluster']==groups.loc['v','cluster']!=groups.loc['w','cluster']


def test_the_selected_segment_cosine_excludes_the_flanking_pixels(tmp_path):
    from scipy.spatial.distance import cosine as scipy_cosine
    bins=pd.DataFrame({'chrom':'chrQ','start':np.arange(6)*10,'end':(np.arange(6)+1)*10})
    ref=np.ones((6,6)); a=ref.copy(); b=ref.copy()
    a[2:4,2:4]=[[4,2],[2,3]]; b[2:4,2:4]=[[8,2],[2,3]]
    b[:2,:2]=[[60,30],[30,40]]  # flanking contacts change the window reading
    objects=[]
    i,j=np.triu_indices(6)
    for sample,matrix in [('reference',ref),('alpha',a),('beta',b)]:
        p=tmp_path/(sample+'.cool')
        cooler.create_cooler(str(p),bins,pd.DataFrame({'bin1_id':i,'bin2_id':j,'count':matrix[i,j]}))
        objects.append(StepInput(sample,'matrix',p,None,dict(sample=sample,condition='Q')))
    seg=tmp_path/'segments.parquet'
    pd.DataFrame([dict(chrom='chrQ',start=20,end=40,condition='Q',segment_id='chosen')]).to_parquet(seg)
    member=tmp_path/'membership.parquet'
    pd.DataFrame({'sample':['alpha','beta'],'interval_included':True}).to_parquet(member)
    inputs={'segments':[StepInput('s','metric_table',seg,None,{'selection_samples':['alpha','beta']})],
            'reference_matrix':[objects[0]],'matrices':objects[1:],
            'membership':[StepInput('n','metric_table',member,None,{})]}
    readings={}
    for geometry in ('segment','center_window'):
        ctx=StepContext(tmp_path/geometry,tmp_path,1,{},geometry);ctx.staging.mkdir()
        result=similarity.run(ctx,inputs,dict(cosine_geometry=geometry,cosine_flank_bp=30,median_size=1,weight=False,rpm_target=1e7,similarity='cosine',similarity_samples=[],similarity_labels={}))
        readings[geometry]=pd.read_parquet(result.files['pairs']).iloc[0]
    exact=readings['segment']
    assert (exact.start,exact.end,exact.n_pixels)==(20,40,4)
    def relative(matrix):
        return np.log1p(matrix*1e7/matrix.sum())-np.log1p(ref*1e7/ref.sum())
    expected=1-scipy_cosine(relative(a)[2:4,2:4].ravel(),relative(b)[2:4,2:4].ravel())
    assert exact.cosine==pytest.approx(expected)
    assert readings['center_window'].n_pixels==36
    assert exact.cosine!=pytest.approx(readings['center_window'].cosine)


def _cis_normalization(tmp_path):
    bins=pd.DataFrame({'chrom':['chrQ']*5,'start':np.arange(5)*10,'end':(np.arange(5)+1)*10,
                       'weight':[1.,1.,np.nan,1.,1.]})
    a,b=np.triu_indices(5)
    path=tmp_path/'matrix.cool'
    cooler.create_cooler(str(path),bins,pd.DataFrame({'bin1_id':a,'bin2_id':b,'count':np.arange(len(a))+1}))
    clr=cooler.Cooler(str(path))
    mat,good,total=drf.load_cis(clr,'chrQ',False,1e7)
    # RPM uses the symmetric matrix, not cooler's stored upper-triangle total.
    expected=clr.matrix(balance=False).fetch('chrQ')
    assert total==expected.sum()
    np.testing.assert_allclose(mat.toarray(),expected*1e7/expected.sum())
    weighted,good,total=drf.load_cis(clr,'chrQ','weight',1e7)
    np.testing.assert_allclose(drf.load_cis(clr,'chrQ',True,1e7)[0].toarray(),weighted.toarray())
    np.testing.assert_array_equal(good,[True,True,False,True,True])
    assert np.isfinite(weighted.data).all()
    empty=tmp_path/'empty.cool'
    cooler.create_cooler(str(empty),bins,pd.DataFrame({'bin1_id':a,'bin2_id':b,'count':np.zeros(len(a),int)}))
    with pytest.raises(ValueError,match='no positive cis contact sum'):
        drf.load_cis(cooler.Cooler(str(empty)),'chrQ',False,1e7)


def test_dense_drf_equals_the_cooler_drf_of_the_same_contacts(tmp_path):
    objects = dense_set(tmp_path)
    bins = pd.DataFrame({'chrom': 'chrT', 'start': np.arange(N) * RES, 'end': (np.arange(N) + 1) * RES})
    i, j = np.triu_indices(N)

    def cool(name, seed):
        path = tmp_path / f'{name}.cool'
        mat = toy(seed)
        cooler.create_cooler(str(path), bins, pd.DataFrame({'bin1_id': i, 'bin2_id': j, 'count': mat[i, j]}), dtypes={'count': float})
        return SimpleNamespace(facts=dict(sample=name, condition=name), uri=str(path), path=path, object_id=name)
    params = dict(median_size=3, rpm_target=1e7, weight=False, endpoint_policy='source_zero', chunk_bins=7, chroms=[],
                  drf_range=[20, 100])
    reference = objects['ref']
    cool_a, cool_ref = cool('a', 1), cool('ref', 0)
    dense = drf.run(ctx_for(tmp_path, 'dense'), {'matrix': [objects['a']], 'reference_matrix': [reference]}, params)
    cool_out = drf.run(ctx_for(tmp_path, 'cool'), {'matrix': [cool_a], 'reference_matrix': [cool_ref]}, params)
    a, b = (pd.read_parquet(o.files['values']) for o in (dense, cool_out))
    assert a.evaluable.sum() > 0
    np.testing.assert_allclose(a.value.to_numpy(), b.value.to_numpy(), rtol=0, atol=1e-12)
    assert dense.stats['unused_params'].keys() == {'weight', 'normalization'}
    with pytest.raises(ValueError, match='no weight column'):
        drf.run(ctx_for(tmp_path, 'w'), {'matrix': [objects['a']], 'reference_matrix': [reference]}, dict(params, weight='weight'))


def test_fig7e_similarity_is_the_correlation_of_the_cosine_matrix_and_keeps_the_plain_cosine(tmp_path):
    objects = dense_set(tmp_path)
    segments = tmp_path / 'segments.parquet'
    pd.DataFrame([dict(chrom='chrT', start=150, end=200, condition='x', segment_id='s1'),
                  dict(chrom='chrT', start=250, end=280, condition='x', segment_id='s2')]).to_parquet(segments)
    member = tmp_path / 'membership.parquet'
    pd.DataFrame({'sample': SAMPLES[1:], 'condition': SAMPLES[1:], 'interval_included': True}).to_parquet(member)
    names = ['d', 'b', 'c', 'a']          # the order asked for, not the order of the inputs
    labels = {'DD': 'd', 'BB': 'b'}
    inputs = {'segments': [StepInput('s', 'metric_table', segments, None, {'selection_samples': ['a']})],
              'reference_matrix': [objects['ref']], 'matrices': [objects[s] for s in SAMPLES[1:]],
              'membership': [StepInput('m', 'metric_table', member, None, {})]}
    params = dict(cosine_geometry='center_window', cosine_flank_bp=50, median_size=1, weight=False, rpm_target=1e7,
                  similarity='cosine_then_pearson', similarity_samples=names, similarity_labels=labels)
    out = cosine_op.run(ctx_for(tmp_path), inputs, params)
    pairs = pd.read_parquet(out.files['pairs'])
    pairs = pairs[pairs.level == 'sample']
    assert pairs.sample_a.drop_duplicates().tolist() == ['d', 'b', 'c']          # in the asked order
    assert set(pairs.label_a) == {'DD', 'BB', 'c'} and set(pairs.label_b) == {'BB', 'c', 'a'}   # an unlabeled sample keeps its name
    assert out.facts['pairs']['similarity_labels'] == {'DD': 'd', 'BB': 'b', 'c': 'c', 'a': 'a'}

    def relative(name):
        raw = toy(SAMPLES.index(name))
        ref = toy(0)
        return np.log1p(raw * 1e7 / raw.sum()) - np.log1p(ref * 1e7 / ref.sum())
    for segment, center in {'s1': 17, 's2': 26}.items():       # centre bin, flank 5 bins
        lo, hi = max(0, center - 5), min(N, center + 5)
        flat = {n: relative(n)[lo:hi, lo:hi].ravel() for n in names}
        csim = pd.DataFrame([[1 - scipy_cosine(flat[x], flat[y]) for y in names] for x in names], index=names, columns=names)
        expected = np.corrcoef(csim.to_numpy().T)       # the authors' csim.corr(): between the columns, over the rows
        part = pairs[pairs.segment_id == segment].set_index(['sample_a', 'sample_b'])
        for (x, y), row in part.iterrows():
            assert row.cosine == pytest.approx(csim.loc[x, y])
            assert row.pearson_of_cosine == pytest.approx(expected[names.index(x), names.index(y)])
            assert row.similarity == pytest.approx(row.pearson_of_cosine)
    again = cosine_op.run(ctx_for(tmp_path, 'plain'), inputs, dict(params, similarity='cosine'))
    plain = pd.read_parquet(again.files['pairs'])
    assert (plain.similarity.fillna(0) == plain.cosine.fillna(0)).all()
    summary = pd.read_parquet(again.files['summary'])
    assert {'label_a', 'label_b', 'median_pearson_of_cosine', 'median_similarity'} <= set(summary.columns)
    with pytest.raises(ValueError, match='similarity_samples'):
        cosine_op.run(ctx_for(tmp_path, 'missing'), inputs, dict(params, similarity_samples=['a', 'nope']))


def test_drf_tiles_equal_the_dense_formula_and_cis_normalization_leaves_invalid_bins_out(tmp_path):
    _tiles()
    _cis_normalization(tmp_path)


def test_profiles_align_on_both_sides_with_half_open_transitions_and_cosine_is_defined_by_pattern():
    _profiles()
    _cosine_patterns()


def hic_only(tmp_path, raw, normalizations=('VC_SQRT', 'KR'), keep_cooler=False):
    """`change` part for the toy registry: every sample gets a .hic (the reference chain's PC1 reads the .hic, D136); without
    keep_cooler it is the only map of the sample, with it the cooler stays beside it for the steps that read one."""
    from hicagent.schema import sha256_file
    for name, sample in raw['samples'].items():
        mcool = sample['files']['mcool'] if keep_cooler else sample['files'].pop('mcool')
        if not keep_cooler:
            sample['files'].pop('features', None)
        path = tmp_path / f'{name}.hic'
        path.write_bytes(name.encode())
        sample['files']['hic'] = {
            'path': str(path), 'sha256': sha256_file(path), 'size': path.stat().st_size, 'mtime_ns': path.stat().st_mtime_ns,
            'resolutions': sorted(mcool['resolutions']), 'normalizations': list(normalizations),
            'chromsizes': next(iter(mcool['resolutions'].values()))['chromsizes']}


def test_a_transition_proximity_request_binds_no_sample_pc1(tmp_path):
    """Reference PC1 transitions need only the reference track: by default the plan computes no sample PC1 and no
    profiles, and names both as switched off by transition_profiles (one compile; the enabled cases are in
    tests/e2e/test_reference_drf_profiles.py)."""
    def group_samples(raw):
        for name, sample in raw['samples'].items():
            sample['table'] = {'group': 'others' if name.startswith('C') else 'cohesin_and_loaders'}
        hic_only(tmp_path, raw)

    ws = toy_workspace(tmp_path, group_samples)
    off = compile_query(ws.library(), ws.dataset, ws.store, 'reference-drf-segments',
                        params={'reference_samples': ['C1'],                                 'measures': ['reference_drf_transition_profiles'],
                                'treated_groups': ['cohesin_and_loaders'], 'comparison_groups': ['others']})
    assert not off['errors'] and not off['needs'], off['errors'] or off['needs']
    assert not any(s['operator'] == 'compartment_call' and s['for_each'] for s in off['steps'])
    assert not any(s['operator'] == 'reference_drf_profiles' for s in off['steps'])
    assert {n: off['not_produced'][n] for n in ('tracks', 'profiles')} == {
        'tracks': ['transition_profiles'], 'profiles': ['transition_profiles']}


def _cool(tmp_path, name, seed, chrom):
    bins = pd.DataFrame({'chrom': chrom, 'start': np.arange(N) * RES, 'end': (np.arange(N) + 1) * RES})
    i, j = np.triu_indices(N)
    path = tmp_path / f'{name}.{chrom}.cool'
    mat = toy(seed)
    cooler.create_cooler(str(path), bins, pd.DataFrame({'bin1_id': i, 'bin2_id': j, 'count': mat[i, j]}), dtypes={'count': float})
    return SimpleNamespace(facts=dict(sample=name, condition=name), uri=str(path), path=path, object_id=f'{name}.{chrom}')


DRF_PARAMS = dict(median_size=3, rpm_target=1e7, weight=False, endpoint_policy='source_zero', chunk_bins=7, chroms=[],
                  drf_range=[20, 100], normalization='VC_SQRT')


def test_maps_that_spell_a_chromosome_differently_are_read_under_their_own_names(tmp_path):
    """A merged reference spelling T against a sample spelling chrT (nakato: 1 against chr1) is one chromosome: the
    job reads each map under its own name and writes the reference's spelling; the numbers equal a one-spelling job."""
    same = drf.run(ctx_for(tmp_path, 'same'), {'matrix': [_cool(tmp_path, 'a', 1, 'chrT')],
                                                'reference_matrix': [_cool(tmp_path, 'ref', 0, 'chrT')]}, DRF_PARAMS)
    for chroms in ([], ['chrT'], ['T']):
        mixed = drf.run(ctx_for(tmp_path, f'mixed{len(chroms)}{"".join(chroms)}'),
                        {'matrix': [_cool(tmp_path, 'a', 1, 'chrT')], 'reference_matrix': [_cool(tmp_path, 'ref', 0, 'T')]},
                        dict(DRF_PARAMS, chroms=chroms))
        a, b = (pd.read_parquet(o.files['values']) for o in (same, mixed))
        assert set(b.chrom) == {'T'} and b.feature_id.str.startswith('T:').all()
        np.testing.assert_allclose(a.value.to_numpy(), b.value.to_numpy(), rtol=0, atol=0)
    # the selected-window cosine on segments spelled as the reference, samples spelled chrT
    ctx = ctx_for(tmp_path, 'seg')
    segments = common.write_table(ctx, 'segments.parquet', pd.DataFrame(
        [dict(chrom='T', start=150, end=200, condition='a', segment_id='s1')]), {'selection_samples': ['a']})
    membership = common.write_table(ctx, 'membership.parquet', pd.DataFrame(
        [dict(sample=s, condition=s, interval_included=True) for s in ('a', 'b')]))
    out = cosine_op.run(ctx_for(tmp_path, 'cos'), {
        'segments': [StepInput('segments', 'metric_table', segments, None, {'selection_samples': ['a']})],
        'membership': [StepInput('membership', 'metric_table', membership, None, {})],
        'reference_matrix': [_cool(tmp_path, 'ref', 0, 'T')],
        'matrices': [_cool(tmp_path, 'a', 1, 'chrT'), _cool(tmp_path, 'b', 2, 'chrT')]},
        dict(median_size=3, rpm_target=1e7, weight=False, cosine_flank_bp=50, cosine_geometry='center_window',
             similarity='cosine_then_pearson', similarity_samples=[], similarity_labels={}, normalization='VC_SQRT'))
    pairs = pd.read_parquet(out.files['pairs'])
    assert len(pairs) and pairs.cosine.notna().all() and set(pairs.chrom) == {'T'}
    # profiles: a PC1 track spelled chrT read at segments spelled T
    track = common.write_table(ctx, 'pc1.parquet', pd.DataFrame({'chrom': 'chrT', 'start': np.arange(N) * RES,
                                                                 'end': (np.arange(N) + 1) * RES, 'E1': np.arange(N, dtype=float)}))
    rows = profile.local_profiles(pd.DataFrame([dict(chrom='T', start=150, end=200, condition='a', segment_id='s1')]),
                                  [('a', 'a', 'pc1', pd.read_parquet(track), 'E1', None)], 2, RES, set())
    assert rows.value.notna().all() and set(rows.chrom) == {'T'}


def test_a_hic_is_read_as_its_juicer_dump_not_converted(tmp_path, monkeypatch):
    """A .hic map is read as the dense matrix the image dumps in the asked normalization (VC_SQRT, the vector
    custardpy_differential_DRF reads), the same numbers as the registered dense matrices of those contacts."""
    objects = dense_set(tmp_path)
    dumped = []

    def fake_dump(ctx, obj, chrom, norm, base):
        base.mkdir(parents=True, exist_ok=True)
        dumped.append((obj.facts['sample'], chrom, norm))
        path = base / 'observed.matrix.gz'
        write_dense(path, toy(SAMPLES.index(obj.facts['sample'])))
        return path, {'dump': ['juicer_tools', 'dump', norm], 'dense': ['convert_JuicerDump_to_dense.py']}
    monkeypatch.setattr(drf._juicer, 'make_dense', fake_dump)

    def hic(name):
        return SimpleNamespace(object_id=f'{name}.hic', path=tmp_path / f'{name}.hic', uri=None,
                               facts=dict(sample=name, condition=name, matrix_format='juicer_hic',
                                          normalizations=['NONE', 'VC_SQRT', 'KR'],
                                          reference={'assembly': 'synth', 'chroms': [['chrT', N * RES]]},
                                          binning={'bin_size': RES}))
    params = dict(DRF_PARAMS, weight=False)
    dense = drf.run(ctx_for(tmp_path, 'dense'), {'matrix': [objects['a']], 'reference_matrix': [objects['ref']]}, params)
    out = drf.run(ctx_for(tmp_path, 'hic'), {'matrix': [hic('a')], 'reference_matrix': [hic('ref')]}, params)
    a, b = (pd.read_parquet(o.files['values']) for o in (dense, out))
    np.testing.assert_allclose(a.value.to_numpy(), b.value.to_numpy(), rtol=0, atol=0)
    assert sorted(dumped) == [('a', 'chrT', 'VC_SQRT'), ('ref', 'chrT', 'VC_SQRT')]
    assert 'dump' in out.stats['container_commands'] and 'normalization' not in out.stats['unused_params']
    with pytest.raises(ValueError, match='no normalization SCALE'):
        drf.run(ctx_for(tmp_path, 'scale'), {'matrix': [hic('a')], 'reference_matrix': [hic('ref')]},
                dict(params, normalization='SCALE'))


def test_every_operator_that_reads_a_hic_natively_is_handed_the_facts_it_reads_it_by():
    # coverage wave A8: reference_drf took juicer_hic but its reads_facts left out normalizations, so the first real
    # .hic run failed in _juicer.normalization_of (a test that builds the object's facts by hand cannot see it)
    from tests.helpers.library import code_files, shipped
    lib, missing = shipped(), []
    for name, op in lib.operators.items():
        for method, each in ((op.methods or {None: op})).items():
            spec = each.spec
            if 'juicer_hic' not in (spec.get('matrix_formats') or []) or '_juicer.py' not in code_files(lib, spec):
                continue
            reads = spec.get('reads_facts')
            if reads is None:
                continue
            for put, decl in (spec.get('inputs') or {}).items():
                if decl.get('type') == 'matrix' and put in reads:
                    lacks = {'matrix_format', 'normalizations'} - set(reads[put] or [])
                    if lacks:
                        missing.append((name, method, put, sorted(lacks)))
    assert not missing, missing


def test_the_script_runs_a_bare_number_chromosome_as_chr_and_gives_the_segments_the_reference_name(tmp_path):
    # coverage wave, nakato_rpe chr21: the merged reference .hic names its chromosomes 1, 2, ...; pandas read 21 in the
    # genome table as an integer and custardpy_differential_DRF failed at odir + '/DRFdiff.' + chr
    script = operator_module('reference_drf_custardpy')
    from tests.helpers.library import context

    def dense(name, condition, chrom):
        folder = tmp_path / 'maps' / name
        folder.mkdir(parents=True)
        (folder / f'{chrom}.gz').write_text('')
        return SimpleNamespace(object_id=name, path=str(folder), facts={
            'sample': name, 'condition': condition, 'matrix_format': 'juicer_dense', 'matrix_normalization': 'VC_SQRT',
            'reference': {'chroms': [[chrom, 1000000]]}, 'binning': {'bin_size': 25000}, 'dense_names': {chrom: f'{chrom}.gz'}})

    class Image:
        def run(self, name, fields, read=(), log_name=None):
            self.table = Path(fields['genometable']).read_text()
            self.linked = sorted(p.name for p in Path(fields['inputs'][0].split(':')[0]).rglob('*.matrix.gz'))
            odir = Path(fields['odir'])
            odir.mkdir(parents=True)
            chrom = self.table.split('\t')[0]
            (odir / script.RESULT.format(thre=fields['effect_threshold'])).write_text(
                'chromosome\tstart\tend\tDRF maxval\tDRF maxval_abs\n' f'{chrom}\t100000\t150000\t0.9\t0.9\n')
            return tmp_path / 'log', ['stand-in']

        def error(self, message, log):
            return RuntimeError(message)

    import dataclasses
    ctx = dataclasses.replace(context(tmp_path, 'script'), container=Image())
    reference = dense('Control_merged', 'Control', '1')
    maps = [dense('Rad21KD_1', 'Rad21KD', 'chr1'), dense('Control_1', 'Control', 'chr1')]
    params = dict(selection_conditions=['Rad21KD'], reference_condition='Control', drf_range=[500000, 2000000], chroms=[],
                  weight=None, normalization='VC_SQRT', effect_threshold=0.7)
    out = script.run(ctx, {'matrices': maps, 'reference_matrix': [reference]}, params)
    assert ctx.container.table == 'chr1\t1000000\n'                         # the script never sees a bare number
    assert ctx.container.linked == ['observed.VC_SQRT.chr1.matrix.gz']
    segments = pd.read_parquet(out.files['segments'])
    assert segments.chrom.tolist() == ['1']                      # the reference map's own name


def test_custardpy_releases_generated_dense_matrices_between_chromosomes(tmp_path, monkeypatch):
    from dataclasses import replace

    script = operator_module('reference_drf_custardpy')
    header = b'chromosome\tstart\tend\tDRF maxval\tDRF maxval_abs\n'
    rows = {'chr22': b'chr22\t100000\t150000\t0.9\t0.9\n', 'chr21': b'',
            'chr20': b'chr20\t50000\t100000\t-0.8\t0.8\n'}

    def hic(sample, condition):
        return StepInput(sample, 'matrix', tmp_path / f'{sample}.hic', None, {
            'sample': sample, 'condition': condition, 'matrix_format': 'juicer_hic', 'normalizations': ['VC_SQRT'],
            'binning': {'bin_size': 25000}, 'reference': {'chroms': [[chrom, 1000000] for chrom in rows]}})

    def make_dense(ctx, obj, chrom, norm, base):
        base.mkdir(parents=True)
        path = base / 'observed.matrix.gz'
        path.touch()
        return path, {}

    class Image:
        def run(self, name, fields, read=(), log_name=None):
            chroms = [row.split('\t')[0] for row in Path(fields['genometable']).read_text().splitlines()]
            assert len(chroms) == 1
            generated = list(ctx.tmp.rglob('observed.matrix.gz'))
            assert len(generated) == 3
            assert {path.parent.name for path in generated} == set(chroms)
            folder = Path(fields['odir'])
            folder.mkdir()
            (folder / script.RESULT.format(thre=fields['effect_threshold'])).write_bytes(header + rows[chroms[0]])
            return tmp_path / 'log', ['stand-in']

    monkeypatch.setattr(script._juicer, 'make_dense', make_dense)
    ctx = replace(ctx_for(tmp_path), container=Image(), tmp=tmp_path / 'job')
    ctx.tmp.mkdir()
    reference = hic('reference', 'Control')
    maps = [hic('treated', 'Treatment'), hic('control', 'Control')]
    params = dict(selection_conditions=['Treatment'], reference_condition='Control', drf_range=[500000, 2000000],
                  chroms=list(rows), weight=False, normalization='VC_SQRT', effect_threshold=0.7)
    out = script.run(ctx, {'matrices': maps, 'reference_matrix': [reference]}, params)
    raw = out.files['segments'].parent / script.RESULT.format(thre=params['effect_threshold'])
    assert raw.read_bytes() == header + b''.join(rows.values())
    assert not list(ctx.tmp.rglob('*.matrix.gz'))
