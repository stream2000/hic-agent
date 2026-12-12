"""The sample's own .hic is bound also beside a cooler, and not in an equal-depth branch (both depths then read the
cooler route). Registered feature files (registry files.features.<role>) are listed by hic samples, not bound: a
registered loop list is given to the measure that reads it. A per-sample table whose output declares a label column
is handed on as a copy holding the sample's label (keyed by it); one table per sample given to a job that reads one
on every map is refused. A fixed set (equal_depth_branch: as_given) is not redone in an equal-depth branch, and a
measure that reads no map and nothing it could redo opens none. A measure that pools per condition (`pooled_by:`) runs one
job per condition, drawn to the shallowest condition's cis contacts with equal_depth; an input read under some
parameters only (`inputs_when:`) is otherwise neither bound nor keyed; an input a measure makes itself (`made_by:`) is
made by the other measure when not given and read as it is when given, without resolving a layer it does not read."""
import itertools
import json
import types
from pathlib import Path

import pytest
import yaml

import hicrun
from hicrun import api, measure_inputs, maps, measure_page
from hicrun import result as rs


def _sample(name, files):
    return types.SimpleNamespace(name=name, record={'files': files})


def test_hic_bound_beside_a_cooler_and_left_out_of_an_equal_depth_branch(tmp_path, monkeypatch):
    hic, cool = tmp_path / 'a.hic', tmp_path / 'a.mcool'
    hic.write_text('h')
    cool.write_text('c')
    reg = tmp_path / 'd.yaml'
    reg.write_text(yaml.safe_dump({'schema_version': 1, 'assembly': 'hg38', 'samples': {'a': {
        'condition': 'c', 'files': {'mcool': {'path': str(cool), 'resolutions': {5000: {}}}, 'hic': {'path': str(hic)}}}}}))
    record = {'name': 'calls', 'recipe': 'calls.py', 'per': 'sample', 'inputs': {'map': 'the map', 'hic': 'optional: .hic'},
              'parameters': {'resolution': {'default': 5000, 'type': 'int', 'level': 'question', 'source': 's'}},
              'depth_line': False}
    seen = []

    def fake_run_many(jobs, cores_per_job=1):
        seen.extend(jobs)
        raise RuntimeError('stop')

    monkeypatch.setattr(api.catalog, 'get', lambda name: ('measure', record))
    monkeypatch.setattr(maps, '_map_uris', lambda ds, samples, res, convert, draw=None, carried=False: ({'a': f'{cool}::/resolutions/5000'}, [], []))
    monkeypatch.setattr(api, 'run_many', fake_run_many)
    ds = hicrun.dataset(str(reg))
    for draw, want in ((None, str(hic)), ({'targets': {}, 'seed': 0}, None)):
        seen.clear()
        with pytest.raises(RuntimeError):
            api.measure('calls', ds, samples=['a'], depth_draws=0, _draw=draw)
        assert seen and seen[0]['inputs'].get('hic') == want


def _two_maps(tmp_path, monkeypatch, cis, conditions=None, **more):
    """A registry of the samples of `cis` (two by default) with a cooler, a .hic and registered loops, each its own
    condition unless `conditions` names it; map_depth gives `cis` contacts each; the jobs are faked (each writes a
    summary row and a loops table, one row; a job pooling `maps` writes their labels as selected_on) and recorded.
    `more`: keys added to the faked measure's record."""
    from hicrun import config
    from hicrun.data import Sample
    from hicrun.run import JobResult
    samples = {}
    for n in cis:
        for ext in ('mcool', 'hic', 'bedpe'):
            (tmp_path / f'{n}.{ext}').write_text(ext)
        samples[n] = {'condition': (conditions or {}).get(n, n), 'files': {
            'mcool': {'path': str(tmp_path / f'{n}.mcool'), 'resolutions': {5000: {}}},
            'hic': {'path': str(tmp_path / f'{n}.hic')},
            'features': {'loop': {'path': str(tmp_path / f'{n}.bedpe'), 'algorithm': 'Juicer HiCCUPS'}}}}
    reg = tmp_path / 'd.yaml'
    reg.write_text(yaml.safe_dump({'schema_version': 1, 'assembly': 'hg38', 'samples': samples}))
    record = {'name': 'calls', 'recipe': 'calls.py', 'per': 'sample',
              'inputs': {'map': 'the map', 'hic': 'optional: .hic'},
              'parameters': {'resolution': {'default': 5000, 'type': 'int', 'level': 'question', 'source': 's'}},
              'summary': {'table': 'summary', 'columns': ['n']},
              'outputs': {'loops': {'label_column': 'selected_on', 'united_by': 'one_set'}, 'summary': {}},
              'depth_sensitive': {'draws': 1, 'source': 's'}, **more}
    from test_result_file import _map_depth_record
    depth_record = _map_depth_record()
    seen, count = [], itertools.count()

    def fake_run_many(jobs, cores_per_job=1):
        out = []
        for j in jobs:
            seen.append(j)
            folder = tmp_path / 'jobs' / f'{j["measure"]}-{j["label"]}-{next(count)}'
            folder.mkdir(parents=True)
            if j['measure'] == 'map_depth':
                (folder / 'depth.tsv').write_text('total_contacts\tcis_contacts\tcis_share\tmap_resolution_bp\n'
                                                  f'{cis[j["label"]]}\t{cis[j["label"]]}\t1\t5000\n')
                (folder / 'chroms.tsv').write_text(f'chrom\tcis_contacts\nchr1\t{cis[j["label"]]}\n')
                out.append(JobResult(j['label'], folder, {'depth': str(folder / 'depth.tsv'),
                                                          'chroms': str(folder / 'chroms.tsv')}, {}, {}, [], 0, False))
                continue
            (folder / 'summary.tsv').write_text(f'sample\tn\n{j["label"]}\t{len(seen)}\n')
            members = ';'.join(m['label'] for m in j['inputs'].get('maps', []))
            (folder / 'loops.tsv').write_text('chrom1\tstart1' + ('\tselected_on' if members else '') + '\nchr1\t100'
                                              + (f'\t{members}' if members else '') + '\n')   # one table for every map
            out.append(JobResult(j['label'], folder, {'summary': str(folder / 'summary.tsv'),
                                                      'loops': str(folder / 'loops.tsv')}, {}, {}, [], 0, False))
        return out

    monkeypatch.setattr(api.catalog, 'get', lambda name: ('measure', depth_record if name == 'map_depth' else record))
    monkeypatch.setattr(maps, '_map_uris', lambda ds, samples, res, convert, draw=None, carried=False: (
        {s.name: f'{tmp_path}/{"drawn-" if draw else ""}{s.name}.mcool::/resolutions/5000' for s in samples}, [], []))
    monkeypatch.setattr(api, 'run_many', fake_run_many)
    monkeypatch.setattr(Sample, 'weight_notes', lambda self, *a, **k: [])
    monkeypatch.setattr(config, 'work', lambda: tmp_path / 'work')
    monkeypatch.setattr(measure_page, '_write_card', lambda result, rows: None)      # the card is not under test here
    return hicrun.dataset(str(reg)), seen


