"""C-WS-3 (data layer): confirmed condition labels select their members, the registry builds identities from stat and registered
metadata (never reading matrix bytes) and notices a changed file, registered feature and external files enter identities by
content not path, a missing registered file is said before the run, and declared external sets resolve. Synthetic registries."""
from copy import deepcopy
from pathlib import Path
from types import SimpleNamespace

import pandas as pd
import pytest
import yaml

from hicagent.compiler import compile_query, parameter_default, stops, unreadable_row
from hicagent.dataset import Dataset
from hicagent.finding import describe
from hicagent.importing import declare_sets
from hicagent.library import load
from hicagent.schema import make_object_id, sha256_file
from hicagent.workspace.store import Store
from tests.helpers.engine import env, shipped_rules


from tests.helpers.library import SET as ASSETS  # the library tree: core + lab + the test set


def registry(tmp_path):
    file = tmp_path / 'raw.mcool'
    file.write_bytes(b'registered data; must never be read to build identities')
    res = {'chromsizes': {'chr1': 100000}, 'weight_columns': ['weight']}
    sample = {'condition': 'Control', 'replicate': 1, 'files': {'mcool': {
        'path': str(file), 'sha256': 'a' * 64, 'size': file.stat().st_size, 'mtime_ns': file.stat().st_mtime_ns, 'resolutions': {25000: res}}}}
    raw = {'assembly': 'hg38', 'samples': {'Control_1': sample}, 'conditions': {'Control': {'aliases': ['mock']}}, 'defaults': {'bin_size': 25000}}
    (tmp_path / 'toy.yaml').write_text(yaml.safe_dump(raw))
    return Dataset('toy', tmp_path), file


def file_record(path):
    stat = path.stat()
    return dict(path=str(path), size=stat.st_size, mtime_ns=stat.st_mtime_ns, sha256=sha256_file(path))


def external_record(path, adapter, **options):
    return {'adapter': adapter, 'file': file_record(path), 'declare': {
        'assembly': 'hg38', 'coordinate_system': '0-based half-open', 'condition': 'untreated', 'cell': 'another cell',
        'source': 'published table', 'role': 'fixed anchors'}, 'options': options}


# ---- condition labels ---------------------------------------------------------------------------------------------------

def labelled(env):
    library, dataset, store, _ = env
    dataset.members = lambda c: [s for s, row in dataset.samples.items() if row['condition'] == c]
    dataset.matrix = lambda name, resolution, store, condition=None: 'mat-' + name
    dataset.select = Dataset.select.__get__(dataset)
    q = deepcopy(library.queries['full'])
    q['parameters'].update(confirmed_groups={'type': 'mapping'})
    return library, dataset, store, q


def test_confirmed_group_labels_select_their_members_and_an_unknown_name_is_reported_with_the_group_keys(env):
    library, dataset, store, q = labelled(env)
    groups = {'ctrl': ['c1', 'c2'], 'treated': ['k1']}
    params = dict(conditions=['treated'], reference_condition='ctrl', confirmed_groups=groups)
    first = compile_query(library, dataset, store, q, params)
    assert not first['errors'], first['errors'] and first['params']['confirmed_groups'] == groups
    assert first['params']['confirmed_groups'] == groups
    second = compile_query(library, dataset, store, q, dict(params, conditions=['KD']))
    assert next(e for e in second['errors'] if e['where'] == 'params.conditions')['options'] == ['ctrl', 'treated']
    bad = compile_query(library, dataset, store, q, dict(conditions=['treated'], reference_condition='missing', confirmed_groups=groups))
    error = next(e for e in bad['errors'] if e['where'] == 'params.reference_condition')
    assert error['got'] == 'missing' and error['options'] == ['ctrl', 'treated']
    assert all(text in error['hint'] for text in ('reference_condition', 'missing', 'ctrl', 'treated'))


def test_the_users_wording_of_a_registered_condition_is_the_registered_group(env):
    library, dataset, store, q = labelled(env)               # run 344: groups keyed mock with reference_condition Control raised KeyError downstream
    for reference in ('mock', 'Control'):
        result = compile_query(library, dataset, store, q, dict(reference_condition=reference, confirmed_groups={'mock': ['c1', 'c2'], 'depleted': ['k1']}))
        assert not result['errors'], result['errors']
        assert result['params']['confirmed_groups'] == {'Control': ['c1', 'c2'], 'KD': ['k1']}
        assert (result['params']['reference_condition'], result['params']['conditions']) == ('Control', ['KD'])


