"""The library the tests run on: the asset repository's core set plus the lab set and the test-only set synth, built once per
process into one tree (`assets/` of a private temporary directory) as a workspace loads it. `tests/__init__.py` puts the
tree's parent on sys.path, so `from assets.operators._common import ...` in a test reads this tree."""
import atexit
import shutil
import tempfile
from pathlib import Path

from hicagent.library.sets import assemble_sources

ROOT = Path(__file__).resolve().parents[2]
REPO = ROOT / 'assets'                      # the asset repository: sets/core, sets/lab
SYNTH_SET = ROOT / 'tests/asset-sets/synth'  # the test-only set: the synthetic assembly synth1
TEST_SETS = ('lab', str(SYNTH_SET))          # what the tests enable besides core (the root conftest does the same)

_TREES = {}


def library_tree(requested=TEST_SETS):
    """The library tree of core plus the requested sets (default: the test sets): one root with every set's files and the
    merged definition files. Built once per process; removed at exit."""
    key = tuple(str(r) for r in requested)
    if key not in _TREES:
        parent = Path(tempfile.mkdtemp(prefix='hicagent-libtree-'))
        atexit.register(shutil.rmtree, parent, ignore_errors=True)
        _TREES[key] = assemble_sources(REPO, list(key), parent / 'assets')
    return _TREES[key]
