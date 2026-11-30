"""Registered feature files (registry files.features.<role>) are bound as registered_<role> inputs only when every
compared sample has one and never in an equal-depth branch; the sample's own .hic is bound also beside a cooler."""
import types

import pytest
import yaml

import hicrun
from hicrun import api


def _sample(name, files):
    return types.SimpleNamespace(name=name, record={'files': files})


def test_registered_features_bound_only_when_every_sample_has_them(tmp_path):
    loops = {'path': str(tmp_path / 'a.bedpe'), 'algorithm': 'HiCCUPS', 'sha256': 'x'}
    both = [_sample('a', {'mcool': {}, 'features': {'loop': loops}}), _sample('b', {'features': {'loop': loops}})]
    bound, notes = api._registered_features('loop_calls', {}, {'map', 'registered_loop'}, both, None)
    assert bound == {'a': {'registered_loop': {'path': loops['path'], 'algorithm': 'HiCCUPS'}},
                     'b': {'registered_loop': {'path': loops['path'], 'algorithm': 'HiCCUPS'}}} and not notes
    one = [both[0], _sample('c', {'mcool': {}})]
    bound, notes = api._registered_features('loop_calls', {}, {'map', 'registered_loop'}, one, None)
    assert bound == {} and '1 of 2 samples' in notes[0]
    bound, notes = api._registered_features('loop_calls', {}, {'map', 'registered_loop'}, both, {'seed': 0})
    assert bound == {} and 'equal-depth' in notes[0]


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
    monkeypatch.setattr(api, '_map_uris', lambda ds, samples, res, draw=None, carried=False: ({'a': f'{cool}::/resolutions/5000'}, [], []))
    monkeypatch.setattr(api, 'run_many', fake_run_many)
    ds = hicrun.dataset(str(reg))
    for draw, want in ((None, str(hic)), ({'targets': {}, 'seed': 0}, None)):
        seen.clear()
        with pytest.raises(RuntimeError):
            api.measure('calls', ds, samples=['a'], depth_draws=0, _draw=draw)
        assert seen and seen[0]['inputs'].get('hic') == want


def _two_maps(tmp_path, monkeypatch, cis):
    """A registry of two samples with a cooler, a .hic and registered loops; map_depth gives `cis` contacts each; the
    jobs are faked (each writes a summary row and a loops table) and recorded."""
    from hicrun import config
    from hicrun.data import Sample
    from hicrun.run import JobResult
    samples = {}
    for n in ('a', 'b'):
        for ext in ('mcool', 'hic', 'bedpe'):
            (tmp_path / f'{n}.{ext}').write_text(ext)
        samples[n] = {'condition': n, 'files': {
            'mcool': {'path': str(tmp_path / f'{n}.mcool'), 'resolutions': {5000: {}}},
            'hic': {'path': str(tmp_path / f'{n}.hic')},
            'features': {'loop': {'path': str(tmp_path / f'{n}.bedpe'), 'algorithm': 'Juicer HiCCUPS'}}}}
    reg = tmp_path / 'd.yaml'
    reg.write_text(yaml.safe_dump({'schema_version': 1, 'assembly': 'hg38', 'samples': samples}))
    record = {'name': 'calls', 'recipe': 'calls.py', 'per': 'sample',
              'inputs': {'map': 'the map', 'hic': 'optional: .hic', 'registered_loop': 'optional: registered'},
              'parameters': {'resolution': {'default': 5000, 'type': 'int', 'level': 'question', 'source': 's'}},
              'summary': {'table': 'summary', 'columns': ['n']}, 'outputs': {'summary': {}, 'loops': {}},
              'depth_sensitive': {'draws': 1, 'source': 's'}}
    depth_record = {'name': 'map_depth', 'recipe': 'map_depth.py', 'parameters': {}}
    seen = []

    def fake_run_many(jobs, cores_per_job=1):
        out = []
        for j in jobs:
            seen.append(j)
            folder = tmp_path / 'jobs' / f'{j["measure"]}-{j["label"]}-{len(seen)}'
            folder.mkdir(parents=True)
            if j['measure'] == 'map_depth':
                (folder / 'depth.tsv').write_text('total_contacts\tcis_contacts\tcis_share\tmap_resolution_bp\n'
                                                  f'{cis[j["label"]]}\t{cis[j["label"]]}\t1\t5000\n')
                (folder / 'chroms.tsv').write_text(f'chrom\tcis_contacts\nchr1\t{cis[j["label"]]}\n')
                out.append(JobResult(j['label'], folder, {'depth': str(folder / 'depth.tsv'),
                                                          'chroms': str(folder / 'chroms.tsv')}, {}, {}, [], 0, False))
                continue
            (folder / 'summary.tsv').write_text(f'sample\tn\n{j["label"]}\t{len(seen)}\n')
            (folder / 'loops.tsv').write_text('chrom1\n')
            facts = {'beside': 'agree'} if 'beside_of' in j['inputs'] else {}
            out.append(JobResult(j['label'], folder, {'summary': str(folder / 'summary.tsv'),
                                                      'loops': str(folder / 'loops.tsv')}, {}, facts, [], 0, False))
        return out

    monkeypatch.setattr(api.catalog, 'get', lambda name: ('measure', depth_record if name == 'map_depth' else record))
    monkeypatch.setattr(api, '_map_uris', lambda ds, samples, res, draw=None, carried=False: (
        {s.name: f'{tmp_path}/{"drawn-" if draw else ""}{s.name}.mcool::/resolutions/5000' for s in samples}, [], []))
    monkeypatch.setattr(api, 'run_many', fake_run_many)
    monkeypatch.setattr(Sample, 'weight_notes', lambda self, *a, **k: [])
    monkeypatch.setattr(config, 'work', lambda: tmp_path / 'work')
    monkeypatch.setattr(api, '_write_card', lambda result, rows: None)      # the card is not under test here
    return hicrun.dataset(str(reg)), seen