# ---- identities from the registry ---------------------------------------------------------------------------------------

def test_the_registry_builds_identities_from_stat_alone_and_a_changed_file_is_one_error(tmp_path, monkeypatch):
    dataset, file = registry(tmp_path)
    store = Store(tmp_path / 'workspace')
    real_open = Path.open

    def guarded_open(path, *a, **kw):
        assert path != file or 'w' in str(kw.get('mode', a[0] if a else 'r')), 'matrix bytes were read'
        return real_open(path, *a, **kw)
    monkeypatch.setattr(Path, 'open', guarded_open)
    ids = dataset.select({'select': {'conditions': ['$condition'], 'bin_size': '$bin_size'}}, {'condition': 'mock', 'bin_size': 25000}, store)
    assert dataset.file_errors(ids, store) == [] and store.resolve(ids[0]).internal == '/resolutions/25000'
    assert store.get(ids[0])['facts']['condition']['value'] == 'Control'
    assert dataset.select({'select': {'samples': ['Control_1'], 'bin_size': 25000}}, {}, store) == ids
    file.write_bytes(b'changed')
    assert [e['what'] for e in dataset.file_errors(ids, store)] == ['file does not match its registration']
    run, path = store.new_run()                                                            # a staged object is registered and its reuse is durable
    stage = path / 'staging/test'
    stage.mkdir()
    (stage / 'table.tsv').write_text('value\n1\n')
    oid = store.register({'object_id': 'bdl-123456789abc', 'type': 'boundary_delta', 'content': {'hash': 'sha256:a', 'files': [{'path': 'data/table.tsv', 'hash': 'sha256:b'}]},
                          'facts': {}, 'provenance': {'run': run}, 'unknown': {}, 'label': {}}, stage)
    store.record_reuse('sha256:key', [oid], run)
    reopened = Store(store.root)
    assert reopened.resolve(oid).path.read_text() == 'value\n1\n' and reopened.reuse('sha256:key') == {'objects': [oid], 'run_id': run} and not stage.exists()


def test_overlapping_condition_groups_keep_stable_sample_facts_and_registered_feature_files_enter_ids_by_content(tmp_path):
    dataset, _ = registry(tmp_path)
    dataset.conditions['Timepoint'] = {'aliases': ['late time point'], 'members': ['Control_1']}
    dataset.conditions['Pooled'] = {'aliases': [], 'members': ['Control_1']}
    feature = tmp_path / 'loops.bedpe'
    feature.write_text('chr1\t0\t100\tchr1\t1000\t1100\n')
    dataset.samples['Control_1']['files']['features'] = {'loop': {'path': str(feature), 'size': feature.stat().st_size, 'mtime_ns': feature.stat().st_mtime_ns, 'sha256': 'b' * 64}}
    store = Store(tmp_path / 'workspace')
    assert dataset.groups({'conditions': ['Timepoint'], 'reference_condition': 'Pooled'}) == {'Pooled': ['Control_1'], 'Timepoint': ['Control_1']}
    ids = dataset.select({'select': {'conditions': ['Pooled', 'late time point'], 'bin_size': 25000}}, {}, store)
    assert len(ids) == 1 and store.resolve(ids[0]).facts['condition'] == 'Control' and store.resolve(ids[0]).facts['features']['loop']['path'] == str(feature)
    assert dataset.file_errors(ids, store) == []
    feature.write_text('changed')
    errors = dataset.file_errors(ids, store)
    assert len(errors) == 1 and str(feature) in errors[0]['where']
    made = []
    for where in ('a', 'b'):                                                               # the same content at another path: the same object
        other = tmp_path / where
        other.mkdir()
        ds, _ = registry(other)
        feat = other / 'loops.bedpe'
        feat.write_text(where)
        ds.samples['Control_1']['files']['features'] = {'loop': {'path': str(feat), 'size': 1, 'mtime_ns': feat.stat().st_mtime_ns + len(where), 'sha256': 'c' * 64}}
        made.append(ds.matrix('Control_1', 25000, Store(other / 'workspace')))
    assert made[0] == made[1]


