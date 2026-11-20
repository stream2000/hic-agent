"""Compile-only imports are disposable and use the same identities as real runs."""

from copy import deepcopy
import json
import shutil

import pytest
import yaml

from hicagent.compiler import compile_query
from hicagent.dataset import Dataset
from hicagent.importing import declare_sets
from hicagent.library.load import load
from hicagent.workspace.preview import preview_store
from hicagent.workspace.store import Store


def declaration(path):
    return dict(path=str(path), type='loop_set', adapter='loop_bedpe',
                declare=dict(assembly='synthetic', coordinate_system='0-based half-open',
                             condition='Control', cell='synthetic', source='fixture', role='input intervals'))


def test_preview_compiles_new_imports_with_existing_provided_objects(tmp_path):
    registry = tmp_path / 'toy.yaml'
    registry.write_text(yaml.safe_dump({'assembly': 'synthetic', 'samples': {
        'A': {'condition': 'Control', 'replicate': 1, 'files': {}}}}))
    live = Store(tmp_path / 'workspace')
    dataset = Dataset('toy', tmp_path)
    original = tmp_path / 'registered.bedpe'
    original.write_bytes(b'chrA\t0\t10\tchrA\t30\t40\n')
    records, errors = declare_sets({'registered': declaration(original)}, dataset, live)
    assert not errors
    existing_id = records[0]['object_id']
    existing_payload = live.resolve(existing_id).path
    existing_identity = live.get(existing_id)
    overlay_path = live.root / 'external_sets.json'
    original_overlay = overlay_path.read_bytes()

    assets = tmp_path / 'assets'
    assets.mkdir()
    (assets / 'assetset.yaml').write_text('name: synthetic\nversion: test\nenvironment: env.yaml\n')
    (assets / 'env.yaml').write_text('name: synthetic\n')
    (assets / 'types').mkdir()
    (assets / 'types/loop_set.yaml').write_text('prefix: loop\nstorage: parquet\n')
    library = load(assets)
    script = tmp_path / 'pass_through.py'
    script.write_text('def run(*args):\n    raise AssertionError("compile must never run this script")\n')
    query = dict(
        format=1, kind='query', name='preview', parameters={},
        inputs={'new': {'type': 'loop_set', 'select': {'external_sets': ['new']}},
                'provided': {'type': 'loop_set'}},
        steps=[{'id': 'compare', 'script': script.name, 'in': {'new': 'new', 'provided': 'provided'},
                'inputs': {'new': {'type': 'loop_set'}, 'provided': {'type': 'loop_set'}},
                'outputs': {'out': {'type': 'loop_set'}}}],
        outputs={'out': {'type': 'loop_set', 'from': 'compare'}},
    )
    source = tmp_path / 'new.bedpe'
    contents = b'chrA\t5\t15\tchrA\t40\t60\n'
    source.write_bytes(contents)
    relocated = tmp_path / 'relocated.bedpe'
    shutil.copyfile(original, relocated)

    with preview_store(live) as preview:
        root = preview.root
        copied = deepcopy(dataset)
        assert root.parent == live.root
        assert (root / 'external_sets.json').read_bytes() == original_overlay

        imports = {'new': declaration(source), 'relocated': declaration(relocated)}
        records, errors = declare_sets(imports, copied, preview)
        assert not errors
        new_id, relocated_id = [row['object_id'] for row in records]
        assert relocated_id == existing_id
        assert preview.get(existing_id)['provenance']['source_files'][0]['path'] == str(relocated)
        assert preview.resolve(existing_id).path == existing_payload
        assert preview.resolve(new_id).path.is_relative_to(root)
        assert preview.resolve(new_id).path.is_file()
        assert set(json.loads((root / 'external_sets.json').read_bytes())) == {'registered', 'new', 'relocated'}

        compiled = compile_query(library, copied, preview, query, provide={'provided': [existing_id]}, base=tmp_path)
        assert not compiled['errors'], compiled['errors']
        assert not compiled['needs'], compiled['needs']
        assert compiled['inputs'] == {'new': [new_id], 'provided': [existing_id]}
        with pytest.raises(FileNotFoundError):
            live.get(new_id)

    assert not root.exists()
    assert list(dataset.external_sets) == ['registered']
    assert live.get(existing_id) == existing_identity
    assert overlay_path.read_bytes() == original_overlay
    assert source.read_bytes() == contents

    confirmed = Store(tmp_path / 'confirmed')
    records, errors = declare_sets({'new': declaration(source)}, deepcopy(dataset), confirmed)
    assert not errors
    assert records[0]['object_id'] == new_id


def test_preview_reads_workspace_history_and_discards_receipts_and_writes(tmp_path):
    live = Store(tmp_path / 'workspace')
    run_id, _ = live.new_run()
    receipt = {'run_id': run_id, 'status': 'completed', 'steps': []}
    history = {'run_id': run_id, 'status': 'completed'}
    live.write_receipt(receipt)
    live.append_history(history)
    live.record_reuse('job', ['existing-object'], run_id)

    class StopPreview(Exception):
        pass

    with pytest.raises(StopPreview), preview_store(live) as preview:
        root = preview.root
        assert preview.read_receipt(run_id) == receipt
        assert preview.read_history() == [history]
        assert preview.reuse('job') == live.reuse('job')
        temporary_run_id, _ = preview.new_run()
        temporary_receipt = dict(receipt, run_id=temporary_run_id)
        preview.write_receipt(temporary_receipt)
        assert preview.read_receipt(temporary_run_id) == temporary_receipt
        preview.record_reuse('job', ['temporary-object'], temporary_run_id)
        preview.append_history({'run_id': temporary_run_id})
        assert preview.reuse('job')['objects'] == ['temporary-object']
        raise StopPreview

    assert not root.exists()
    assert live.reuse('job')['objects'] == ['existing-object']
    assert live.read_history() == [history]
    with pytest.raises(FileNotFoundError):
        live.read_receipt(temporary_run_id)
