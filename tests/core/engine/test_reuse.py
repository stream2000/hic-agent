"""C-EXEC-1: reuse keys hash content, not object ids or directories. A changed version, resource or sidecar invalidates
them; a changed later parameter reuses the earlier steps; scripts see the bound asset set only while they run."""
import importlib
import shutil
import sys
from copy import deepcopy
from pathlib import Path

import cooler
import yaml

from hicagent import open_workspace
from hicagent.library import bind_scripts, load
from hicagent.schema import sha256_file
from tests.helpers.executor import compiled, execute, executor, step
from tests.helpers.library import SET, copy_repository, copy_synth_set


ROOT = Path(__file__).resolve().parents[3]
SYNTH = ROOT / 'tests/fixtures/synth'


def test_a_changed_later_parameter_reuses_the_earlier_step_across_queries_and_library_versions(setup):
    old = execute(setup, compiled([step(), step("second", "first", {"value": 1})]))
    modified = compiled([step(), step("second", "first", {"value": 2})])
    modified["query"].update(name="another-query", version="another-version")
    modified["params"] = {"unused": "ignored"}
    setup[0].version = "unrelated-library-change"
    new = execute(setup, modified)
    assert new["status"] == "completed"
    assert new["steps"][0]["reused_from"] == old["run_id"] and new["steps"][0]["elapsed_seconds"] == 0
    assert new["steps"][1]["reused_from"] is None


def test_reuse_hashes_the_content_and_only_the_declared_facts_not_object_ids(setup):
    _, store = setup
    plan = compiled([step()])
    first = execute(setup, plan)
    store.identities["renamed"] = deepcopy(store.get("input-a"))
    store.identities["renamed"]["facts"]["irrelevant"] = {"value": "changed", "source": "declared"}
    plan["inputs"]["initial"] = ["renamed"]
    assert execute(setup, plan)["steps"][0]["reused_from"] == first["run_id"]     # another id, an undeclared fact changed
    store.identities["renamed"]["facts"]["sample"]["value"] = "different sample"
    assert execute(setup, plan)["steps"][0]["reused_from"] is None                # a declared fact changed
    store.identities["renamed"]["content"]["external"]["internal"] = "/another-resolution"
    assert execute(setup, plan)["steps"][0]["reused_from"] is None                # the same file read at another place


def test_a_changed_version_used_resource_or_sidecar_invalidates_and_an_unused_resource_does_not(setup):
    library, store = setup
    library.references = {"test": {"content": "one"}, "unused": {"content": "unused"}}
    plan = compiled([step()])
    first = execute(setup, plan)
    library.references["unused"]["content"] = "changed"
    assert execute(setup, plan)["steps"][0]["reused_from"] == first["run_id"]
    library.references["test"]["content"] = "two"
    assert execute(setup, plan)["steps"][0]["reused_from"] is None
    plan["steps"][0]["version"] = plan["steps"][0]["code"] = "new source"
    fourth = execute(setup, plan)
    assert fourth["steps"][0]["reused_from"] is None
    plan["steps"][0]["params"]["sidecar"] = "changed attachment"
    fifth = execute(setup, plan)
    assert store.get(fourth["outputs"][0]["object_id"])["content"]["hash"] != store.get(
        fifth["outputs"][0]["object_id"])["content"]["hash"]


def test_a_script_moved_to_another_path_keeps_its_reuse_key(setup, tmp_path):
    first = step()
    path = Path(setup[0].operators["copy"].run.__code__.co_filename)
    first["script"] = str(path)
    del first["operator"]
    plan = compiled([first])
    old = execute(setup, plan)
    relocated = tmp_path / "relocated.py"
    relocated.write_bytes(path.read_bytes())
    first["script"] = str(relocated)
    new = execute(setup, plan)
    assert new["steps"][0]["reused_from"] == old["run_id"]


def test_a_reuse_candidate_the_data_cannot_give_falls_back_to_the_original_inputs(setup):
    unavailable = step('candidate', params={'unavailable_sample': 'A'})
    receiver = step('receiver')
    receiver['in']['cached'] = ['candidate.out']
    receiver['spec']['inputs']['cached'] = {'type': 'toy', 'count': {'min': 0}}
    receiver['spec']['reuse_inputs'] = {'cached': {'operator': 'copy', 'output': 'out'}}
    result = execute(setup, compiled([unavailable, receiver]))
    assert result['status'] == 'completed', result['errors']
    assert [row['status'] for row in result['steps']] == ['unavailable', 'completed']
    assert Path(next(iter(result['outputs'][0]['paths'].values()))).read_text() == 'A'