def test_companion_table_binding_preserves_the_measures_depth_rule(tmp_path, monkeypatch):
    ds, _ = _two_maps(tmp_path, monkeypatch, {'a': 100, 'b': 40}, per='group',
                      inputs={'maps': 'registered maps', 'extra': 'optional: companion table'},
                      companion_tables={'extra': {'from': 'values', 'table': 'extra'}},
                      depth_sensitive={'draws': 0, 'why_off': 'the ratio uses fixed positions'})
    out = api.measure('calls', ds)
    assert any('the ratio uses fixed positions' in c['text'] for c in out.choices)
    assert not any(p['kind'] == 'depth' for p in out.problems)


def test_depth_targets_keep_the_series_reference_and_show_independent_pair_depths(tmp_path, monkeypatch):
    import csv
    ds, _ = _two_maps(tmp_path, monkeypatch, {'a': 100, 'b': 80, 'b2': 70, 'c': 10},
                      conditions={'a': 'A', 'b': 'B', 'b2': 'B', 'c': 'C'})
    result = api.measure('calls', ds)
    assert len(result.equal_depth) == 1 and 'depth_targets.tsv' in result.text
    with (result.folder / 'depth_targets.tsv').open() as handle:
        rows = list(csv.DictReader(handle, delimiter='\t'))
    assert len(rows) == 3 and {r['group_target_cis'] for r in rows} == {'10'}
    ab, = [r for r in rows if r['condition_a'] == 'A' and r['condition_b'] == 'B']
    assert ab['pair_target_cis'] == '70' and ab['samples'] == 'a,b,b2'
    pair = api.measure('calls', ds, samples=ab['samples'].split(','))
    assert '70 cis contacts' in ' '.join(pair.card_lines) and 'depth_targets.tsv' not in pair.text


def test_equal_depth_branch_calls_the_cooler_at_both_depths(tmp_path, monkeypatch):
    ds, seen = _two_maps(tmp_path, monkeypatch, {'a': 100, 'b': 50})
    result = api.measure('calls', ds, samples=['a', 'b'])
    calls = [j for j in seen if j['measure'] == 'calls']
    main = [j for j in calls if 'drawn-' not in j['inputs']['map']]
    drawn = [j for j in calls if 'drawn-' in j['inputs']['map']]
    # full depth: no .hic, the same route as the drawn maps; the registered loop list is never bound
    assert len(main) == 2 and all(set(j['inputs']) == {'map'} for j in main)
    assert len(drawn) == 2 and all(set(j['inputs']) == {'map'} for j in drawn)
    assert len(result.equal_depth) == 1 and not hasattr(result, 'beside')
    (tmp_path / 'x').mkdir()
    ds, seen = _two_maps(tmp_path / 'x', monkeypatch, {'a': 100, 'b': 100})       # same depth: the .hic
    api.measure('calls', ds, samples=['a', 'b'])
    assert all(set(j['inputs']) == {'map', 'hic'} for j in seen if j['measure'] == 'calls')


def _reader(monkeypatch, record):
    """A second measure `read` (record) beside `calls` in the faked catalog."""
    get = api.catalog.get
    monkeypatch.setattr(api.catalog, 'get', lambda name: ('measure', record) if name == 'read' else get(name))


