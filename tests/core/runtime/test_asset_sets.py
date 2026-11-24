"""Several named asset sets in one library (hicagent.library.sets): which sets, in what order, what each may name,
collisions and overrides, per-set registration and identity. Small sets written in tmp_path (the engine knows none of
their names); the shipped repository for core alone and core + lab."""
import json
from pathlib import Path

import pytest
import yaml

from hicagent.library import load
from hicagent.library.sets import SetError, assemble, assemble_sources, resolve
from hicagent.workspace.registry import register_assets, registered_library
from hicagent.workspace.store import Store

ROOT = Path(__file__).resolve().parents[3]
SYNTH = ROOT / 'tests/asset-sets/synth'

OPERATOR = '''operators:
  {name}:
    impl: {name}.py
    inputs: {{}}
    outputs:
      table: {{type: metric_table}}
'''
CODE = '''from ._common import helper


def run(ctx, inputs, params):
    return helper()
'''


def write(path, text):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text)


def make_set(repo, name, requires=(), overrides=(), operators=(), fragments=None, extra=None):
    """A minimal set under repo/sets/<name>: its operators (each importing core's _common helper) and fragments
    ({name: [operator or include names]})."""
    root = repo / 'sets' / name
    manifest = {'name': name, 'version': f'{name}-1', 'format': 1}
    if name == 'core':    # the tests' base: it declares the image environment and holds the shared helper
        manifest['environment'] = 'environment.yml'
        write(root / 'environment.yml', 'name: test\n')
        write(root / 'types/metric_table.yaml', yaml.safe_dump({'prefix': 'mt'}))
        write(root / 'operators/_common.py', 'def helper():\n    return None\n')
    if requires:
        manifest['requires'] = list(requires)
    if overrides:
        manifest['overrides'] = list(overrides)
    write(root / 'assetset.yaml', yaml.safe_dump(manifest))
    for op in operators:
        write(root / f'operators/{op}.yaml', OPERATOR.format(name=op))
        write(root / f'operators/{op}.py', CODE)
    for frag, uses in (fragments or {}).items():
        steps = [{'id': f's{i}', **({'include': u[1:]} if u.startswith('@') else {'operator': u})} for i, u in enumerate(uses)]
        write(root / f'fragments/{frag}/fragment.yaml',
              yaml.safe_dump({'format': 1, 'kind': 'fragment', 'name': frag, 'inputs': {}, 'steps': steps, 'outputs': {}}))
    for rel, text in (extra or {}).items():
        write(root / rel, text)
    return root


@pytest.fixture
def repo(tmp_path):
    repo = tmp_path / 'repo'
    make_set(repo, 'core', operators=['insulation'], fragments={'boundary': ['insulation']})
    make_set(repo, 'lab', requires=['core'], operators=['drf'], fragments={'drf-chain': ['drf', 'insulation', '@boundary']})
    return repo


def test_requires_closure_and_order(repo, tmp_path):
    make_set(repo, 'differential', requires=['core'])
    make_set(repo, 'lab2', requires=['differential', 'lab'])
    sets = resolve(repo, ['lab2'])
    assert [s.name for s in sets] == ['core', 'differential', 'lab', 'lab2']
    assert set(sets[-1].closure) == {'lab2', 'differential', 'lab', 'core'}
    # a set given by directory is found by its name for the sets that require it
    own = make_set(tmp_path / 'mine', 'mine', requires=['lab'])
    assert [s.name for s in resolve(repo, [str(own)])] == ['core', 'lab', 'mine']


def test_cycle_and_missing_set_are_refused_by_name(repo):
    make_set(repo, 'a', requires=['b'])
    make_set(repo, 'b', requires=['a'])
    with pytest.raises(SetError, match='cycle: a -> b -> a'):
        resolve(repo, ['a'])
    make_set(repo, 'c', requires=['nowhere'])
    with pytest.raises(SetError, match="'nowhere'.*needed by set 'c'"):
        resolve(repo, ['c'])
    with pytest.raises(SetError, match="'absent'"):
        resolve(repo, ['absent'])


