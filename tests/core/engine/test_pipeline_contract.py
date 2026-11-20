"""New scripts become reusable typed tasks without editing the reviewed asset set."""
from types import SimpleNamespace
import shutil

import pytest
import yaml

from hicagent import open_workspace
from hicagent.compiler import compile_query
from hicagent.library import register_operator


SCRIPT = '''from .helper import FACTOR
from hicagent.asset_api import StepOutput

def run(ctx, inputs, params):
    value = sum(float(obj.path.read_text()) for obj in inputs['items']) if inputs['items'] else params['value']
    path = ctx.staging / 'value.txt'
    path.write_text(str(value * FACTOR))
    return StepOutput(files={'out': path}, facts={'out': {}}, stats={'value': value * FACTOR})
'''


@pytest.fixture
def project(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv('HICAGENT_MAX_PROCS', '2')
    monkeypatch.setenv('HICAGENT_SCRATCH', str(tmp_path / 'scratch'))
    repo = tmp_path / 'assets'
    assets = repo / 'sets/core'      # a repository whose only set is a toy base set
    (assets / 'operators').mkdir(parents=True)
    (assets / 'assetset.yaml').write_text('name: core\nversion: one\nenvironment: environment.yml\n')
    (assets / 'environment.yml').write_text('dependencies: []\n')
    (assets / 'types').mkdir()
    (assets / 'types/number.yaml').write_text('prefix: n\nstorage: text\nidentity_fields: []\n')
    (assets / 'operators/_common.py').write_text('')
    registry = tmp_path / 'registry'
    registry.mkdir()
    (registry / 'toy.yaml').write_text('assembly: toy\nsamples:\n  A: {condition: Control, replicate: 1, files: {}}\n')
    ws = open_workspace('toy', root=tmp_path / 'ws', assets_dir=repo, asset_sets=[], registry_dir=registry)
    source = tmp_path / 'new-code'
    source.mkdir()
    (source / 'task.py').write_text(SCRIPT)
    (source / 'helper.py').write_text('FACTOR = 2\n')
    manifest = source / 'operator.yaml'
    manifest.write_text(yaml.safe_dump({'operators': {'scale': {
        'impl': 'task.py', 'sources': ['helper.py'],
        'inputs': {'items': {'type': 'number', 'count': {'min': 0}}},
        'outputs': {'out': {'type': 'number'}},
        'params': {'value': {'type': 'float', 'default': 1}},
        'reads_facts': {}, 'checks': [], 'report': ['value'],
        'does': 'Synthetic arithmetic for the pipeline contract test.'}}}))
    return ws, manifest


def flow():
    # Deliberately authored consumer-first, including a gathered parameter sweep.
    return {'format': 1, 'name': 'arithmetic', 'parameters': {}, 'inputs': {}, 'steps': [
        {'id': 'gather', 'operator': 'scale', 'in': {'items': 'mapped.out'}},
        {'id': 'mapped', 'operator': 'scale', 'in': {'items': 'seeds.out'}, 'for_each': 'seeds.out'},
        {'id': 'seeds', 'for_values': {'value': [1, 2]}, 'steps': [
            {'id': 'seed', 'operator': 'scale', 'in': {'items': []}, 'params': {'value': '$value'}}],
         'outputs': {'out': 'seed.out'}}],
        'outputs': {'value': {'type': 'number', 'from': 'gather.out'}}}


def test_register_map_gather_reuse_and_revision_replacement(project, tmp_path):
    ws, manifest = project
    original_set = {str(p.relative_to(ws.assets_dir)): p.read_bytes() for p in ws.assets_dir.rglob('*') if p.is_file()}
    first_registration = register_operator(ws.library(), manifest)
    original_library = ws.library()
    assert register_operator(original_library, manifest) == first_registration
    query = tmp_path / 'flow.yaml'
    query.write_text(yaml.safe_dump(flow()))
    first = ws.run(flow=str(query))
    assert first['status'] == 'completed', first
    receipt = ws.store.read_receipt(first['run_id'])
    assert float(ws.store.resolve(receipt['outputs'][0]['object_id']).path.read_text()) == 24
    assert len(receipt['steps']) == 5  # two seed jobs, two mapped jobs, one gather
    again = ws.run(flow=str(query))
    assert again['status'] == 'completed', again
    assert again['how']['steps']['reused'] == 5
    for output in ws.store.read_receipt(again['run_id'])['outputs']:
        if output['name'] != 'value':
            continue
        oid = output['object_id']
        assert ws.store.get(oid)['label']['origin'] == 'candidate_query'

    # Source edits alone do not change an installed revision, even in this process.
    (manifest.parent / 'helper.py').write_text('FACTOR = 3\n')
    assert ws.library().operators['scale'].version == original_library.operators['scale'].version
    with pytest.raises(ValueError):
        register_operator(ws.library(), manifest)
    updated = register_operator(ws.library(), manifest, replace=True)
    assert updated['revision'] != first_registration['revision']
    after = ws.run(flow=str(query))
    assert after['status'] == 'completed', after
    output = next(o for o in ws.store.read_receipt(after['run_id'])['outputs'] if o['name'] == 'value')
    assert float(ws.store.resolve(output['object_id']).path.read_text()) == 81
    assert ws.store.get(output['object_id'])['label']['origin'] == 'candidate_query'
    assert after['how']['steps']['reused'] == 0
    # A plan/library already in hand keeps the old immutable implementation.
    stage = tmp_path / 'old-stage'
    stage.mkdir()
    old = original_library.operators['scale'].run(SimpleNamespace(staging=stage), {'items': []}, {'value': 1})
    assert float(old.files['out'].read_text()) == 2
    assert original_set == {str(p.relative_to(ws.assets_dir)): p.read_bytes() for p in ws.assets_dir.rglob('*')
                            if p.is_file() and '__pycache__' not in p.parts}


@pytest.mark.parametrize('invalid', ['type', 'count', 'default', 'source', 'signature', 'environment', 'nested-entrypoint',
                                     'cores-zero', 'cores-text', 'cores-float', 'cores-true', 'execution-list'])
def test_bad_registration_leaves_no_published_operator(project, invalid):
    ws, manifest = project
    doc = yaml.safe_load(manifest.read_text())
    spec = doc['operators']['scale']
    if invalid == 'type':
        spec['outputs']['out']['type'] = 'unknown'
    elif invalid == 'count':
        spec['inputs']['items']['count'] = {'min': 2, 'max': 1}
    elif invalid == 'default':
        spec['params']['value']['default'] = 'not a number'
    elif invalid == 'source':
        spec['sources'] = []  # helper import must be in the content closure
    elif invalid == 'signature':
        (manifest.parent / 'task.py').write_text('def run(ctx):\n    pass\n')
    elif invalid == 'environment':
        spec['environment'] = 'unregistered'
    elif invalid.startswith('cores-'):
        spec['execution'] = {'cores': {'zero': 0, 'text': 'many', 'float': 2.5, 'true': True}[invalid[6:]]}
    elif invalid == 'execution-list':
        spec['execution'] = ['cores']
    elif invalid == 'nested-entrypoint':
        nested = manifest.parent / 'nested'
        nested.mkdir()
        (nested / 'task.py').write_text(SCRIPT)
        (nested / 'helper.py').write_text('FACTOR = 2\n')
        spec.update(impl='nested/task.py', sources=['nested/helper.py'])
    manifest.write_text(yaml.safe_dump(doc))
    with pytest.raises(ValueError):
        register_operator(ws.library(), manifest)
    assert 'scale' not in ws.library().operators


def test_cycles_and_wrong_ports_are_rejected_before_execution(project):
    ws, manifest = project
    register_operator(ws.library(), manifest)
    query = flow()
    query['steps'] = [
        {'id': 'a', 'operator': 'scale', 'in': {'items': 'b.out'}},
        {'id': 'b', 'operator': 'scale', 'in': {'items': 'a.out'}}]
    query['outputs']['value']['from'] = 'a.out'
    plan = compile_query(ws.library(), ws.dataset, ws.store, query)
    assert any(e['what'] == 'cyclic step dependencies' for e in plan['errors'])
    query['steps'][1]['in']['items'] = []
    query['steps'][0]['in']['items'] = 'b.missing'
    plan = compile_query(ws.library(), ws.dataset, ws.store, query)
    assert plan['errors']


def test_environment_content_changes_version_but_transport_does_not(project):
    ws, manifest = project
    refs = ws.assets_dir / 'sets/core/references'
    (refs / 'images').mkdir(parents=True)
    image = {'path': 'worker.sif', 'sha256': 'a' * 64, 'size': 10}
    images = refs / 'images/worker.yaml'
    images.write_text(yaml.safe_dump(image))
    assetset = ws.assets_dir / 'sets/core/assetset.yaml'
    doc = yaml.safe_load(assetset.read_text())
    doc['execution_environment'] = 'worker'
    assetset.write_text(yaml.safe_dump(doc))
    ws.register_assets()
    register_operator(ws.library(), manifest)
    first = ws.library().operators['scale']
    assert first.spec['environment'] == 'worker'
    image['path'] = 'another-worker.sif'
    images.write_text(yaml.safe_dump(image))
    ws.register_assets()
    assert ws.library().operators['scale'].version == first.version
    image['sha256'] = 'b' * 64
    images.write_text(yaml.safe_dump(image))
    ws.register_assets()
    assert ws.library().operators['scale'].version != first.version


def test_registration_cannot_shadow_shipped_names_or_load_tampered_code(project):
    ws, manifest = project
    # Publish the same contract as a reviewed-set operator first.
    (ws.assets_dir / 'sets/core/operators/task.py').write_text(SCRIPT)
    (ws.assets_dir / 'sets/core/operators/helper.py').write_text('FACTOR = 2\n')
    shipped = ws.assets_dir / 'sets/core/operators/scale.yaml'
    shipped.write_bytes(manifest.read_bytes())
    ws.register_assets()
    with pytest.raises(ValueError):
        register_operator(ws.library(), manifest, replace=True)
    shipped.unlink()
    ws.register_assets()
    registered = register_operator(ws.library(), manifest)
    bundle = ws.local / 'operator-revisions' / registered['revision'].split(':')[1]
    (bundle / 'helper.py').write_text('FACTOR = 9\n')
    with pytest.raises(ValueError):
        ws.library()


def test_registered_library_revisions_resolve_their_own_tool_data(project, tmp_path):
    from hicagent.composing import composer
    from hicagent.library import load, module_at
    from hicagent.planning import get_response

    ws, _ = project
    source = ws.assets_dir / 'sets/core'
    tool = '''from pathlib import Path
import yaml
ROOT = Path(__file__).resolve().parent
VALUE = yaml.safe_load((ROOT / 'value.yaml').read_text())['value']
def respond():
    return str(ROOT), VALUE
'''
    for name in ('composer', 'cards', 'response'):
        (source / f'{name}.py').write_text(tool)
    manifest = source / 'assetset.yaml'
    doc = yaml.safe_load(manifest.read_text())
    doc.update(composer='composer.py', response='response.py:respond', cards='cards.py')
    manifest.write_text(yaml.safe_dump(doc))
    (source / 'value.yaml').write_text('value: mutable\n')
    assert composer(load(source)).respond() == (str(source), 'mutable')

    # The registry hands Library immutable roots; only YAML changes between them.
    libraries = []
    for revision in ('one', 'two'):
        root = tmp_path / '.registered-assets' / revision / 'tree/assets'
        shutil.copytree(source, root, ignore=shutil.ignore_patterns('__pycache__'))
        (root / 'value.yaml').write_text(f'value: {revision}\n')
        libraries.append(load(root))
    for library, revision in zip(libraries, ('one', 'two')):
        expected = (str(library.root), revision)
        assert composer(library).respond() == expected
        assert get_response(library.registered_response())() == expected
        assert module_at(library.root / library.manifest['cards']).respond() == expected
    assert composer(load(source)).respond() == (str(source), 'mutable')
