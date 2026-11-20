"""Registration keeps renderer planning on a private candidate until checks pass."""

from pathlib import Path
from types import SimpleNamespace
import shutil

import pytest
import yaml

from hicagent.workspace.registry import register_assets, registered_library
from hicagent.workspace.store import Store
from tests.helpers.library import REPO, TEST_SETS


RENDERER = '''
import os
from pathlib import Path
from shutil import copytree
import sys
from tempfile import TemporaryDirectory

from hicagent.workspace.registry import register_assets
from hicagent.workspace.store import Store


def compose(*args, **kwargs):
    raise AssertionError('This fixture plans a named query')


def check():
    # Bound a regression to one extra renderer instead of a recursive process tree.
    if os.environ.get('TEST_RENDER_ENTERED'):
        sys.exit('Renderer re-entered from a different validation')
    os.environ['TEST_RENDER_ENTERED'] = '1'
    candidate = Path(__file__).resolve().parents[1]
    with TemporaryDirectory() as scratch:
        work = Path(scratch)
        repository = work / 'repository'
        copytree(candidate, repository / 'sets/core')
        store = Store(work / 'ws')
        try:
            register_assets(store, repository)
        except ValueError as error:
            assert 'Cannot register an asset revision while checking one' in str(error)
        else:
            raise AssertionError('Candidate was registered in a renderer workspace')
        with store._connect() as db:
            for table in ('active_assets', 'asset_revisions', 'asset_files'):
                assert db.execute(f'SELECT COUNT(*) FROM {table}').fetchone()[0] == 0
    if (candidate / 'invalid').exists():
        sys.exit('Planted renderer failure after successful candidate planning')
    if (candidate / 'mutate').exists():
        (candidate / 'added-by-renderer').touch()


if __name__ == '__main__' and sys.argv[1:] == ['--check']:
    check()
'''


@pytest.fixture
def project(tmp_path, monkeypatch):
    """(store, repository, set): a repository whose only set is a toy base set `core` with a renderer that checks it."""
    monkeypatch.setenv('HICAGENT_METADATA', str(tmp_path / 'metadata'))
    repository = tmp_path / 'assets'
    source = repository / 'sets/core'
    (source / 'tools').mkdir(parents=True)
    (source / 'operators').mkdir()
    (source / 'queries' / 'toy').mkdir(parents=True)
    (source / 'types').mkdir()
    for name, content in {
        'assetset.yaml': 'name: core\nversion: test\nenvironment: env.yaml\ncomposer: tools/render.py\n',
        'env.yaml': 'name: synthetic\n',
        'types/toy.yaml': 'prefix: toy\nstorage: text\nidentity_fields: []\n',
        'tools/render.py': RENDERER,
        'operators/_common.py': '',
        'operators/toy.py': 'def run(*args):\n    raise AssertionError("Plan-only ran an operator")\n',
        'operators/toy.yaml': 'toy: {impl: "toy.py:run", inputs: {}, outputs: {out: {type: toy}}}\n',
        'queries/toy/query.yaml': ('name: toy\ntitle: Synthetic plan\ninputs: {}\n'
                                   'steps: [{id: make, operator: toy, in: {}}]\n'
                                   'outputs: {out: {type: toy, from: make}}\n'),
    }.items():
        (source / name).write_text(content)
    return SimpleNamespace(store=Store(tmp_path / 'workspace'), repository=repository, source=source)


def test_registration_plans_in_renderer_before_activating_candidate(project):
    record = register_assets(project.store, project.repository)

    active, _ = registered_library(project.store, project.repository, bootstrap=False)
    assert active == Path(record['root'])
    assert (active / 'tools/render.py').read_text() == (project.source / 'tools/render.py').read_text()


@pytest.mark.parametrize(('plant', 'diagnostic'), [
    ('invalid', 'Planted renderer failure after successful candidate planning'),
    ('mutate', 'Asset candidate changed during validation'),
])
def test_registration_publishes_no_revision_when_candidate_fails(project, plant, diagnostic):
    store = project.store
    (project.source / plant).touch()

    with pytest.raises(ValueError, match=diagnostic):
        register_assets(store, project.repository)

    with pytest.raises(FileNotFoundError):
        registered_library(store, project.repository, bootstrap=False)
    with store._connect() as db:
        for table in ('active_assets', 'asset_revisions', 'asset_files'):
            assert db.execute(f'SELECT COUNT(*) FROM {table}').fetchone()[0] == 0
    assert not list((store.root / '.registered-assets').iterdir())


def test_shipped_assets_register_without_a_configured_test_dataset(tmp_path, monkeypatch):
    # Validation runs from the immutable staged tree, whose siblings do not
    # include the checkout's tests/helpers or synthetic contact maps.
    monkeypatch.setenv('HICAGENT_REGISTRY', str(tmp_path / 'unconfigured-registry'))
    store = Store(tmp_path / 'workspace')

    record = register_assets(store, REPO, TEST_SETS)

    root, _ = registered_library(store, REPO, TEST_SETS, bootstrap=False)
    assert root == Path(record['root'])
    assert (root / 'queries/reference-drf-segments/query.yaml').is_file()
    assert not (tmp_path / 'unconfigured-registry').exists()


def test_a_bundled_reference_outside_the_set_is_refused_and_nothing_is_activated(project, tmp_path):
    reference = tmp_path / 'reference' / 'chromsizes.tsv'
    reference.parent.mkdir()
    reference.write_text('chrA\t1000\n')
    (project.source / 'references/assemblies').mkdir(parents=True)
    (project.source / 'references/assemblies/synthetic.yaml').write_text(
        yaml.safe_dump({'chromsizes': {
            'path': '../../../reference/chromsizes.tsv', 'sha256': 'synthetic', 'size': 10, 'chromsizes': {'chrA': 1000}}}))

    with pytest.raises(ValueError, match='outside the set'):
        register_assets(project.store, project.repository)

    with project.store._connect() as db:
        assert db.execute('SELECT COUNT(*) FROM active_assets').fetchone()[0] == 0


def test_the_workspace_must_be_outside_the_asset_source(project):
    inside = Store(project.source / 'workspace')
    with pytest.raises(ValueError, match='outside the asset source'):
        register_assets(inside, project.repository)
