"""The find page belongs to the asset set: a set without one is refused when the server opens it and when find is
called. One bad workspace question never takes find or the lists down; a flow with one is refused. Synthetic toy
registry (the engine `project` fixture)."""
import pytest
import yaml

from hicagent.mcp_server import create_server


def test_a_set_that_registers_no_find_page_is_refused_at_open_and_by_find(project):
    ws, _, assets, registry = project
    manifest = assets / 'sets/core/assetset.yaml'
    spec = yaml.safe_load(manifest.read_text())
    assert create_server('toy', ws.store.root, assets, registry)   # with its page it opens
    del spec['response']
    manifest.write_text(yaml.safe_dump(spec))
    ws.register_assets()
    with pytest.raises(ValueError):
        create_server('toy', ws.store.root, assets, registry)
    with pytest.raises(ValueError):
        ws.find('Did the boundaries weaken?')


BAD_ENTRY = {'I want to know which contacts gain after cohesin loss': 'compare, then classify'}   # YAML of an unquoted ': '


def test_a_workspace_question_with_a_mapping_entry_is_skipped_by_find_and_catalog_and_a_flow_with_one_is_refused(project):
    ws, flow, assets, _ = project
    bad = yaml.safe_load((assets / 'sets/lab/queries/reference-boundaries/query.yaml').read_text())
    bad.update(name='contact-classes', questions=['Which contacts gain?', BAD_ENTRY])
    (ws.local / 'queries/contact-classes').mkdir(parents=True)
    (ws.local / 'queries/contact-classes/query.yaml').write_text(yaml.safe_dump(bad))
    page = ws.find('Which contacts gain after cohesin loss?')['page']   # answers, and names what it skipped
    listed = ws.catalog('questions')
    assert 'contact-classes' in page and 'contact-classes' in listed
    assert 'reference-boundaries' in listed                              # the rest of the list is still there
    written = yaml.safe_load(flow.read_text())
    written['questions'] = [BAD_ENTRY]
    flow.write_text(yaml.safe_dump(written))
    with pytest.raises(ValueError):
        ws.run(flow=str(flow), plan_only=True)