def test_a_per_sample_table_is_handed_on_with_the_sample_s_label(tmp_path, monkeypatch):
    ds, seen = _two_maps(tmp_path, monkeypatch, {'a': 100, 'b': 100})
    calls = api.measure('calls', ds, samples=['a', 'b'])
    # per-sample jobs: each reads its own sample's table, the label column holding the label
    _reader(monkeypatch, {'name': 'read', 'recipe': 'read.py', 'per': 'sample', 'inputs': {'map': 'm', 'loops': 'l'},
                          'parameters': {'resolution': {'default': 5000, 'type': 'int', 'level': 'q', 'source': 's'}},
                          'outputs': {'summary': {}}, 'summary': {'table': 'summary', 'columns': ['n']}})
    seen.clear()
    api.measure('read', ds, samples=['a', 'b'], loops=calls)
    bound = {j['label']: j['inputs']['loops'] for j in seen if j['measure'] == 'read'}
    for label, path in bound.items():
        assert Path(path).read_text() == f'chrom1\tstart1\tselected_on\nchr1\t100\t{label}\n'
        assert Path(path).parent == tmp_path / 'work' / 'content'
    assert bound['a'] != bound['b']          # one cached table, two labels: two inputs, two job keys
    # blank lines are skipped; a row with another number of fields than the header is refused, naming the file
    table = tmp_path / 'blank.tsv'
    table.write_text('chrom1\tstart1\n\nchr1\t100\n\n')
    record = {'outputs': {'loops': {'label_column': 'selected_on'}}}
    copy = measure_inputs._labelled(types.SimpleNamespace(record=record), 'loops', 'a', table)
    assert Path(copy).read_text() == 'chrom1\tstart1\tselected_on\nchr1\t100\ta\n'
    table.write_text('chrom1\tstart1\nchr1\t100\nchr1\n')
    with pytest.raises(api.MeasureError, match=r'blank.tsv'):
        measure_inputs._labelled(types.SimpleNamespace(record=record), 'loops', 'a', table)
    # a group job reading every map: one sample's table as one file, several refused naming the set to make
    _reader(monkeypatch, {'name': 'read', 'recipe': 'read.py', 'per': 'group', 'inputs': {'maps': 'm', 'loops': 'l'},
                          'parameters': {'resolution': {'default': 5000, 'type': 'int', 'level': 'q', 'source': 's'}},
                          'outputs': {'summary': {}}, 'summary': {'table': 'summary', 'columns': ['n']}})
    one = api.measure('calls', ds, samples=['a'])
    seen.clear()
    api.measure('read', ds, samples=['a', 'b'], loops=one)
    job = next(j for j in seen if j['measure'] == 'read')
    assert job['inputs']['loops'] == bound['a']
    with pytest.raises(api.MeasureError) as refused:
        api.measure('read', ds, samples=['a', 'b'], loops=calls)
    assert 'one_set' in str(refused.value)                # the set to make instead
    # a group job that reads no map takes them as a list, each labelled
    _reader(monkeypatch, {'name': 'read', 'recipe': 'read.py', 'per': 'group', 'inputs': {'loops': 'l'},
                          'parameters': {}, 'outputs': {'summary': {}}})
    seen.clear()
    api.measure('read', ds, loops=calls)
    items = next(j for j in seen if j['measure'] == 'read')['inputs']['loops']
    assert [(x['label'], x['path']) for x in items] == [('a', bound['a']), ('b', bound['b'])]


def test_a_fixed_set_is_not_redone_and_opens_no_equal_depth_branch(tmp_path, monkeypatch):
    ds, seen = _two_maps(tmp_path, monkeypatch, {'a': 100, 'b': 50})
    calls = api.measure('calls', ds, samples=['a', 'b'], depth_draws=0)
    record = {'name': 'read', 'recipe': 'read.py', 'per': 'group', 'inputs': {'loops': 'l'}, 'parameters': {},
              'outputs': {'summary': {}}, 'summary': {'table': 'summary', 'columns': ['n']},
              'depth_sensitive': {'draws': 1, 'source': 's'}}
    _reader(monkeypatch, record)
    # calls that can be made again on drawn maps: redone, the branch opens
    seen.clear()
    read = api.measure('read', ds, loops=calls)
    assert len(read.equal_depth) == 1 and any('drawn-' in j['inputs'].get('map', '') for j in seen)
    assert 'Recomputed on each draw: loops' in ' '.join(read.card_lines)
    # the same calls declared a fixed set: used as they are, no branch, said in Choices
    calls.record = dict(calls.record, equal_depth_branch='as_given')
    assert api._redo_inputs(calls, {'targets': {}, 'seed': 0}) is calls
    seen.clear()
    read = api.measure('read', ds, loops=calls, label='fixed')
    assert 'Recomputed on each draw' not in ' '.join(read.card_lines)
    assert not read.equal_depth and not any('drawn-' in j['inputs'].get('map', '') for j in seen)
    assert not any(p['kind'] == 'depth' and p['object'] == 'read' for p in read.problems)   # (the input's own is carried)


def test_samples_lists_registered_feature_files(tmp_path, monkeypatch, capsys):
    from hicrun import cli
    _two_maps(tmp_path, monkeypatch, {'a': 100, 'b': 100})
    real = hicrun.dataset
    monkeypatch.setattr(hicrun, 'dataset', lambda name: real(str(tmp_path / 'd.yaml')))
    for argv in (['samples', 'd'], ['samples', 'd', '--detail']):
        try:
            cli.main(argv)
        except SystemExit:
            pass
    folded, detail = capsys.readouterr().out.split('Dataset(')[1:]
    # by default one line a kind, with how many samples have one; --detail gives each sample's path
    assert 'of 2 samples (Juicer HiCCUPS' in folded and f'{tmp_path}/a.bedpe' not in folded and '--detail' in folded
    assert f'{tmp_path}/a.bedpe' in detail and 'Juicer HiCCUPS' in detail


def test_samples_shows_the_registration_s_notes_defaults_and_files_without_their_digests(tmp_path):
    from hicrun import cli, data
    reg = tmp_path / 'd.yaml'
    reg.write_text(yaml.safe_dump({
        'schema_version': 1, 'assembly': 'hg38', 'samples': {'a': {'condition': 'c', 'files': {}}},
        'notes': ['Two cultures of donor 415.'], 'defaults': {'reference_condition': 'c'},
        'external_sets': {'genes': {'type': 'gene_set', 'path': '/x/genes.tsv', 'file': {'path': '/x/genes.tsv',
                                                                                   'sha256': 'f' * 64, 'mtime_ns': 1}}},
        'published_rna_files': {'GSM1': {'condition': 'c', 'file': {'path': '/x/rna.txt.gz', 'sha256': 'e' * 64}}},
        'time_axis': {'field': 'hours'}}))
    text = cli.registration_text(data.Dataset('d', reg))
    assert all(x in text for x in ('Two cultures of donor 415.', 'reference_condition', '/x/genes.tsv', '/x/rna.txt.gz',
                                   'time_axis'))
    assert 'sha256' not in text and 'fff' not in text and 'mtime' not in text


