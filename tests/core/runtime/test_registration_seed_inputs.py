"""The engine registration fixture cannot hide changed external validation inputs."""
import pytest
import yaml

from hicagent.workspace.registry import register_assets
from hicagent.workspace.store import Store
from tests.helpers.registered_assets import registered_libraries, reuse_registered_libraries


@pytest.mark.parametrize('kind', ['reference', 'image'])
def test_seed_revalidates_changed_external_payload(tmp_path, kind):
    repository = tmp_path / 'assets'
    assets = repository / 'sets/core'
    for directory in ('operators', 'tools', 'references/assemblies', 'references/images'):
        (assets / directory).mkdir(parents=True)
    payload = tmp_path / 'external-payload'
    payload.write_text('valid')
    (assets / 'assetset.yaml').write_text('name: core\nversion: test\nenvironment: env.yaml\ncomposer: tools/render.py\n')
    (assets / 'env.yaml').write_text('name: synthetic\n')
    (assets / 'operators/_common.py').write_text('')
    (assets / 'tools/render.py').write_text(
        'from pathlib import Path\nimport sys\n'
        'def compose(*args, **kwargs): pass\n'
        'if __name__ == "__main__":\n'
        f'    if Path({str(payload)!r}).read_text() != "valid": sys.exit("external payload failed validation")\n')
    if kind == 'reference':
        document = {
            'fasta': {'path': str(payload), 'external': True, 'size': 5, 'sha256': 'synthetic'},
            'chromsizes': {'path': str(payload), 'external': True, 'size': 5, 'sha256': 'synthetic', 'chromsizes': {'chr1': 10}}}
        name = 'assemblies/synthetic.yaml'
    else:
        document = {'path': str(payload), 'external': True, 'size': 5, 'sha256': 'synthetic'}
        name = 'images/synthetic.yaml'
    (assets / 'references' / name).write_text(yaml.safe_dump(document))
    first = Store(tmp_path / 'one')
    register_assets(first, repository)
    # Same snapshot, changed external bytes. A seed hit would skip the checker.
    payload.write_text('invalid payload')
    second = Store(tmp_path / 'two')
    with pytest.raises(ValueError, match='external payload failed validation'):
        register_assets(second, repository)
    with second._connect() as db:
        assert db.execute('SELECT count(*) FROM active_assets').fetchone()[0] == 0


def test_registration_validates_on_a_machine_without_the_worker_image(tmp_path, monkeypatch):
    """The validation plans and runs no job: the image runner and a missing image must not stop a registration."""
    monkeypatch.setenv('HICAGENT_RUNNER', 'image')
    repository = tmp_path / 'assets'
    assets = repository / 'sets/core'
    for directory in ('operators', 'tools'):
        (assets / directory).mkdir(parents=True)
    (assets / 'assetset.yaml').write_text('name: core\nversion: test\nenvironment: env.yaml\ncomposer: tools/render.py\n')
    (assets / 'env.yaml').write_text('name: synthetic\n')
    (assets / 'operators/_common.py').write_text('')
    (assets / 'tools/render.py').write_text(
        'import os, sys\ndef compose(*args, **kwargs): pass\nif __name__ == "__main__" and os.environ.get("HICAGENT_RUNNER") != "host":\n'
        '    sys.exit("validation planned with the image runner")\n')
    register_assets(Store(tmp_path / 'ws'), repository)
