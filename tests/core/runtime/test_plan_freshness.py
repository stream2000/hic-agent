"""Confirmed plans read only their bound inputs and guard them through dispatch."""
from copy import deepcopy
import hashlib
import os
from pathlib import Path
import shutil

import pytest
import yaml

from hicagent import compiler, plan_freshness
from hicagent.runtime_protocol import ProtocolError
from hicagent.schema import sha256_file
from tests.core.runtime.test_protocol import project  # shared synthetic operator fixture


def _map_record(path, *, complete=False):
    info = path.stat()
    result = {'path': str(path), 'size': info.st_size, 'mtime_ns': info.st_mtime_ns,
              'sha256': sha256_file(path), 'resolutions': {50000: {'chromsizes': {'chrA': 2000000}}}}
    if complete:
        result.update(ctime_ns=info.st_ctime_ns, ino=info.st_ino)
    return result


def _replace_with_same_size_and_mtime(path):
    original = path.stat()
    replacement = path.with_suffix('.replacement')
    payload = path.read_bytes()
    replacement.write_bytes(payload[:-1] + bytes([payload[-1] ^ 1]))
    os.utime(replacement, ns=(original.st_atime_ns, original.st_mtime_ns))
    replacement.replace(path)


@pytest.fixture
def selection(project):
    (project.assets / 'types/matrix.yaml').write_text(
        yaml.safe_dump({'prefix': 'mat', 'storage': 'matrix', 'identity_fields': []}))

    manifest = project.assets / 'operators' / 'toy.yaml'
    spec = yaml.safe_load(manifest.read_text())
    spec['operators']['toy']['inputs'] = {'matrices': {'type': 'matrix'}}
    manifest.write_text(yaml.safe_dump(spec))
    operator = manifest.with_suffix('.py')
    operator.write_text(operator.read_text().replace("str(params['choice'])",
        "str(len(inputs['matrices'][0].path.read_bytes()))"))

    selected = project.root / 'selected.mcool'
    unselected = project.root / 'unselected.mcool'
    fixture = Path(__file__).resolve().parents[2] / 'fixtures' / 'synth' / 'ctrl_rep1.mcool'
    shutil.copyfile(fixture, selected)
    shutil.copyfile(fixture, unselected)
    registry = project.registry / 'toy.yaml'
    selected_record = _map_record(selected)
    selected_record['resolutions'][50000].update(
        weight_columns=['weight'], weight_attributes={'weight': {'converged': [False]}})
    raw = {'assembly': 'synth1', 'samples': {
        'A': {'replicate': 1, 'condition': 'Control', 'files': {'mcool': selected_record},
              'alignment_stats': str(project.source)},
        'B': {'replicate': 2, 'condition': 'Control', 'files': {'mcool': _map_record(unselected)}}}}
    registry.write_text(yaml.safe_dump(raw))

    template = deepcopy(project.template)
    template['inputs'] = {'matrices': {'type': 'matrix', 'select': {'samples': ['A'], 'bin_size': 50000}}}
    template['steps'][0]['in'] = {'matrices': 'matrices'}
    (project.assets / 'queries' / 'toy' / 'query.yaml').write_text(yaml.safe_dump(template))
    project.ws = project.reopen()
    project.ws.register_assets()
    flow = project.root / 'read-one.yaml'
    flow.write_text(yaml.safe_dump({**template, 'name': 'read-one'}))
    return project.ws, flow, selected, unselected


def _count_map_hashes(monkeypatch, *paths):
    hashed = []
    original = hashlib.file_digest

    def record(stream, *args, **kwargs):
        path = Path(stream.name)
        if path in paths:
            hashed.append(path)
        return original(stream, *args, **kwargs)

    monkeypatch.setattr(hashlib, 'file_digest', record)
    return hashed


