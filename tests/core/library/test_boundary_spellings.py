"""The boundary family reads a TAD file and tracks that may spell chromosomes two ways (coverage wave Q07: the registered
TAD set spells chr21, the merged Juicer map and its track 21). The reference boundaries keep the asked chromosomes in
either spelling, and each track is measured on them whatever its spelling."""
import pandas as pd

from assets.operators import boundary_multifactor_measure, tad_endpoints
from assets.operators._common import read_table
from hicagent.schema import StepContext, StepInput


def test_tad_endpoints_keep_the_asked_chromosomes_when_the_tad_file_spells_them_the_other_way(tmp_path):
    tads = tmp_path / 'tads.parquet'
    pd.DataFrame([('chr21', 0, 100), ('chr22', 0, 100), ('chr1', 0, 100)], columns=['chrom', 'start', 'end']).to_parquet(tads)
    reference = {'assembly': 'hg38'}
    inputs = {'tads': [StepInput('tads', 'tad_set', tads, None, {'reference_members': ['M'], 'reference': reference})],
              'reference_matrix': [StepInput('M', 'matrix', tmp_path / 'm.cool', None, {'sample': 'M', 'reference': reference})]}
    ctx = StepContext(tmp_path / 'out', tmp_path / 'tmp', 1, {})
    # the engine respells chroms to the reference matrix (a Juicer map: 21, 22)
    result = tad_endpoints.run(ctx, inputs, {'bin_size': 10, 'chroms': ['21', '22']})
    frame = read_table(result.files['boundaries'])[0]
    assert sorted(frame.chrom.unique()) == ['chr21', 'chr22'] and result.stats['n_tads'] == 2


def test_a_track_spelled_without_chr_is_measured_on_boundaries_spelled_with_it():
    track = pd.DataFrame({'chrom': ['21', '21', '22'], 'start': [0, 10, 0], 'end': [10, 20, 10],
                          'value': [1.0, 3.0, 5.0], 'evaluable': [True, True, True]})
    boundaries = pd.DataFrame({'chrom': ['chr21', 'chr22'], 'start': [0, 0], 'end': [20, 10]})
    out = boundary_multifactor_measure.interval_means(track, boundaries)
    assert out.value.tolist() == [2.0, 5.0] and out.evaluable.all() and out.chrom.tolist() == ['chr21', 'chr22']


def test_tad_endpoints_from_registered_hic_members_match_the_pooled_cooler_bytes(tmp_path):
    tads = tmp_path / 'tads.parquet'
    pd.DataFrame([('chr1', 0, 50), ('chr1', 50, 100), ('chr2', 0, 100)],
                 columns=['chrom', 'start', 'end']).to_parquet(tads)
    reference = {'assembly': 'hg38', 'chroms': [['chr1', 100], ['chr2', 100]], 'lengths': 'exact'}
    members = ['M1', 'M2']
    fixed = StepInput('tads', 'tad_set', tads, None, {'reference_members': members})
    hic = [StepInput(sample, 'matrix', tmp_path / f'{sample}.hic', None,
                     {'sample': sample, 'reference': reference, 'matrix_format': 'juicer_hic'})
           for sample in members]
    cooler = StepInput('pool', 'matrix', tmp_path / 'pool.cool', None,
                       {'sample': 'pool', 'reference': reference, 'members': members})
    params = {'bin_size': 10, 'chroms': ['1']}
    results = [tad_endpoints.run(StepContext(tmp_path / name, tmp_path, 1, {}),
                                 {'tads': [fixed], 'reference_matrix': maps}, params)
               for name, maps in [('native', hic), ('converted', [cooler])]]
    assert results[0].files['boundaries'].read_bytes() == results[1].files['boundaries'].read_bytes()
    frame = pd.read_parquet(results[0].files['boundaries'])
    assert frame[['start', 'end']].values.tolist() == [[0, 10], [40, 60], [90, 100]]


def test_boundary_matches_respell_both_readings_without_rewriting_query_coordinates(tmp_path):
    from assets.operators import match_boundaries
    from tests.helpers.library import context, defaults, shipped, table_input

    def boundary(name, chrom):
        path = tmp_path / f'{name}.parquet'
        pd.DataFrame({'chrom': [chrom], 'start': [100], 'end': [200]}).to_parquet(path)
        return table_input(path, 'boundary_set', sample=name)

    inputs = {'reference': [boundary('control', 'chr1')], 'query': [boundary('treatment', '1')],
              'support': [], 'near': [boundary('transitions', '1')], 'subset': []}
    result = match_boundaries.run(context(tmp_path, 'matched'), inputs, defaults(shipped(), 'match_boundaries'))
    summary = read_table(result.files['summary'])[0].iloc[0]
    assert (summary.n_retained_any, summary.n_query_matched, summary.n_new) == (1, 1, 0)
    assert read_table(result.files['near'])[0].iloc[0].n_retained_near == 1
    assert read_table(result.files['retained'])[0].chrom.tolist() == ['1']


def test_preview_refuses_boundary_sets_with_disjoint_chromosomes(tmp_path):
    import yaml
    from tests.helpers.engine import toy_workspace
    from tests.core.engine.test_input_checks import declaration

    ws = toy_workspace(tmp_path)
    sets = {}
    for slot, chrom in [('reference', 'chrA'), ('query', 'chrB')]:
        path = tmp_path / f'{slot}.bed'
        path.write_text(f'{chrom}\t100\t200\n')
        sets[slot] = declaration(path, 'boundary_set', 'boundary_table', assembly='synth1')
    flow = tmp_path / 'match.yaml'
    flow.write_text(yaml.safe_dump({
        'name': 'match-test',
        'parameters': {slot + '_sets': {'type': 'list[string]', 'default': [slot]} for slot in sets},
        'inputs': {slot: {'type': 'boundary_set', 'count': 1,
                          'select': {'external_sets': '$' + slot + '_sets'}} for slot in sets},
        'steps': [{'id': 'match', 'operator': 'match_boundaries', 'in': {slot: slot for slot in sets}}],
        'outputs': {'summary': {'type': 'metric_table', 'from': 'match.summary'}},
    }))
    result = ws.run(flow=flow, external_sets=sets, plan_only=True)
    [error] = [e for e in result.get('errors') or [] if e['what'] == 'no common chromosome for interval matching']
    assert 'chrA' in error['hint'] and 'chrB' in error['hint'] and 'assembly' in error['hint']


def test_query_universe_in_another_spelling_still_filters_the_query(tmp_path):
    from assets.operators import match_boundaries
    from tests.helpers.library import context, defaults, shipped, table_input

    def boundary(name, rows):
        path = tmp_path / f'{name}.parquet'
        pd.DataFrame(rows, columns=['chrom', 'start', 'end']).to_parquet(path)
        return table_input(path, 'boundary_set', sample=name)

    inputs = {'reference': [boundary('control', [('chr1', 100, 200)])],
              'query': [boundary('treatment', [('1', 100, 200), ('1', 500, 600)])],
              'query_universe': [boundary('universe', [('chr1', 100, 200)])],
              'support': [], 'near': [], 'subset': []}
    result = match_boundaries.run(context(tmp_path, 'matched'), inputs, defaults(shipped(), 'match_boundaries'))
    summary = read_table(result.files['summary'])[0].iloc[0]
    assert (summary.n_query, summary.n_query_matched) == (1, 1)
