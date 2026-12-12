"""The records `hic ui` and `hic export` read, on a synthetic work folder: which calls belong to a session, the pages
made from them with nothing active and no private path, and the bundle that replays a run and checks every input and
output by digest."""
import json
import subprocess
from pathlib import Path
from types import SimpleNamespace
from zipfile import ZipFile

import pytest

from hicrun import config, export, run
from hicrun.ui import build, markdown
from hicrun.ui.history import History


def test_markdown_rejects_active_html():
    got = markdown.render('''# Reading

**Observed** *cis* `value` [paper](https://example.org/paper) [bad](javascript:alert)
<img src=x onerror=x>

- one
- two

| Sample | Contact count |
| ------ | ------------: |
| one | 12 |

```py
3 < 4
```
''')
    assert 'href="https://example.org/paper"' in got and 'javascript:' not in got
    assert '&lt;img' in got and '<img' not in got and '3 &lt; 4' in got


def test_history_finds_the_calls_of_a_relocated_folder_and_groups_them_by_the_hour(tmp_path):
    work = tmp_path / 'copied'
    for item in ('A', 'B', 'C', 'D'):
        folder = work / 'measure' / item
        folder.mkdir(parents=True)
        (folder / 'RESULT.md').write_text(f'# {item}\n')
    (work / 'RUNLOG.md').write_text(
        '# Run log\n\n1. 09:01:00 measure A: ok — /previous/hic/measure/A/RESULT.md\n'
        '2. 09:25:00 measure B: ok — /previous/hic/measure/B/RESULT.md\n'
        '3. 10:30:00 measure C: ok — /previous/hic/measure/C/RESULT.md\n'
        '4. 13:00:00 measure D: ok — /previous/hic/measure/D/RESULT.md\n')
    history = History(work)
    assert [[call['number'] for call in group] for group in history.outside] == [[4], [3], [1, 2]]
    assert {c['number']: c['path'] for c in history.calls}[3] == work / 'measure/C/RESULT.md'
    target = tmp_path / 'site'
    target.mkdir()
    build(history, target, datasets={})
    assert all((target / 'calls' / str(n) / 'index.html').exists() for n in (1, 2, 3, 4))


