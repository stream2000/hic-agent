"""Settings layers (C-CFG-1): no file means defaults under the user's XDG directories; then the XDG YAML, the file
`HICAGENT_CONFIG` names, and environment variables override one another in that order."""
import pytest

from hicagent_config import Config


@pytest.fixture(autouse=True)
def no_settings_but_the_ones_a_test_sets(monkeypatch, tmp_path):
    """The root conftest points the settings at a synthetic home and registry; these tests start from nothing."""
    for key in ('HICAGENT_CONFIG', 'HICAGENT_HOME', 'HICAGENT_REGISTRY', 'HICAGENT_ASSETS', 'HICAGENT_WORKSPACES',
                'HICAGENT_SCRATCH', 'HICAGENT_REFERENCES', 'HICAGENT_IMAGES', 'HICAGENT_RUNS', 'HICAGENT_CACHE',
                'HICAGENT_DATASET'):
        monkeypatch.delenv(key, raising=False)
    for name in ('config', 'data', 'cache'):
        monkeypatch.setenv(f'XDG_{name.upper()}_HOME', str(tmp_path / name))


def registry(path):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text('assembly: test\nsamples: {control: {replicate: 1}}\n')
    return path


def test_with_no_settings_every_default_lives_under_the_users_xdg_directories(tmp_path):
    settings = Config()
    home = tmp_path / 'data/hicagent'
    assert settings.file == tmp_path / 'config/hicagent/config.yaml' and not settings.file.exists()
    assert settings.home == home
    for place in (settings.registry, settings.references, settings.images, settings.runs, settings.workspaces,
                  settings.scratch):
        assert home in place.parents, place
    assert settings.cache == tmp_path / 'cache/hicagent'


def test_workspace_uses_xdg_yaml_and_explicit_overrides(tmp_path, monkeypatch):
    from hicagent.api import Workspace

    config_path = tmp_path / 'config/hicagent/config.yaml'
    config_path.parent.mkdir(parents=True)
    config_path.write_text('home: state\nregistry: dataset/toy.yaml\nassets: library\n')
    monkeypatch.setenv('HICAGENT_ASSET_SETS', '')      # this test's repository holds only a base set
    (config_path.parent / 'library/sets/core').mkdir(parents=True)      # the configured asset repository, with its base set
    (config_path.parent / 'library/sets/core/assetset.yaml').write_text('name: core\n')
    yaml_registry = registry(config_path.parent / 'dataset/toy.yaml')
    ws = Workspace('toy')
    assert ws.dataset.path == yaml_registry
    assert ws.assets_dir == config_path.parent / 'library'
    assert ws.store.root == config_path.parent / 'state/workspaces/toy'

    env_registry = registry(tmp_path / 'env/toy.yaml')
    monkeypatch.setenv('HICAGENT_REGISTRY', str(env_registry.parent))
    monkeypatch.setenv('HICAGENT_WORKSPACES', str(tmp_path / 'workspaces'))
    assert Workspace('toy').dataset.path == env_registry
    assert Workspace('toy').store.root == tmp_path / 'workspaces/toy'
    assert Workspace('toy', registry_dir=yaml_registry, root=tmp_path / 'explicit').store.root == tmp_path / 'explicit'


def test_explicit_config_selects_reference_root_and_image_override(tmp_path, monkeypatch):
    config_path = tmp_path / 'site.yaml'
    config_path.write_text('references: inputs\nimages: containers\ncontainer_images: {test: override.sif}\n')
    monkeypatch.setenv('HICAGENT_CONFIG', str(config_path))
    settings = Config()
    record = {'path': 'genome.fa'}
    bundled = tmp_path / 'library'
    assert settings.reference_path(record, bundled) == bundled / 'genome.fa'
    assert settings.reference_path(dict(record, external=True), bundled) == tmp_path / 'inputs/genome.fa'
    image = {'path': 'docker://example/tool:1', 'local': 'cached.sif'}
    assert settings.image_path('test', image) == str(tmp_path / 'containers/override.sif')
    assert settings.image_path('other', image) == str(tmp_path / 'containers/cached.sif')

    config_path.unlink()
    with pytest.raises(FileNotFoundError):  # a named file that is not there is an error, not a silent default
        Config()
    monkeypatch.delenv('HICAGENT_CONFIG')
    # no images root set: the local build still runs from the default root, never the registry path
    assert Config().image_path('test', image) == str(Config().images / 'cached.sif')
    config_path.write_text("container_images: {test: 'docker://example/tool@sha256:abc'}\n")
    monkeypatch.setenv('HICAGENT_CONFIG', str(config_path))
    assert Config().image_path('test', image) == 'docker://example/tool@sha256:abc'   # only an explicit choice pulls