def test_each_tool_role_has_exactly_one_provider_whatever_its_name(repo, tmp_path):
    manifest = yaml.safe_load((repo / 'sets/lab/assetset.yaml').read_text())
    write(repo / 'sets/lab/assetset.yaml', yaml.safe_dump(dict(manifest, environment='environment.yml')))
    with pytest.raises(SetError, match="environment is declared by sets 'core', 'lab'"):
        resolve(repo, ['lab'])
    # a base of any name: the set that declares the roles; with none configured, the sets that require nothing
    other = tmp_path / 'other'
    make_set(other, 'core', operators=['insulation'])
    (other / 'sets/core').rename(other / 'sets/foundation')
    write(other / 'sets/foundation/assetset.yaml', yaml.safe_dump({'name': 'foundation', 'version': 'f-1',
                                                                   'environment': 'environment.yml'}))
    make_set(other, 'extra', requires=['foundation'])
    assert [s.name for s in resolve(other, [])] == ['foundation']
    assert [s.name for s in resolve(other, ['extra'])] == ['foundation', 'extra']
    make_set(other, 'bare')
    with pytest.raises(SetError, match='no enabled set declares environment'):
        resolve(other, ['bare'])


def test_tree_holds_every_set_and_lab_uses_core(repo, tmp_path):
    tree = assemble_sources(repo, ['lab'], tmp_path / 'tree')
    lib = load(tree)
    assert {'insulation', 'drf'} <= set(lib.operators)
    assert [e['name'] for e in lib.sets] == ['core', 'lab']
    # the lab operator imports core's helper and its version covers that file, as before
    core_only = load(assemble_sources(repo, [], tmp_path / 'core'))
    assert core_only.operators['insulation'].version == lib.operators['insulation'].version
    assert 'drf' not in core_only.operators


def test_core_naming_a_lab_asset_is_out_of_scope(repo, tmp_path):
    make_set(repo, 'core', operators=['insulation'], fragments={'boundary': ['insulation', 'drf']})
    with pytest.raises(SetError, match="set 'core'.*operator 'drf'.*does not require"):
        assemble_sources(repo, ['lab'], tmp_path / 'tree')
    # a sibling extension's operator is out of scope too
    make_set(repo, 'core', operators=['insulation'], fragments={'boundary': ['insulation']})
    make_set(repo, 'other', requires=['core'], fragments={'uses-lab': ['drf']})
    with pytest.raises(SetError, match="set 'other'.*'drf'.*only in set\\(s\\) \\['lab'\\]"):
        assemble_sources(repo, ['lab', 'other'], tmp_path / 'tree2')
    make_set(repo, 'other', requires=['core'], fragments={'unknown': ['nothing_here']})
    with pytest.raises(SetError, match="'nothing_here' is defined by no enabled set"):
        assemble_sources(repo, ['other'], tmp_path / 'tree3')


def test_collision_needs_an_override_and_the_override_wins(repo, tmp_path):
    make_set(repo, 'lab', requires=['core'], operators=['drf', 'insulation'], fragments={'drf-chain': ['drf']})
    with pytest.raises(SetError, match="operators/insulation.yaml is in sets 'core' and 'lab'"):
        assemble_sources(repo, ['lab'], tmp_path / 'tree')
    # the same operator at another path cannot be replaced (an override is a file at the same path)
    write(repo / 'sets/lab/operators/more.yaml', OPERATOR.format(name='insulation'))
    with pytest.raises(SetError, match="operator 'insulation' is defined by sets 'core'.*and 'lab' \\(operators/more.yaml\\)"):
        assemble_sources(repo, ['lab'], tmp_path / 'tree0')
    (repo / 'sets/lab/operators/more.yaml').unlink()
    make_set(repo, 'lab', requires=['core'], overrides=['operators/insulation'], operators=['drf', 'insulation'],
             fragments={'drf-chain': ['drf']})
    write(repo / 'sets/lab/operators/insulation.py', CODE + '# lab variant\n')
    tree = assemble_sources(repo, ['lab'], tmp_path / 'tree2')
    assert (tree / 'operators/insulation.py').read_text().endswith('# lab variant\n')