def test_export_replays_bound_jobs_and_checks_inputs_and_output_digests(tmp_path, monkeypatch, capsys):
    work = tmp_path / 'original'
    input_path = tmp_path / 'input.mcool'
    input_path.write_bytes(b'original contact map')
    image = tmp_path / 'example.sif'
    image.write_bytes(b'mock image')
    image_sha = export.sha256(image)
    assets = tmp_path / 'assets'
    recipe = assets / 'recipes' / 'example.py'
    recipe.parent.mkdir(parents=True)
    recipe.write_text('# asset checked independently\n')
    monkeypatch.setenv('HICRUN_ASSETS', str(assets))
    monkeypatch.setenv('HICRUN_WORK', str(work))
    config.config.cache_clear()
    scope = {'core_commit': 'a' * 40, 'assets_commit': 'b' * 40,
             'assets_digest': config.assets_digest(assets), 'hicrun_version': '0.9.0'}
    monkeypatch.setattr(export.provenance, 'snapshot', lambda: scope)
    monkeypatch.setattr(export.catalog, 'images', lambda: {'example': {'sha256': image_sha}})
    monkeypatch.setattr(run, 'image_of', lambda _: (image, {}))
    monkeypatch.setenv('HICRUN_REGISTRY', str(tmp_path / 'registry'))
    config.config.cache_clear()
    registry_path = tmp_path / 'registry' / 'registered.yaml'
    registry_path.parent.mkdir()
    registry_path.write_text(
        f'assembly: test\nsamples:\n  s:\n    replicate: 1\n    files:\n      mcool:\n'
        f'        path: {input_path}\n        url: https://example.org/input\n'
    )
    ledger = []
    previous = input_path
    for number in (1, 2):
        folder = work / 'jobs' / 'example' / str(number)
        (folder / 'out').mkdir(parents=True)
        output = folder / 'out' / 'counts.tsv'
        output.write_text(f'count\n{number}\n')
        bound = str(previous) + ('::/resolutions/1' if number == 1 else '')
        export.dump(folder / 'job.json', {
            'inputs': {'data': bound}, 'params': {'value': number}, 'nproc': 2, 'references': {},
            'files': [[str(previous), previous.stat().st_size, previous.stat().st_mtime_ns]],
        })
        export.dump(folder / 'result.json', {'tables': {'counts': str(output)}})
        ledger.append({
            'id': str(number), 'kind': 'job', 'measure': 'example', 'label': 'sample',
            'image': 'example', 'image_sha256': image_sha, 'recipe': 'example.py', 'folder': str(folder),
            'recipe_sha256': export.sha256(recipe), 'outputs': {'counts': export.sha256(output)},
            'context': {'dataset': 'registered'},
        })
        previous = output
    ledger.append({'id': 'call', 'kind': 'measure', 'measure': 'example', 'provenance': scope})
    (work / 'ledger.jsonl').write_text(''.join(json.dumps(row) + '\n' for row in ledger))

    bundle = tmp_path / 'bundle'
    archive = export.create(str(work), bundle, zipped=True)
    assert export.loads(bundle / 'environment.json')['assets_commit'] == scope['assets_commit']
    with ZipFile(archive) as zipped:
        assert zipped.testzip() is None
    assert not (bundle / 'ro-crate-metadata.json').exists()
    assert 'verify.sh' in (bundle / 'reproduce.sh').read_text()
    assert subprocess.run(['sh', '-n', bundle / 'reproduce.sh'], check=False).returncode == 0
    assert str(input_path) not in (bundle / 'replay.json').read_text()
    assert str(input_path) not in (bundle / 'registry' / 'registered.yaml').read_text()
    external = export.loads(bundle / 'inputs.json')[0]
    supplied = bundle / external['path']
    supplied.parent.mkdir(parents=True)
    supplied.write_bytes(b'mutated')
    fresh = tmp_path / 'fresh'
    with pytest.raises(ValueError, match='checksum or size differs'):
        export.prepare(bundle, fresh, bundle / 'inputs')
    assert not fresh.exists()
    supplied.unlink()
    assert external['url'] == 'https://example.org/input'

    def fake_download(url, path, digest, **kwargs):
        assert url == external['url'] and digest == external['sha256']
        path.write_bytes(input_path.read_bytes())

    monkeypatch.setattr(export.fetch, 'download', fake_download)

    def fake_recipe(measure, label, recipe_name, *, inputs, params, **kwargs):
        number = params['value']
        if number == 1:
            assert inputs['data'] == str(supplied) + '::/resolutions/1'
        else:
            assert Path(inputs['data']).read_text() == 'count\n1\n'
        path = fresh / f'counts-{number}.tsv'
        path.write_text(f'count\n{number}\n')
        return SimpleNamespace(error=None, tables={'counts': str(path)}, files={})

    monkeypatch.setattr(run, 'run_job', fake_recipe)
    export.prepare(bundle, fresh, bundle / 'inputs')
    export.replay_job(bundle, fresh, 1)
    export.replay_job(bundle, fresh, 2)
    assert export.verify(bundle, fresh) == 0
    assert capsys.readouterr().out.count('MATCH') == 2
    (fresh / 'counts-2.tsv').write_text('count\n9\n')
    assert export.verify(bundle, fresh) == 1
    assert 'DIFFERS' in capsys.readouterr().out
    config.config.cache_clear()


