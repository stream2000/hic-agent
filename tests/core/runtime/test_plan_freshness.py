"""Confirmed plans read only their bound inputs and guard them through dispatch."""
from copy import deepcopy
import hashlib
import os
from pathlib import Path
import shutil

import pytest
import yaml

from hicagent.runtime_protocol import ProtocolError
from hicagent.schema import sha256_file
from tests.core.runtime.test_protocol import project  # shared synthetic operator fixture


def _map_record(path, *, complete=False):
    info = path.stat()
    result = {'path': str(path), 'size': info.st_size, 'mtime_ns': info.st_mtime_ns,
              'sha256': sha256_file(path), 'resolutions': {50000: {'chromsizes': {'chrA': 2000000}}}}
    if complete:
        result.update(ctime_ns=info.st_ctime_ns, dev=info.st_dev, ino=info.st_ino)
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
    raw = {'assembly': 'synth1', 'samples': {
        'A': {'replicate': 1, 'condition': 'Control', 'files': {'mcool': _map_record(selected)},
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
    assert ws.run_plan(plan['plan_id'])['status'] == 'completed'
    assert hashed == [selected]


@pytest.mark.parametrize('during_dispatch', [False, True])
def test_selected_payload_change_with_restored_mtime_refuses_before_execution(selection, monkeypatch, during_dispatch):
    ws, flow, selected, _ = selection
    plan = ws.explain(flow=flow, params={'choice': 1})
    assert plan['status'] == 'ready', plan['decisions']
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