def test_definitions_are_one_file_each_so_sets_share_them_by_path(repo, tmp_path):
    write(repo / 'sets/core/vocabulary/concepts/window.yaml', yaml.safe_dump({'name': 'window', 'means': 'w'}))
    write(repo / 'sets/lab/vocabulary/concepts/drf_range.yaml', yaml.safe_dump({'name': 'drf_range', 'means': 'r'}))
    write(repo / 'sets/lab/types/drf_track.yaml', yaml.safe_dump({'prefix': 'drf'}))
    lib = load(assemble_sources(repo, ['lab'], tmp_path / 'tree'))
    assert set(lib.types) == {'metric_table', 'drf_track'}
    assert sorted(p.name for p in (lib.root / 'vocabulary/concepts').iterdir()) == ['drf_range.yaml', 'window.yaml']
    write(repo / 'sets/lab/vocabulary/concepts/window.yaml', yaml.safe_dump({'name': 'window', 'means': 'other'}))
    with pytest.raises(SetError, match="vocabulary/concepts/window.yaml is in sets 'core' and 'lab'"):
        assemble_sources(repo, ['lab'], tmp_path / 'tree2')
    manifest = yaml.safe_load((repo / 'sets/lab/assetset.yaml').read_text())
    write(repo / 'sets/lab/assetset.yaml', yaml.safe_dump(dict(manifest, overrides=['vocabulary/concepts/window'])))
    tree = assemble_sources(repo, ['lab'], tmp_path / 'tree3')
    assert yaml.safe_load((tree / 'vocabulary/concepts/window.yaml').read_text())['means'] == 'other'


def test_a_new_set_with_a_new_kind_of_definition_loads_without_an_engine_change(repo, tmp_path):
    """A set written from scratch: a new name, its own new kind of shared definition, an operator of its own using core."""
    mine = make_set(tmp_path / 'elsewhere', 'chromatin-loops-plus', requires=['lab'], operators=['loop_score'],
                    fragments={'loop-score': ['loop_score', '@boundary']},
                    extra={'palettes/warm.yaml': 'colors: [red, orange]\n',
                           'types/loop_score_table.yaml': 'prefix: lst\n'})
    tree = assemble_sources(repo, [str(mine)], tmp_path / 'tree')
    lib = load(tree)
    assert [e['name'] for e in lib.sets] == ['core', 'lab', 'chromatin-loops-plus']
    assert {'loop_score', 'drf', 'insulation'} <= set(lib.operators) and 'loop_score_table' in lib.types
    assert yaml.safe_load((tree / 'palettes/warm.yaml').read_text()) == {'colors': ['red', 'orange']}
    # a second set defining the same new entity collides by path, like any other
    other = make_set(tmp_path / 'elsewhere', 'warm-colors', requires=['core'], extra={'palettes/warm.yaml': 'colors: []\n'})
    with pytest.raises(SetError, match="palettes/warm.yaml is in sets"):
        assemble_sources(repo, [str(mine), str(other)], tmp_path / 'tree2')


def test_each_set_registers_its_own_revision(repo, tmp_path):
    store = Store(tmp_path / 'ws')
    record = register_assets(store, repo, ['lab'])
    core_revision = record['sets'][0]['revision']
    write(repo / 'sets/lab/operators/drf.py', CODE + '# edited\n')
    again = register_assets(store, repo, ['lab'])
    assert again['sets'][0]['revision'] == core_revision            # editing lab leaves core's revision
    assert again['sets'][1]['revision'] != record['sets'][1]['revision']
    assert again['library'] != record['library']
    root, active = registered_library(store, repo, ['lab'], bootstrap=False)
    lib = load(root, None, active)
    assert [(e['name'], e['revision']) for e in lib.sets] == [(e['name'], e['revision']) for e in again['sets']]
    assert lib.version == again['library']
    # a source edited after registration changes nothing until it is registered
    write(repo / 'sets/lab/operators/drf.py', CODE + '# unregistered\n')
    assert registered_library(store, repo, ['lab'], bootstrap=False)[1]['version'] == again['library']


def test_registration_refuses_a_broken_library_and_activates_nothing(repo, tmp_path):
    make_set(repo, 'core', operators=['insulation'], fragments={'boundary': ['insulation', 'drf']})
    store = Store(tmp_path / 'ws')
    with pytest.raises(SetError):
        register_assets(store, repo, ['lab'])
    with pytest.raises(FileNotFoundError):
        registered_library(store, repo, ['lab'], bootstrap=False)


