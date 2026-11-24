"""New scripts become reusable typed tasks without editing the reviewed asset set."""
from hashlib import sha256
from types import SimpleNamespace
import shutil
import sys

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
    # the output names the unreviewed workspace operator it rests on, and the run page says so
    from hicagent.mcp_server import candidate_lines
    value = next(o for o in receipt['outputs'] if o['name'] == 'value')
    assert {'name': 'scale', 'origin': 'workspace operator',
            'revision': first_registration['revision']} in value['supporting_definitions']
    assert candidate_lines({'outputs': receipt['outputs']}) == [
        f"Rests on unreviewed workspace definitions: scale {first_registration['revision']} (outputs: value)"]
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
                                     'cores-zero', 'cores-text', 'cores-float', 'cores-true', 'execution-list',
                                     'asset-helper', 'missing-import'])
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
    elif invalid == 'asset-helper':   # what describe("script") teaches script steps; an operator cannot pin it
        (manifest.parent / 'task.py').write_text('from assets.operators._common import output\n' + SCRIPT)
    elif invalid == 'missing-import':  # the library loads it on every call: refused at registration, not after
        (manifest.parent / 'task.py').write_text('import gapfill_no_such_module\n' + SCRIPT)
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


PINNED_IMAGE = 'docker://registry.test/tool@sha256:' + 'a' * 64
SCRIPT_ENTRY = '''import json
from pathlib import Path
import sys

if __name__ != '__main__':
    raise RuntimeError('script entries must not be imported')
job = json.loads(Path(sys.argv[1]).read_text())
value = sum(float(Path(obj['path']).read_text()) for obj in job['inputs']['items']) or job['params']['value']
(Path(job['output_dir']) / 'value.txt').write_text(str(2 * value))
Path(job['result']).write_text(json.dumps({'files': {'out': 'value.txt'}}))
'''


@pytest.fixture
def pull_image(tmp_path, monkeypatch):
    apptainer = tmp_path / 'apptainer'
    apptainer.write_text(f'#!{sys.executable}\n' + '''import sys
from pathlib import Path

_, command, output, source = sys.argv
assert command == 'pull'
Path(output).write_text(source)
if '/broken@' in source:
    print('Registry refused this image', file=sys.stderr)
    sys.exit(1)
''')
    apptainer.chmod(0o755)
    monkeypatch.setattr('hicagent.container.APPTAINER', str(apptainer))


def test_workspace_image_and_interpreter_run_with_unreviewed_evidence(project, tmp_path, pull_image):
    from hicagent.mcp_server import candidate_lines

    ws, manifest = project
    doc = yaml.safe_load(manifest.read_text())
    spec = doc['operators']['scale']
    spec.update(interpreter=['python3'], environment='test-tool', impl='task.script', sources=[])
    (manifest.parent / spec['impl']).write_text(SCRIPT_ENTRY)
    manifest.write_text(yaml.safe_dump(doc))
    with pytest.raises(ValueError):
        ws.register_operator(manifest)
    doc['images'] = {'test-tool': {'path': PINNED_IMAGE, 'source': 'Synthetic tool', 'checked': 'python3'}}
    manifest.write_text(yaml.safe_dump(doc))
    registration = ws.register_operator(manifest)
    image_dir = ws.local / 'images'
    sif = image_dir / 'test-tool.sif'
    digest = sha256(PINNED_IMAGE.encode()).hexdigest()
    assert sif.read_text() == PINNED_IMAGE
    record = yaml.safe_load((image_dir / 'test-tool.yaml').read_text())
    assert record == registration['images']['test-tool'] == ws.library().image_records['test-tool']
    assert record['sha256'] == digest and record['size'] == len(PINNED_IMAGE) and record['workspace'] is True
    assert ws.library().images['test-tool']['path'] == str(sif)

    (tmp_path / 'plain.py').write_text('''from hicagent.asset_api import StepOutput

def run(ctx, inputs, params):
    path = ctx.staging / 'value.txt'
    path.write_text('7')
    return StepOutput(files={'out': path}, facts={'out': {}})
''')
    authored = flow()
    authored['steps'].append({'id': 'plain', 'script': 'plain.py', 'environment': 'test-tool', 'in': {},
                              'inputs': {}, 'outputs': {'out': 'number'}})
    authored['outputs']['plain_value'] = {'type': 'number', 'from': 'plain.out'}
    query = tmp_path / 'flow.yaml'
    query.write_text(yaml.safe_dump(authored))
    run = ws.run(flow=str(query))
    assert run['status'] == 'completed', run
    receipt = ws.store.read_receipt(run['run_id'])
    value = next(row for row in receipt['outputs'] if row['name'] == 'value')
    assert float(ws.store.resolve(value['object_id']).path.read_text()) == 24
    assert {item['origin']: (item['name'], item['revision']) for item in value['supporting_definitions']} == {
        'workspace operator': ('scale', registration['revision']), 'workspace image': ('test-tool', 'sha256:' + digest)}
    plain = next(row for row in receipt['outputs'] if row['name'] == 'plain_value')
    assert ws.store.resolve(plain['object_id']).path.read_text() == '7'
    assert plain['supporting_definitions'] == [dict(name='test-tool', origin='workspace image', revision='sha256:' + digest)]
    assert 'test-tool' in candidate_lines(receipt)[0]
    original = ws.library().operators['scale'].version

    # A failed pull may write a partial SIF, but cannot replace the active image.
    doc['images']['test-tool']['path'] = PINNED_IMAGE.replace('/tool@', '/broken@')
    manifest.write_text(yaml.safe_dump({'images': doc['images']}))
    with pytest.raises(ValueError, match='Registry refused this image'):
        ws.register_operator(manifest, replace=True)
    assert sif.read_text() == PINNED_IMAGE

    # A same-size edit, then deletion, each leave the workspace available for repair.
    sif.write_text(PINNED_IMAGE.replace('/tool@', '/edit@'))
    assert 'SHA-256' in ws.library().broken_images['test-tool']
    sif.unlink()
    broken = ws.library()
    assert 'test-tool' not in broken.images and 'test-tool' not in broken.image_records
    assert str(sif) in broken.broken_images['test-tool'] and 'scale' in broken.broken_operators
    plan = compile_query(broken, ws.dataset, ws.store, flow())
    assert any('test-tool' in error['what'] for error in plan['errors'])
    refused = ws.run(flow=str(query), plan_only=True)
    assert any('test-tool' in error['what'] for error in refused['errors'])

    replacement = tmp_path / 'tool.sif'
    replacement.write_bytes(b'local image')
    doc['images']['test-tool']['path'] = str(replacement)
    manifest.write_text(yaml.safe_dump({'images': doc['images']}))
    with pytest.raises(ValueError):
        ws.register_operator(manifest)
    ws.register_operator(manifest, replace=True)
    fixed = ws.library()
    assert not fixed.broken_images and fixed.images['test-tool']['path'] == str(replacement)
    assert fixed.operators['scale'].version != original