def test_pooled_per_condition_jobs_and_the_hic_read_with_one_caller_only(tmp_path, monkeypatch):
    cis = {'a1': 100, 'a2': 60, 'b': 50}
    pool = {'default': 'none', 'choices': ['none', 'full_depth', 'equal_depth'], 'level': 'q', 'source': 's'}
    caller = {'default': 'dots', 'choices': ['dots', 'hiccups'], 'level': 'c', 'source': 's'}
    ds, seen = _two_maps(tmp_path, monkeypatch, cis, {'a1': 'A', 'a2': 'A', 'b': 'B'}, pooled_by='pool',
                         inputs_when={'hic': {'caller': 'hiccups'}})
    record = api.catalog.get('calls')[1]
    record['parameters'].update(pool=pool, caller=caller)
    record['inputs']['maps'] = 'optional: one condition\'s maps'
    # the .hic is read with caller hiccups only: not bound, not keyed, and refused when given, with dots
    api.measure('calls', ds, depth_draws=0)
    assert all(set(j['inputs']) == {'map'} for j in seen if j['measure'] == 'calls')
    with pytest.raises(api.MeasureError, match=r"hic="):
        api.measure('calls', ds, hic={'b': 'x.hic'})
    seen.clear()
    api.measure('calls', ds, depth_draws=0, caller='hiccups')
    assert all(set(j['inputs']) == {'map', 'hic'} for j in seen if j['measure'] == 'calls')
    own = {j['label']: j for j in seen if j['measure'] == 'calls'}       # caller hiccups, per sample
    # pooled: one job per condition reading its maps, no .hic, no equal-depth branch, pool itself not in the key; a
    # condition of one map (B) is that sample's own job, with its .hic under hiccups: the per-sample call's cache
    seen.clear()
    full = api.measure('calls', ds, pool='full_depth')
    jobs = {j['label']: j for j in seen if j['measure'] == 'calls'}
    assert set(jobs) == {'A', 'b'} and not full.equal_depth
    assert [m['label'] for m in jobs['A']['inputs']['maps']] == ['a1', 'a2'] and set(jobs['A']['inputs']) == {'maps'}
    assert 'pool' not in jobs['A']['params'] and 'draw_cis' not in jobs['A']['params'], jobs['A']
    assert set(jobs['b']['inputs']) == {'map'} and jobs['b']['params']['pool'] == 'none', jobs['b']
    seen.clear()
    api.measure('calls', ds, pool='full_depth', caller='hiccups')
    hic = {j['label']: j for j in seen if j['measure'] == 'calls'}
    assert (hic['b']['inputs'], hic['b']['params']) == (own['b']['inputs'], own['b']['params']), (hic['b'], own['b'])
    assert set(hic['A']['inputs']) == {'maps'}
    # equal depth: the deeper condition drawn to the shallowest's cis contacts; the shallowest's job is its full_depth job
    seen.clear()
    api.measure('calls', ds, pool='equal_depth')
    equal = {j['label']: j for j in seen if j['measure'] == 'calls'}
    assert equal['A']['params']['draw_cis'] == 50 and equal['b']['params'] == jobs['b']['params']
    assert equal['b']['inputs'] == jobs['b']['inputs']
    # a made input other than a list made by condition (each) is refused in the pooled path in its own words
    monkeypatch.setattr(api, '_again', lambda *a, **k: types.SimpleNamespace(errors=[], jobs={}, folder='made', params={}))
    record['made_by'] = {'x': {'measure': 'other', 'params': []}}
    with pytest.raises(api.MeasureError, match=r"pool='none'"):
        api.measure('calls', ds, pool='full_depth')
    del record['made_by']


def test_an_input_made_by_another_measure_or_given(tmp_path, monkeypatch):
    cis = {'a1': 100, 'a2': 60, 'b': 50}
    ds, seen = _two_maps(tmp_path, monkeypatch, cis, {'a1': 'A', 'a2': 'A', 'b': 'B'}, pooled_by='pool')
    record = api.catalog.get('calls')[1]
    record['parameters']['pool'] = {'default': 'none', 'choices': ['none', 'full_depth'], 'level': 'q', 'source': 's'}
    record['inputs']['maps'] = 'optional: one condition\'s maps'
    finest = {'default': 'finest', 'finest': {'min': 10000}, 'type': 'int', 'level': 'q', 'source': 's'}
    _reader(monkeypatch, {'name': 'read', 'recipe': 'read.py', 'per': 'group', 'inputs': {'calls': 'the calls, or {name: one sample\'s calls}'},
                          'made_by': {'calls': {'measure': 'calls', 'params': ['pool']}},
                          'parameters': {'pool': {'default': 'full_depth', 'choices': ['full_depth', 'equal_depth'],
                                                  'level': 'q', 'source': 's', 'decision': 'd.'}, 'resolution': finest},
                          'outputs': {'summary': {}}})
    # not given: made by calls with this pool, one job per condition, each condition its own group, the pooled
    # table's own selected_on kept
    read = api.measure('read', ds)
    job = next(j for j in seen if j['measure'] == 'read')
    assert sorted((x['label'], x['group']) for x in job['inputs']['calls']) == [('A', 'A'), ('b', 'B')]
    by = {x['label']: x['path'] for x in job['inputs']['calls']}
    assert Path(by['A']).read_text().endswith('\ta1;a2\n') and Path(by['b']).read_text().endswith('\tb\n')
    assert any(c['param'] == 'pool' and c['how'] == 'default' for c in read.choices), read.choices   # read: a decision
    # given: read as it is, no layer resolved (the measure reads no map), a parameter that makes it refused
    calls = api.measure('calls', ds, samples=['a1', 'b'], depth_draws=0)
    seen.clear()
    given = api.measure('read', ds, calls=calls)
    assert not any(c['param'] == 'pool' for c in given.choices), given.choices      # not read: no Choices line
    job = next(j for j in seen if j['measure'] == 'read')
    assert [(x['label'], x['group']) for x in job['inputs']['calls']] == [('a1', 'A'), ('b', 'B')]
    assert job['params']['resolution'] == 'finest' and not any(j['measure'] == 'calls' for j in seen)
    with pytest.raises(api.MeasureError, match=r'calls= is given'):
        api.measure('read', ds, calls=calls, pool='equal_depth')
    # a per-sample result in a dict is one sample's labelled table; several samples there are refused
    one = api.measure('calls', ds, samples=['a1'], depth_draws=0)
    seen.clear()
    api.measure('read', ds, calls={'x': one})
    path = next(j for j in seen if j['measure'] == 'read')['inputs']['calls']['x']
    assert Path(path).read_text() == 'chrom1\tstart1\tselected_on\nchr1\t100\ta1\n'
    with pytest.raises(api.MeasureError, match=r'x='):
        api.measure('read', ds, calls={'x': calls})