def test_shipped_core_alone_and_with_lab(tmp_path):
    """The shipped repository: core alone holds no lab asset and no question; core + lab has the seven questions (E4: the replicate vote has its own)."""
    core = load(assemble_sources(ROOT / 'assets', [str(SYNTH)], tmp_path / 'core'))
    both = load(assemble_sources(ROOT / 'assets', ['lab', str(SYNTH)], tmp_path / 'both'))
    assert core.requests() == []
    assert not {n for n in core.operators if n.startswith(('reference_drf', 'boundary_multifactor', 'compartment_domain'))}
    assert {'factor_comparison', 'recovery_status'} <= set(both.operators) - set(core.operators)
    assert len(both.requests()) == 7
    shared = set(core.operators) & set(both.operators)
    assert all(core.operators[n].version == both.operators[n].version for n in shared)
    assert [e['name'] for e in both.sets] == ['core', 'lab', 'synth']


def test_an_input_selecting_by_a_parameter_of_another_set_is_out_of_scope(repo, tmp_path):
    concept = yaml.safe_dump({'name': 'tad_set', 'list': 'tad_sets', 'type': 'string'})
    write(repo / 'sets/core/vocabulary/inputs/tads.yaml',
          yaml.safe_dump({'name': 'tads', 'spec': {'type': 'metric_table', 'select': {'external_sets': '$tad_sets'}}}))
    write(repo / 'sets/lab/vocabulary/concepts/tad_set.yaml', concept)
    with pytest.raises(SetError, match=r"inputs/tads.yaml: parameter 'tad_sets' is defined only in set\(s\) \['lab'\]"):
        assemble_sources(repo, ['lab'], tmp_path / 'tree')
    (repo / 'sets/lab/vocabulary/concepts/tad_set.yaml').unlink()
    write(repo / 'sets/core/vocabulary/concepts/tad_set.yaml', concept)
    assert assemble_sources(repo, ['lab'], tmp_path / 'tree2').is_dir()


def test_the_active_library_is_the_registered_one_whatever_the_source_says_since(repo, tmp_path):
    store = Store(tmp_path / 'ws')
    record = register_assets(store, repo, ['lab'])
    manifest = yaml.safe_load((repo / 'sets/lab/assetset.yaml').read_text())
    write(repo / 'sets/lab/assetset.yaml', yaml.safe_dump(dict(manifest, version='lab-2', overrides=['operators/x'],
                                                               requires=['core', 'nowhere'])))
    _, active = registered_library(store, repo, ['lab'], bootstrap=False)
    assert active['version'] == record['library']
    assert [e['release'] for e in active['sets']] == ['core-1', 'lab-1']


def test_a_set_failing_validation_activates_no_set_and_stores_no_revision(repo, tmp_path):
    store = Store(tmp_path / 'ws')
    write(repo / 'sets/lab/operators/drf.py', 'def run(ctx, inputs, params:\n')
    with pytest.raises(ValueError, match='Asset validation failed'):
        register_assets(store, repo, ['lab'])
    with pytest.raises(FileNotFoundError):
        registered_library(store, repo, ['lab'], bootstrap=False)
    with store._connect() as db:
        assert db.execute('SELECT COUNT(*) FROM asset_revisions').fetchone()[0] == 0


def test_a_combination_of_revisions_never_registered_together_is_validated_before_it_loads(repo, tmp_path):
    store = Store(tmp_path / 'ws')
    write(repo / 'sets/core/operators/_common.py', 'def helper():\n    return None\n\n\ndef extra():\n    return None\n')
    write(repo / 'sets/lab/operators/drf.py', CODE.replace('import helper', 'import extra as helper'))
    register_assets(store, repo, ['lab'])
    # core alone is registered again without the helper only lab imports
    write(repo / 'sets/core/operators/_common.py', 'def helper():\n    return None\n')
    register_assets(store, repo, [])
    marked = sorted((store.root / '.registered-assets/library').glob('*/validated'))
    with pytest.raises(ValueError, match='Asset validation failed'):
        registered_library(store, repo, ['lab'], bootstrap=False)
    assert sorted((store.root / '.registered-assets/library').glob('*/validated')) == marked   # the refusal is not marked
    # registering core + lab together again makes it a library that loads
    write(repo / 'sets/core/operators/_common.py', 'def helper():\n    return None\n\n\ndef extra():\n    return None\n')
    record = register_assets(store, repo, ['lab'])
    assert registered_library(store, repo, ['lab'], bootstrap=False)[1]['version'] == record['library']