@pytest.mark.parametrize('invalid', ['tag', 'source', 'shipped-name', 'interpreter-without-environment'])
def test_invalid_workspace_image_or_script_is_refused_without_publishing(project, invalid):
    ws, manifest = project
    doc = yaml.safe_load(manifest.read_text())
    image = {'path': PINNED_IMAGE, 'source': 'Synthetic tool'}
    if invalid == 'tag':
        image['path'] = 'docker://registry.test/tool:latest'
    elif invalid == 'source':
        del image['source']
    elif invalid == 'shipped-name':
        images = ws.assets_dir / 'sets/core/references/images'
        images.mkdir(parents=True)
        (images / 'test-tool.yaml').write_text(yaml.safe_dump({'path': 'tool.sif', 'sha256': 'a' * 64}))
        ws.register_assets()
    else:
        doc['operators']['scale']['interpreter'] = ['python3']
    if invalid != 'interpreter-without-environment':
        doc = {'images': {'test-tool': image}}
    manifest.write_text(yaml.safe_dump(doc))
    with pytest.raises(ValueError):
        ws.register_operator(manifest, replace=True)
    assert not (ws.local / 'images/test-tool.yaml').exists()
    assert 'scale' not in ws.library().operators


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
    from hicagent.library import load, module_at
    from hicagent.planning import get_response

    def build(library):   # the set's `build` tool module, as the engine loads it
        return module_at(library.root / library.manifest['build'])

    ws, _ = project
    source = ws.assets_dir / 'sets/core'
    tool = '''from pathlib import Path
import yaml
ROOT = Path(__file__).resolve().parent
VALUE = yaml.safe_load((ROOT / 'value.yaml').read_text())['value']
def respond():
    return str(ROOT), VALUE
'''
    for name in ('build', 'cards', 'response'):
        (source / f'{name}.py').write_text(tool)
    manifest = source / 'assetset.yaml'
    doc = yaml.safe_load(manifest.read_text())
    doc.update(build='build.py', response='response.py:respond', cards='cards.py')
    manifest.write_text(yaml.safe_dump(doc))
    (source / 'value.yaml').write_text('value: mutable\n')
    assert build(load(source)).respond() == (str(source), 'mutable')

    # The registry hands Library immutable roots; only YAML changes between them.
    libraries = []
    for revision in ('one', 'two'):
        root = tmp_path / '.registered-assets' / revision / 'tree/assets'
        shutil.copytree(source, root, ignore=shutil.ignore_patterns('__pycache__'))
        (root / 'value.yaml').write_text(f'value: {revision}\n')
        libraries.append(load(root))
    for library, revision in zip(libraries, ('one', 'two')):
        expected = (str(library.root), revision)
        assert build(library).respond() == expected
        assert get_response(library.registered_response())() == expected
        assert module_at(library.root / library.manifest['cards']).respond() == expected
    assert build(load(source)).respond() == (str(source), 'mutable')