def test_a_condition_of_only_pooled_maps_is_not_a_default_comparison_condition(tmp_path):
    file = tmp_path / 'raw.mcool'
    file.write_bytes(b'x')
    res = {'chromsizes': {'chr1': 100000}, 'weight_columns': ['weight']}

    def sample(condition, **lineage):
        return {'condition': condition, 'replicate': 1, **lineage, 'files': {'mcool': {
            'path': str(file), 'sha256': 'a' * 64, 'size': 1, 'mtime_ns': file.stat().st_mtime_ns, 'resolutions': {25000: res}}}}
    raw = {'assembly': 'hg38', 'samples': {'H01': sample('C0'), 'H02': sample('C0'), 'H03': sample('C1'),
                                          'HREF': sample('C0_merged', pooled=True, members=['H01', 'H02']),
                                          'HSUM': sample('C1_sum', source_samples=['H03', 'H01'])}}
    (tmp_path / 'toy.yaml').write_text(yaml.safe_dump(raw))
    dataset = Dataset('toy', tmp_path)
    assert dataset.derived_only('C0_merged') and dataset.derived_only('C1_sum') and not dataset.derived_only('C0') and not dataset.derived_only('C1')
    spec = {'type': 'list[condition]', 'default_from': 'dataset.other_conditions'}
    assert parameter_default(SimpleNamespace(rules=shipped_rules()), dataset, 'conditions', spec, {'reference_condition': 'C0'}) == (['C1'], 'data')


# ---- registered files ------------------------------------------------------------------------------------------------------

def test_a_registered_file_a_quantity_reads_that_is_missing_is_said_before_the_run_and_a_present_one_says_nothing(tmp_path):
    present = tmp_path / 'present.stats.txt'
    present.write_text('stats\n')
    samples = {name: {'alignment_stats': [str(tmp_path / 'gone' / f'{name}.stats.txt')]} for name in ('C1', 'C2', 'T1', 'T2')}
    dataset = SimpleNamespace(samples=samples)
    need = {'files': 'alignment_stats'}
    row = unreadable_row(dataset, ['C1', 'C2', 'T1', 'T2'], 'library_qc', need)
    assert row['kind'] == 'files' and row['total'] and row['item'] == 'library_qc' and sorted(row['samples']) == ['C1', 'C2', 'T1', 'T2'] and stops(row)
    assert len(row['unreadable']) == 4 and row['fix']
    samples['C1'] = {'alignment_stats': [str(present)]}
    partial = unreadable_row(dataset, ['C1', 'C2', 'T1', 'T2'], 'library_qc', need)
    assert not partial['total'] and 'C1' not in partial['samples'] and not stops(partial)   # those samples' rows are left out, the rest computes
    assert unreadable_row(SimpleNamespace(samples={n: {'alignment_stats': [str(present)]} for n in samples}), list(samples), 'library_qc', need) is None


# ---- the per-layer files and declared external sets ------------------------------------------------------------------------

def test_a_resolution_layer_gives_a_new_identity_from_the_legacy_one_and_a_changed_layer_file_is_an_error(tmp_path):
    dataset, _ = registry(tmp_path)
    store = Store(tmp_path / 'workspace')
    old = dataset.matrix('Control_1', 25000, store)
    assert old == make_object_id('matrix', 'sha256:' + 'a' * 64, {'internal': '/resolutions/25000'}, {'condition': 'Control', 'replicate': 1, 'sample': 'Control_1'})
    layer = deepcopy(dataset.samples['Control_1']['files']['mcool']['resolutions'][25000])
    cool = tmp_path / 'single.cool'
    cool.write_bytes(b'single layer')
    layer.update(file_record(cool), internal='')
    dataset.samples['Control_1']['files']['mcool'] = {'resolutions': {25000: layer}}
    new = dataset.matrix('Control_1', 25000, store)
    assert new != old and store.resolve(new).uri == str(cool) and store.get(new)['facts']['reference']['value']['chroms'] == [['chr1', 100000]]
    assert 'converged' not in store.resolve(new).facts['weights']['weight'] and dataset.options('shared_bin_sizes') == [25000] and not dataset.file_errors([new], store)
    with pytest.raises(ValueError, match='no resolution'):
        dataset.matrix('Control_1', 100000, store)
    cool.write_bytes(b'changed layer')
    assert len(dataset.file_errors([new], store)) == 1


