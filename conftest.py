"""Test isolation for every test in this repository (docs/TESTING.md).

Tiers are directories, not markers: `scripts/test/tier.sh core` runs tests/core (blocks every commit);
`scripts/test/tier.sh e2e` runs tests/e2e (blocks nothing; on demand and on a schedule).

Before anything is collected, the settings a developer or a lab
machine may have exported are cleared and the XDG directories point into a private temporary directory, so no
test reads ~/.config/hicagent/config.yaml, an exported registry, or a lab data root. `HICAGENT_REGISTRY` points
at a synthetic registry with one dataset, `toy` (tests/helpers/synthetic.py), so a test that opens `toy`
without a registry argument works on a fresh clone. Set HICAGENT_TEST_KEEP_ENV=1 to keep the caller's settings
(the private integration repository runs these helpers against the lab configuration that way).
"""
import os
import shutil
import tempfile
from pathlib import Path

import pytest

# Settings read by hicagent_config.Config, and model credentials no test may use; cleared unless HICAGENT_TEST_KEEP_ENV=1.
CLEARED = ('HICAGENT_CONFIG', 'HICAGENT_HOME', 'HICAGENT_REGISTRY', 'HICAGENT_REFERENCES', 'HICAGENT_IMAGES',
           'HICAGENT_RUNS', 'HICAGENT_WORKSPACES', 'HICAGENT_SCRATCH', 'HICAGENT_CACHE', 'HICAGENT_ASSETS', 'HICAGENT_ASSET_SETS',
           'HICAGENT_SCRUB_ROOTS', 'HICAGENT_DATASET', 'HICAGENT_INTEGRATION_REPO',
           'ANTHROPIC_BASE_URL', 'ANTHROPIC_API_KEY', 'OPENAI_BASE_URL', 'OPENAI_API_KEY')

_private = None


def pytest_configure(config):
    global _private
    if os.environ.get('HICAGENT_TEST_KEEP_ENV') == '1':
        return
    _private = Path(tempfile.mkdtemp(prefix='hicagent-test-env-'))
    # matplotlib keeps its font cache under the XDG cache; it is not a hicagent setting, and rebuilding it in every
    # worker and every step process costs minutes of CPU per run, so it stays where it was
    cache = os.environ.get('XDG_CACHE_HOME') or str(Path.home() / '.cache')
    os.environ.setdefault('MPLCONFIGDIR', str(Path(cache) / 'matplotlib'))
    for name in CLEARED:
        os.environ.pop(name, None)
    # Synthetic core/e2e tests run in the supplied test environment. Tests of
    # image selection and transport explicitly choose their runner mode.
    os.environ['HICAGENT_RUNNER'] = 'host'
    for name in ('XDG_CONFIG_HOME', 'XDG_DATA_HOME', 'XDG_CACHE_HOME', 'XDG_STATE_HOME'):
        path = _private / name.lower()
        path.mkdir()
        os.environ[name] = str(path)
    os.environ['HICAGENT_HOME'] = str(_private / 'hicagent-home')
    # The library the tests run on: core, the lab set (the six shipped queries) and the test-only set synth (the
    # synthetic assembly synth1 of the toy dataset). A test of core alone passes asset_sets itself.
    os.environ['HICAGENT_ASSET_SETS'] = os.pathsep.join(['lab', str(Path(__file__).resolve().parent / 'tests/asset-sets/synth')])
    from tests.helpers.synthetic import synthetic_registry
    os.environ['HICAGENT_REGISTRY'] = str(synthetic_registry(_private))


def pytest_unconfigure(config):
    if _private is not None:
        shutil.rmtree(_private, ignore_errors=True)


@pytest.hookimpl(wrapper=True)
def pytest_collection_modifyitems(config, items):
    yield
    if not config.getoption('loadgroup', False):
        return
    # xdist 3.8 appends group suffixes to _nodeid. Pytest 9.2 reads nodeid
    # from the structured id, so copy the suffix before xdist sends the list.
    for item in items:
        grouped_nodeid = getattr(item, '_nodeid', '')
        if grouped_nodeid.startswith(item.nodeid + '@'):
            item._id = type(item.id).parse(grouped_nodeid)