def test_ui_keeps_links_to_archived_companion_tables(tmp_path):
    from hicrun.cli import main

    archive = tmp_path / 'archive'
    work = archive / 'hic'
    session = work / 'sessions' / 'example'
    session.mkdir(parents=True)
    export.dump(session / 'session.json', {'id': 'example', 'status': 'done', 'answer': 'answer.md'})
    (session / 'answer.md').write_text('[Contrasts](/workspace/tables/spatial.tsv)')
    (work / 'RUNLOG.md').write_text('# Run log\n')
    (archive / 'tables').mkdir()
    (archive / 'tables' / 'spatial.tsv').write_text('bin\tcount\n1\t2\n')
    target = tmp_path / 'site'
    assert main(['ui', '--work', str(archive), '--build', str(target)]) == 0
    download, = target.rglob('spatial.tsv')
    rel = download.relative_to(target).as_posix()
    assert f'href="../../{rel}"' in (target / 'sessions' / 'example' / 'index.html').read_text()   # a copy: relative
    assert download.read_text() == 'bin\tcount\n1\t2\n'


def test_replay_runs_independent_jobs_within_the_budget_and_waits_for_inputs(tmp_path, monkeypatch):
    from threading import Barrier

    bundle, work = tmp_path / 'bundle', tmp_path / 'work'
    bundle.mkdir()
    jobs = [
        {'id': 1, 'arguments': {}, 'cores': 2, 'backend': 'cpu'},
        {'id': 2, 'arguments': {}, 'cores': 1, 'backend': 'cpu'},
        {'id': 3, 'arguments': {'inputs': {'__hic_path__': {'job': 1}}}, 'cores': 5, 'backend': 'cpu'},
    ]
    export.dump(bundle / 'replay.json', {'jobs': jobs})
    monkeypatch.setattr(export, '_state', lambda *_: None)
    monkeypatch.setattr(config, 'cores', lambda: 3)
    together, complete = Barrier(2), set()

    def run_job(bundle, work, number, cores):
        if number in {1, 2}:
            assert cores == jobs[number - 1]['cores']
            together.wait()
        else:
            assert complete == {1, 2} and cores == 3
        complete.add(number)
        return 0

    monkeypatch.setattr(export, '_job_process', run_job)
    assert export.replay_all(bundle, work) == 0
    assert complete == {1, 2, 3}


def test_legacy_image_substitution_uses_only_the_registered_cpu_measure(monkeypatch):
    monkeypatch.setattr(export, '_replacement_images', lambda: {
        'slim': {'same_results_as': {'image': 'custardpy-3.6.1', 'measures': ['decay_curve']}}
    })
    original = {'image': 'custardpy-3.6.1', 'measure': 'decay_curve', 'backend': 'cpu'}
    jobs = [dict(original, id=1), dict(original, id=2, measure='loop_calls'), dict(original, id=3, backend='cuda')]
    monkeypatch.setattr(config, 'prefer_light_images', lambda: False)
    assert export._substitutes(jobs) == {}                   # off: every job in the image it recorded
    monkeypatch.setattr(config, 'prefer_light_images', lambda: True)
    assert export._substitutes(jobs) == {'1': 'slim'}


def test_replay_compares_cooler_content_when_file_metadata_changes(tmp_path, monkeypatch):
    bundle, work = tmp_path / 'bundle', tmp_path / 'work'
    (work / '.hic-replay').mkdir(parents=True)
    bundle.mkdir()
    output = work / 'output.cool'
    output.write_bytes(b'new creation date')
    export.dump(bundle / 'replay.json', {'jobs': [
        {'id': 1, 'measure': 'example', 'label': 'sample', 'outputs': [
            {'group': 'files', 'name': 'map', 'sha256': 'old-file-digest', 'cooler_sha256': 'v2:contact-digest'}]}]})
    export.dump(work / '.hic-replay' / 'run.json', {'manifest': export.sha256(bundle / 'replay.json')})
    export.dump(work / '.hic-replay' / '1.json', {'files': {'map': str(output)}})
    monkeypatch.setattr(export, 'cooler_digest', lambda _: 'v2:contact-digest')
    assert export.verify(bundle, work) == 0
    monkeypatch.setattr(export, 'cooler_digest', lambda _: 'changed pixels')
    assert export.verify(bundle, work) == 1