def test_external_tables_keep_their_coordinates_columns_and_type_and_a_changed_source_is_one_error(tmp_path):
    dataset, _ = registry(tmp_path)
    store = Store(tmp_path / 'workspace')
    path = tmp_path / 'loops.tsv'
    path.write_text('chr1\tx1\tx2\tchr2\ty1\ty2\tnumber collapsed\tcentroid1\nchr1\t10\t20\tchr1\t50\t60\t2\t12.5\nchrX\t0\t10\tchrX\t20\t30\t1\t2.5\n')
    columns = dict(zip(['chrom1', 'start1', 'end1', 'chrom2', 'start2', 'end2'], ['chr1', 'x1', 'x2', 'chr2', 'y1', 'y2']))
    dataset.external_sets['loops'] = external_record(path, 'loop_bedpe', columns=columns)
    ids = dataset.select({'type': 'loop_set', 'select': {'external_sets': ['$set']}}, {'set': 'loops'}, store)
    obj = store.resolve(ids[0])
    frame = pd.read_parquet(obj.path)
    assert list(frame) == list(columns) and frame.iloc[0].tolist() == ['chr1', 10, 20, 'chr1', 50, 60]
    assert pd.read_parquet(obj.path.with_name('annotations.parquet')).to_dict('list') == {'source_row': [0, 1], 'number collapsed': [2, 1], 'centroid1': [12.5, 2.5]}
    assert obj.facts['cell'] == 'another cell'
    # the loop anchors give lower bounds of the lengths (the furthest start + 1), from the data
    assert obj.facts['reference'] == {'assembly': 'hg38', 'chroms': [['chr1', 51], ['chrX', 21]], 'lengths': 'lower_bound',
                                      'lengths_source': 'interval starts'}
    assert dataset.external('loops', store) == obj.object_id and not dataset.file_errors(ids, store)
    changed = deepcopy(dataset.external_sets['loops'])
    changed['options']['columns']['start1'] = 'x2'
    dataset.external_sets['changed'] = changed
    assert store.get(dataset.external('changed', store))['content']['hash'] != store.get(obj.object_id)['content']['hash']
    path.write_text(path.read_text() + 'chr1\t1\t2\tchr1\t3\t4\t1\t1\n')
    assert len(dataset.file_errors(ids, store)) == 1
    for adapter, type_ in (('peak_bed', 'peak_set'), ('boundary_table', 'boundary_set'), ('boundary_table', 'tad_set')):   # headerless intervals
        bed = tmp_path / f'{type_}.bed'
        bed.write_text('chrY\t0\t1\nchrM\t1\t2\n')
        record = external_record(bed, adapter, header=False)
        record['type'] = type_
        dataset.external_sets['intervals'] = record
        oid = dataset.external('intervals', store)
        assert store.get(oid)['type'] == type_ and pd.read_parquet(store.resolve(oid).path).to_dict('list') == {'chrom': ['chrY', 'chrM'], 'start': [0, 1], 'end': [1, 2]}
        record['declare'].pop('assembly')                                                  # no assembly: imported, its reference unknown
        unknown = store.get(dataset.external('intervals', store))
        assert 'reference' not in unknown['facts'] and 'genome assembly' in unknown['unknown']['reference']
        record['declare'].pop('coordinate_system')
        with pytest.raises(ValueError, match='declare.coordinate_system'):
            dataset.external('intervals', store)


def test_a_headerless_bed6_is_read_without_options_and_a_bad_mapping_is_one_bounded_error(tmp_path):
    dataset, _ = registry(tmp_path)      # verify-custardpy deg-1: every row number of the strand column was listed (559k characters)
    store = Store(tmp_path / 'workspace')
    path = tmp_path / 'genes.bed6'
    path.write_text(''.join(f'chr1\t{i * 30}\t{i * 30 + 20}\tG{i}\t0\t{"+-"[i % 2]}\n' for i in range(3000)))

    def declaration(**options):
        return {'path': str(path), 'type': 'gene_set', 'adapter': 'gene_bed', 'options': options, 'declare': {
            'assembly': 'hg38', 'coordinate_system': '0-based half-open', 'condition': 'treated', 'cell': 'another cell', 'source': 'DESeq2', 'role': 'genes'}}
    for options in ({}, {'header': False}, {'header': False, 'columns': {'chrom': 0, 'start': 1, 'end': 2}}):
        imported, errors = declare_sets({'genes': declaration(**options)}, dataset, store)
        assert not errors and imported
        obj = store.resolve(imported[0]['object_id'])
        assert pd.read_parquet(obj.path).iloc[1].tolist() == ['chr1', 30, 50]
        assert list(pd.read_parquet(obj.path.with_name('annotations.parquet'))) == (['source_row', '3', '4', '5'] if options.get('columns') else ['source_row', 'name', 'score', 'strand'])
    _, errors = declare_sets({'genes': declaration(header=False, columns={'chrom': 0, 'start': 1, 'end': 7})}, dataset, store)
    assert len(errors) == 1 and errors[0]['hint']
    _, errors = declare_sets({'genes': declaration(header=False, columns={'chrom': 0, 'start': 1, 'end': 5})}, dataset, store)
    assert len(errors) == 1 and errors[0]['rows'] == [0, 1, 2, 3, 4] and errors[0]['n_rows'] == 3000
    assert errors[0]['example']['5'] == '+' and len(str(errors)) < 2000                   # one error, five row numbers, the total, one example