def test_series_read_beside_supplied_input(tmp_path, monkeypatch):
    ds, seen = _two_maps(tmp_path, monkeypatch, {'a': 100, 'b': 100},
                         inputs={'map': 'the map', 'annotation': 'optional: shared track'})
    annotation = tmp_path / 'shared.tsv'
    annotation.write_text('chrom\tstart\nchr1\t0\n')
    tracks = api.measure('calls', ds, annotation=annotation)
    record = {'name': 'read', 'recipe': 'read.py', 'per': 'sample', 'inputs': {'map': 'm', 'track': 't'},
              'parameters': {'resolution': {'default': 5000, 'type': 'int', 'level': 'question', 'source': 's'}},
              'outputs': {'summary': {}}, 'summary': {'table': 'summary', 'columns': ['n']},
              'readings': {'main': {'column': 'n', 'answers': 'the given track'}},
              'beside_input': {'input': 'track', 'inherit': [], 'params': ['resolution'], 'inputs': ['annotation'],
                               'sources': {'calls': {'series': True, 'measure': 'calls', 'column': 'other_n',
                                                     'given_answers': 'individual tracks', 'answers': 'shared track'}}}}
    _reader(monkeypatch, record)
    plain = api.measure('read', ds, track=tracks)
    assert 'other_n' not in plain.values()[0]
    ds.record['series'] = {'time': 'stage'}
    for i, sample in enumerate(ds.samples()):
        sample.record['stage'] = i
    seen.clear()
    compared = api.measure('read', ds, track=tracks)
    assert compared.folder != plain.folder and 'individual tracks' in compared.text and 'shared track' in compared.text
    assert '| sample (condition) | individual tracks | shared track |' in compared.text
    assert 'other_n took' in ' '.join(compared.card_lines) and 'other_n took' not in compared.text
    for row in compared.values():
        assert f'| {row["sample"]} ({row["condition"]}) | {row["n"]} | {row["other_n"]} |' in compared.text
    assert len([j for j in seen if j['measure'] == 'read']) == 4
    assert all(float(r['other_n']) > float(r['n']) for r in compared.values())
    run = api.run_many

    def reused(*args, **kwargs):
        jobs = run(*args, **kwargs)
        for job in jobs:
            job.reused = True
        return jobs

    with monkeypatch.context() as reuse:
        reuse.setattr(api, 'run_many', reused)
        again = api.measure('read', ds, track=tracks)
        assert 'other_n' in again.values()[0] and 'other_n took' not in ' '.join(again.card_lines)
    # Compositions control their own inputs. They must not trigger another series or overwrite the direct result.
    with api.runlog.call():
        nested = api.measure('read', ds, track=tracks)
    assert nested.folder == plain.folder and 'other_n' not in nested.values()[0]
    assert 'other_n' in compared.values()[0] and 'also' not in record['readings']
    # Reopening a folder must recover the same shared annotation from its jobs. A missing annotation must
    # neither silently change the analysis nor prevent reading the supplied track.
    for job in tracks.jobs.values():
        (job.folder / 'job.json').write_text(json.dumps({'inputs': {'annotation': str(annotation)}}))
    seen.clear()
    reopened = api.measure('read', ds, track=tracks.folder)
    assert 'other_n' in reopened.values()[0]
    assert [j['inputs']['annotation'] for j in seen if j['measure'] == 'calls'] == [str(annotation)] * 2
    annotation.rename(tmp_path / 'moved.tsv')
    partial = api.measure('read', ds, track=tracks.folder)
    assert 'other_n' not in partial.values()[0] and 'additional reading unavailable' in partial.text


def test_made_inputs_each_follows_the_draw_any_other_is_made_at_full_depth(monkeypatch):
    # another layer of the same map (each) is made on the parent's drawn maps; a set made for the call (no each) is
    # made once at full depth and read on the drawn maps, so a depth check reads one set
    seen = []

    class Made:
        errors, jobs, folder, params = [], {}, 'made', {}

    def again(measure, ds, call, label=None, _draw=None, **kw):
        seen.append((measure, kw.get('resolution'), _draw))
        return Made()
    monkeypatch.setattr(api, '_again', again)
    record = {'made_by': {'layers': {'measure': 'calls', 'each': {'resolution': 'layers_at'}, 'params': 'all'},
                          'set': {'measure': 'other', 'params': ['pool']}}}
    params = {'layers_at': [10, 25], 'pool': 'full_depth', 'resolution': 10}
    api._made('calls', record, None, {'given': {}}, params, {}, {}, draw='drawn')
    assert seen == [('calls', 10, 'drawn'), ('calls', 25, 'drawn'), ('other', None, None)], seen


