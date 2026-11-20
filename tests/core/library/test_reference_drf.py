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

from hicagent.dataset import Dataset
from hicagent.schema import StepContext, StepInput
from hicagent.workspace.store import Store
from tests.helpers.library import operator_module

drf = operator_module('reference_drf')
screen = operator_module('reference_drf_screen')
intervals = operator_module('reference_drf_intervals')
relations = operator_module('reference_drf_relations')
grouping = operator_module('reference_drf_grouping')
segment = operator_module('reference_drf_segments')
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
    n, mean, low, high, status = intervals.interval([2, 3, 4, np.nan], .99)
    radius = t.ppf(.995, 2) / np.sqrt(3)
    np.testing.assert_allclose([n, mean, low, high], [3, 3, 3 - radius, 3 + radius])
    assert intervals.interval([1, np.nan], .99)[0] == 1 and np.isnan(intervals.interval([1, np.nan], .99)[2:4]).all()
    np.testing.assert_allclose(intervals.interval([2, 2], .99)[2:4], [2, 2])


def _group_selection(tmp_path):
    def screened(values, baseline, confidence, threshold, chosen):
        rows=[]
        for key, part in values.groupby(common.COORDS+["condition"]):
            n,mean,low,high,status=intervals.interval(part.value,confidence)
            rows.append(dict(zip(common.COORDS+["condition"],key),n=n,mean=mean,ci_low=low,ci_high=high,interval_status=status,confidence=confidence))
        frame=pd.DataFrame(rows)
        ctx=StepContext(tmp_path/"selection",tmp_path,1,{})
        path=common.write_table(ctx,"intervals.parquet",frame)
        obj=StepInput("interval","metric_table",path,None,{})
        membership=pd.DataFrame([dict(sample=c,condition=c,interval_included=True) for c in values.condition.unique()])
        path=common.write_table(ctx,"membership.parquet",membership)
        member=StepInput("membership","metric_table",path,None,{})
        out=screen.run(ctx,{"intervals":[obj],"membership":[member]},{"reference_condition":baseline,"effect_threshold":threshold,"selection_conditions":chosen})
        return common.read_table(out.files["bins"])[0]
    rows=[]
    for start, vals in [(0,[2,2.01,2.02]),(10,[-2,-2.01,-2.02]),(30,[2,2.01,2.02])]:
        for c, v in [('target',[.1,.11,.12]),('change',vals),('single',[3]),('missing',[np.nan])]:
            rows.extend(dict(chrom='chrQ',start=start,end=start+10,condition=c,value=x,evaluable=True) for x in v)
    bins=screened(pd.DataFrame(rows),'target',.99,.7,['change','single'])
    selected=bins.loc[bins.condition.eq('change')]
    assert selected.selected.all()
    assert not bins.loc[bins.condition.eq('single'),'selected'].any()
    assert not bins.loc[bins.condition.eq('missing'),'direction'].eq('zero').any()
    merged=segment.segments(bins,1,'any',['u','v'])
    np.testing.assert_array_equal(merged[['start','end']].to_numpy(),[[0,20],[30,40]])
    assert merged.direction.tolist()==['mixed','positive']
    same=segment.segments(bins,1,'same')
    np.testing.assert_array_equal(same[['start','end']].to_numpy(),[[0,10],[10,20],[30,40]])
    assert len(segment.segments(bins,2,'same'))==0
    # Against a high baseline, a negative interval shift can coexist with positive mean DRF.
    opposite=pd.DataFrame([dict(chrom='chrQ',start=0,end=10,condition=c,value=x,evaluable=True)
        for c,v in [('target',[4,4.01,4.02]),('change',[2,2.01,2.02])] for x in v])
    b=screened(opposite,'target',.99,.7,[])
    assert b.loc[b.condition.eq('change'),'selected'].all()
    assert b.loc[b.condition.eq('change'),'direction'].iloc[0]=='positive'


def _independent_units(tmp_path):
    ctx=StepContext(tmp_path/'inputs',tmp_path,1,{})
    frame=pd.DataFrame({'chrom':['chrQ'],'start':[0],'end':[10],'metric':[drf.METRIC],'value':[2.],
                        'evaluable':[True]})
    objects=[]
    for name,members in [('one',[]),('two',[]),('pool',['one','two'])]:
        path=common.write_table(ctx,name+'.parquet',frame)
        objects.append(StepInput(name,'feature_values',path,None,{'sample':name,'condition':'renamed','members':members}))
    values,membership=intervals.independent_readings(objects,['one','two','pool'],{})
    assert len(values)==2
    assert membership.loc[membership['sample'].eq('pool'),'interval_included'].iloc[0]==False
    with pytest.raises(ValueError,match='independent unit'):
        intervals.independent_readings(objects,[],{'one':'same-donor','two':'same-donor'})
    with pytest.raises(ValueError,match='more than once'):
        intervals.independent_readings([objects[0],objects[0]],[],{})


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
    assert dense.stats['unused_params'].keys() == {'weight'}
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


def test_a_group_is_selected_by_its_effect_and_a_pool_or_duplicate_cannot_inflate_n(tmp_path):
    _group_selection(tmp_path / 'g')
    _independent_units(tmp_path / 'u')


def test_profiles_align_on_both_sides_with_half_open_transitions_and_cosine_is_defined_by_pattern():
    _profiles()
    _cosine_patterns()