def test_chromosome_arm_and_gc_errors_are_listed_together_before_the_run(env, tmp_path):
    library, dataset, store, _ = env
    dataset.raw = {'assembly': 'mouse'}                                                    # chromosome / arm table / GC errors, listed through pending steps
    library.root = ASSETS
    reference = {'assembly': 'mouse', 'chroms': [['chr1', 100000], ['chr1_random', 200]]}
    store.identities['mat-c1']['facts'].update(reference={'value': reference, 'source': 'data'}, binning={'value': {'bin_size': 20000}, 'source': 'data'})
    library.references = {'mouse': {'chroms': ['chr1', 'chr1_random'], 'chromsizes': {'chromsizes': {'chr1': 100000}}, 'gc': {100000: 'unused'}, 'content': {}}}
    op = deepcopy(library.operators['score'])
    op.spec['inputs']['matrix']['type'] = 'track'
    op.spec['params'] = {'chroms': {'type': 'list'}, 'view': {'type': 'string'}}
    op.spec['references'] = ['gc', {'track': 'arms', 'when': {'view': 'arms'}}]
    library.operators['eigs_cis'] = op
    library.operators['score'].spec['inputs']['matrix']['type'] = 'matrix'
    resources = {'name': 'resources', 'parameters': {}, 'inputs': {'matrices': {'type': 'matrix'}}, 'steps': [
        {'id': 'upstream', 'operator': 'score', 'in': ['matrices']},
        {'id': 'pc1', 'operator': 'eigs_cis', 'in': ['upstream'], 'params': {'view': 'arms', 'chroms': ['chr1', 'chr20', 'chr21', 'chr22']}}],
        'outputs': {'track': {'type': 'track', 'from': 'pc1'}}}
    result = compile_query(library, dataset, store, resources, provide={'matrices': ['mat-c1']})
    assert {e['what'] for e in result['errors']} == {'chromosomes absent from assembly', 'chromosomes absent from input matrix',
                                                     'view=arms requires an assembly arm table', 'assembly has no registered GC at resolution'}
    assert next(e for e in result['errors'] if 'missing' in e)['missing'] == ['chr20', 'chr21', 'chr22']
    library.references['mouse']['gc'][20000] = 'registered'
    resources['steps'][1]['params'] = {'view': 'chrom', 'chroms': ['chr1', 'chr1_random']}
    assert not compile_query(library, dataset, store, resources, provide={'matrices': ['mat-c1']})['errors']
    resources['steps'][1]['params']['chroms'] = []
    assert not compile_query(library, dataset, store, resources, provide={'matrices': ['mat-c1']})['errors']


def test_a_mini_axis_missing_a_chromosome_of_the_full_assembly_is_one_error_and_the_registered_external_sets_are_listed(env, tmp_path):
    library, dataset, store, _ = env
    sizes = tmp_path / 'chromsizes.tsv'
    sizes.write_text('chr1\t10000\nchr2\t20000\n')
    dataset.raw = {'assembly': 'toy'}
    library.root = ASSETS
    library.references['toy'] = {'chroms': ['chr1', 'chr2'], 'chromsizes': str(sizes), 'arms': 'registered', 'gc': {100000: 'registered'}}
    store.identities['mat-c1']['facts']['reference'] = {'value': {'assembly': 'toy', 'chroms': [['chr2', 20000]]}, 'source': 'data'}
    library.operators['score'].spec['params'] = {'chroms': {'type': 'list'}, 'view': {'type': 'string'}}
    query = {'name': 'mini', 'parameters': {}, 'inputs': {'matrices': {'type': 'matrix'}}, 'steps': [
        {'id': 'score', 'operator': 'score', 'in': ['matrices'], 'params': {'view': 'arms', 'chroms': ['chr1', 'chr2']}}],
        'outputs': {'track': {'type': 'track', 'from': 'score'}}}
    [error] = compile_query(library, dataset, store, query, provide={'matrices': ['mat-c1']})['errors']
    assert error['what'] == 'chromosomes absent from input matrix' and error['missing'] == ['chr1']
    ds, _ = registry(tmp_path)
    ds.defaults['reference_condition'] = 'Control'
    peak = tmp_path / 'peak.bed'
    peak.write_text('chr1\t0\t10\n')
    ds.external_sets['fixed_peaks'] = external_record(peak, 'peak_bed', header=False)
    lib = load(ASSETS)
    page = describe(lib, ds, 'external_sets')['external_sets'][0]
    assert page['type'] == 'peak_set' and page['select'] == {'external_sets': ['fixed_peaks']}


