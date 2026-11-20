"""A refusal lists its errors in the same order whatever the interpreter's hash seed (B23, found by W4).

The compiler used to loop over `supplied.keys() - declarations.keys()` and similar set differences, so two runs of the same
request gave the same errors in different orders (PYTHONHASHSEED), and identical runs looked different to the
reproducibility checks. Several unknown parameters and unknown checks at once hit the unknown-parameter and unknown-check
loops; the order is the request's own (parameters) or sorted (checks). Synthetic toy registry; plan only.
In e2e, not core: two cold interpreters each load the library (about 14 s alone, 54 s beside a parallel core tier)."""
import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
SCRIPT = """
import json, sys
from tests.helpers.engine import toy_workspace
from pathlib import Path
ws = toy_workspace(Path(sys.argv[1]))
params = {n: 1 for n in ('zeta_x', 'alpha_x', 'mu_x', 'beta_x', 'omega_x', 'gamma_x', 'kappa_x')}
plan = ws.compose(['compartment_strength'], params=params, accept=['zz_check', 'aa_check', 'mm_check', 'bb_check'], plan_only=True)
print(json.dumps({'status': plan['status'], 'errors': plan['errors']}, default=str))
"""


def refusal(seed):
    env = dict(os.environ, PYTHONHASHSEED=str(seed), PYTHONPATH=os.pathsep.join([str(ROOT), str(ROOT / 'src')]))
    with tempfile.TemporaryDirectory() as tmp:
        done = subprocess.run([sys.executable, '-c', SCRIPT, tmp], capture_output=True, text=True, cwd=ROOT, env=env)
    assert done.returncode == 0, done.stderr[-2000:]
    return json.loads(done.stdout.splitlines()[-1])


def test_a_refusal_lists_its_errors_in_a_fixed_order_whatever_the_hash_seed():
    first = refusal(1)
    where = [e['where'] for e in first['errors']]
    assert first['status'] == 'needs_input' and len(where) >= 8, first
    assert [w for w in where if w.startswith('params.')] == [f'params.{n}_x' for n in
                                                              ('zeta', 'alpha', 'mu', 'beta', 'omega', 'gamma', 'kappa')]
    assert refusal(2) == first