def test_unread_registry_payload_changes_leave_the_plan_ready(project, selection, monkeypatch):
    ws, flow, selected, unselected = selection
    hashed = _count_map_hashes(monkeypatch, selected, unselected, project.source)
    plan = ws.explain(flow=flow, params={'choice': 1})
    assert plan['status'] == 'ready', plan['decisions']
    assert hashed == [selected]
    _replace_with_same_size_and_mtime(unselected)
    project.source.write_text('new unread statistics')
    result = ws.run_plan(plan['plan_id'])
    assert result['status'] == 'completed'
    assert hashed == [selected]
    explained = ws.store.read_receipt(plan['explain_run_id'])
    confirmed = ws.store.read_receipt(result['run_id'])
    [note] = confirmed['dataset_notes']
    assert 'chrA' in note and 'weight' in note
    assert confirmed['dataset_notes'] == explained['dataset_notes']
    assert confirmed['compiled_from']['status'] == 'reused'


@pytest.mark.parametrize('during_dispatch', [False, True])
def test_selected_payload_change_with_restored_mtime_refuses_before_execution(selection, monkeypatch, during_dispatch):
    ws, flow, selected, _ = selection
    plan = ws.explain(flow=flow, params={'choice': 1})
    assert plan['status'] == 'ready', plan['decisions']
    calls = []
    compile_query = compiler.compile_query

    def count(*args, **kwargs):
        calls.append(1)
        return compile_query(*args, **kwargs)

    monkeypatch.setattr(compiler, 'compile_query', count)
    if during_dispatch:
        original = ws._run

        def race(**kwargs):
            if kwargs.get('lifecycle'):
                _replace_with_same_size_and_mtime(selected)
            return original(**kwargs)

        monkeypatch.setattr(ws, '_run', race)
    else:
        _replace_with_same_size_and_mtime(selected)
    with pytest.raises(ProtocolError) as error:
        ws.run_plan(plan['plan_id'])
    assert error.value.code == 'stale_plan'
    stored = ws.store.get_record('plans', plan['plan_id'])
    assert stored['status'] == 'stale'
    assert 'run_id' not in stored
    assert not list((ws.store.root / 'objects').glob('*/identity.json'))
    validation = ws.store.read_receipt(plan['explain_run_id'])['compiled_from']
    assert validation['reason'] in ('input_files_changed', 'input_file_metadata_changed')
    if during_dispatch:     # the dispatch compile saw the change
        assert calls == [1] and validation['status'] == 'recompiled'
    else:                   # refused before any compile; the caller explains again
        assert calls == [] and validation['status'] == 'stale'


def test_registered_digest_shortcuts_only_a_matching_full_stat(project, selection, monkeypatch):
    _, flow, selected, _ = selection
    registry = project.registry / 'toy.yaml'
    raw = yaml.safe_load(registry.read_text())
    raw['samples']['A']['files']['mcool'] = _map_record(selected, complete=True)
    registry.write_text(yaml.safe_dump(raw))
    ws = project.reopen()
    hashed = _count_map_hashes(monkeypatch, selected)
    plan = ws.explain(flow=flow, params={'choice': 1})
    assert plan['status'] == 'ready', plan['decisions']
    assert hashed == []
    _replace_with_same_size_and_mtime(selected)
    with pytest.raises(ProtocolError) as error:
        ws.run_plan(plan['plan_id'])
    assert error.value.code == 'stale_plan'
    assert hashed == [selected]


def test_a_record_that_names_its_size_bytes_gets_the_same_stat_match(tmp_path):
    """Conversion provenance (rao2017 source_hic, source_image) records the size under bytes; such a record must still
    attest by stat, and a rewrite of the file must not."""
    path = tmp_path / 'map.hic'
    path.write_bytes(b'contact bytes' * 100)
    record = _map_record(path, complete=True)
    record['bytes'] = record.pop('size')
    key = plan_freshness._stat_key(path.stat())
    assert plan_freshness.stat_matches(record, key)
    assert plan_freshness.attestation(path, record) == plan_freshness.STAT_MATCH
    _replace_with_same_size_and_mtime(path)
    assert not plan_freshness.stat_matches(record, plan_freshness._stat_key(path.stat()))