def test_an_operator_is_given_only_the_facts_it_declares_it_reads(setup):
    library, store = setup
    first = step()
    first["spec"]["reads_facts"] = {"items": ["sample"]}
    inputs, references, _, _ = executor._inputs(library, store, first, {"items": ["input-a"]})
    assert inputs["items"][0].facts == {"sample": "A"} and references == {}


def test_the_assets_binding_lasts_until_the_last_overlapping_run_ends_then_the_previous_modules_are_back():
    before = importlib.import_module('assets.operators')
    layered = load(SET)
    first, second = bind_scripts(layered), bind_scripts(layered)       # two runs overlap in one server process
    assert sys.modules['assets.operators'] is sys.modules[layered.package + '.operators']
    first()
    assert sys.modules['assets.operators'] is sys.modules[layered.package + '.operators']   # the other still runs
    second()
    assert sys.modules['assets.operators'] is before


def install(target):
    """One copy of the asset repository, one of the test set synth (the synthetic assembly, registered by relative path),
    and one of the registry."""
    registry = target / 'registry'
    registry.mkdir(parents=True)
    samples = {}
    for name, condition, source in [('C1', 'Control', 'ctrl_rep1'), ('T1', 'Treatment', 'treat_rep1')]:
        path = SYNTH / f'{source}.mcool'
        clr = cooler.Cooler(f'{path}::/resolutions/50000')
        samples[name] = {'condition': condition, 'replicate': 1, 'files': {'mcool': {
            'path': str(path), 'sha256': sha256_file(path), 'size': path.stat().st_size, 'mtime_ns': path.stat().st_mtime_ns,
            'resolutions': {50000: {'chromsizes': {str(k): int(v) for k, v in clr.chromsizes.items()},
                                    'weight_columns': ['weight']}}}}}
    (registry / 'toy.yaml').write_text(yaml.safe_dump({
        'assembly': 'synth1', 'samples': samples, 'conditions': {'Control': {}, 'Treatment': {}},
        'defaults': {'reference_condition': 'Control', 'reference_samples': ['C1'], 'bin_size': 50000, 'exclude_samples': []}}))
    return copy_repository(target / 'assets'), copy_synth_set(target / 'synth-set'), registry


def run_there(monkeypatch, target, store, assets, synth, registry):
    work = target / 'work'
    work.mkdir(exist_ok=True)
    monkeypatch.chdir(work)
    monkeypatch.setenv('HICAGENT_SCRATCH', str(target / 'scratch'))
    ws = open_workspace('toy', root=store, assets_dir=assets, asset_sets=['lab', str(synth)], registry_dir=registry)
    result = ws.run(query='time-course-endpoints', params={
        'chroms': ['chrA'], 'condition_order': ['Control', 'Treatment'], 'measures': ['decay_slope']})
    assert result['status'] == 'completed', (result.get('errors'), result.get('needs'))
    receipt = ws.store.read_receipt(result['run_id'])
    return (result, {s['job']: s['reuse_key'] for s in receipt['steps']}, {s['job']: s['outputs'] for s in receipt['steps']})


def test_object_ids_and_reuse_keys_do_not_depend_on_where_the_assets_registry_and_store_sit(tmp_path, monkeypatch):
    monkeypatch.setenv('HICAGENT_MAX_PROCS', '2')
    one, two = tmp_path / 'one', tmp_path / 'elsewhere/two'
    assets_one, synth_one, registry_one = install(one)
    assets_two, synth_two, registry_two = install(two)
    first, keys_one, outputs_one = run_there(monkeypatch, one, one / 'store', assets_one, synth_one, registry_one)
    second, keys_two, outputs_two = run_there(monkeypatch, two, two / 'store', assets_two, synth_two, registry_two)
    assert first['how']['steps']['reused'] == second['how']['steps']['reused'] == 0
    assert keys_one == keys_two and outputs_one == outputs_two
    # the first store, moved beside the second copy, with the first copy gone: every step is reused
    moved = two / 'moved-store'
    shutil.copytree(one / 'store', moved, symlinks=True)
    shutil.rmtree(one)
    again, keys_again, outputs_again = run_there(monkeypatch, two, moved, assets_two, synth_two, registry_two)
    assert again['how']['steps']['reused'] == again['how']['steps']['total'] > 0
    assert keys_again == keys_one and outputs_again == outputs_one