def test_equal_depth_branch_calls_both_depths_and_reads_registered_beside(tmp_path, monkeypatch):
    ds, seen = _two_maps(tmp_path, monkeypatch, {'a': 100, 'b': 50})
    result = api.measure('calls', ds, samples=['a', 'b'])
    calls = [j for j in seen if j['measure'] == 'calls']
    main = [j for j in calls if 'beside_of' not in j['inputs'] and 'drawn-' not in j['inputs']['map']]
    drawn = [j for j in calls if 'drawn-' in j['inputs']['map']]
    side = [j for j in calls if 'beside_of' in j['inputs']]
    # full depth: no registered result and no .hic, the same route as the drawn maps
    assert len(main) == 2 and all('registered_loop' not in j['inputs'] and 'hic' not in j['inputs'] for j in main)
    assert len(drawn) == 2 and all('registered_loop' not in j['inputs'] for j in drawn)
    # the registered reading beside: the registered file, and the call's tables to compare with
    assert len(side) == 2 and all(j['inputs']['registered_loop']['algorithm'] == 'Juicer HiCCUPS' for j in side)
    assert {j['label']: j['inputs']['beside_of']['loops'] for j in side} == \
        {r.label: r.tables['loops'] for r in result.jobs.values()}
    assert len(result.beside) == 1 and len(result.equal_depth) == 1
    assert 'Registered reading beside' in result.text and 'a: agree' in result.text and '_beside_line' not in result.params
    assert any('one method at both depths' in n for n in result.notes)


def test_registered_calls_stay_the_main_reading_without_a_branch(tmp_path, monkeypatch):
    ds, seen = _two_maps(tmp_path, monkeypatch, {'a': 100, 'b': 100})       # same depth: no branch
    result = api.measure('calls', ds, samples=['a', 'b'])
    calls = [j for j in seen if j['measure'] == 'calls']
    assert len(calls) == 2 and all('registered_loop' in j['inputs'] and 'hic' in j['inputs'] for j in calls)
    assert not result.beside and not result.equal_depth
    (tmp_path / 'x').mkdir()
    ds, seen = _two_maps(tmp_path / 'x', monkeypatch, {'a': 100, 'b': 50})
    result = api.measure('calls', ds, samples=['a', 'b'], depth_draws=0)     # different depths, branch off
    calls = [j for j in seen if j['measure'] == 'calls']
    assert len(calls) == 2 and all('registered_loop' in j['inputs'] for j in calls) and not result.beside


def test_samples_prints_the_registration_s_notes_defaults_and_registered_files(tmp_path):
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
    assert '- Two cultures of donor 415.' in text and 'Defaults: reference_condition: c' in text
    assert 'genes  gene_set  /x/genes.tsv' in text and 'GSM1  c          /x/rna.txt.gz' in text
    assert 'a measure takes the path, not the name' in text
    assert 'sha256' not in text and 'fff' not in text and 'mtime' not in text
    assert text.endswith(f'Also in the registration ({reg}): time_axis')