def test_a_large_input_is_hashed_once_across_processes_and_a_replacement_is_still_caught(project, selection, monkeypatch):
    """B2: a plan of eight 2.4 GB .hic files rehashed all of them on every compile. The digest is kept by path and full
    stat key, so a new process reuses it and a file replaced with the same size and mtime is hashed again."""
    _, flow, selected, _ = selection
    monkeypatch.setattr(plan_freshness, 'KEEP_DIGEST_BYTES', 0)
    hashed = _count_map_hashes(monkeypatch, selected)
    first = project.reopen().explain(flow=flow, params={'choice': 1})
    assert first['status'] == 'ready', first['decisions']
    plan_freshness._digest.cache_clear()  # what a new process starts with
    ws = project.reopen()
    second = ws.explain(flow=flow, params={'choice': 2})
    assert second['status'] == 'ready', second['decisions']
    assert hashed == [selected]
    _replace_with_same_size_and_mtime(selected)
    plan_freshness._digest.cache_clear()
    with pytest.raises(ProtocolError) as error:
        ws.run_plan(second['plan_id'])
    assert error.value.code == 'stale_plan'
    assert hashed == [selected, selected]


def test_fingerprints_reference_payloads_for_the_bound_assembly(project, selection, monkeypatch):
    ws, flow, _, _ = selection
    manifest = project.assets / 'operators' / 'toy.yaml'
    spec = yaml.safe_load(manifest.read_text())
    spec['operators']['toy']['reads_facts'] = {'matrices': ['reference']}
    manifest.write_text(yaml.safe_dump(spec))
    operator = manifest.with_suffix('.py')
    operator.write_text(operator.read_text().replace(
        "str(len(inputs['matrices'][0].path.read_bytes()))",
        "open(ctx.references['synth1']['chromsizes']).read()"))
    assemblies = project.assets / 'references/assemblies'
    assemblies.mkdir(parents=True)
    entries, paths = {}, {}
    for assembly in ('synth1', 'unused'):
        path = project.root / f'{assembly}.tsv'
        path.write_text('chrA\t2000000\n')
        entries[assembly] = {'chromsizes': {
            'path': str(path), 'external': True, 'size': path.stat().st_size, 'sha256': sha256_file(path),
            'chromsizes': {'chrA': 2000000},
        }}
        paths[assembly] = path
    for assembly, entry in entries.items():
        (assemblies / f'{assembly}.yaml').write_text(yaml.safe_dump(entry))
    ws.register_assets()

    hashed = _count_map_hashes(monkeypatch, *paths.values())
    plan = ws.explain(flow=flow, params={'choice': 1})
    assert plan['status'] == 'ready', plan['decisions']
    assert hashed == [paths['synth1']]
    paths['unused'].write_text('chrA\t1000000\n')
    assert ws.run_plan(plan['plan_id'])['status'] == 'completed'

    plan = ws.explain(flow=flow, params={'choice': 2})
    paths['synth1'].write_text('chrA\t1500000\n')
    with pytest.raises(ProtocolError) as error:
        ws.run_plan(plan['plan_id'])
    assert error.value.code == 'stale_plan'


