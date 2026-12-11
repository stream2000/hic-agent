# Testing

The tests prove that the runtime (`src/hicrun`, `bin/hic`) still keeps its promises to a caller. They are
small on purpose: a test that fails while the code is right costs more than it saves.

## One tier

| tier | where | what it guards | when it runs | blocks |
|---|---|---|---|---|
| **core** (alias `all`) | `tests/` (and `eval/tests/` where `eval/` is present) | behaviors a caller of hicrun relies on: job keys and reuse, heavy-step reuse (conversion, balancing), GPU jobs, inputs (given, handed on with a sample's label, made by another measure, pooled per condition, joined on the chromosomes both calls read) and registered feature files, the call result and the run log, the definition fields (`readings:`, `problems:`, `auto:`); the container engines and first-use fetches (network and engine mocked), setup (config, doctor, agents, `hic ask`), registration, export and replay, and the records `hic wait`, `hic history` and `hic ui` read | every commit, every hand-back | **yes** |

The asset set's own tests (recipes run in their registered images on small inputs against archived outputs, and
the checks of the definition files) are not in this repository. They are the integration test: pytest in the assets
repository, run against a core checkout:

```bash
scripts/test/integration.sh <images directory> <this checkout> [pytest options]   # in the assets repository
scripts/test/integration.sh <images> <this checkout> -k 'decay or e1_inputs'      # groups and scripts by name; --row <id> for one row
scripts/test/integration.sh <images> <this checkout> --references               # before a release: the reference scripts run again too
```

Tests that need real lab data (registries, references, real images on real maps) are not in this repository either.

## Running

```bash
scripts/test/tier.sh core                                  # every commit; about 10-15 s with 8-32 workers
scripts/test/tier.sh core tests/test_gpu_jobs.py -k device   # only the given paths; pytest options pass through
scripts/test/clean_env.sh                                  # the tier in an offline container with no lab paths (HICAGENT_CLEAN_IMAGE)
```

`tier.sh` uses the active Conda environment (`environment.yml`). In order it:

1. compiles every `.py` file of the checkout (`scripts/test/syntax_check.py`), and `src/` and `assets/` again under
   the Python `bin/hic` runs (`HICRUN_PYTHON`, else `/usr/bin/python3`, often older), and stops with exit 4 naming the
   file that does not parse; checks the environment (Python 3.12, PyYAML, pytest, pytest-timeout, pytest-xdist) and stops
   with exit 3 and the reason when something is missing;
2. copies the checkout to a private scratch directory (`HICAGENT_TEST_SCRATCH`, default `~/.cache/hicagent/tests`)
   and runs there, so a test never writes into the directory it was started from. It uses `PYTEST_WORKERS` if set
   (`0` for serial), then `HICAGENT_MAX_PROCS`, then the lesser of `nproc` and 32;
3. writes `SUMMARY.md`, `junit.xml` and `pytest.log` under `<runs>/tests/<date-time-host-tier-pid>/` (`runs` from
   `hicagent_config`, default `~/.local/share/hicagent/runs`) and prints the summary. A test over 20 s is named there.

A path that does not exist stops the run with exit 2 before anything runs. Plain `pytest` also works (it collects
`tests`, the `testpaths` in `pyproject.toml`), but use `tier.sh` for a result you report.

## Isolation

The root `conftest.py` runs before collection. It clears exported `HICRUN_*` settings, the `hicagent_config`
settings and model endpoint variables, and points `XDG_CONFIG_HOME`, `XDG_DATA_HOME`, `XDG_CACHE_HOME` and
`XDG_STATE_HOME` into a private temporary directory. Every test also ignores the installer's
`~/.hicagent/config.yaml` and sees Apptainer as the container engine, whatever the machine has (jobs are faked; the
engine detection tests call `engine._detect`). So no test reads a lab asset set, registry, image folder or work
folder, and a fresh clone passes with no configuration. A test that needs one builds it under its own `tmp_path`.
`HICAGENT_TEST_KEEP_ENV=1` keeps the caller's settings.

## Writing a test

A test belongs here when it guards a behavior a caller relies on and would notice if it broke. Write it so:

- it asserts **outcomes**: status, values, files and their columns, job keys, reuse, the ledger;
- it never asserts wording, page text, field order, line counts or timing;
- a wait for something that must happen (an event, a child process) has no timeout of its own: pytest-timeout
  (`timeout` in `pyproject.toml`) is the one deadlock failsafe;
- it uses synthetic data only (small files and fake images written in `tmp_path`), nothing under a lab data root,
  no network, no model endpoint;
- it is fast: well under 10 s;
- it names the behavior in its function name or docstring, in one sentence.

## When a test fails

Read the first line of each failure in `SUMMARY.md`, then decide which case it is:

- **The code is wrong.** Fix the code. The test was right.
- **The code is right and the test pinned a detail or an old output.** Delete the test, or loosen it to the
  outcome it should guard, in the same commit, and say why in the commit message. Do not re-pin the expectation.
- **The behavior changed on purpose.** Change the test to the new behavior and say what changed and why.
- **It depends on the machine or on timing** (passes on one host, fails on another, passes on a rerun). Rewrite
  it to look at results or the order of events, or delete it. A known failure is never left in the tier.
