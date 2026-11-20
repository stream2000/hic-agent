"""The README quick start works as written for a new user (publish audit Q2, Q13).

Every other test runs under the root conftest, which fixes the runner and enables the lab set, so no gate saw what a
new user gets. Here the README's Python block runs in a fresh process with none of that: no conftest settings, no
HICAGENT_ASSET_SETS, only what the README itself tells the reader to set (the registry, and the host runner when
there is no worker image) on the toy dataset.
"""
import os
import re
import subprocess
import sys
import tempfile
from pathlib import Path

from tests.helpers.synthetic import synthetic_registry

ROOT = Path(__file__).resolve().parents[3]


def quick_start():
    readme = (ROOT / 'README.md').read_text()
    section = readme.split('## Run a query', 1)[1]
    return re.search(r'```python\n(.*?)```', section, re.S).group(1).replace('my_dataset', 'toy')


def run_as_a_new_user(code):
    with tempfile.TemporaryDirectory(prefix='hicagent-quickstart-') as tmp:
        tmp = Path(tmp)
        env = {'PATH': os.environ['PATH'], 'HOME': str(tmp / 'home'), 'PYTHONPATH': str(ROOT / 'src'),
               'HICAGENT_HOME': str(tmp / 'hicagent-home'), 'HICAGENT_REGISTRY': str(synthetic_registry(tmp)),
               'HICAGENT_RUNNER': 'host'}
        return subprocess.run([sys.executable, '-c', code], env=env, cwd=tmp, text=True, capture_output=True,
                              timeout=600)


def test_the_readme_quick_start_asks_and_explains_with_no_test_configuration():
    done = run_as_a_new_user(quick_start())
    assert done.returncode == 0, done.stderr[-2000:]
    assert 'needs_input' in done.stdout and 'factor_groups' in done.stdout, done.stdout[-2000:]


def test_core_alone_is_the_default_and_the_readme_says_so():
    without_lab = quick_start().replace(', asset_sets=["lab"]', '')
    assert without_lab != quick_start()
    done = run_as_a_new_user(without_lab)
    assert done.returncode != 0 and 'is not a template of this asset set' in done.stderr, done.stderr[-2000:]