def test_cores_uses_process_affinity_and_honors_the_override(monkeypatch):
    monkeypatch.setattr(config, 'config', lambda: {})
    monkeypatch.setattr(export.os, 'sched_getaffinity', lambda pid: {3, 4, 9}, raising=False)
    assert config.cores() == 3
    monkeypatch.setattr(config, 'config', lambda: {'cores': 2})
    assert config.cores() == 2


@pytest.mark.parametrize('missing', ['provenance', 'output'])
def test_replay_fails_despite_matching_table_when_original_has_a_gap(tmp_path, monkeypatch, missing):
    work, bundle, fresh = (tmp_path / name for name in ('original', 'bundle', 'fresh'))
    work.mkdir()
    table = work / 'table.tsv'
    table.write_text('value\n1\n')
    scope = {'core_commit': 'a' * 40, 'assets_commit': 'b' * 40}
    job = {
        'kind': 'job', 'id': '1', 'measure': 'example', 'label': 'sample', 'recipe': 'example.py',
        'folder': str(work / 'job'), 'image': 'example', 'image_digest': '0' * 64,
        'replay': {'inputs': {}}, 'artifacts': {'tables': {'table': str(table)}},
        'provenance': scope if missing == 'output' else {},
    }
    if missing == 'output':
        job['artifacts']['files'] = {'plot': str(work / 'missing.png')}
    (work / 'ledger.jsonl').write_text(json.dumps(job) + '\n')
    monkeypatch.setattr(export.catalog, 'images', dict)
    export.create(str(work), bundle)
    manifest = export.loads(bundle / 'replay.json')
    state = fresh / '.hic-replay'
    state.mkdir(parents=True)
    export.dump(state / 'run.json', {'manifest': export.sha256(bundle / 'replay.json')})
    export.dump(state / '1.json', {'tables': {'table': str(table)}})
    assert export.verify(bundle, fresh) == 1
    assert manifest['incomplete'] and manifest['gaps']


def test_verify_accepts_a_completed_check_without_files_but_requires_declared_digests(tmp_path, monkeypatch):
    monkeypatch.setattr(export, '_state', lambda *_: (tmp_path, {}))
    job = {'id': 1, 'measure': 'check', 'label': 'sample', 'outputs': []}
    export.dump(tmp_path / 'replay.json', {'jobs': [job]})
    assert export.verify(tmp_path, tmp_path) == 1  # no replay
    export.dump(tmp_path / '1.json', {'failed': True})
    assert export.verify(tmp_path, tmp_path) == 1
    export.dump(tmp_path / '1.json', {'failed': False, 'tables': {}, 'files': {}})
    assert export.verify(tmp_path, tmp_path) == 0
    export.dump(tmp_path / '1.json', {'files': {'map': 'map.cool'}})
    assert export.verify(tmp_path, tmp_path) == 1
    job['outputs'].append({'group': 'files', 'name': 'map'})
    export.dump(tmp_path / 'replay.json', {'jobs': [job]})
    assert export.verify(tmp_path, tmp_path) == 1


def test_verify_rejects_a_gap_even_if_the_manifest_says_complete(tmp_path, monkeypatch):
    table = tmp_path / 'value.tsv'
    table.write_text('value\n1\n')
    export.dump(tmp_path / '1.json', {'tables': {'value': str(table)}})
    export.dump(tmp_path / 'replay.json', {'incomplete': False, 'gaps': ['missing provenance'], 'jobs': [
        {'id': 1, 'measure': 'example', 'label': 'sample',
         'outputs': [{'group': 'tables', 'name': 'value', 'sha256': export.sha256(table)}]},
    ]})
    monkeypatch.setattr(export, '_state', lambda *_: (tmp_path, {}))
    assert export.verify(tmp_path, tmp_path) == 1


def test_asset_content_digest_is_identical_with_a_release_receipt(tmp_path):
    (tmp_path / 'images.yaml').write_text('{}')
    before = config.assets_digest(tmp_path)
    (tmp_path / 'COMMIT').write_text('a' * 40)
    assert config.assets_digest(tmp_path) == before