def test_a_registered_digest_stands_while_size_mtime_ctime_and_inode_match_whatever_the_device(tmp_path, monkeypatch):
    """D115: one NFS file has another st_dev on each host, so the registered sha256 is taken on a stat match of size,
    mtime_ns, ctime_ns and ino at the registered path; any field off rehashes; a record without them falls back."""
    path = tmp_path / 'map.hic'
    path.write_bytes(b'contact bytes' * 100)
    record = _map_record(path, complete=True)
    hashed = _count_map_hashes(monkeypatch, path)
    digest = {'sha256': record['sha256'].removeprefix('sha256:')}

    assert plan_freshness.content(path, record={**record, 'dev': -1}) == digest
    assert plan_freshness.attestation(path, record) == plan_freshness.STAT_MATCH
    assert hashed == []
    for field in ('size', 'mtime_ns', 'ctime_ns', 'ino'):
        plan_freshness._digest.cache_clear()
        off = {**record, field: record[field] + 1}
        assert plan_freshness.content(path, record=off) == digest
        assert plan_freshness.attestation(path, off) == plan_freshness.RECOMPUTED
        assert len(hashed) == 1, field
        hashed.clear()
    plan_freshness._digest.cache_clear()
    old = _map_record(path)   # registered before D115: no ctime_ns, no ino
    assert plan_freshness.content(path, record=old) == digest
    assert plan_freshness.attestation(path, old) == plan_freshness.RECOMPUTED and hashed == [path]


def test_the_plan_receipt_says_how_each_registered_input_was_attested(project, selection):
    ws, flow, selected, _ = selection
    registry = project.registry / 'toy.yaml'
    raw = yaml.safe_load(registry.read_text())
    raw['samples']['A']['files']['mcool'] = _map_record(selected, complete=True)
    registry.write_text(yaml.safe_dump(raw))
    ws = project.reopen()
    plan = ws.explain(flow=flow, params={'choice': 1})
    assert plan['status'] == 'ready', plan['decisions']
    stored = ws.store.get_record('plans', plan['plan_id'])
    assert stored['fingerprints']['attested'] == {str(selected): plan_freshness.STAT_MATCH}


@pytest.mark.parametrize('change_payload', [False, True])
def test_two_plans_share_a_registered_annotation_materialized_by_the_first(project, change_payload):
    from hicagent.importing import declare_sets
    from hicagent.workspace.preview import preview_store

    annotation = project.root / 'annotation.bedpe'
    annotation.write_text('chrA\t0\t10\tchrA\t30\t40\n')
    registry = project.registry / 'toy.yaml'
    raw = yaml.safe_load(registry.read_text())
    raw.update(assembly='synthetic', external_sets={})
    raw['samples']['A']['files'] = {'hic': {'chromsizes': {'chrA': 100}, 'resolutions': []}}
    registry.write_text(yaml.safe_dump(raw))
    ws = project.reopen()
    # Obtain the registry record through the normal import declaration path.
    with preview_store(ws.store) as preview:
        records, errors = declare_sets({'loops': {
            'path': str(annotation), 'type': 'loop_set', 'adapter': 'loop_bedpe',
            'declare': {'assembly': 'synthetic', 'coordinate_system': '0-based half-open',
                        'condition': 'Control', 'cell': 'toy', 'source': 'fixture', 'role': 'positions'},
        }}, deepcopy(ws.dataset), preview)
        assert not errors, errors
        oid = records[0]['object_id']
        raw['external_sets'] = yaml.safe_load((preview.root / 'external_sets.json').read_text())
    registry.write_text(yaml.safe_dump(raw))
    (project.assets / 'types/loop_set.yaml').write_text('prefix: loop\nstorage: parquet\n')
    manifest = project.assets / 'operators/toy.yaml'
    spec = yaml.safe_load(manifest.read_text())
    spec['operators']['toy']['inputs'] = {'loops': {'type': 'loop_set'}}
    manifest.write_text(yaml.safe_dump(spec))
    template = deepcopy(project.template)
    template['inputs'] = {'loops': {'type': 'loop_set', 'select': {'external_sets': ['loops']}}}
    template['steps'][0]['in'] = {'loops': 'loops'}
    (project.assets / 'queries/toy/query.yaml').write_text(yaml.safe_dump(template))
    ws = project.reopen()
    ws.register_assets()
    first, second = (ws.explain(query='toy', params={'choice': choice}) for choice in (1, 2))
    assert first['status'] == second['status'] == 'ready', (first['decisions'], second['decisions'])
    with pytest.raises(FileNotFoundError):
        ws.store.get(oid)
    assert ws.run_plan(first['plan_id'])['status'] == 'completed'
    resolved = ws.store.resolve(oid)
    assert resolved.path.is_file()
    if change_payload:
        _replace_with_same_size_and_mtime(resolved.path)
        with pytest.raises(ProtocolError) as error:
            ws.run_plan(second['plan_id'])
        assert error.value.code == 'stale_plan'
    else:
        run = ws.run_plan(second['plan_id'])
        assert run['status'] == 'completed'
        receipt = ws.store.read_receipt(run['run_id'])
        assert ws.store.resolve(receipt['steps'][0]['outputs'][0]).path.read_text() == '2'