def test_a_pinned_library_reads_no_source_and_a_new_root_set_does_not_join_the_default(repo, tmp_path):
    store = Store(tmp_path / 'ws')
    record = register_assets(store, repo, ['lab'])
    # the source manifest broken, then the whole set moved away: the registered library still loads
    write(repo / 'sets/lab/assetset.yaml', 'name: lab\nrequires: core\n')
    assert registered_library(store, repo, ['lab'], bootstrap=False)[1]['version'] == record['library']
    (repo / 'sets/lab').rename(tmp_path / 'lab-moved')
    assert registered_library(store, repo, ['lab'], bootstrap=False)[1]['version'] == record['library']
    # with no set configured, the library is the workspace's registered root sets, not every root in the source
    default = register_assets(store, repo, [])
    make_set(repo, 'fork', operators=['other'])
    write(repo / 'sets/fork/assetset.yaml', yaml.safe_dump({'name': 'fork', 'version': 'f-1', 'environment': 'e.yml'}))
    _, active = registered_library(store, repo, [])
    assert active['version'] == default['library'] and [e['name'] for e in active['sets']] == ['core']


def test_first_use_validates_and_marks_the_one_combination_it_loads(repo, tmp_path):
    store = Store(tmp_path / 'ws')
    root, record = registered_library(store, repo, ['lab'])          # bootstrap: registered on first use
    assert [e['name'] for e in record['sets']] == ['core', 'lab'] and load(root).operators['drf']
    # lab's source now requires a set nobody asked for; a new set joins: lab keeps its registered requirements
    make_set(repo, 'extra', requires=['core'])
    manifest = yaml.safe_load((repo / 'sets/lab/assetset.yaml').read_text())
    write(repo / 'sets/lab/assetset.yaml', yaml.safe_dump(dict(manifest, requires=['core', 'extra'])))
    mine = make_set(tmp_path / 'elsewhere', 'mine', requires=['lab'])
    root, record = registered_library(store, repo, ['lab', str(mine)])
    assert [e['name'] for e in record['sets']] == ['core', 'lab', 'mine']
    with store._connect() as db:
        sources = {Path(r[0]).name for r in db.execute('SELECT source FROM active_assets')}
    assert sources == {'core', 'lab', 'mine'}
    marked = [json.loads((p).read_text()) for p in (store.root / '.registered-assets/library').glob('*/validated')]
    assert [e['revision'] for e in record['sets']] in marked


def test_measure_fields_naming_another_sets_assets_are_out_of_scope(repo, tmp_path):
    for field, value, kind in (('verdict', {'by': 'drf'}, 'operator'), ('alongside', ['lab_measure'], 'measure'),
                               ('checks', ['lab_check'], 'check')):
        write(repo / 'sets/core/measures/core_measure.yaml', yaml.safe_dump({'measure': 'core_measure', 'fragment': 'boundary',
                                                                             field: value}))
        write(repo / 'sets/lab/measures/lab_measure.yaml', yaml.safe_dump({'measure': 'lab_measure', 'fragment': 'drf-chain'}))
        write(repo / 'sets/lab/checks/lab_check/check.yaml', yaml.safe_dump({'name': 'lab_check'}))
        with pytest.raises(SetError, match=f"set 'core' measures/core_measure.yaml: {kind} .*does not require"):
            assemble_sources(repo, ['lab'], tmp_path / f'tree-{field}')