def test_single_session_export_copies_only_that_sessions_scripts(tmp_path, monkeypatch):
    work, target = tmp_path / 'work', tmp_path / 'bundle'
    session = work / 'sessions' / 'only'
    session.mkdir(parents=True)
    export.dump(session / 'session.json', {'id': 'only', 'status': 'done', 'started': '2000-01-01T00:00:00Z'})
    (session / 'included.py').write_text('# recorded')
    (work / 'outside.py').write_text('# work-wide')
    (session / 'answer.md').write_text('[Earlier script](../../outside.py)')
    monkeypatch.setattr(config, 'work', lambda: work)
    export.create('only', target)
    assert (target / 'included.py').read_text() == '# recorded' and not (target / 'agent-scripts').exists()
    assert all(path.read_bytes() != b'# work-wide' for path in target.rglob('*') if path.is_file())


@pytest.mark.parametrize('change', ['index', 'weight', 'divisive_weights', 'bin-size', 'genome-assembly', 'creation-date'])
def test_cooler_digest_tracks_interpretation_but_ignores_creation_date(tmp_path, change):
    h5py = pytest.importorskip('h5py')
    from hicrun._cooler_digest import digest

    path = tmp_path / 'fixture.mcool'
    with h5py.File(path, 'w') as handle:
        layer = handle.create_group('resolutions/10')
        layer['chroms/name'] = [b'chr1']
        layer['bins/weight'] = [1.0, 2.0]
        layer['pixels/count'] = [5, 3]
        layer['indexes/bin1_offset'] = [0, 1, 2]
    before = digest(path)
    with h5py.File(path, 'r+') as handle:
        layer = handle['resolutions/10']
        if change == 'index':
            layer['indexes/bin1_offset'][1] = 0
        elif change in {'weight', 'divisive_weights'}:
            layer['bins/weight'].attrs['converged' if change == 'weight' else change] = True
        else:
            layer.attrs[change] = {'bin-size': 10, 'genome-assembly': 'test', 'creation-date': '2026-12-08'}[change]
    assert (digest(path) == before) == (change == 'creation-date')


def test_replay_accepts_only_declared_job_fields(tmp_path, monkeypatch):
    descriptor = {'inputs': {}, 'params': {}, 'out_dir': 'unrecognized'}
    bundle, work = tmp_path / 'bundle', tmp_path / 'work'
    bundle.mkdir()
    export.dump(bundle / 'replay.json', {'jobs': [
        {'recipe': 'example.py', 'measure': 'example', 'label': 'example', 'recipe_sha256': None,
         'image': 'example', 'cores': 1, 'backend': 'cpu', 'arguments': descriptor},
    ]})
    monkeypatch.setattr(export, '_state', lambda *_: (tmp_path, {'inputs': {}}))
    args = {}

    def run_recipe(*_, **kwargs):
        args.update(kwargs)
        return SimpleNamespace(tables={}, files={}, error=None)

    monkeypatch.setattr(run, 'run_job', run_recipe)
    assert export.replay_job(bundle, work, 1) == 0
    assert 'out_dir' not in args


def test_replay_refuses_an_unbound_absolute_path(tmp_path):
    with pytest.raises(ValueError):
        export._argument({'inputs': {'map': [str(tmp_path / 'fixture.cool')]}}, tmp_path, {})


def test_reference_under_work_is_external_with_source_and_checksum(tmp_path):
    work = tmp_path / 'work'
    refs = work / 'references' / 'hg38'
    refs.mkdir(parents=True)
    genome = refs / 'genome.fa'
    genome.write_text('>chr1\nAAA\n')
    (refs / 'reference.yaml').write_text('hg38:\n  fasta: https://example.org/genome.fa.gz\n')
    target = tmp_path / 'bundle'
    target.mkdir()
    bundle = export.Bundle(History(work), target)
    record = bundle._input(str(genome), {}, reference=True)
    assert record['kind'] == 'reference' and not record['bundled']
    assert record['sha256'] == export.sha256(genome)
    assert record['source_url'] == 'https://example.org/genome.fa.gz'
    assert not (target / record['path']).exists()


