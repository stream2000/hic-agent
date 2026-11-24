"""The same compose request gives the same composed query whatever the interpreter's hash seed: a note or parameter
order taken from a set changed between processes (11-20: condition_separation's two switch notes swapped places)."""
import json
import os
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
SCRIPT = """
import json, sys
from tests.helpers.library import shipped
from hicagent.planner.compose import Composer
r = Composer(shipped()).compose({'name': 'x-seed', 'question': 'seed', 'measures': sys.argv[1:]})
print(json.dumps(r, sort_keys=True, default=str))
"""


def composed(seed, measures):
    env = dict(os.environ, PYTHONHASHSEED=str(seed), PYTHONPATH=os.pathsep.join([str(ROOT), str(ROOT / 'src')]))
    done = subprocess.run([sys.executable, '-c', SCRIPT, *measures], capture_output=True, text=True, cwd=ROOT, env=env)
    assert done.returncode == 0, done.stderr[-2000:]
    return json.loads(done.stdout.splitlines()[-1])


def test_a_compose_does_not_depend_on_the_hash_seed():
    measures = ['condition_separation', 'replicate_scc', 'sample_grouping']
    first = composed(1, measures)
    assert first['switched_on'], 'the case must name switches to test their order'
    for seed in (2, 3):
        assert composed(seed, measures) == first