# ---- per-chromosome balancing attributes (asset-test B6: nf-core/hic mcool, cooler balance --cis-only) ----------------

def per_chromosome_registry(tmp_path, converged):
    """A tiny two-chromosome cooler whose weight column carries cis-only balancing attributes, one value per chromosome
    (chr2's scale NaN: too few valid bins), registered the way a registry script copies them from the file."""
    import cooler
    import h5py
    import numpy as np
    bins = pd.DataFrame({'chrom': ['chr1'] * 4 + ['chr2'] * 2, 'start': [0, 25000, 50000, 75000, 0, 25000],
                         'end': [25000, 50000, 75000, 100000, 25000, 50000]})
    pixels = pd.DataFrame({'bin1_id': [0, 0, 1, 2, 4], 'bin2_id': [0, 1, 2, 3, 5], 'count': [5, 3, 4, 2, 1]})
    path = tmp_path / 'tiny.cool'
    cooler.create_cooler(str(path), bins, pixels)
    with h5py.File(path, 'r+') as f:
        f['bins'].create_dataset('weight', data=np.ones(len(bins)))
        attrs = f['bins/weight'].attrs
        attrs.update(cis_only=True, converged=np.array(converged), scale=np.array([2.5, np.nan]),
                     var=np.array([1e-6, np.nan]), mad_max=10)
    with h5py.File(path, 'r') as f:
        weight_attributes = {k: v.tolist() if hasattr(v, 'tolist') else v for k, v in f['bins/weight'].attrs.items()}
    res = {'chromsizes': {'chr1': 100000, 'chr2': 50000}, 'weight_columns': ['weight'],
           'weight_attributes': {'weight': weight_attributes}}
    sample = {'condition': 'Control', 'replicate': 1, 'files': {'mcool': {**file_record(path), 'resolutions': {25000: res}}}}
    raw = {'assembly': 'hg38', 'samples': {'Control_1': sample}, 'defaults': {'bin_size': 25000}}
    (tmp_path / 'toy.yaml').write_text(yaml.safe_dump(raw))
    return Dataset('toy', tmp_path)


def test_a_nan_inside_a_per_chromosome_attribute_is_null_in_the_facts_and_the_layer_stays_usable(tmp_path):
    dataset = per_chromosome_registry(tmp_path, [True, True])
    store = Store(tmp_path / 'workspace')
    matrix = dataset.matrix('Control_1', 25000, store)   # writes the facts as JSON: a NaN would raise here
    weights = store.get(matrix)['facts']['weights']['value']['weight']
    assert weights['scale'] == [2.5, None] and weights['var'][1] is None and weights['converged'] == [True, True]
    assert not dataset.unbalanced and dataset.options('shared_bin_sizes') == [25000]


def test_a_chromosome_that_did_not_converge_is_named_and_the_layer_stays_usable(tmp_path):
    # D110: cooler store_final keeps such weights with a warning and cooltools uses them; the run goes on and says so
    from hicagent.dataset import unconverged_notes
    dataset = per_chromosome_registry(tmp_path, [True, False])
    store = Store(tmp_path / 'workspace')
    assert not dataset.unbalanced
    matrix = dataset.matrix('Control_1', 25000, store)
    [line] = unconverged_notes(store, [matrix])
    assert 'chr2' in line and 'chr1' not in line and 'Control_1' in line and not line.startswith('EVERY')
    [only] = unconverged_notes(store, [matrix], chroms=['chr2'])
    assert only.startswith('EVERY CHROMOSOME THIS REQUEST READS')
    [mixed] = unconverged_notes(store, [matrix], chroms=['chr1', 'chr2'])
    assert not mixed.startswith('EVERY')
    assert unconverged_notes(store, [matrix], chroms=['chr1']) == []
    converged = per_chromosome_registry(tmp_path / 'ok', [True, True]) if (tmp_path / 'ok').mkdir() is None else None
    assert unconverged_notes(Store(tmp_path / 'ok' / 'ws'), [converged.matrix('Control_1', 25000, Store(tmp_path / 'ok' / 'ws'))]) == []