def test_a_default_list_of_layers_keeps_the_layers_every_map_stores_and_says_so(monkeypatch):
    # loop_calls' dots_resolutions [10000, 25000] on maps without a 25 kb layer (the demo's): called at 10 kb alone,
    # here and in reference_loops, which hands the list on; a list the caller gave is read as given
    seen = []

    class Made:
        errors, jobs, folder, params = [], {}, 'made', {}

    class Sample:
        def __init__(self, name):
            self.name = name

        def resolutions(self):
            return [5000, 10000, 30000]

    class Data:
        def sample(self, name):
            return Sample(name)

    monkeypatch.setattr(api, '_again', lambda measure, ds, call, label=None, _draw=None, **kw: seen.append(kw) or Made())
    calls = {'name': 'calls', 'parameters': {'layers_at': {'default': [10000, 25000]}},
             'made_by': {'layers': {'measure': 'calls', 'each': {'resolution': 'layers_at'}, 'params': 'all'}}}
    monkeypatch.setattr(api.catalog, 'get', lambda name: ('measure', calls))
    params = {'layers_at': [10000, 25000], 'resolution': 10000}
    lines, _ = api._made('calls', calls, Data(), {'given': {}, 'samples': ['a', 'b']}, params, {}, {})
    assert params['layers_at'] == [10000] and seen == []            # one layer: called at it, nothing made per layer
    assert lines[0].startswith('layers_at [10000, 25000] -> [10000]') and 'shared layers [5000, 10000, 30000]' in lines[0]
    fixed = {'name': 'fixed', 'parameters': {'layers_at': {'default': [10000, 25000]}},
             'made_by': {'calls': {'measure': 'calls', 'params': ['layers_at']}}}
    params = {'layers_at': [10000, 25000]}
    lines, _ = api._made('fixed', fixed, Data(), {'given': {}, 'samples': ['a']}, params, {}, {})
    assert seen == [{'layers_at': [10000]}] and lines[0].startswith('layers_at [10000, 25000] -> [10000]')
    params = {'layers_at': [10000, 25000]}
    api._made('fixed', fixed, Data(), {'given': {'layers_at': [10000, 25000]}, 'samples': ['a']}, params, {}, {})
    assert seen[-1] == {'layers_at': [10000, 25000]}                 # given: read as given (loop_calls refuses it)


def test_made_by_each_names_one_list():
    rs.check_record({'_path': 'x.yaml', 'made_by': {'layers': {'measure': 'm', 'each': {'resolution': 'at'}}}})
    with pytest.raises(rs.AssetError, match=r'made_by.layers.each'):
        rs.check_record({'_path': 'x.yaml', 'made_by': {'layers': {'measure': 'm', 'each': {'a': 'b', 'c': 'd'}}}})


