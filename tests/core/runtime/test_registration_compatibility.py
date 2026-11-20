"""Registration preserves YAML acceptance and the renderer's fresh interpreter."""
from pathlib import Path

import pytest

from hicagent.workspace.registry import register_assets, registered_library
from tests.core.runtime.test_registry_validation import project  # noqa: F401


@pytest.mark.parametrize(('text', 'accepted'), [
    ('description: |\n  \tindented value\n', True),
    ('label:\tvalue\n', False),
])
def test_registration_preserves_yaml_tab_rules(project, text, accepted):
    store, repository, source = project.store, project.repository, project.source
    (source / 'assetset.yaml').write_text('name: core\nversion: test\nenvironment: env.yaml\n')
    (source / 'metadata.yaml').write_text(text)

    if accepted:
        record = register_assets(store, repository)
        assert (Path(record['root']) / 'metadata.yaml').read_text() == text
    else:
        with pytest.raises(ValueError, match='Asset validation failed'):
            register_assets(store, repository)
        with pytest.raises(FileNotFoundError):
            registered_library(store, repository, bootstrap=False)


def test_renderer_check_has_no_state_from_composer_import(project):
    (project.source / 'tools/render.py').write_text('''
import builtins

def compose(*args, **kwargs):
    return {}

if __name__ == '__main__':
    assert not hasattr(builtins, '_hicagent_composer_imported'), 'composer import leaked into CLI'
else:
    builtins._hicagent_composer_imported = True
''')

    record = register_assets(project.store, project.repository)

    root, _ = registered_library(project.store, project.repository, bootstrap=False)
    assert root == Path(record['root'])