def test_a_variant_or_comparison_naming_another_sets_asset_is_out_of_scope(repo, tmp_path):
    write(repo / 'sets/core/variants/defaults.yaml', yaml.safe_dump({'kind': 'variant', 'name': 'defaults', 'extends': [
        {'group': 'drf-chain', 'overrides': {'window': {'default': 1}}}]}))
    with pytest.raises(SetError, match="variants/defaults.yaml: flow 'drf-chain' is defined only in set"):
        assemble_sources(repo, ['lab'], tmp_path / 'tree')
    write(repo / 'sets/core/variants/defaults.yaml', yaml.safe_dump({'kind': 'variant', 'name': 'defaults', 'extends': [
        {'measures': ['lab_measure'], 'overrides': {'window': {'default': 1}}}]}))
    write(repo / 'sets/lab/measures/lab_measure.yaml', yaml.safe_dump({'measure': 'lab_measure', 'fragment': 'drf-chain'}))
    with pytest.raises(SetError, match="variants/defaults.yaml: measure 'lab_measure' is defined only in set"):
        assemble_sources(repo, ['lab'], tmp_path / 'tree3')
    (repo / 'sets/core/variants/defaults.yaml').unlink()
    write(repo / 'sets/lab/comparisons/series.yaml', yaml.safe_dump({'course': {'operator': 'drf'}}))
    write(repo / 'sets/core/comparisons/steps.yaml', yaml.safe_dump({'extends': 'series'}))
    with pytest.raises(SetError, match="comparisons/steps.yaml: file 'comparisons/series.yaml' is defined only in set"):
        assemble_sources(repo, ['lab'], tmp_path / 'tree2')


def test_a_list_parameter_two_sets_define_in_different_files_is_refused(repo, tmp_path):
    write(repo / 'sets/core/vocabulary/concepts/tad_set.yaml', yaml.safe_dump({'name': 'tad_set', 'list': 'tad_sets'}))
    write(repo / 'sets/lab/vocabulary/concepts/lab_tad.yaml', yaml.safe_dump({'name': 'lab_tad', 'list': 'tad_sets'}))
    with pytest.raises(SetError, match="parameter 'tad_sets' is defined by sets 'core'"):
        assemble_sources(repo, ['lab'], tmp_path / 'tree')


def test_a_file_naming_itself_by_another_name_is_refused(repo, tmp_path):
    write(repo / 'sets/core/glossary/term.window.yaml', yaml.safe_dump({'key': 'term.window'}))
    write(repo / 'sets/lab/glossary/term.window_lab.yaml', yaml.safe_dump({'key': 'term.window'}))
    with pytest.raises(SetError, match="glossary/term.window_lab.yaml: key 'term.window' differs from its file name"):
        assemble_sources(repo, ['lab'], tmp_path / 'tree')


def test_tool_roles_may_come_from_several_sets(repo, tmp_path):
    from hicagent.library.sets import library_manifest
    manifest = yaml.safe_load((repo / 'sets/lab/assetset.yaml').read_text())
    write(repo / 'sets/lab/assetset.yaml', yaml.safe_dump(dict(manifest, cards='tools/cards.py')))
    write(repo / 'sets/lab/tools/cards.py', 'def cards(*a, **k):\n    return []\n')
    sets = resolve(repo, ['lab'])
    assert library_manifest(sets) == {'name': 'core+lab', 'version': 'core-1+lab-1', 'environment': 'environment.yml',
                                      'cards': 'tools/cards.py'}


def test_a_base_without_the_shared_helper_loads_its_operators(tmp_path):
    repo = tmp_path / 'repo'
    root = make_set(repo, 'base', operators=['plain'])
    write(root / 'assetset.yaml', yaml.safe_dump({'name': 'base', 'version': 'b-1', 'environment': 'environment.yml'}))
    write(root / 'environment.yml', 'name: test\n')
    write(root / 'types/metric_table.yaml', yaml.safe_dump({'prefix': 'mt'}))
    write(root / 'operators/plain.py', 'def run(ctx, inputs, params):\n    return None\n')
    lib = load(assemble_sources(repo, [], tmp_path / 'tree'))
    assert lib.operators['plain'].version


def test_an_assembled_tree_edited_afterwards_is_another_library(repo, tmp_path):
    import shutil
    tree = assemble_sources(repo, ['lab'], tmp_path / 'tree')
    copy = tmp_path / 'copy'
    shutil.copytree(tree, copy)
    assert load(copy).version == load(tree).version
    (copy / 'operators/drf.py').write_text(CODE + '# edited after assembly\n')
    assert load(copy).version != load(tree).version


def test_a_set_may_not_ship_the_library_record(repo, tmp_path):
    write(repo / 'sets/lab/library.json', '{}')
    with pytest.raises(SetError, match='reserved for the library tree'):
        resolve(repo, ['lab'])
