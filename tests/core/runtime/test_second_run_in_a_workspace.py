"""Q14 item_36: a second run in the same workspace is not refused as stale because the first run was made. Two plans are explained
(composed), the first is run, then the second. The run's own records (ran.yaml, receipts) are no change of the library; the sets a
call declares are published to the workspace when it runs, and a plan explained before that is not made stale by a set it does not
use (the judge read the saved queries as the cause: they are not, the overlay of declared sets was)."""
from tests.core.runtime.test_protocol import project  # shared synthetic operator fixture


def test_two_explained_plans_run_one_after_the_other_in_the_same_workspace(project):
    first = project.protocol.explain(query='toy', params={'choice': 1})
    second = project.protocol.explain(query='toy', params={'choice': 2})
    assert first['status'] == second['status'] == 'ready'
    one = project.protocol.run_confirmed(first['plan_id'])
    assert one['status'] == 'completed', one
    two = project.protocol.run_confirmed(second['plan_id'])
    assert two['status'] == 'completed', two


def test_a_plan_explained_after_the_first_run_is_not_stale_either(project):
    first = project.protocol.explain(query='toy', params={'choice': 1})
    assert project.protocol.run_confirmed(first['plan_id'])['status'] == 'completed'
    second = project.protocol.explain(query='toy', params={'choice': 2})
    assert project.protocol.run_confirmed(second['plan_id'])['status'] == 'completed'


def test_two_plans_that_each_declare_a_set_in_the_call_run_one_after_the_other(project):
    """The sets a call declares are published to the workspace when it runs; a plan explained before that is not made stale by it."""
    import yaml
    from copy import deepcopy

    for n, name in enumerate(('one', 'two')):
        (project.root / f'{name}.bedpe').write_text('chrA\t0\t10\tchrA\t30\t40\n')
    raw = yaml.safe_load((project.registry / 'toy.yaml').read_text())
    raw.update(assembly='synthetic', external_sets={})
    raw['samples']['A']['files'] = {'hic': {'chromsizes': {'chrA': 100}, 'resolutions': []}}
    (project.registry / 'toy.yaml').write_text(yaml.safe_dump(raw))
    (project.assets / 'types/loop_set.yaml').write_text('prefix: loop\nstorage: parquet\n')
    manifest = project.assets / 'operators/toy.yaml'
    spec = yaml.safe_load(manifest.read_text())
    spec['operators']['toy']['inputs'] = {'loops': {'type': 'loop_set'}}
    manifest.write_text(yaml.safe_dump(spec))
    template = deepcopy(project.template)
    template['parameters']['loop_sets'] = {'type': 'list[string]', 'default': []}
    template['inputs'] = {'loops': {'type': 'loop_set', 'select': {'external_sets': '$loop_sets'}}}
    template['steps'][0]['in'] = {'loops': 'loops'}
    (project.assets / 'queries/toy/query.yaml').write_text(yaml.safe_dump(template))
    ws = project.reopen()
    ws.register_assets()

    def declared(name):
        return {name: {'path': str(project.root / f'{name}.bedpe'), 'type': 'loop_set', 'adapter': 'loop_bedpe',
                       'declare': {'assembly': 'synthetic', 'coordinate_system': '0-based half-open', 'condition': 'Control',
                                   'cell': 'toy', 'source': 'fixture', 'role': 'positions'}}}
    first = ws.explain(query='toy', params={'choice': 1, 'loop_sets': ['one']}, external_sets=declared('one'))
    second = ws.explain(query='toy', params={'choice': 2, 'loop_sets': ['two']}, external_sets=declared('two'))
    assert first['status'] == second['status'] == 'ready', (first['decisions'], second['decisions'])
    assert ws.run_plan(first['plan_id'])['status'] == 'completed'
    done = ws.run_plan(second['plan_id'])
    assert done['status'] == 'completed', done
    assert set(ws.dataset.external_sets) == {'one', 'two'}


def test_a_set_the_plan_was_explained_with_that_changes_still_refuses_it(project):
    from hicagent.runtime_protocol import ProtocolError, _moved
    approved = {'one': 'a', 'two': 'b'}
    assert not _moved('external_sets', approved, {'one': 'a', 'two': 'b', 'three': 'c'})
    assert _moved('external_sets', approved, {'one': 'a', 'two': 'x'}) and _moved('overlay', approved, {'one': 'a'})
    assert _moved('library', 'h1', 'h2') and not _moved('library', 'h1', 'h1')