# ---- E3 (row 24): a provide value that is not an object id ---------------------------------------------------------

@pytest.mark.parametrize('value', [{'external_set': 'x'}, [{'external_set': 'x'}, 'nope'], 3, [None]])
def test_a_provide_value_that_names_no_object_does_not_crash_the_freshness_read(selection, value):
    """R2 Q14 r1: provide={'oci_association_signals': {'external_set': 'imr90_dnase'}} reached `{oid for ids in provide.values()
    for oid in ...}` and raised `TypeError: unhashable type: 'dict'`, which the reply called an engine fault. Such a value names
    no object; the compile reports it, and the freshness read skips it."""
    ws, _, _, _ = selection
    plan = {'inputs': {}, 'steps': []}
    ids = [i for i in plan_freshness.provided_object_ids({'slot': value})]
    assert all(isinstance(i, str) for i in ids)
    if isinstance(value, list) and 'nope' in value:
        assert ids == ['nope']
    else:
        assert ids == []
        found = plan_freshness.compiled_inputs(plan, ws.dataset, ws.library(), ws.store, ws.store, {'slot': value})
        assert found['files'] == {} or isinstance(found['files'], dict)


def test_an_object_reference_in_provide_is_its_object_id():
    assert plan_freshness.provided_object_ids({'a': {'object': 'obj-1'}, 'b': ['obj-2', {'object': 'obj-1'}], 'c': 'obj-3'}) \
        == ['obj-1', 'obj-2', 'obj-3']


def test_a_bare_oserror_says_what_was_being_read(selection, monkeypatch):
    """A bare OSError() (no file name, no text) reached the caller as an empty message; the read now says what it was reading."""
    ws, _, selected, _ = selection
    plan = {'inputs': {}, 'steps': [{'in': {}, 'params': {'path': str(selected)}, 'spec': {}}]}

    def bare(path, **kwargs):
        raise OSError()

    monkeypatch.setattr(plan_freshness, 'content', bare)
    with pytest.raises(OSError) as error:
        plan_freshness.compiled_inputs(plan, ws.dataset, ws.library(), ws.store, ws.store, {})
    assert str(selected) in str(error.value)
    monkeypatch.setattr(plan_freshness, 'content', lambda path, **kwargs: (_ for _ in ()).throw(FileNotFoundError(2, 'No such file', str(path))))
    with pytest.raises(FileNotFoundError, match='No such file'):      # an OSError that already says something is untouched
        plan_freshness.compiled_inputs(plan, ws.dataset, ws.library(), ws.store, ws.store, {})


def test_a_free_text_parameter_longer_than_a_file_name_is_words_not_a_path(tmp_path):
    """Batch 9b: a measure's long basis text (over 255 characters, no newline) is a compiled step parameter; asking the file system
    about it raised 'File name too long' and stopped the compose. Text that cannot be a file name is skipped; a real file is still found."""
    real = tmp_path / 'track.bed'
    real.write_text('chr1\t0\t10\n')
    text = 'library choice: one third. ' + 'A per-position test at q below the fdr level counts far fewer positions. ' * 6
    assert len(text) > 255 and '\n' not in text
    found = list(plan_freshness._file_values({'basis': text, 'nested': [str(real), text]}, tmp_path))
    assert found == [real]