def test_stored_layers_nearest_within_bounds_and_resolution_alignment(monkeypatch):
    # Parameters with `layers: {min, max}` (loop_calls dots_resolutions: 4-28 kb) keep [10000, 25000] when shared,
    # substitute missing targets with nearest shared layer in log-scale within bounds, align symbolic resolution
    # to the finest chosen layer, refuse zero eligible layers before computing, and preserve explicit overrides.
    seen = []

    class Made:
        errors, jobs, folder, params = [], {}, 'made', {}

    class Sample:
        def __init__(self, name, res):
            self.name = name
            self._res = res

        def resolutions(self):
            return list(self._res)

    class Data:
        def __init__(self, by_name):
            self._by = {k: Sample(k, v) for k, v in by_name.items()}

        def sample(self, name):
            return self._by[name]

        def samples(self):
            return list(self._by.values())

    monkeypatch.setattr(api, '_again', lambda measure, ds, call, label=None, _draw=None, **kw: seen.append((measure, kw)) or Made())
    calls = {
        'name': 'loop_calls',
        'parameters': {
            'caller': {'default': 'dots'},
            'resolution': {'default': 'finest', 'finest': {'min': 10000}},
            'dots_resolutions': {'default': [10000, 25000], 'layers': {'min': 4000, 'max': 28000}},
        },
        'made_by': {'layers': {'measure': 'loop_calls', 'when': {'caller': 'dots'},
                               'each': {'resolution': 'dots_resolutions'}, 'params': 'all'}},
    }
    fixed = {
        'name': 'reference_loops',
        'parameters': {
            'caller': {'default': 'dots'},
            'resolution': {'default': 'finest', 'finest': {'min': 10000}},
            'dots_resolutions': {'default': [10000, 25000]},   # also inherits bounds from inner loop_calls
        },
        'made_by': {'calls': {'measure': 'loop_calls', 'params': ['caller', 'resolution', 'dots_resolutions']}},
    }
    monkeypatch.setattr(api.catalog, 'get', lambda name: ('measure', calls if name == 'loop_calls' else fixed))

    def run(record, by_name, given=None, **over):
        seen.clear()
        params = {'caller': 'dots', 'resolution': 'finest', 'dots_resolutions': [10000, 25000], **over}
        call = {'given': dict(given or {}), 'samples': list(by_name)}
        lines, _ = api._made(record['name'], record, Data(by_name), call, params, {}, {})
        return params, lines, list(seen)

    # 1. 4DN ladder: [10000, 25000] kept verbatim, no fallback line, resolution stays 'finest' for shared_layer
    p, lines, made = run(calls, {'a': [1000, 5000, 10000, 25000, 50000], 'b': [5000, 10000, 25000]})
    assert p['dots_resolutions'] == [10000, 25000] and p['resolution'] == 'finest'
    assert not any(l.startswith('dots_resolutions ') for l in lines)
    assert [kw['resolution'] for _, kw in made] == [10000, 25000]

    # 2. Binary ladder (default cooler zoomify): selects [8000, 16000] and aligns symbolic resolution -> 8000
    bin_res = [1000, 2000, 4000, 8000, 16000, 32000]
    p, lines, made = run(calls, {'a': bin_res, 'b': bin_res})
    assert p['dots_resolutions'] == [8000, 16000] and p['resolution'] == 8000
    assert lines[0].startswith('dots_resolutions [10000, 25000] -> [8000, 16000]: 10000, 25000 bp')
    assert '4 kb-28 kb' in lines[0] and [kw['resolution'] for _, kw in made] == [8000, 16000]
    assert 'not the 10 kb + 25 kb calls' in lines[0]

    # 3. 1000N ladder (GSE246947) and mixed binary+decimal (GSE178982): selects [10000, 20000], NOT [5000, 10000] or [5000, 8000]
    p, lines, made = run(calls, {'a': [1000, 2000, 5000, 10000, 20000, 50000]})
    assert p['dots_resolutions'] == [10000, 20000] and p['resolution'] == 10000
    assert [kw['resolution'] for _, kw in made] == [10000, 20000]
    p, _, _ = run(calls, {'a': [4000, 5000, 8000, 10000, 16000, 20000, 32000]})
    assert p['dots_resolutions'] == [10000, 20000] and p['resolution'] == 10000

    # 4. 1-5-10-30 kb ladder (dRAD21 demo): 10 kb is closest to both 10 and 25 kb in 4-28 kb -> [10000] alone
    p, lines, made = run(calls, {'a': [1000, 5000, 10000, 30000, 50000]})
    assert p['dots_resolutions'] == [10000] and p['resolution'] == 10000 and made == []
    assert 'at 10000 bp alone' in lines[0]
    assert 'not the 10 kb + 25 kb calls' in lines[0]

    # 5. Single eligible layer below finest.min (8 kb with 32 kb above, or 4-8 kb only): calls 8000 directly
    p, lines, made = run(calls, {'a': [1000, 2000, 8000, 32000]})
    assert p['dots_resolutions'] == [8000] and p['resolution'] == 8000 and made == []
    p, _, made = run(calls, {'a': [1000, 2000, 4000, 8000]})
    assert p['dots_resolutions'] == [8000] and p['resolution'] == 8000 and made == []
    p, _, made = run(calls, {'a': [20000, 40000]})
    assert p['dots_resolutions'] == [20000] and p['resolution'] == 20000 and made == []

    # 6. Zero eligible layers in 4-28 kb (coarse-only, fine-only, or disjoint): fails cleanly before computing
    for bad_maps in ({'a': [50000, 100000]}, {'a': [500, 1000, 2000]}, {'a': [8000, 16000], 'b': [10000, 20000]}):
        with pytest.raises(api.MeasureError, match=r'no shared layer in 4 kb-28 kb'):
            run(calls, bad_maps)

    # 7. Explicit dots_resolutions override is preserved verbatim; single explicit layer still aligns symbolic resolution
    p, lines, made = run(calls, {'a': [5000, 10000, 20000]}, given={'dots_resolutions': [5000, 10000]},
                         dots_resolutions=[5000, 10000])
    assert p['dots_resolutions'] == [5000, 10000] and [kw['resolution'] for _, kw in made] == [5000, 10000]
    p, lines, made = run(calls, {'a': [5000, 10000, 20000]}, given={'dots_resolutions': [20000]},
                         dots_resolutions=[20000])
    assert p['dots_resolutions'] == [20000] and p['resolution'] == 20000 and made == []

    # 8. reference_loops inherits bounds from inner loop_calls and forwards resolved layers + aligned resolution
    p, lines, made = run(fixed, {'a': bin_res, 'b': bin_res})
    assert p['dots_resolutions'] == [8000, 16000] and p['resolution'] == 8000
    assert made == [('loop_calls', {'caller': 'dots', 'resolution': 8000, 'dots_resolutions': [8000, 16000]})]
    assert lines[0].startswith('dots_resolutions [10000, 25000] -> [8000, 16000]')

    # 9. caller=hiccups does not trigger dots_resolutions fallback
    p, lines, made = run(calls, {'a': [50000, 100000]}, caller='hiccups')
    assert p['dots_resolutions'] == [10000, 25000] and lines == [] and made == []

    # A singleton reads the parent's map. Refuse conflicts before making even the pooled input.
    for record in (calls, fixed):
        with pytest.raises(api.MeasureError, match='single calling layer is 20000 bp'):
            given = {'resolution': 10000, 'dots_resolutions': (20000,)}
            run(record, {'a': [10000, 20000]}, given, **given)
        assert seen == []
        for ladder, given, layer in [
                ([5000, 10000, 30000], {'resolution': 5000}, 10000),
                ([5000, 10000, 20000], {'resolution': 10000, 'dots_resolutions': [20000]}, 20000),
                ([5000, 10000, 30000], {'resolution': 'coarsest'}, 10000)]:
            with pytest.raises(api.MeasureError, match=rf'resolution=.*dots_resolutions=.*single calling layer is {layer} bp'):
                run(record, {'a': ladder}, given, **given)
            assert seen == []
            matching = {**given, 'resolution': layer}
            p, lines, made = run(record, {'a': ladder}, matching, **matching)
            assert p['resolution'] == layer and p['dots_resolutions'] == [layer]
            assert any(f'{layer} bp (single calling layer' in line for line in lines)
            if record is fixed:
                assert made[0][1]['resolution'] == layer