def test_weight_notes_follow_each_steps_resolved_chromosomes(env):
    library, dataset, store, _ = env
    for sample in ('c1', 'c2'):
        store.add('mat-' + sample, 'matrix', sample, 'Control',
                  reference={'chroms': [['chr1', 100000], ['chr2', 100000]]},
                  weights={'weight': {'converged': [True, False]}})
    library.operators['score'].spec['params']['chroms'] = {'type': 'list[string]'}
    query = {
        'name': 'scoped',
        'parameters': {},
        'inputs': {slot: {'type': 'matrix'} for slot in ('first', 'second')},
        'steps': [{'id': slot + '_read', 'operator': 'score', 'in': [slot], 'params': {'chroms': [chrom]}}
                  for slot, chrom in [('first', 'chr1'), ('second', 'chr2')]],
        'outputs': {slot: {'type': 'track', 'from': slot + '_read'} for slot in ('first', 'second')},
    }
    plan = compile_query(library, dataset, store, query, provide={'first': ['mat-c1'], 'second': ['mat-c2']})
    assert not plan['errors'], plan['errors']
    [note] = plan['unconverged_notes']
    assert 'c2' in note and 'chr2' in note and 'c1' not in note


def scalar_registry(tmp_path, **attrs):
    """The toy registry with one whole-genome balance's attributes on its weight column (cooler balance without --cis-only)."""
    file = tmp_path / 'raw.mcool'
    file.write_bytes(b'registered data; must never be read to build identities')
    res = {'chromsizes': {'chr1': 100000}, 'weight_columns': ['weight'],
           'weight_attributes': {'weight': {'cis_only': False, 'scale': 2.5, 'var': 1e-3, **attrs}}}
    sample = {'condition': 'Control', 'replicate': 1, 'files': {'mcool': {**file_record(file), 'resolutions': {25000: res}}}}
    (tmp_path / 'toy.yaml').write_text(yaml.safe_dump({'assembly': 'hg38', 'samples': {'Control_1': sample}}))
    return Dataset('toy', tmp_path)


def test_a_whole_genome_balance_that_did_not_converge_is_said_on_every_chromosome_and_not_refused(tmp_path):
    # D114: cooler store_final (its default) keeps the final weights and cooltools reads them; the run goes on
    from hicagent.dataset import unconverged_notes
    dataset = scalar_registry(tmp_path, converged=False)
    store = Store(tmp_path / 'workspace')
    assert not dataset.unbalanced
    [line] = unconverged_notes(store, [dataset.matrix('Control_1', 25000, store)])
    assert line.startswith('EVERY CHROMOSOME THIS REQUEST READS') and 'Control_1' in line and 'weight' in line


def test_nan_balancing_attributes_still_refuse_the_layer(tmp_path):
    dataset = scalar_registry(tmp_path, converged=False, var=float('nan'))
    assert dataset.unbalanced == {('Control_1', 25000): ['weight']}
    with pytest.raises(ValueError, match='cannot be used'):
        dataset.matrix('Control_1', 25000, Store(tmp_path / 'workspace'))


def store_nan_registry(tmp_path, weights):
    """A tiny mcool with two layers: 25 kb whose whole-genome balance did not converge (finite scale and var, as
    cooler writes them) with the given weights, and 50 kb that converged."""
    import cooler
    import h5py
    import numpy as np
    path = tmp_path / 'tiny.mcool'
    resolutions = {}
    for size, converged in ((25000, False), (50000, True)):
        n = 100000 // size
        bins = pd.DataFrame({'chrom': ['chr1'] * n, 'start': [i * size for i in range(n)],
                             'end': [(i + 1) * size for i in range(n)]})
        pixels = pd.DataFrame({'bin1_id': list(range(n)), 'bin2_id': list(range(n)), 'count': [3] * n})
        cooler.create_cooler(f'{path}::/resolutions/{size}', bins, pixels, mode='a')
        with h5py.File(path, 'r+') as f:
            column = f[f'resolutions/{size}/bins'].create_dataset(
                'weight', data=np.asarray(weights if not converged else np.ones(n), float))
            column.attrs.update(cis_only=False, converged=converged, scale=2.5, var=1e-3)
        resolutions[size] = {'chromsizes': {'chr1': 100000}, 'weight_columns': ['weight'],
                             'weight_attributes': {'weight': {'cis_only': False, 'converged': converged,
                                                              'scale': 2.5, 'var': 1e-3}}}
    sample = {'condition': 'Control', 'replicate': 1, 'files': {'mcool': {**file_record(path), 'resolutions': resolutions}}}
    (tmp_path / 'toy.yaml').write_text(yaml.safe_dump({'assembly': 'hg38', 'samples': {'Control_1': sample}}))
    return Dataset('toy', tmp_path)


