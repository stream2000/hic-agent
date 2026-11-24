"""The library the tests run on: the asset repository's core set plus the lab set and the test-only set synth, built once per
process into one tree (`assets/` of a private temporary directory) as a workspace loads it. `tests/__init__.py` puts the
tree's parent on sys.path, so `from assets.operators._common import ...` in a test reads this tree."""
import atexit
import os
import shutil
import tempfile
from pathlib import Path

from hicagent.library.sets import assemble_sources

ROOT = Path(__file__).resolve().parents[2]
REPO = ROOT / 'assets'                      # the asset repository: sets/core, sets/lab
SYNTH_SET = ROOT / 'tests/asset-sets/synth'  # the test-only set: the synthetic assembly synth1
TEST_SETS = ('lab', str(SYNTH_SET))          # what the tests enable besides core (the root conftest does the same)

# Where the trees go: the temporary directory this process started with, passed on to the processes it starts through the
# environment. Fixtures set TMPDIR to a test's tmp_path; a pool worker started later inherits that value, and once the
# test's directory is deleted (tmp_path_retention_policy = failed) its import of `tests` could not make its own tree.
_BASE = os.environ.setdefault('HICAGENT_TEST_LIBTREE_BASE', tempfile.gettempdir())
_TREES = {}
_SHARED = 'HICAGENT_TEST_LIBTREE'   # the default tree of the process that started this one (22 MB each)


def library_tree(requested=TEST_SETS):
    """The library tree of core plus the requested sets (default: the test sets): one root with every set's files and the
    merged definition files. Built once per process and removed at exit. A process started by a test process (a pool
    worker, a subprocess) reads the default tree of its parent instead of building its own: a core tier started about a
    hundred of them, 2 GB of its test scratch."""
    key = tuple(str(r) for r in requested)
    if key not in _TREES:
        shared = os.environ.get(_SHARED)
        if key == tuple(TEST_SETS) and shared and Path(shared).is_dir():
            _TREES[key] = Path(shared)
            return _TREES[key]
        parent = Path(tempfile.mkdtemp(prefix='hicagent-libtree-', dir=_BASE))
        atexit.register(shutil.rmtree, parent, ignore_errors=True)
        _TREES[key] = assemble_sources(REPO, list(key), parent / 'assets')
        if key == tuple(TEST_SETS):
            os.environ[_SHARED] = str(_TREES[key])
    return _TREES[key]