def test_overlapping_sessions_and_a_direct_call_keep_their_own_ledger_rows(tmp_path, monkeypatch):
    from hicrun import ledger, runlog

    monkeypatch.setattr(config, 'work', lambda: tmp_path)
    folder = tmp_path / 'queries' / 'same'
    folder.mkdir(parents=True)
    result = folder / 'RESULT.md'
    result.write_text('# query\n')
    for sid in ('a', 'b'):
        session = tmp_path / 'sessions' / sid
        session.mkdir(parents=True)
        export.dump(session / 'session.json', {'id': sid, 'status': 'done', 'call_attribution': 'session_id',
                                                'runlog_from': 1, 'runlog_to': 30})
    rows = {}
    for sid in ('a', None, 'b'):
        if sid:
            monkeypatch.setenv('HICRUN_SESSION_ID', sid)
        else:
            monkeypatch.delenv('HICRUN_SESSION_ID')
        with runlog.call('query', 'same'):
            rows[sid] = ledger.append(kind='query', query='same', folder=str(folder))
            runlog.write('query', 'same', 'ok', result)
    history = History(tmp_path)
    assert {s['id']: [call['record']['id'] for call in s['items']] for s in history.sessions} == {
        sid: [rows[sid]['id']] for sid in ('a', 'b')}
    assert [call['record']['id'] for group in history.outside for call in group] == [rows[None]['id']]


def test_methods_counts_recorded_sample_selection(tmp_path, monkeypatch):
    from hicrun import methods

    recorded = {'kind': 'measure', 'dataset': 'cohort', 'assembly': 'original-assembly',
                'samples': {'s1': 'A', 's2': 'B'}}
    historical = {'kind': 'measure', 'dataset': 'older-cohort'}
    monkeypatch.setattr(methods, 'run_rows', lambda *_: ('example', None, [recorded], [recorded, historical], []))
    got = methods.methods(work=tmp_path)
    assert 'cohort (original-assembly, A 1 map, B 1 map)' in got
    assert 'older-cohort' in got and 'older-cohort (' not in got


def test_query_pages_on_different_registrations_have_distinct_paths(tmp_path, monkeypatch):
    from hicrun import api

    query = tmp_path / 'query.py'
    query.write_text('def run(hic, dataset, params, folder):\n'
                     '    result = folder / "RESULT.md"\n'
                     '    result.write_text(dataset.name)\n'
                     '    return result\n')
    monkeypatch.setattr(config, 'work', lambda: tmp_path)
    monkeypatch.setattr(api.catalog, 'get', lambda _: ('query', {}))
    monkeypatch.setattr(api.catalog, 'query_code', lambda _: query)
    first, second = (api.query('q', SimpleNamespace(name=name, assembly='test')) for name in ('first', 'second'))
    assert first.read_text() == 'first' and second.read_text() == 'second'


def test_ui_takes_the_next_free_port(tmp_path, monkeypatch, capsys):
    import socket
    from hicrun import ui

    taken = socket.socket()
    taken.bind(('127.0.0.1', 0))
    taken.listen()
    port = taken.getsockname()[1]
    served = {}

    class Server(ui.HTTPServer):
        def serve_forever(self, *a, **k):
            served['port'] = self.server_port
            raise KeyboardInterrupt
    monkeypatch.setattr(ui, 'HTTPServer', Server)
    try:
        ui.serve(tmp_path, port)
    finally:
        taken.close()
    assert served['port'] != port and f'http://127.0.0.1:{served["port"]}/' in capsys.readouterr().out