def test_unconverged_weights_stored_as_nan_are_selected_as_registered_and_the_compiler_rebalances_them(tmp_path):
    # cooler --convergence-policy store_nan: converged false with finite attributes, every weight NaN (Q12,
    # GSE163548 FLS_Unstim_420 10-100 kb); every step reading it failed at run time (cooltools "no track values",
    # an all-NaN insulation track). The layer is no longer refused (D149): it is selected as registered, and the compiler
    # puts rebalance_matrix in front of its readers (test_hic_conversion, test_ifull_b2) without rebalance_samples
    dataset = store_nan_registry(tmp_path, [float('nan')] * 4)
    store = Store(tmp_path / 'workspace')
    assert dataset.unbalanced == {('Control_1', 25000): ['weight']} and dataset.rebalanceable('Control_1', 25000)
    assert dataset.matrix('Control_1', 25000, store) and dataset.matrix('Control_1', 50000, store)
    spec = {'select': {'samples': ['Control_1'], 'bin_size': 25000}}
    assert len(dataset.select(spec, {}, store)) == 1
    assert dataset.usable_sizes() == [50000]


def test_a_layer_whose_balance_attributes_are_nan_is_not_rebalanced_by_default(tmp_path):
    # NaN attributes (var NaN) say nothing about whether the counts were balanced: not the store_nan case, still refused
    dataset = scalar_registry(tmp_path, converged=False, var=float('nan'))
    assert dataset.unbalanced and not dataset.nan_weights
    with pytest.raises(ValueError, match='did not converge|no finite|NaN'):
        dataset.matrix('Control_1', 25000, Store(tmp_path / 'workspace'))


def test_unconverged_weights_with_finite_values_stay_usable(tmp_path):
    # D114: store_final keeps the final weights; a layer with any finite weight is not refused
    dataset = store_nan_registry(tmp_path, [1.0, float('nan'), 2.0, 1.5])
    assert not dataset.unbalanced
    dataset.matrix('Control_1', 25000, Store(tmp_path / 'workspace'))


def test_the_refusal_of_an_unusable_layer_names_the_parameter_the_request_selects_it_by(env, tmp_path, monkeypatch):
    """B10: a composed query selects the decay maps by decay_bin_size; the refusal said "give bin_size", which that
    request does not have, so every caller's next call was refused again."""
    from hicagent import compiler
    library, dataset, store, _ = env
    real = scalar_registry(tmp_path, converged=False, var=float('nan'))
    layers = real.samples['Control_1']['files']['mcool']['resolutions']
    layers[50000] = {'chromsizes': {'chr1': 100000}, 'weight_columns': ['weight']}   # a layer that converged
    monkeypatch.setattr(compiler, 'select_with_earlier',
                        lambda *a, **k: [real.matrix('Control_1', 25000, Store(tmp_path / 'workspace'))])
    library.queries['composed'] = {
        'name': 'composed', 'parameters': {'decay_bin_size': {'type': 'int'}},
        'inputs': {'matrices': {'type': 'matrix', 'select': {'samples': ['Control_1'], 'bin_size': '$decay_bin_size'}}},
        'steps': [{'id': 'score', 'operator': 'score', 'in': ['matrices'], 'for_each': 'matrices'}],
        'outputs': {'track': {'type': 'track', 'from': 'score'}}}
    result = compile_query(library, dataset, store, 'composed', params={'decay_bin_size': 25000})
    [error] = [e for e in result['errors'] if e['where'] == 'inputs.matrices.select']
    assert 'give decay_bin_size one of them' in error['what'] and '50000' in error['what']
    with pytest.raises(ValueError, match='give bin_size one of them'):   # a caller that knows no name gets bin_size
        real.matrix('Control_1', 25000, Store(tmp_path / 'workspace2'))