def test_a_published_operator_that_stops_loading_does_not_stop_the_workspace(project, tmp_path, monkeypatch):
    """gap-fill 11-21: a registered operator whose import failed at load stopped every later call, the MCP server's
    start included, so register_operator(replace=true) could not be reached to fix it."""
    import sys
    ws, manifest = project
    extra = tmp_path / 'site'
    extra.mkdir()
    (extra / 'gapfill_probe_mod.py').write_text('X = 1\n')
    monkeypatch.syspath_prepend(str(extra))
    task = manifest.parent / 'task.py'
    task.write_text('import gapfill_probe_mod\n' + SCRIPT)
    register_operator(ws.library(), manifest)
    # the environment changes under the published revision
    (extra / 'gapfill_probe_mod.py').unlink()
    sys.modules.pop('gapfill_probe_mod', None)
    # as in a new process: no module of the published revision is loaded yet
    for key in [k for k, m in sys.modules.items() if str(ws.local) in (getattr(m, '__file__', None) or '')]:
        del sys.modules[key]
    library = ws.library()
    assert 'scale' not in library.operators
    assert "No module named 'gapfill_probe_mod'" in library.broken_operators['scale']
    plan = compile_query(library, ws.dataset, ws.store, flow())
    assert any('does not load' in e['what'] and 'replace=true' in e['what'] for e in plan['errors']), plan['errors']
    task.write_text(SCRIPT)
    register_operator(library, manifest, replace=True)
    fixed = ws.library()
    assert 'scale' in fixed.operators and not fixed.broken_operators
    query = tmp_path / 'flow.yaml'
    query.write_text(yaml.safe_dump(flow()))
    assert ws.run(flow=str(query))['status'] == 'completed'


def test_a_failed_module_load_is_not_returned_half_run(tmp_path):
    from hicagent.library.load import module_at
    source = tmp_path / 'broken.py'
    source.write_text('def run(ctx, inputs, params):\n    pass\nimport gapfill_no_such_module\n')
    for _ in range(2):   # the second load raises the import error again, not a missing name
        with pytest.raises(ModuleNotFoundError):
            module_at(source)


def test_delivery_describes_each_resolved_readout_of_a_registered_operator(project, tmp_path):
    import json

    ws, _ = project
    flow = tmp_path / 'readout-flow.yaml'
    definitions = {1: 'Counts the synthetic observations.',
                   2: 'Sums the synthetic observations.',
                   3: 'Takes the largest synthetic observation.'}
    (tmp_path / 'readout.py').write_text("""from hicagent.asset_api import StepOutput

def run(ctx, inputs, params):
    observations = [2, 5]
    value = {1: len, 2: sum, 3: max}[params['readout']](observations)
    path = ctx.staging / 'result' / 'readouts' / f"{params['readout']}.txt"
    path.parent.mkdir(parents=True)
    path.write_text(str(value))
    return StepOutput(files={'value': path}, facts={'value': {}}, stats={})
""")
    manifest = tmp_path / 'operator.yaml'
    spec = {
        'impl': 'readout.py',
        'does': definitions[1],
        'inputs': {},
        'outputs': {'value': {'type': 'number'}},
        'params': {
            'readout': {'type': 'int', 'default': 1, 'enum': [1, 2, 3], 'does_by_value': definitions},
            'a_label': {'type': 'string', 'default': 'other',
                        'does_by_value': {'other': 'A later declaration.'}},
        },
    }
    manifest.write_text(yaml.safe_dump({'operators': {'readout': spec}}, sort_keys=False))
    ws.register_operator(manifest)
    steps = [{'id': name, 'operator': 'readout', 'in': {}, 'params': {'readout': value}}
             for name, value in [('total', 2), ('largest', 3)]]
    flow.write_text(yaml.safe_dump({
        'format': 1, 'kind': 'query', 'name': 'readout-delivery', 'question': 'Read the observations',
        'inputs': {}, 'parameters': {}, 'steps': steps,
        'outputs': {step['id']: {'type': 'number', 'from': step['id'] + '.value'} for step in steps},
    }))
    result = ws.run(flow=str(flow))
    assert result['status'] == 'completed', result
    receipt = ws.store.read_receipt(result['run_id'])
    delivery = tmp_path / result['delivery_folder']
    step_page = (delivery / 'readouts/README.md').read_text().split('## Methods and complete actual parameters of this step')[1]
    run_page = (delivery / 'README.md').read_text().split('## Methods')[1].split('\n## ')[0]
    methodology = receipt['methodology']['text']
    cards = json.loads((ws.store.root / 'runs' / result['run_id'] / 'methods.json').read_text())
    for job in receipt['steps']:
        value = job['params']['readout']
        assert int((delivery / 'readouts' / f'{value}.txt').read_text()) == {2: 7, 3: 5}[value]
        assert any(job['id'] in line and definitions[value] in line for line in step_page.splitlines())
        assert definitions[value] in run_page and definitions[value] in methodology
        assert any(definitions[value] in card and f'"readout":{value}' in card for card in cards)
    for page in (step_page, run_page, methodology, '\n'.join(cards)):
        assert definitions[1] not in page
