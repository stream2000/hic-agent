"""scripts/test/tier.sh and its syntax check (C-TOOL-1): the paths given are exactly what runs, a path that does not
exist stops the run before anything else, and a file that does not parse is named. 2026-11-15: a tier run given 19
test files ran the whole repository and none of the 19, and the summary said all green."""
import os
import shutil
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT / 'scripts/test'))
import syntax_check  # noqa: E402


def mini_checkout(tmp_path):
    """A one-file checkout with the real tier scripts and one passing and one failing test."""
    checkout = tmp_path / 'checkout'
    shutil.copytree(ROOT / 'scripts/test', checkout / 'scripts/test', ignore=shutil.ignore_patterns('__pycache__'))
    shutil.copy(ROOT / 'conftest.py', checkout)
    (checkout / 'src').mkdir()
    shutil.copy(ROOT / 'src/hicagent_config.py', checkout / 'src')
    (checkout / 'tests/core').mkdir(parents=True)
    (checkout / 'tests/core/test_green.py').write_text('''\
import pytest

pytestmark = pytest.mark.xdist_group("shared-run")

@pytest.fixture(scope="module", autouse=True)
def run_once(tmp_path_factory):
    # Sibling worker basetemps share this parent. A second setup fails.
    (tmp_path_factory.getbasetemp().parent / "fixture-built").touch(exist_ok=False)

@pytest.mark.parametrize("case", [1, 2])
def test_green(case, pytestconfig):
    assert pytestconfig.workerinput["workercount"] == 2
''')
    (checkout / 'tests/core/test_red.py').write_text('def test_red():\n    assert False\n')
    return checkout


def tier(checkout, tmp_path, *args):
    env = {**os.environ, 'CONDA_PREFIX': sys.prefix, 'HICAGENT_RUNS': str(tmp_path / 'runs'),
           'HICAGENT_TEST_SCRATCH': str(tmp_path / 'scratch'), 'HICAGENT_CONFIG': str(tmp_path / 'none.yaml'),
           'HICAGENT_MAX_PROCS': '2', 'HICAGENT_TEST_KEEP_ENV': '1'}
    env.pop('PYTEST_WORKERS', None)
    (tmp_path / 'none.yaml').write_text('{}\n')
    return subprocess.run(['bash', str(checkout / 'scripts/test/tier.sh'), 'core', *args], env=env, cwd=checkout,
                          capture_output=True, text=True, timeout=120)


def test_tier_sh_runs_exactly_the_paths_given_and_stops_on_a_path_that_does_not_exist(tmp_path):
    checkout = mini_checkout(tmp_path)
    done = tier(checkout, tmp_path, 'tests/core/test_green.py')
    assert done.returncode == 0, done.stdout + done.stderr  # the failing file was not run
    records = sorted((tmp_path / 'runs/tests').iterdir())
    missing = tier(checkout, tmp_path, 'tests/core/test_green.py', 'tests/core/no_such_test.py')
    assert missing.returncode == 2, missing.stdout + missing.stderr
    assert sorted((tmp_path / 'runs/tests').iterdir()) == records  # stopped before a run was even recorded


def test_a_file_that_does_not_parse_is_named_and_nothing_is_written(tmp_path):
    (tmp_path / 'pkg').mkdir()
    (tmp_path / 'pkg/good.py').write_text('x = f"{1 + 1}"\n')
    (tmp_path / 'pkg/bad.py').write_text('def f(:\n    pass\n')
    (tmp_path / 'scratch').mkdir()
    (tmp_path / 'scratch/ignored.py').write_text('def (\n')
    before = sorted(p.relative_to(tmp_path) for p in tmp_path.rglob('*'))
    assert [(p, line) for p, line, _ in syntax_check.broken(tmp_path)] == [('pkg/bad.py', 1)]
    script = ROOT / 'scripts/test/syntax_check.py'
    done = subprocess.run([sys.executable, str(script), str(tmp_path)], capture_output=True, text=True)
    assert done.returncode == 1 and 'pkg/bad.py' in done.stdout
    assert sorted(p.relative_to(tmp_path) for p in tmp_path.rglob('*')) == before  # no __pycache__
    (tmp_path / 'pkg/bad.py').write_text('def f():\n    pass\n')
    assert subprocess.run([sys.executable, str(script), str(tmp_path)]).returncode == 0