def test_a_shared_snapshot_redacts_the_text_files_of_a_session_report(tmp_path):
    from hicrun.ui import Pages

    report = tmp_path / 'work' / 'sessions' / 's1' / 'report'
    (report / 'files').mkdir(parents=True)
    (report / 'report.html').write_text('<p>Folder: /home/someone/work/queries/q</p>')
    (report / 'files' / 'RESULT.md').write_text('Folder: /tmp/x/work/queries/q')
    (report / 'files' / 'fig.png').write_bytes(b'\x89PNG/home/kept')
    target = tmp_path / 'site'
    target.mkdir()
    pages = Pages(SimpleNamespace(work=tmp_path / 'work'), target, transform=export.redact)
    link = pages.report_link({'id': 's1', 'directory': report.parent})
    copied = (target / link.lstrip('/')).parent        # sessions/s1/report/
    assert '/home/' not in (copied / 'report.html').read_text()
    assert (copied / 'files' / 'RESULT.md').read_text() == 'Folder: [local path]'
    assert (copied / 'files' / 'fig.png').read_bytes() == b'\x89PNG/home/kept'


def test_a_calls_tables_are_at_their_paths_and_downloaded_named_by_the_call_and_the_sample(tmp_path):
    """A table is at its path in the work folder, beside the pages in a copy; it is downloaded named by its call and
    sample, so a table a script of one's own reads keeps them (a 12-10 trial's P(s) plot read 00006-curve.tsv,
    00012-curve.tsv, ... and scrambled the samples)."""
    from hicrun import ui
    (tmp_path / 'site').mkdir()
    pages = ui.Pages(SimpleNamespace(work=tmp_path), tmp_path / 'site')
    call = {'number': 3, 'path': tmp_path / 'calls' / 'q' / 'RESULT.md'}
    job = tmp_path / 'jobs' / 'decay_curve' / f'Control_1-{"a" * 16}' / 'out' / 'curve.tsv'
    again = tmp_path / 'jobs' / 'decay_curve' / f'Control_1-{"c" * 16}' / 'out' / 'curve.tsv'   # other parameters
    stored = tmp_path / 'store' / 'jobs' / 'decay_curve' / f'Rad21KD 1-{"b" * 16}' / 'out' / 'curve.tsv'
    own = tmp_path / 'calls' / 'q' / 'tables' / 'summary.tsv'
    for path in (job, again, stored, own):
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text('a\tb\n1\t2\n')
    names = [pages.table_name(call, p) for p in (job, again, stored, own)]
    assert names == ['call-3-decay_curve-Control_1-curve.tsv', 'call-3-decay_curve-Control_1-curve.tsv',
                     'call-3-decay_curve-Rad21KD_1-curve.tsv', 'call-3-tables-summary.tsv']
    links = [pages.asset(p) for p in (job, again, stored, own)]
    assert links == ['/' + p.relative_to(tmp_path).as_posix().replace(' ', '%20') for p in (job, again, stored, own)]
    assert all((tmp_path / 'site' / p.relative_to(tmp_path)).read_text() == 'a\tb\n1\t2\n' for p in (job, stored))


def test_methods_and_report_skip_newer_unfinished_sessions(tmp_path, monkeypatch):
    from hicrun import ledger, methods, report, runlog

    monkeypatch.setattr(config, 'work', lambda: tmp_path)
    for n, status in enumerate(('done', 'running', 'queued'), 1):
        session = tmp_path / 'sessions' / status
        session.mkdir(parents=True)
        export.dump(session / 'session.json', {'id': status, 'status': status, 'call_attribution': 'session_id',
                                                'started': f'2026-12-0{n}T00:00:00Z'})
        monkeypatch.setenv('HICRUN_SESSION_ID', status)
        with runlog.call('query', 'test'):
            ledger.append(kind='query', query='test', folder=str(session))
            runlog.write('query', 'test', 'ok', session / 'RESULT.md')
    monkeypatch.delenv('HICRUN_SESSION_ID')
    assert methods.run_rows()[0] == 'session done'
    reports = []
    monkeypatch.setattr(report, 'build', lambda work, sid, *args: reports.append(sid))
    for args in ([], ['last'], ['running']):
        report.main(args)
    assert reports == ['done', 'done', 'running']
    monkeypatch.setenv('HICRUN_SESSION_ID', 'running')
    assert methods.run_rows()[0] == 'session running'
    with pytest.raises(SystemExit, match='no finished session'):
        report.main([])