def test_check_record_parameter_layers_bounds():
    rs.check_record({'_path': 'x.yaml', 'parameters': {'dots_resolutions': {'layers': {'min': 4000, 'max': 28000}}}})
    for bad in ({'min': 28000, 'max': 4000}, {'min': 4000}, {'min': True, 'max': 28000}, [4000, 28000]):
        with pytest.raises(rs.AssetError, match=r'parameters\.dots_resolutions\.layers'):
            rs.check_record({'_path': 'x.yaml', 'parameters': {'dots_resolutions': {'layers': bad}}})


def test_joined_inputs_carry_the_chromosomes_their_calls_read(tmp_path, monkeypatch):
    """A measure joining two inputs (joined_inputs) gets, for each one a call made, that call's chroms and the
    chromosomes each of its jobs read (their facts chroms, or track_peaks' chromosomes), per entry of a dict input; a
    given file says none. They are in the job key: two calls whose tables are alike but read other chromosomes are two
    jobs."""
    from hicrun import run
    ds, seen = _two_maps(tmp_path, monkeypatch, {'a': 100, 'b': 100})
    calls = api.measure('calls', ds, samples=['a', 'b'])
    calls.jobs['a'].facts['chroms'] = ['chr1', 'chr2']
    calls.jobs['b'].facts['chroms'] = ['chr1', 'chrX']
    given = tmp_path / 'sites.bed'
    given.write_text('chr1\t1\t2\n')
    _reader(monkeypatch, {'name': 'read', 'recipe': 'read.py', 'per': 'group', 'inputs': {'loops': 'l', 'sites': 'named files {name: BED}'},
                          'joined_inputs': ['loops', 'sites'], 'parameters': {}, 'outputs': {'summary': {}}})
    one = api.measure('calls', ds, samples=['b'])
    one.jobs['b'].facts['chromosomes'] = ['chr1']     # track_peaks' name for the list
    seen.clear()
    api.measure('read', ds, loops=calls, sites={'given': str(given), 'made': one})
    job = next(j for j in seen if j['measure'] == 'read')
    # each job's own list (not their union): a recipe reading two conditions' calls knows what each read
    assert job['input_chroms'] == {'loops': {'a': {'chroms': None, 'read': ['chr1', 'chr2']},
                                             'b': {'chroms': None, 'read': ['chr1', 'chrX']}},
                                   'sites': {'made': {'chroms': None, 'read': ['chr1']}}}
    key = lambda chroms: run.job_key(Path(hicrun.__file__), 'custardpy-3.6.1', {}, {}, {}, input_chroms=chroms)[0]
    assert key(None) == key({}) != key(job['input_chroms'])
    # a measure that declares none gets none
    _reader(monkeypatch, {'name': 'read', 'recipe': 'read.py', 'per': 'group', 'inputs': {'loops': 'l'},
                          'parameters': {}, 'outputs': {'summary': {}}})
    seen.clear()
    api.measure('read', ds, loops=calls)
    assert 'input_chroms' not in next(j for j in seen if j['measure'] == 'read')
    rs.check_record({'_path': 'x.yaml', 'inputs': {'a': 'a', 'b': 'b'}, 'joined_inputs': ['a', 'b']})
    for bad in (['a'], ['a', 'c'], 'a'):
        with pytest.raises(rs.AssetError, match='joined_inputs: two or more'):
            rs.check_record({'_path': 'x.yaml', 'inputs': {'a': 'a', 'b': 'b'}, 'joined_inputs': bad})


def test_a_call_named_as_an_input_is_read_as_its_result_and_anything_else_refused_before_a_job(tmp_path, monkeypatch):
    ds, seen = _two_maps(tmp_path, monkeypatch, {'a': 100, 'b': 100})
    calls = api.measure('calls', ds, samples=['a', 'b'])
    _reader(monkeypatch, {'name': 'read', 'recipe': 'read.py', 'per': 'sample', 'inputs': {'map': 'm', 'loops': 'l'},
                          'parameters': {'resolution': {'default': 5000, 'type': 'int', 'level': 'q', 'source': 's'}},
                          'outputs': {'summary': {}}, 'summary': {'table': 'summary', 'columns': ['n']}})
    bound = lambda: {j['label']: j['inputs']['loops'] for j in seen if j['measure'] == 'read'}
    seen.clear()
    api.measure('read', ds, samples=['a', 'b'], loops=calls)
    want = bound()
    # its folder, its RESULT.md's folder given relative to here, its run log number: each sample's own table
    monkeypatch.chdir(calls.folder.parent)
    for given in (str(calls.folder), calls.folder.name, calls.entry, str(calls.entry)):
        seen.clear()
        api.measure('read', ds, samples=['a', 'b'], loops=given)
        assert bound() == want
    # a file by a relative path is handed to the job whole
    monkeypatch.chdir(tmp_path)
    seen.clear()
    api.measure('read', ds, samples=['a', 'b'], loops='a.bedpe')
    assert set(bound().values()) == {str(tmp_path / 'a.bedpe')}
    # anything else is refused before any job starts, saying what was given and what the input takes
    (tmp_path / 'q').mkdir()
    (tmp_path / 'q' / 'steps.tsv').write_text(f'step\tmeasure\tstatus\tproblems\tresult\n'
                                              f'one\tcalls\tok\t0\t{calls.result_path}\n')
    for given, said in (('nope', 'nope'), (str(tmp_path / 'work'), ''), (str(tmp_path / 'q'), str(calls.folder)),
                        (999, '999')):
        seen.clear()
        with pytest.raises(api.MeasureError) as refused:
            api.measure('read', ds, samples=['a', 'b'], loops=given)
        assert said in str(refused.value) and not seen          # a query's folder: the step folder to give
