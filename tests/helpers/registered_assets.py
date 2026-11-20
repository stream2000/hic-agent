"""Session asset registrations for engine tests; each workspace keeps its own database.

Engine tests exercise discovery, planning, execution and edits to registered
libraries. A library tree already validated this session is not validated again;
every new tree still validates. Dedicated registry tests do not install this fixture.
"""
import fcntl
from hashlib import sha256
from pathlib import Path
import pickle

import pytest
import yaml

from hicagent.workspace import registry
from hicagent_config import Config, registry_file


def validation_context():
    config = Config()
    toy = registry_file(config.registry, 'toy')
    return (str(toy), toy.read_bytes() if toy.exists() else None,
            str(config.references), str(config.images), registry.dumps(config.values))


def validation_inputs(source):
    """External validation inputs are not covered by the asset snapshot digest."""
    config = Config()
    paths = {}

    def references(value):
        if isinstance(value, dict):
            if 'path' in value:
                if value.get('external') or Path(value['path']).expanduser().is_absolute():
                    path = config.reference_path(value, source / 'references')
                    paths['reference:' + str(path)] = path
            else:
                for child in value.values():
                    references(child)
        elif isinstance(value, list):
            for child in value:
                references(child)

    for path in sorted((source / 'references/assemblies').glob('*.yaml')):
        references(yaml.safe_load(path.read_text()))
    records = {path.stem: yaml.safe_load(path.read_text()) for path in sorted((source / 'references/images').glob('*.yaml'))}
    records = {**config.get('execution_images', {}), **records}
    for name, record in records.items():
        path = config.image_path(name, record)
        if '://' not in path:
            paths['image:' + name] = Path(path)
    identities = []
    for name, path in sorted(paths.items()):
        try:
            stat = path.stat()
            identity = (str(path), stat.st_dev, stat.st_ino, stat.st_size, stat.st_mtime_ns, stat.st_ctime_ns)
        except FileNotFoundError:
            identity = None
        identities.append((name, identity))
    return identities


@pytest.fixture(scope='session')
def registered_libraries(tmp_path_factory, request, testrun_uid):
    # xdist workers have sibling basetemps in this one test run. Only fixture
    # registration rows are shared; each test still gets independent DB/payloads.
    base = tmp_path_factory.getbasetemp()
    if hasattr(request.config, 'workerinput'):
        base = base.parent
    # Serial pytest sessions use sibling pytest-N basetemps. Never place their
    # validation seeds in a common parent, and key xdist sharing by invocation.
    root = base / ('registered-library-seeds-' + testrun_uid)
    root.mkdir(exist_ok=True)
    return root, validation_context(), {}


@pytest.fixture(scope='module', autouse=True)
def reuse_registered_libraries(registered_libraries):
    """Validation (the separate process that loads the library and runs its self-check) is what costs; it runs once
    per distinct library tree and validation context this session. Snapshots, per-set revisions, database rows and
    pinned trees are written by the normal registration path in every workspace."""
    validate = registry._validate_staged
    seeds, default_context, done = registered_libraries

    def cached(root, revision):
        context = validation_context()
        # Root conftest gives each worker the same read-only synthetic data at
        # different temporary registry paths. Changed settings get a separate key.
        context = 'default-synthetic-fixture' if context == default_context else context
        key = sha256(pickle.dumps((registry._snapshot(Path(root))[0], context, validation_inputs(Path(root))))).hexdigest()
        marker = seeds / (key + '.validated')
        if key in done or marker.exists():
            return
        with (seeds / (key + '.lock')).open('ab') as lock:
            fcntl.flock(lock, fcntl.LOCK_EX)
            if not marker.exists():
                validate(root, revision)
                marker.touch()
        done[key] = True

    # Module scope includes discovery/MCP fixtures that open a library during
    # their own setup. It ends before a dedicated runtime test module begins.
    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(registry, '_validate_staged', cached)
        yield
